from __future__ import annotations

import json
import os
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from astrbot.core.provider.provider import Provider
from astrbot.core.utils.astrbot_path import get_astrbot_temp_path
from astrbot.core.utils.session_lock import session_lock_manager

from .client import LocalWorkerClient
from .session_cache import CaptureSession, CaptureSessionCache, build_capture_session

DraftGenerator = Callable[..., Awaitable[str]]
CaptureSyncer = Callable[[dict[str, Any], Any], Awaitable[Any]]
_SESSION_LOCK_PREFIX = "wecom-local-worker-semi-auto"
_MAX_AUDIT_TRAIL_ENTRIES = 20
_STATE_FILE_NAME = "semi_auto_sessions.json"
_DEFAULT_STATE_TTL_SECONDS = 24 * 60 * 60


def get_default_semi_auto_persistence_path() -> str:
    return os.path.join(
        get_astrbot_temp_path(),
        "wecom_local_worker",
        _STATE_FILE_NAME,
    )


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _utc_now_iso(value: datetime | None = None) -> str:
    current = value or _utc_now()
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    return current.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _parse_utc_datetime(value: str | None) -> datetime | None:
    if not value:
        return None
    normalized = value.strip()
    if not normalized:
        return None
    if normalized.endswith("Z"):
        normalized = f"{normalized[:-1]}+00:00"
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


@dataclass(slots=True)
class PendingDraft:
    conversation_id: str
    context_token: str
    reply_text: str

    def to_dict(self) -> dict[str, str]:
        return {
            "conversation_id": self.conversation_id,
            "context_token": self.context_token,
            "reply_text": self.reply_text,
        }

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> PendingDraft:
        return cls(
            conversation_id=str(payload.get("conversation_id") or ""),
            context_token=str(payload.get("context_token") or ""),
            reply_text=str(payload.get("reply_text") or ""),
        )


@dataclass(slots=True)
class SessionOwnership:
    operator_id: str
    acquired_at: str
    last_action: str
    last_action_at: str

    def to_dict(self) -> dict[str, str]:
        return {
            "operator_id": self.operator_id,
            "acquired_at": self.acquired_at,
            "last_action": self.last_action,
            "last_action_at": self.last_action_at,
        }

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> SessionOwnership:
        return cls(
            operator_id=str(payload.get("operator_id") or ""),
            acquired_at=str(payload.get("acquired_at") or ""),
            last_action=str(payload.get("last_action") or ""),
            last_action_at=str(payload.get("last_action_at") or ""),
        )


@dataclass(slots=True)
class SessionAuditEntry:
    action: str
    operator_id: str
    at: str
    conversation_id: str | None = None
    request_id: str | None = None
    status: str | None = None

    def to_dict(self) -> dict[str, str | None]:
        return {
            "action": self.action,
            "operator_id": self.operator_id,
            "at": self.at,
            "conversation_id": self.conversation_id,
            "request_id": self.request_id,
            "status": self.status,
        }

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> SessionAuditEntry:
        return cls(
            action=str(payload.get("action") or ""),
            operator_id=str(payload.get("operator_id") or ""),
            at=str(payload.get("at") or ""),
            conversation_id=(
                str(payload.get("conversation_id"))
                if payload.get("conversation_id") is not None
                else None
            ),
            request_id=(
                str(payload.get("request_id"))
                if payload.get("request_id") is not None
                else None
            ),
            status=(
                str(payload.get("status"))
                if payload.get("status") is not None
                else None
            ),
        )


@dataclass(slots=True)
class SessionDurability:
    last_updated_at: str | None = None
    restored_from_disk: bool = False

    def to_persisted_dict(self) -> dict[str, str]:
        if not self.last_updated_at:
            return {}
        return {"last_updated_at": self.last_updated_at}

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> SessionDurability:
        last_updated_at = payload.get("last_updated_at")
        return cls(
            last_updated_at=(
                str(last_updated_at) if last_updated_at is not None else None
            ),
            restored_from_disk=False,
        )


@dataclass(slots=True)
class SessionExpiry:
    expired_at: str
    ttl_seconds: int
    last_updated_at: str | None = None
    conversation_id: str | None = None
    had_capture_state: bool = False
    had_pending_draft: bool = False

    def to_error_details(self, *, required_state: str) -> dict[str, Any]:
        details: dict[str, Any] = {
            "expired_at": self.expired_at,
            "ttl_seconds": self.ttl_seconds,
            "required_state": required_state,
        }
        if self.conversation_id:
            details["conversation_id"] = self.conversation_id
        return details

    def to_durability_dict(self, *, enabled: bool) -> dict[str, Any]:
        return {
            "enabled": enabled,
            "ttl_seconds": self.ttl_seconds,
            "last_updated_at": self.last_updated_at,
            "expires_at": self.expired_at,
            "restored_from_disk": False,
            "expired": True,
            "expired_at": self.expired_at,
            "conversation_id": self.conversation_id,
        }


class SemiAutoSessionError(Exception):
    def __init__(
        self,
        message: str,
        *,
        code: str = "session_error",
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.details = details or {}


class LocalWorkerSemiAutoSessionService:
    def __init__(
        self,
        *,
        client=None,
        client_factory=None,
        draft_generator: DraftGenerator,
        capture_syncer: CaptureSyncer | None = None,
        allow_missing_provider: bool = False,
        persistence_path: str | None = None,
        state_ttl_seconds: int = _DEFAULT_STATE_TTL_SECONDS,
        now_factory: Callable[[], datetime] | None = None,
    ) -> None:
        self._client = client
        self._client_factory = client_factory or LocalWorkerClient
        self._draft_generator = draft_generator
        self._capture_syncer = capture_syncer
        self._allow_missing_provider = bool(allow_missing_provider)
        self._persistence_path = persistence_path
        self._state_ttl_seconds = max(1, int(state_ttl_seconds))
        self._now_factory = now_factory or _utc_now
        self.capture_cache = CaptureSessionCache()
        self.inbox_cache: dict[str, list[dict[str, Any]]] = {}
        self.capture_payload_cache: dict[str, dict[str, Any]] = {}
        self.pending_draft_cache: dict[str, PendingDraft] = {}
        self.ownership_cache: dict[str, SessionOwnership] = {}
        self.audit_trail_cache: dict[str, list[SessionAuditEntry]] = {}
        self.durability_cache: dict[str, SessionDurability] = {}
        self.expired_session_cache: dict[str, SessionExpiry] = {}
        self._load_persisted_state()

    def _get_client(self):
        if self._client is None:
            self._client = self._client_factory()
        return self._client

    @staticmethod
    def _build_lock_key(session_key: str) -> str:
        return f"{_SESSION_LOCK_PREFIX}:{session_key}"

    def _now(self) -> datetime:
        current = self._now_factory()
        if current.tzinfo is None:
            current = current.replace(tzinfo=timezone.utc)
        return current.astimezone(timezone.utc)

    def _now_iso(self) -> str:
        return _utc_now_iso(self._now())

    def _session_keys(self) -> set[str]:
        session_keys = (
            set(self.capture_payload_cache)
            | set(self.pending_draft_cache)
            | set(self.ownership_cache)
            | set(self.audit_trail_cache)
            | set(self.durability_cache)
        )
        session_keys.update(self.capture_cache.keys())
        return session_keys

    def _touch_session_state(self, session_key: str) -> None:
        self.expired_session_cache.pop(session_key, None)
        if not self._persistence_path:
            return
        self.durability_cache[session_key] = SessionDurability(
            last_updated_at=self._now_iso(),
            restored_from_disk=False,
        )

    def _is_durability_expired(self, durability: SessionDurability | None) -> bool:
        if durability is None or not durability.last_updated_at:
            return False
        last_updated_at = _parse_utc_datetime(durability.last_updated_at)
        if last_updated_at is None:
            return False
        expires_at = last_updated_at + timedelta(seconds=self._state_ttl_seconds)
        return expires_at <= self._now()

    def _drop_session_state(self, session_key: str) -> None:
        self.capture_cache.pop(session_key, None)
        self.capture_payload_cache.pop(session_key, None)
        self.pending_draft_cache.pop(session_key, None)
        self.ownership_cache.pop(session_key, None)
        self.audit_trail_cache.pop(session_key, None)
        self.durability_cache.pop(session_key, None)

    def _compute_expired_at(self, last_updated_at: str | None) -> str:
        parsed_last_updated_at = _parse_utc_datetime(last_updated_at)
        if parsed_last_updated_at is None:
            return self._now_iso()
        return _utc_now_iso(
            parsed_last_updated_at + timedelta(seconds=self._state_ttl_seconds)
        )

    def _build_session_expiry_from_components(
        self,
        *,
        last_updated_at: str | None,
        pending_draft: PendingDraft | None,
        capture_session: CaptureSession | None,
    ) -> SessionExpiry | None:
        if pending_draft is None and capture_session is None:
            return None

        conversation_id = None
        if pending_draft is not None:
            conversation_id = pending_draft.conversation_id or None
        elif capture_session is not None:
            conversation_id = capture_session.conversation_id or None

        return SessionExpiry(
            expired_at=self._compute_expired_at(last_updated_at),
            ttl_seconds=self._state_ttl_seconds,
            last_updated_at=last_updated_at,
            conversation_id=conversation_id,
            had_capture_state=capture_session is not None,
            had_pending_draft=pending_draft is not None,
        )

    def _build_session_expiry(
        self,
        session_key: str,
    ) -> SessionExpiry | None:
        durability = self.durability_cache.get(session_key)
        return self._build_session_expiry_from_components(
            last_updated_at=durability.last_updated_at if durability is not None else None,
            pending_draft=self.pending_draft_cache.get(session_key),
            capture_session=self.capture_cache.get(session_key),
        )

    def _raise_if_session_expired(
        self,
        session_key: str,
        *,
        required_state: str,
    ) -> None:
        expired_session = self.expired_session_cache.get(session_key)
        if expired_session is None:
            return
        if required_state == "pending_draft" and not expired_session.had_pending_draft:
            return
        if required_state == "capture" and not expired_session.had_capture_state:
            return

        raise SemiAutoSessionError(
            "当前半自动会话状态已过期，请重新接手会话并生成新草稿后再继续。",
            code="session_expired",
            details=expired_session.to_error_details(required_state=required_state),
        )

    def cleanup_expired_state(self, session_key: str | None = None) -> None:
        if not self._persistence_path:
            return

        session_keys = [session_key] if session_key is not None else self._session_keys()
        expired_keys = [
            key
            for key in session_keys
            if self._is_durability_expired(self.durability_cache.get(key))
        ]
        if not expired_keys:
            return

        for key in expired_keys:
            expired_session = self._build_session_expiry(key)
            if expired_session is not None:
                self.expired_session_cache[key] = expired_session
            self._drop_session_state(key)
        self._persist_state()

    def _resolve_target(self, session_key: str, raw_target: str) -> str:
        target = raw_target.strip()
        if not target or not target.isdigit():
            return target

        inbox = self.inbox_cache.get(session_key) or []
        index = int(target) - 1
        if index < 0 or index >= len(inbox):
            return target

        conversation = inbox[index]
        return str(
            conversation.get("conversationId") or conversation.get("name") or target
        )

    def _load_persisted_state(self) -> None:
        if not self._persistence_path:
            return

        persistence_file = Path(self._persistence_path)
        if not persistence_file.exists():
            return

        try:
            payload = json.loads(persistence_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return

        sessions = payload.get("sessions")
        if not isinstance(sessions, dict):
            return

        rewrite_required = False
        for session_key, session_payload in sessions.items():
            if not isinstance(session_key, str) or not isinstance(session_payload, dict):
                continue

            durability_payload = session_payload.get("durability")
            if isinstance(durability_payload, dict):
                durability = SessionDurability.from_dict(durability_payload)
                if not durability.last_updated_at:
                    durability.last_updated_at = self._now_iso()
                    rewrite_required = True
            else:
                durability = SessionDurability(
                    last_updated_at=self._now_iso(),
                    restored_from_disk=True,
                )
                rewrite_required = True

            if self._is_durability_expired(durability):
                pending_draft = None
                pending_draft_payload = session_payload.get("pending_draft")
                if isinstance(pending_draft_payload, dict):
                    pending_draft = PendingDraft.from_dict(pending_draft_payload)

                capture_session = None
                capture_payload = session_payload.get("capture")
                if isinstance(capture_payload, dict):
                    capture_session = CaptureSession.from_payload(capture_payload)

                expired_session = self._build_session_expiry_from_components(
                    last_updated_at=durability.last_updated_at,
                    pending_draft=pending_draft,
                    capture_session=capture_session,
                )
                if expired_session is not None:
                    self.expired_session_cache[session_key] = expired_session
                rewrite_required = True
                continue

            capture_payload = session_payload.get("capture")
            if isinstance(capture_payload, dict):
                self.capture_cache.store(
                    session_key,
                    CaptureSession.from_payload(capture_payload),
                )

            raw_capture_payload = session_payload.get("capture_payload")
            if isinstance(raw_capture_payload, dict):
                self.capture_payload_cache[session_key] = raw_capture_payload

            pending_draft_payload = session_payload.get("pending_draft")
            if isinstance(pending_draft_payload, dict):
                self.pending_draft_cache[session_key] = PendingDraft.from_dict(
                    pending_draft_payload
                )

            ownership_payload = session_payload.get("ownership")
            if isinstance(ownership_payload, dict):
                self.ownership_cache[session_key] = SessionOwnership.from_dict(
                    ownership_payload
                )

            audit_payload = session_payload.get("audit_trail")
            if isinstance(audit_payload, list):
                audit_entries = [
                    SessionAuditEntry.from_dict(entry)
                    for entry in audit_payload
                    if isinstance(entry, dict)
                ]
                if audit_entries:
                    self.audit_trail_cache[session_key] = audit_entries[
                        -_MAX_AUDIT_TRAIL_ENTRIES:
                    ]

            durability.restored_from_disk = True
            self.durability_cache[session_key] = durability

        if rewrite_required:
            self._persist_state()

    def _serialize_persisted_state(self) -> dict[str, Any]:
        session_keys = self._session_keys()

        sessions: dict[str, dict[str, Any]] = {}
        for session_key in session_keys:
            session_payload: dict[str, Any] = {}

            capture_session = self.capture_cache.get(session_key)
            if capture_session is not None:
                session_payload["capture"] = capture_session.to_legacy_dict()

            capture_payload = self.capture_payload_cache.get(session_key)
            if capture_payload is not None:
                session_payload["capture_payload"] = capture_payload

            pending_draft = self.pending_draft_cache.get(session_key)
            if pending_draft is not None:
                session_payload["pending_draft"] = pending_draft.to_dict()

            ownership = self.ownership_cache.get(session_key)
            if ownership is not None:
                session_payload["ownership"] = ownership.to_dict()

            audit_trail = self.audit_trail_cache.get(session_key) or []
            if audit_trail:
                session_payload["audit_trail"] = [
                    entry.to_dict() for entry in audit_trail[-_MAX_AUDIT_TRAIL_ENTRIES:]
                ]

            durability = self.durability_cache.get(session_key)
            if durability is not None:
                persisted_durability = durability.to_persisted_dict()
                if persisted_durability:
                    session_payload["durability"] = persisted_durability

            if session_payload:
                sessions[session_key] = session_payload

        return {
            "version": 1,
            "sessions": sessions,
        }

    def _persist_state(self) -> None:
        if not self._persistence_path:
            return

        persistence_file = Path(self._persistence_path)
        persistence_file.parent.mkdir(parents=True, exist_ok=True)

        payload = self._serialize_persisted_state()
        temp_file = persistence_file.with_suffix(f"{persistence_file.suffix}.tmp")
        temp_file.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        os.replace(temp_file, persistence_file)

    def get_ownership(self, session_key: str) -> dict[str, str] | None:
        self.cleanup_expired_state(session_key)
        ownership = self.ownership_cache.get(session_key)
        if ownership is None:
            return None
        return ownership.to_dict()

    def get_audit_trail(self, session_key: str) -> list[dict[str, str | None]]:
        self.cleanup_expired_state(session_key)
        return [
            entry.to_dict() for entry in self.audit_trail_cache.get(session_key) or []
        ]

    def get_durability(self, session_key: str) -> dict[str, Any]:
        self.cleanup_expired_state(session_key)
        durability = self.durability_cache.get(session_key)
        expired_session = self.expired_session_cache.get(session_key)
        expires_at = None
        last_updated_at = None
        restored_from_disk = False

        if durability is not None:
            last_updated_at = durability.last_updated_at
            restored_from_disk = durability.restored_from_disk
            parsed_last_updated_at = _parse_utc_datetime(last_updated_at)
            if parsed_last_updated_at is not None:
                expires_at = _utc_now_iso(
                    parsed_last_updated_at
                    + timedelta(seconds=self._state_ttl_seconds)
                )
            return {
                "enabled": bool(self._persistence_path),
                "ttl_seconds": self._state_ttl_seconds,
                "last_updated_at": last_updated_at,
                "expires_at": expires_at,
                "restored_from_disk": restored_from_disk,
                "expired": False,
                "expired_at": None,
                "conversation_id": None,
            }

        if expired_session is not None:
            return expired_session.to_durability_dict(
                enabled=bool(self._persistence_path)
            )

        return {
            "enabled": bool(self._persistence_path),
            "ttl_seconds": self._state_ttl_seconds,
            "last_updated_at": last_updated_at,
            "expires_at": expires_at,
            "restored_from_disk": restored_from_disk,
            "expired": False,
            "expired_at": None,
            "conversation_id": None,
        }

    def _last_audit_action(self, session_key: str) -> str | None:
        audit_trail = self.audit_trail_cache.get(session_key) or []
        if not audit_trail:
            return None
        return audit_trail[-1].action

    def _append_audit_entry(
        self,
        session_key: str,
        *,
        action: str,
        operator_id: str,
        conversation_id: str | None = None,
        request_id: str | None = None,
        status: str | None = None,
    ) -> None:
        audit_trail = self.audit_trail_cache.setdefault(session_key, [])
        audit_trail.append(
            SessionAuditEntry(
                action=action,
                operator_id=operator_id,
                at=self._now_iso(),
                conversation_id=conversation_id,
                request_id=request_id,
                status=status,
            )
        )
        if len(audit_trail) > _MAX_AUDIT_TRAIL_ENTRIES:
            del audit_trail[:-_MAX_AUDIT_TRAIL_ENTRIES]

    def _touch_or_claim_owner(
        self,
        session_key: str,
        *,
        operator_id: str | None,
        action: str,
        claim_if_missing: bool,
    ) -> SessionOwnership | None:
        if operator_id is None:
            operator_id = ""
        normalized_operator_id = operator_id.strip()

        ownership = self.ownership_cache.get(session_key)
        if ownership is None:
            if not claim_if_missing or not normalized_operator_id:
                return None
            now = self._now_iso()
            ownership = SessionOwnership(
                operator_id=normalized_operator_id,
                acquired_at=now,
                last_action=action,
                last_action_at=now,
            )
            self.ownership_cache[session_key] = ownership
            return ownership

        if ownership.operator_id != normalized_operator_id:
            raise SemiAutoSessionError(
                "当前会话正由其他操作员处理，请等待其完成或改用新的 session_key。",
                code="ownership_conflict",
                details={
                    "owner_operator_id": ownership.operator_id,
                    "requested_operator_id": normalized_operator_id,
                    "action": action,
                },
            )

        ownership.last_action = action
        ownership.last_action_at = self._now_iso()
        return ownership

    async def health(self):
        client = self._get_client()
        return await client.get_health()

    async def scan(self, *, limit: int = 10):
        client = self._get_client()
        return await client.scan_unread_conversations(limit=limit)

    async def load_inbox(self, session_key: str, *, limit: int = 10):
        self.cleanup_expired_state(session_key)
        payload = await self.scan(limit=limit)
        self.inbox_cache[session_key] = payload.get("unreadConversations", [])
        return payload

    async def peek(self, session_key: str, target: str):
        self.cleanup_expired_state(session_key)
        client = self._get_client()
        return await client.capture_conversation(
            self._resolve_target(session_key, target)
        )

    async def _capture_locked(
        self,
        session_key: str,
        conversation_id: str,
        *,
        operator_id: str | None = None,
    ) -> dict[str, Any]:
        self.cleanup_expired_state(session_key)
        self._touch_or_claim_owner(
            session_key,
            operator_id=operator_id,
            action="capture",
            claim_if_missing=False,
        )

        client = self._get_client()
        payload = await client.capture_conversation(conversation_id.strip())
        if self._capture_syncer is not None:
            await self._capture_syncer(payload, client)
        self.capture_cache.store(session_key, build_capture_session(payload))
        self.capture_payload_cache[session_key] = payload
        self.pending_draft_cache.pop(session_key, None)
        self._touch_session_state(session_key)
        self._persist_state()
        return payload

    async def capture(
        self,
        session_key: str,
        conversation_id: str,
        *,
        operator_id: str | None = None,
    ):
        async with session_lock_manager.acquire_lock(self._build_lock_key(session_key)):
            return await self._capture_locked(
                session_key,
                conversation_id,
                operator_id=operator_id,
            )

    async def _draft_locked(
        self,
        session_key: str,
        *,
        provider: Provider | None,
        operator_id: str | None = None,
        operator_instruction: str = "",
        ownership_action: str,
        audit_action: str | None = None,
    ) -> PendingDraft:
        self.cleanup_expired_state(session_key)
        capture_payload = self.capture_payload_cache.get(session_key)
        capture_session = self.capture_cache.get(session_key)
        if capture_payload is None or capture_session is None:
            self._raise_if_session_expired(session_key, required_state="capture")
            raise SemiAutoSessionError(
                "当前会话没有缓存的 capture 上下文，请先运行 /wecomdraft capture <conversation-id-or-title>。",
            )
        if provider is None and not self._allow_missing_provider:
            raise SemiAutoSessionError(
                "当前会话没有可用的对话模型 provider，请先在 AstrBot 中配置 Chat Completion provider。",
            )

        self._touch_or_claim_owner(
            session_key,
            operator_id=operator_id,
            action=ownership_action,
            claim_if_missing=False,
        )

        reply_text = await self._draft_generator(
            capture_payload,
            provider=provider,
            operator_instruction=operator_instruction,
        )
        pending_draft = PendingDraft(
            conversation_id=capture_session.conversation_id,
            context_token=capture_session.context_token,
            reply_text=reply_text,
        )
        self.pending_draft_cache[session_key] = pending_draft
        ownership = self._touch_or_claim_owner(
            session_key,
            operator_id=operator_id,
            action=ownership_action,
            claim_if_missing=True,
        )
        if audit_action and ownership is not None:
            self._append_audit_entry(
                session_key,
                action=audit_action,
                operator_id=ownership.operator_id,
                conversation_id=pending_draft.conversation_id,
            )
        self._touch_session_state(session_key)
        self._persist_state()
        return pending_draft

    async def pickup(
        self,
        session_key: str,
        target: str,
        *,
        provider: Provider | None,
        operator_id: str | None = None,
        operator_instruction: str = "",
    ) -> PendingDraft:
        async with session_lock_manager.acquire_lock(self._build_lock_key(session_key)):
            await self._capture_locked(
                session_key,
                self._resolve_target(session_key, target),
                operator_id=operator_id,
            )
            return await self._draft_locked(
                session_key,
                provider=provider,
                operator_id=operator_id,
                operator_instruction=operator_instruction,
                ownership_action="pickup",
                audit_action="pickup",
            )

    async def draft(
        self,
        session_key: str,
        *,
        provider: Provider | None,
        operator_id: str | None = None,
        operator_instruction: str = "",
    ) -> PendingDraft:
        async with session_lock_manager.acquire_lock(self._build_lock_key(session_key)):
            return await self._draft_locked(
                session_key,
                provider=provider,
                operator_id=operator_id,
                operator_instruction=operator_instruction,
                ownership_action="draft",
            )

    async def edit(
        self,
        session_key: str,
        reply_text: str,
        *,
        operator_id: str | None = None,
    ) -> PendingDraft:
        async with session_lock_manager.acquire_lock(self._build_lock_key(session_key)):
            self.cleanup_expired_state(session_key)
            pending_draft = self.pending_draft_cache.get(session_key)
            if pending_draft is None:
                self._raise_if_session_expired(
                    session_key,
                    required_state="pending_draft",
                )
                raise SemiAutoSessionError(
                    "当前会话没有待编辑的 draft，请先运行 /wecomdraft draft。",
                )

            ownership = self._touch_or_claim_owner(
                session_key,
                operator_id=operator_id,
                action="edit",
                claim_if_missing=True,
            )
            updated_draft = PendingDraft(
                conversation_id=pending_draft.conversation_id,
                context_token=pending_draft.context_token,
                reply_text=reply_text.strip(),
            )
            self.pending_draft_cache[session_key] = updated_draft
            if ownership is not None:
                self._append_audit_entry(
                    session_key,
                    action="edit",
                    operator_id=ownership.operator_id,
                    conversation_id=updated_draft.conversation_id,
                )
            self._touch_session_state(session_key)
            self._persist_state()
            return updated_draft

    async def send(self, session_key: str, *, operator_id: str | None = None):
        async with session_lock_manager.acquire_lock(self._build_lock_key(session_key)):
            self.cleanup_expired_state(session_key)
            pending_draft = self.pending_draft_cache.get(session_key)
            if pending_draft is None:
                self._raise_if_session_expired(
                    session_key,
                    required_state="pending_draft",
                )
                if self._last_audit_action(session_key) == "send":
                    raise SemiAutoSessionError(
                        "当前会话的 draft 已发送完成，请先重新 pickup 或 draft。",
                        code="duplicate_send_blocked",
                    )
                raise SemiAutoSessionError(
                    "当前会话没有待发送的 draft，请先运行 /wecomdraft draft。",
                )

            ownership = self._touch_or_claim_owner(
                session_key,
                operator_id=operator_id,
                action="send",
                claim_if_missing=True,
            )
            client = self._get_client()
            payload = await client.reply_in_conversation(
                conversation_id=pending_draft.conversation_id,
                reply_text=pending_draft.reply_text,
                expected_context_token=pending_draft.context_token,
            )
            self.pending_draft_cache.pop(session_key, None)
            self.capture_cache.pop(session_key, None)
            self.capture_payload_cache.pop(session_key, None)
            if ownership is not None:
                self._append_audit_entry(
                    session_key,
                    action="send",
                    operator_id=ownership.operator_id,
                    conversation_id=pending_draft.conversation_id,
                    request_id=str(payload.get("requestId") or "") or None,
                    status=str(payload.get("status") or "") or None,
                )
            self.ownership_cache.pop(session_key, None)
            self._touch_session_state(session_key)
            self._persist_state()
            return payload

    async def discard(
        self,
        session_key: str,
        *,
        operator_id: str | None = None,
    ) -> PendingDraft:
        async with session_lock_manager.acquire_lock(self._build_lock_key(session_key)):
            self.cleanup_expired_state(session_key)
            pending_draft = self.pending_draft_cache.pop(session_key, None)
            if pending_draft is None:
                self._raise_if_session_expired(
                    session_key,
                    required_state="pending_draft",
                )
                raise SemiAutoSessionError("当前会话没有待丢弃的 draft。")

            ownership = self._touch_or_claim_owner(
                session_key,
                operator_id=operator_id,
                action="discard",
                claim_if_missing=True,
            )
            if ownership is not None:
                self._append_audit_entry(
                    session_key,
                    action="discard",
                    operator_id=ownership.operator_id,
                    conversation_id=pending_draft.conversation_id,
                )
            self.ownership_cache.pop(session_key, None)
            self._touch_session_state(session_key)
            self._persist_state()
            return pending_draft

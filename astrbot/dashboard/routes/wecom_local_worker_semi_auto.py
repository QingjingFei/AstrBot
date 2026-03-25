from __future__ import annotations

from typing import Any

from quart import g, request

from astrbot.core import sp
from astrbot.core.core_lifecycle import AstrBotCoreLifecycle
from astrbot.core.platform.sources.wecom.local_worker import (
    AiworkerUMOBridge,
    LocalWorkerRequestError,
    LocalWorkerSemiAutoSessionService,
    NativeAiworkerDraftGenerator,
    PendingDraft,
    SemiAutoSessionError,
    build_aiworker_umo,
    generate_reply_draft,
    get_default_semi_auto_persistence_path,
)
from astrbot.core.provider.entities import ProviderType

from .route import Response, Route, RouteContext


class WecomLocalWorkerSemiAutoRoute(Route):
    def __init__(
        self,
        context: RouteContext,
        core_lifecycle: AstrBotCoreLifecycle | Any,
        *,
        service: LocalWorkerSemiAutoSessionService | None = None,
    ) -> None:
        super().__init__(context)
        self.core_lifecycle = core_lifecycle
        star_context = getattr(self.core_lifecycle, "star_context", None)
        conversation_manager = getattr(self.core_lifecycle, "conversation_manager", None)
        self.aiworker_bridge = (
            AiworkerUMOBridge(conversation_manager=conversation_manager)
            if conversation_manager is not None
            else None
        )
        self.native_draft_generator = (
            NativeAiworkerDraftGenerator(
                plugin_context=star_context,
                conversation_manager=conversation_manager,
            )
            if star_context is not None and conversation_manager is not None
            else None
        )
        self.service = service or LocalWorkerSemiAutoSessionService(
            draft_generator=(
                self.native_draft_generator
                if self.native_draft_generator is not None
                else generate_reply_draft
            ),
            capture_syncer=self._sync_capture_into_aiworker_umo,
            allow_missing_provider=self.native_draft_generator is not None,
            persistence_path=get_default_semi_auto_persistence_path(),
        )
        self.routes = {
            "/wecom/local-worker/semi-auto/state": ("GET", self.get_state),
            "/wecom/local-worker/semi-auto/health": ("POST", self.health),
            "/wecom/local-worker/semi-auto/inbox": ("POST", self.inbox),
            "/wecom/local-worker/semi-auto/peek": ("POST", self.peek),
            "/wecom/local-worker/semi-auto/capture": ("POST", self.capture),
            "/wecom/local-worker/semi-auto/pickup": ("POST", self.pickup),
            "/wecom/local-worker/semi-auto/draft": ("POST", self.draft),
            "/wecom/local-worker/semi-auto/edit": ("POST", self.edit),
            "/wecom/local-worker/semi-auto/send": ("POST", self.send),
            "/wecom/local-worker/semi-auto/discard": ("POST", self.discard),
        }
        self.register_routes()

    @staticmethod
    def _serialize_pending_draft(pending_draft: PendingDraft | None) -> dict | None:
        if pending_draft is None:
            return None
        return {
            "conversation_id": pending_draft.conversation_id,
            "context_token": pending_draft.context_token,
            "reply_text": pending_draft.reply_text,
        }

    @staticmethod
    def _build_peek_preview(payload: dict[str, Any]) -> dict[str, Any]:
        messages = payload.get("context", {}).get("messages", [])
        return {
            "conversation_id": payload.get("conversationId"),
            "context_token": payload.get("contextToken"),
            "message_count": len(messages),
            "recent_messages": messages[-3:],
        }

    @staticmethod
    def _serialize_provider(provider: Any | None) -> dict[str, str | None] | None:
        if provider is None or not hasattr(provider, "meta"):
            return None
        try:
            meta = provider.meta()
        except Exception:
            return None
        return {
            "id": getattr(meta, "id", None),
            "type": getattr(meta, "type", None),
            "model": getattr(meta, "model", None),
        }

    async def _sync_capture_into_aiworker_umo(
        self,
        payload: dict[str, Any],
        client: Any,
    ) -> None:
        if self.aiworker_bridge is None:
            return
        await self.aiworker_bridge.sync_capture_payload(payload, client=client)

    def _resolve_session_key(self, payload: dict[str, Any] | None = None) -> str:
        raw_payload = payload or {}
        raw_key = raw_payload.get("session_key")
        session_key = str(raw_key).strip() if raw_key is not None else ""
        if session_key:
            return session_key
        username = getattr(g, "username", "dashboard")
        return f"dashboard:wecom-local-worker:{username}"

    def _resolve_operator_id(self, payload: dict[str, Any] | None = None) -> str:
        raw_payload = payload or {}
        raw_operator_id = raw_payload.get("operator_id")
        operator_id = (
            str(raw_operator_id).strip() if raw_operator_id is not None else ""
        )
        if operator_id:
            return operator_id
        return str(getattr(g, "username", "dashboard"))

    async def _resolve_provider(
        self,
        payload: dict[str, Any] | None = None,
    ) -> tuple[Any | None, dict[str, Any] | None]:
        raw_payload = payload or {}
        raw_provider_id = raw_payload.get("provider_id")
        provider_id = (
            str(raw_provider_id).strip() if raw_provider_id is not None else ""
        )
        provider_manager = self.core_lifecycle.provider_manager
        if provider_id:
            provider = await provider_manager.get_provider_by_id(provider_id)
            if provider is None:
                return (
                    None,
                    {
                        "code": "provider_not_found",
                        "message": f"provider_id not found: {provider_id}",
                        "details": {"provider_id": provider_id},
                    },
                )
            return provider, None

        if self.native_draft_generator is not None:
            return None, None

        provider = provider_manager.get_using_provider(ProviderType.CHAT_COMPLETION)
        if provider is None:
            return (
                None,
                {
                    "code": "provider_unavailable",
                    "message": (
                        "当前会话没有可用的对话模型 provider，请先在 AstrBot 中配置 "
                        "Chat Completion provider。"
                    ),
                    "details": {"provider_type": ProviderType.CHAT_COMPLETION.value},
                },
            )
        return provider, None

    async def _build_state(self, session_key: str) -> dict[str, Any]:
        self.service.cleanup_expired_state(session_key)
        capture_session = self.service.capture_cache.get(session_key)
        capture_payload = self.service.capture_payload_cache.get(session_key)
        pending_draft = self.service.pending_draft_cache.get(session_key)
        conversation_id, display_name = self._resolve_aiworker_conversation(
            capture_payload=capture_payload,
            pending_draft=pending_draft,
        )
        umo = self._resolve_aiworker_umo(
            capture_payload=capture_payload,
            pending_draft=pending_draft,
        )
        provider = self._resolve_state_provider(umo)
        persona_state = await self._resolve_state_persona(
            umo=umo,
            conversation_id=conversation_id,
            display_name=display_name,
        )
        return {
            "session_key": session_key,
            "inbox": self.service.inbox_cache.get(session_key) or [],
            "capture": (
                capture_session.to_legacy_dict()
                if capture_session is not None
                else None
            ),
            "capture_payload": capture_payload,
            "pending_draft": self._serialize_pending_draft(pending_draft),
            "provider": self._serialize_provider(provider),
            "umo": umo,
            "persona_id": persona_state["persona_id"],
            "persona_source": persona_state["persona_source"],
            "ownership": self.service.get_ownership(session_key),
            "audit_trail": self.service.get_audit_trail(session_key),
            "durability": self.service.get_durability(session_key),
        }

    @staticmethod
    def _resolve_aiworker_conversation(
        *,
        capture_payload: dict[str, Any] | None,
        pending_draft: PendingDraft | None,
    ) -> tuple[str | None, str | None]:
        conversation_id = None
        display_name = None
        if capture_payload is not None:
            raw_capture_conversation_id = capture_payload.get("conversationId")
            if raw_capture_conversation_id is not None:
                conversation_id = str(raw_capture_conversation_id).strip()
            raw_display_name = capture_payload.get("name")
            if raw_display_name is not None:
                display_name = str(raw_display_name).strip() or None
        if not conversation_id and pending_draft is not None:
            conversation_id = pending_draft.conversation_id.strip()
        return conversation_id or None, display_name

    @staticmethod
    def _resolve_aiworker_umo(
        *,
        capture_payload: dict[str, Any] | None,
        pending_draft: PendingDraft | None,
    ) -> str | None:
        conversation_id, _display_name = (
            WecomLocalWorkerSemiAutoRoute._resolve_aiworker_conversation(
                capture_payload=capture_payload,
                pending_draft=pending_draft,
            )
        )
        if not conversation_id:
            return None
        try:
            return build_aiworker_umo(conversation_id)
        except ValueError:
            return None

    def _resolve_state_provider(self, umo: str | None) -> Any | None:
        star_context = getattr(self.core_lifecycle, "star_context", None)
        if umo and star_context is not None:
            try:
                provider = star_context.get_using_provider(umo=umo)
            except Exception:
                provider = None
            if provider is not None:
                return provider
        return self.core_lifecycle.provider_manager.get_using_provider(
            ProviderType.CHAT_COMPLETION
        )

    async def _resolve_state_persona(
        self,
        *,
        umo: str | None,
        conversation_id: str | None,
        display_name: str | None,
    ) -> dict[str, str | None]:
        if self.native_draft_generator is not None and conversation_id:
            try:
                summary = await self.native_draft_generator.resolve_persona_summary(
                    conversation_id=conversation_id,
                    display_name=display_name,
                )
            except Exception:
                pass
            else:
                persona_id = summary.persona_id
                if persona_id == "[%None]":
                    persona_id = None
                return {
                    "persona_id": str(persona_id) if persona_id else None,
                    "persona_source": summary.persona_source,
                }
        if not umo:
            return {"persona_id": None, "persona_source": None}
        session_service_config = (
            sp.get("session_service_config", {}, scope="umo", scope_id=umo) or {}
        )
        override_persona_id = session_service_config.get("persona_id")
        if override_persona_id:
            return {
                "persona_id": str(override_persona_id),
                "persona_source": "session_override",
            }
        star_context = getattr(self.core_lifecycle, "star_context", None)
        if star_context is None:
            return {"persona_id": None, "persona_source": None}
        provider_settings = star_context.get_config(umo=umo).get("provider_settings", {})
        default_persona_id = provider_settings.get("default_personality")
        if default_persona_id:
            return {
                "persona_id": str(default_persona_id),
                "persona_source": "default",
            }
        return {"persona_id": None, "persona_source": None}

    @staticmethod
    def _ok(
        *,
        action: str,
        state: dict[str, Any],
        worker: dict[str, Any] | None = None,
        extra: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        data: dict[str, Any] = {"action": action, "state": state}
        if worker is not None:
            data["worker"] = worker
        if extra:
            data.update(extra)
        return Response().ok(data).__dict__

    @staticmethod
    def _build_error_details(
        *,
        code: str,
        details: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        error: dict[str, Any] = {"code": code}
        if details:
            error["details"] = details
        return error

    async def _error(
        self,
        message: str,
        *,
        action: str,
        code: str,
        session_key: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        resp = Response().error(message)
        resp.data = {
            "action": action,
            "error": self._build_error_details(code=code, details=details),
        }
        if session_key is not None:
            resp.data["state"] = await self._build_state(session_key)
        return resp.__dict__

    async def _request_error(
        self,
        *,
        action: str,
        session_key: str,
        error: LocalWorkerRequestError,
    ) -> dict[str, Any]:
        return await self._error(
            f"Local worker request failed: {error.reason}",
            action=action,
            code="local_worker_request_failed",
            session_key=session_key,
            details={
                "status_code": error.status_code,
                "reason": error.reason,
                "request_id": error.request_id,
                "payload": error.payload,
            },
        )

    async def _session_error(
        self,
        *,
        action: str,
        session_key: str,
        error: SemiAutoSessionError,
    ) -> dict[str, Any]:
        return await self._error(
            str(error),
            action=action,
            code=error.code,
            session_key=session_key,
            details=error.details or None,
        )

    async def get_state(self):
        session_key = self._resolve_session_key()
        return self._ok(action="state", state=await self._build_state(session_key))

    async def health(self):
        session_key = self._resolve_session_key(
            await request.get_json(silent=True) or {}
        )
        try:
            payload = await self.service.health()
        except ValueError as error:
            return await self._error(
                str(error),
                action="health",
                code="invalid_request",
                session_key=session_key,
            )
        except LocalWorkerRequestError as error:
            return await self._request_error(
                action="health",
                session_key=session_key,
                error=error,
            )
        return self._ok(
            action="health",
            state=await self._build_state(session_key),
            worker=payload,
        )

    async def inbox(self):
        payload = await request.get_json(silent=True) or {}
        session_key = self._resolve_session_key(payload)
        limit = int(payload.get("limit", 10))
        try:
            worker_payload = await self.service.load_inbox(session_key, limit=limit)
        except ValueError as error:
            return await self._error(
                str(error),
                action="inbox",
                code="invalid_request",
                session_key=session_key,
            )
        except LocalWorkerRequestError as error:
            return await self._request_error(
                action="inbox",
                session_key=session_key,
                error=error,
            )
        return self._ok(
            action="inbox",
            state=await self._build_state(session_key),
            worker=worker_payload,
        )

    async def peek(self):
        payload = await request.get_json(silent=True) or {}
        session_key = self._resolve_session_key(payload)
        target = str(
            payload.get("target") or payload.get("conversation_id") or ""
        ).strip()
        if not target:
            return await self._error(
                "Missing key: target",
                action="peek",
                code="missing_key",
                session_key=session_key,
                details={"field": "target"},
            )
        try:
            worker_payload = await self.service.peek(session_key, target)
        except ValueError as error:
            return await self._error(
                str(error),
                action="peek",
                code="invalid_request",
                session_key=session_key,
            )
        except LocalWorkerRequestError as error:
            return await self._request_error(
                action="peek",
                session_key=session_key,
                error=error,
            )
        return self._ok(
            action="peek",
            state=await self._build_state(session_key),
            worker=worker_payload,
            extra={"preview": self._build_peek_preview(worker_payload)},
        )

    async def capture(self):
        payload = await request.get_json(silent=True) or {}
        session_key = self._resolve_session_key(payload)
        operator_id = self._resolve_operator_id(payload)
        conversation_id = str(payload.get("conversation_id") or "").strip()
        if not conversation_id:
            return await self._error(
                "Missing key: conversation_id",
                action="capture",
                code="missing_key",
                session_key=session_key,
                details={"field": "conversation_id"},
            )
        try:
            worker_payload = await self.service.capture(
                session_key,
                conversation_id,
                operator_id=operator_id,
            )
        except ValueError as error:
            return await self._error(
                str(error),
                action="capture",
                code="invalid_request",
                session_key=session_key,
            )
        except LocalWorkerRequestError as error:
            return await self._request_error(
                action="capture",
                session_key=session_key,
                error=error,
            )
        except SemiAutoSessionError as error:
            return await self._session_error(
                action="capture",
                session_key=session_key,
                error=error,
            )
        return self._ok(
            action="capture",
            state=await self._build_state(session_key),
            worker=worker_payload,
        )

    async def pickup(self):
        payload = await request.get_json(silent=True) or {}
        session_key = self._resolve_session_key(payload)
        operator_id = self._resolve_operator_id(payload)
        target = str(
            payload.get("target") or payload.get("conversation_id") or ""
        ).strip()
        if not target:
            return await self._error(
                "Missing key: target",
                action="pickup",
                code="missing_key",
                session_key=session_key,
                details={"field": "target"},
            )

        provider, provider_error = await self._resolve_provider(payload)
        if provider_error:
            return await self._error(
                provider_error["message"],
                action="pickup",
                code=provider_error["code"],
                session_key=session_key,
                details=provider_error.get("details"),
            )

        try:
            pending_draft = await self.service.pickup(
                session_key,
                target,
                provider=provider,
                operator_id=operator_id,
                operator_instruction=str(payload.get("operator_instruction") or ""),
            )
        except ValueError as error:
            return await self._error(
                str(error),
                action="pickup",
                code="invalid_request",
                session_key=session_key,
            )
        except LocalWorkerRequestError as error:
            return await self._request_error(
                action="pickup",
                session_key=session_key,
                error=error,
            )
        except SemiAutoSessionError as error:
            return await self._session_error(
                action="pickup",
                session_key=session_key,
                error=error,
            )
        except Exception as error:
            return await self._error(
                f"Local worker semi-auto draft 生成失败。\n- error: {error}",
                action="pickup",
                code="draft_generation_failed",
                session_key=session_key,
                details={"exception": str(error)},
            )

        return self._ok(
            action="pickup",
            state=await self._build_state(session_key),
            extra={"pending_draft": self._serialize_pending_draft(pending_draft)},
        )

    async def draft(self):
        payload = await request.get_json(silent=True) or {}
        session_key = self._resolve_session_key(payload)
        operator_id = self._resolve_operator_id(payload)
        provider, provider_error = await self._resolve_provider(payload)
        if provider_error:
            return await self._error(
                provider_error["message"],
                action="draft",
                code=provider_error["code"],
                session_key=session_key,
                details=provider_error.get("details"),
            )

        try:
            pending_draft = await self.service.draft(
                session_key,
                provider=provider,
                operator_id=operator_id,
                operator_instruction=str(payload.get("operator_instruction") or ""),
            )
        except SemiAutoSessionError as error:
            return await self._session_error(
                action="draft",
                session_key=session_key,
                error=error,
            )
        except Exception as error:
            return await self._error(
                f"Local worker semi-auto draft 生成失败。\n- error: {error}",
                action="draft",
                code="draft_generation_failed",
                session_key=session_key,
                details={"exception": str(error)},
            )

        return self._ok(
            action="draft",
            state=await self._build_state(session_key),
            extra={"pending_draft": self._serialize_pending_draft(pending_draft)},
        )

    async def edit(self):
        payload = await request.get_json(silent=True) or {}
        session_key = self._resolve_session_key(payload)
        operator_id = self._resolve_operator_id(payload)
        reply_text = str(payload.get("reply_text") or "").strip()
        if not reply_text:
            return await self._error(
                "Missing key: reply_text",
                action="edit",
                code="missing_key",
                session_key=session_key,
                details={"field": "reply_text"},
            )

        try:
            pending_draft = await self.service.edit(
                session_key,
                reply_text,
                operator_id=operator_id,
            )
        except SemiAutoSessionError as error:
            return await self._session_error(
                action="edit",
                session_key=session_key,
                error=error,
            )

        return self._ok(
            action="edit",
            state=await self._build_state(session_key),
            extra={"pending_draft": self._serialize_pending_draft(pending_draft)},
        )

    async def send(self):
        payload = await request.get_json(silent=True) or {}
        session_key = self._resolve_session_key(payload)
        operator_id = self._resolve_operator_id(payload)
        try:
            worker_payload = await self.service.send(
                session_key,
                operator_id=operator_id,
            )
        except ValueError as error:
            return await self._error(
                str(error),
                action="send",
                code="invalid_request",
                session_key=session_key,
            )
        except LocalWorkerRequestError as error:
            return await self._request_error(
                action="send",
                session_key=session_key,
                error=error,
            )
        except SemiAutoSessionError as error:
            return await self._session_error(
                action="send",
                session_key=session_key,
                error=error,
            )
        return self._ok(
            action="send",
            state=await self._build_state(session_key),
            worker=worker_payload,
        )

    async def discard(self):
        payload = await request.get_json(silent=True) or {}
        session_key = self._resolve_session_key(payload)
        operator_id = self._resolve_operator_id(payload)
        try:
            discarded = await self.service.discard(
                session_key,
                operator_id=operator_id,
            )
        except SemiAutoSessionError as error:
            return await self._session_error(
                action="discard",
                session_key=session_key,
                error=error,
            )
        return self._ok(
            action="discard",
            state=await self._build_state(session_key),
            extra={"discarded_draft": self._serialize_pending_draft(discarded)},
        )

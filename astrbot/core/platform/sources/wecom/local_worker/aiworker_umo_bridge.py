from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any

from astrbot.core.platform.message_type import MessageType


def build_aiworker_umo(conversation_id: str) -> str:
    normalized = str(conversation_id or "").strip()
    if not normalized:
        raise ValueError("conversation_id is required")
    return f"wecom_aiworker:{MessageType.FRIEND_MESSAGE.value}:{normalized}"


def build_aiworker_title(
    *,
    conversation_id: str,
    display_name: str | None = None,
) -> str:
    normalized_name = str(display_name or "").strip()
    if normalized_name:
        return normalized_name
    normalized_conversation_id = str(conversation_id or "").strip()
    if normalized_conversation_id:
        return normalized_conversation_id
    return "WeCom AI Worker Session"


def _normalize_message_role(value: Any) -> str:
    normalized = str(value or "").strip().lower()
    if normalized in {"customer", "user", "human", "visitor"}:
        return "user"
    if normalized in {"assistant", "agent", "operator", "staff", "bot"}:
        return "assistant"
    return "user"


def _normalize_message_text(value: Any) -> str:
    text = str(value or "").strip()
    return text


def _normalize_openai_history(
    messages: list[dict[str, Any]] | None,
) -> list[dict[str, str]]:
    history: list[dict[str, str]] = []
    for message in messages or []:
        text = _normalize_message_text(message.get("text"))
        if not text:
            continue
        history.append(
            {
                "role": _normalize_message_role(message.get("role")),
                "content": text,
            }
        )
    return history


def _find_history_overlap(
    backfill_history: list[dict[str, str]],
    capture_history: list[dict[str, str]],
) -> int:
    max_overlap = min(len(backfill_history), len(capture_history))
    for overlap in range(max_overlap, 0, -1):
        if backfill_history[-overlap:] == capture_history[:overlap]:
            return overlap
    return 0


def _history_fingerprint(history: list[dict[str, str]]) -> str:
    serialized = json.dumps(
        history,
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def build_openai_history(
    *,
    backfill_messages: list[dict[str, Any]] | None = None,
    capture_messages: list[dict[str, Any]] | None = None,
) -> list[dict[str, str]]:
    backfill_history = _normalize_openai_history(backfill_messages)
    capture_history = _normalize_openai_history(capture_messages)
    overlap = _find_history_overlap(backfill_history, capture_history)
    return [*backfill_history, *capture_history[overlap:]]


@dataclass(slots=True)
class AiworkerConversationSyncResult:
    conversation_id: str
    umo: str
    title: str
    conversation_cid: str
    history: list[dict[str, str]]
    backfill_used: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "conversation_id": self.conversation_id,
            "umo": self.umo,
            "title": self.title,
            "conversation_cid": self.conversation_cid,
            "history": self.history,
            "backfill_used": self.backfill_used,
        }


class AiworkerUMOBridge:
    def __init__(
        self,
        *,
        conversation_manager: Any,
        platform_id: str = "wecom_aiworker",
        max_scroll_pages: int = 1,
        page_size_hint: int | None = 20,
    ) -> None:
        self.conversation_manager = conversation_manager
        self.platform_id = platform_id
        self.max_scroll_pages = max(1, int(max_scroll_pages))
        self.page_size_hint = (
            int(page_size_hint) if page_size_hint is not None else None
        )
        self._history_fingerprints: dict[str, str] = {}

    def build_umo(self, conversation_id: str) -> str:
        normalized = str(conversation_id or "").strip()
        if not normalized:
            raise ValueError("conversation_id is required")
        return f"{self.platform_id}:{MessageType.FRIEND_MESSAGE.value}:{normalized}"

    async def sync_capture_payload(
        self,
        payload: dict[str, Any],
        *,
        client: Any | None = None,
    ) -> AiworkerConversationSyncResult:
        conversation_id = str(payload.get("conversationId") or "").strip()
        if not conversation_id:
            raise ValueError("payload.conversationId is required")

        title = build_aiworker_title(
            conversation_id=conversation_id,
            display_name=payload.get("name"),
        )
        umo = self.build_umo(conversation_id)
        capture_messages = payload.get("context", {}).get("messages", [])
        backfill_messages: list[dict[str, Any]] = []
        backfill_used = False

        if client is not None and hasattr(client, "backfill_conversation_history"):
            try:
                backfill_payload = await client.backfill_conversation_history(
                    conversation_id,
                    max_scroll_pages=self.max_scroll_pages,
                    page_size_hint=self.page_size_hint,
                )
            except Exception:
                backfill_payload = None
            history_batch = (
                backfill_payload.get("historyBatch", {})
                if isinstance(backfill_payload, dict)
                else {}
            )
            batch_messages = history_batch.get("messages", [])
            if isinstance(batch_messages, list) and batch_messages:
                backfill_messages = batch_messages
                backfill_used = True

        history = build_openai_history(
            backfill_messages=backfill_messages,
            capture_messages=capture_messages,
        )
        history_fingerprint = _history_fingerprint(history)

        conversation_id_in_db = await self.conversation_manager.get_curr_conversation_id(
            umo
        )
        if not conversation_id_in_db:
            conversation_id_in_db = await self.conversation_manager.new_conversation(
                umo,
                platform_id=self.platform_id,
                content=history,
                title=title,
            )

        conversation = await self.conversation_manager.get_conversation(
            umo,
            conversation_id_in_db,
            create_if_not_exists=True,
        )
        if conversation is None:
            raise RuntimeError("failed to load aiworker conversation")

        needs_history_update = False
        if self._history_fingerprints.get(umo) != history_fingerprint:
            needs_history_update = json.loads(conversation.history or "[]") != history
        needs_title_update = conversation.title != title

        if needs_history_update or needs_title_update:
            await self.conversation_manager.update_conversation(
                umo,
                conversation_id=conversation.cid,
                history=history if needs_history_update else None,
                title=title if needs_title_update else None,
            )
            if needs_history_update:
                conversation.history = json.dumps(history)
            if needs_title_update:
                conversation.title = title

        self._history_fingerprints[umo] = history_fingerprint

        return AiworkerConversationSyncResult(
            conversation_id=conversation_id,
            umo=umo,
            title=title,
            conversation_cid=conversation.cid,
            history=history,
            backfill_used=backfill_used,
        )

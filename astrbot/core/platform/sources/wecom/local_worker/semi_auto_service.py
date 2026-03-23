from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from astrbot.core.provider.provider import Provider

from .client import LocalWorkerClient
from .session_cache import CaptureSessionCache, build_capture_session

DraftGenerator = Callable[..., Awaitable[str]]


@dataclass(slots=True)
class PendingDraft:
    conversation_id: str
    context_token: str
    reply_text: str


class SemiAutoSessionError(Exception):
    pass


class LocalWorkerSemiAutoSessionService:
    def __init__(
        self,
        *,
        client=None,
        client_factory=None,
        draft_generator: DraftGenerator,
    ) -> None:
        self._client = client
        self._client_factory = client_factory or LocalWorkerClient
        self._draft_generator = draft_generator
        self.capture_cache = CaptureSessionCache()
        self.inbox_cache: dict[str, list[dict[str, Any]]] = {}
        self.capture_payload_cache: dict[str, dict[str, Any]] = {}
        self.pending_draft_cache: dict[str, PendingDraft] = {}

    def _get_client(self):
        if self._client is None:
            self._client = self._client_factory()
        return self._client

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

    async def health(self):
        client = self._get_client()
        return await client.get_health()

    async def scan(self, *, limit: int = 10):
        client = self._get_client()
        return await client.scan_unread_conversations(limit=limit)

    async def load_inbox(self, session_key: str, *, limit: int = 10):
        payload = await self.scan(limit=limit)
        self.inbox_cache[session_key] = payload.get("unreadConversations", [])
        return payload

    async def peek(self, session_key: str, target: str):
        client = self._get_client()
        return await client.capture_conversation(
            self._resolve_target(session_key, target)
        )

    async def capture(self, session_key: str, conversation_id: str):
        client = self._get_client()
        payload = await client.capture_conversation(conversation_id.strip())
        self.capture_cache.store(session_key, build_capture_session(payload))
        self.capture_payload_cache[session_key] = payload
        self.pending_draft_cache.pop(session_key, None)
        return payload

    async def pickup(
        self,
        session_key: str,
        target: str,
        *,
        provider: Provider | None,
        operator_instruction: str = "",
    ) -> PendingDraft:
        await self.capture(
            session_key,
            self._resolve_target(session_key, target),
        )
        return await self.draft(
            session_key,
            provider=provider,
            operator_instruction=operator_instruction,
        )

    async def draft(
        self,
        session_key: str,
        *,
        provider: Provider | None,
        operator_instruction: str = "",
    ) -> PendingDraft:
        capture_payload = self.capture_payload_cache.get(session_key)
        capture_session = self.capture_cache.get(session_key)
        if capture_payload is None or capture_session is None:
            raise SemiAutoSessionError(
                "当前会话没有缓存的 capture 上下文，请先运行 /wecomdraft capture <conversation-id-or-title>。"
            )
        if provider is None:
            raise SemiAutoSessionError(
                "当前会话没有可用的对话模型 provider，请先在 AstrBot 中配置 Chat Completion provider。"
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
        return pending_draft

    def edit(self, session_key: str, reply_text: str) -> PendingDraft:
        pending_draft = self.pending_draft_cache.get(session_key)
        if pending_draft is None:
            raise SemiAutoSessionError(
                "当前会话没有待编辑的 draft，请先运行 /wecomdraft draft。"
            )

        updated_draft = PendingDraft(
            conversation_id=pending_draft.conversation_id,
            context_token=pending_draft.context_token,
            reply_text=reply_text.strip(),
        )
        self.pending_draft_cache[session_key] = updated_draft
        return updated_draft

    async def send(self, session_key: str):
        pending_draft = self.pending_draft_cache.get(session_key)
        if pending_draft is None:
            raise SemiAutoSessionError(
                "当前会话没有待发送的 draft，请先运行 /wecomdraft draft。"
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
        return payload

    def discard(self, session_key: str) -> PendingDraft:
        discarded = self.pending_draft_cache.pop(session_key, None)
        if discarded is None:
            raise SemiAutoSessionError("当前会话没有待丢弃的 draft。")
        return discarded

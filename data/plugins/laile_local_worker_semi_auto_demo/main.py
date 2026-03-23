from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from astrbot.api import star
from astrbot.api.event import AstrMessageEvent, filter
from astrbot.core.platform.sources.wecom.local_worker import (
    CaptureSessionCache,
    LocalWorkerClient,
    LocalWorkerRequestError,
    build_capture_session,
    build_local_worker_configuration_error_result,
    build_local_worker_request_error_result,
    build_local_worker_text_result,
    format_capture_result,
    format_health_result,
    format_reply_result,
    format_scan_result,
)
from astrbot.core.provider.provider import Provider
from astrbot.core.star.filter.command import GreedyStr
from data.plugins.laile_local_worker_semi_auto_demo.drafting import (
    generate_reply_draft,
)


@dataclass(slots=True)
class PendingDraft:
    conversation_id: str
    context_token: str
    reply_text: str


class LocalWorkerSemiAutoCommands:
    def __init__(
        self,
        *,
        context: star.Context | None = None,
        client=None,
        client_factory=None,
        provider_resolver=None,
    ) -> None:
        self._context = context
        self._client = client
        self._client_factory = client_factory or LocalWorkerClient
        self._provider_resolver = provider_resolver
        self.capture_cache = CaptureSessionCache()
        self.inbox_cache: dict[str, list[dict[str, Any]]] = {}
        self.capture_payload_cache: dict[str, dict[str, Any]] = {}
        self.pending_draft_cache: dict[str, PendingDraft] = {}

    def _get_client(self):
        if self._client is None:
            self._client = self._client_factory()
        return self._client

    def _get_provider(self, event: AstrMessageEvent) -> Provider | None:
        if self._provider_resolver is not None:
            return self._provider_resolver(event)
        if self._context is None:
            return None
        return self._context.get_using_provider(event.unified_msg_origin)

    def _set_text_result(self, event: AstrMessageEvent, text: str) -> None:
        event.set_result(build_local_worker_text_result(text))

    def _set_configuration_error(
        self, event: AstrMessageEvent, error: Exception
    ) -> None:
        event.set_result(build_local_worker_configuration_error_result(error))

    def _set_request_error(
        self, event: AstrMessageEvent, error: LocalWorkerRequestError
    ) -> None:
        event.set_result(build_local_worker_request_error_result(error))

    def _describe_provider(self, provider: Provider) -> str:
        meta = getattr(provider, "meta", None)
        if callable(meta):
            try:
                provider_meta = meta()
                provider_id = getattr(provider_meta, "id", None)
                model = getattr(provider_meta, "model", None)
                if provider_id and model:
                    return f"{provider_id}/{model}"
                if provider_id:
                    return str(provider_id)
            except Exception:
                pass
        return provider.__class__.__name__

    def _resolve_pickup_target(self, session_key: str, raw_target: str) -> str:
        target = raw_target.strip()
        if not target:
            return target
        if not target.isdigit():
            return target

        inbox = self.inbox_cache.get(session_key) or []
        index = int(target) - 1
        if index < 0 or index >= len(inbox):
            return target

        conversation = inbox[index]
        return str(
            conversation.get("conversationId") or conversation.get("name") or target
        )

    def _format_peek_result(self, payload: dict[str, Any]) -> str:
        messages = payload.get("context", {}).get("messages", [])
        preview_messages = messages[-3:] if messages else []

        lines = [
            "Local worker peek",
            f"- request_id: {payload.get('requestId', '-')}",
            f"- status: {payload.get('status', '-')}",
            f"- conversation_id: {payload.get('conversationId', '-')}",
            f"- context_token: {payload.get('contextToken', '-')}",
            f"- message_count: {len(messages)}",
            "- next: /wecomdraft pickup <index-or-conversation-id-or-title>",
        ]

        if preview_messages:
            lines.append("- recent_messages:")
            for message in preview_messages:
                role = str(message.get("role") or "unknown").strip() or "unknown"
                text = str(message.get("text") or "").strip() or "[non-text message]"
                lines.append(f"  - {role}: {text}")

        return "\n".join(lines)

    async def health(self, event: AstrMessageEvent) -> None:
        try:
            client = self._get_client()
        except ValueError as error:
            self._set_configuration_error(event, error)
            return

        try:
            payload = await client.get_health()
        except LocalWorkerRequestError as error:
            self._set_request_error(event, error)
            return

        self._set_text_result(event, format_health_result(payload))

    async def scan(self, event: AstrMessageEvent, limit: int = 10) -> None:
        try:
            client = self._get_client()
        except ValueError as error:
            self._set_configuration_error(event, error)
            return

        try:
            payload = await client.scan_unread_conversations(limit=limit)
        except LocalWorkerRequestError as error:
            self._set_request_error(event, error)
            return

        self._set_text_result(event, format_scan_result(payload))

    async def inbox(self, event: AstrMessageEvent, limit: int = 10) -> None:
        try:
            client = self._get_client()
        except ValueError as error:
            self._set_configuration_error(event, error)
            return

        try:
            payload = await client.scan_unread_conversations(limit=limit)
        except LocalWorkerRequestError as error:
            self._set_request_error(event, error)
            return

        unread_conversations = payload.get("unreadConversations", [])
        self.inbox_cache[event.unified_msg_origin] = unread_conversations

        lines = [
            "Local worker inbox",
            f"- request_id: {payload.get('requestId', '-')}",
            f"- status: {payload.get('status', '-')}",
            f"- count: {len(unread_conversations)}",
            "- next: /wecomdraft pickup <index-or-conversation-id-or-title>",
        ]

        if unread_conversations:
            lines.append("- conversations:")
            for index, conversation in enumerate(unread_conversations, start=1):
                lines.append(
                    f"  {index}. {conversation.get('name') or '-'} ({conversation.get('conversationId') or '-'})"
                )

        self._set_text_result(event, "\n".join(lines))

    async def peek(self, event: AstrMessageEvent, conversation_id: GreedyStr) -> None:
        if not conversation_id.strip():
            self._set_text_result(
                event,
                "用法: /wecomdraft peek <index-or-conversation-id-or-title>",
            )
            return

        try:
            client = self._get_client()
        except ValueError as error:
            self._set_configuration_error(event, error)
            return

        resolved_target = self._resolve_pickup_target(
            event.unified_msg_origin,
            conversation_id,
        )

        try:
            payload = await client.capture_conversation(resolved_target)
        except LocalWorkerRequestError as error:
            self._set_request_error(event, error)
            return

        self._set_text_result(event, self._format_peek_result(payload))

    async def capture(
        self, event: AstrMessageEvent, conversation_id: GreedyStr
    ) -> None:
        if not conversation_id.strip():
            self._set_text_result(
                event,
                "用法: /wecomdraft capture <conversation-id-or-title>",
            )
            return

        try:
            client = self._get_client()
        except ValueError as error:
            self._set_configuration_error(event, error)
            return

        try:
            payload = await client.capture_conversation(conversation_id.strip())
        except LocalWorkerRequestError as error:
            self._set_request_error(event, error)
            return

        session_key = event.unified_msg_origin
        self.capture_cache.store(session_key, build_capture_session(payload))
        self.capture_payload_cache[session_key] = payload
        self.pending_draft_cache.pop(session_key, None)
        self._set_text_result(event, format_capture_result(payload))

    async def pickup(
        self,
        event: AstrMessageEvent,
        conversation_id: GreedyStr,
        operator_instruction: str = "",
    ) -> None:
        resolved_target = self._resolve_pickup_target(
            event.unified_msg_origin,
            conversation_id,
        )
        await self.capture(event, resolved_target)
        if event.unified_msg_origin not in self.capture_payload_cache:
            return
        await self.draft(event, operator_instruction)

    async def draft(
        self, event: AstrMessageEvent, operator_instruction: GreedyStr = ""
    ) -> None:
        session_key = event.unified_msg_origin
        capture_payload = self.capture_payload_cache.get(session_key)
        capture_session = self.capture_cache.get(session_key)
        if capture_payload is None or capture_session is None:
            self._set_text_result(
                event,
                "当前会话没有缓存的 capture 上下文，请先运行 /wecomdraft capture <conversation-id-or-title>。",
            )
            return

        provider = self._get_provider(event)
        if provider is None:
            self._set_text_result(
                event,
                "当前会话没有可用的对话模型 provider，请先在 AstrBot 中配置 Chat Completion provider。",
            )
            return

        try:
            reply_text = await generate_reply_draft(
                capture_payload,
                provider=provider,
                operator_instruction=operator_instruction,
            )
        except Exception as error:
            self._set_text_result(
                event,
                f"Local worker semi-auto draft 生成失败。\n- error: {error}",
            )
            return

        self.pending_draft_cache[session_key] = PendingDraft(
            conversation_id=capture_session.conversation_id,
            context_token=capture_session.context_token,
            reply_text=reply_text,
        )

        lines = [
            "Local worker draft ready",
            f"- provider: {self._describe_provider(provider)}",
            f"- conversation_id: {capture_session.conversation_id or '-'}",
            f"- context_token: {capture_session.context_token or '-'}",
            f"- draft: {reply_text}",
            "- next: /wecomdraft send | /wecomdraft discard",
        ]
        self._set_text_result(event, "\n".join(lines))

    async def edit(self, event: AstrMessageEvent, reply_text: GreedyStr) -> None:
        session_key = event.unified_msg_origin
        pending_draft = self.pending_draft_cache.get(session_key)
        if pending_draft is None:
            self._set_text_result(
                event,
                "当前会话没有待编辑的 draft，请先运行 /wecomdraft draft。",
            )
            return

        edited_reply_text = reply_text.strip()
        if not edited_reply_text:
            self._set_text_result(
                event,
                "用法: /wecomdraft edit <message-text>",
            )
            return

        pending_draft.reply_text = edited_reply_text
        lines = [
            "Local worker draft edited",
            f"- conversation_id: {pending_draft.conversation_id or '-'}",
            f"- context_token: {pending_draft.context_token or '-'}",
            f"- draft: {pending_draft.reply_text}",
            "- next: /wecomdraft send | /wecomdraft discard",
        ]
        self._set_text_result(event, "\n".join(lines))

    async def send(self, event: AstrMessageEvent) -> None:
        session_key = event.unified_msg_origin
        pending_draft = self.pending_draft_cache.get(session_key)
        if pending_draft is None:
            self._set_text_result(
                event,
                "当前会话没有待发送的 draft，请先运行 /wecomdraft draft。",
            )
            return

        try:
            client = self._get_client()
        except ValueError as error:
            self._set_configuration_error(event, error)
            return

        try:
            payload = await client.reply_in_conversation(
                conversation_id=pending_draft.conversation_id,
                reply_text=pending_draft.reply_text,
                expected_context_token=pending_draft.context_token,
            )
        except LocalWorkerRequestError as error:
            self._set_request_error(event, error)
            return

        self.pending_draft_cache.pop(session_key, None)
        self.capture_cache.pop(session_key, None)
        self.capture_payload_cache.pop(session_key, None)
        self._set_text_result(event, format_reply_result(payload))

    async def discard(self, event: AstrMessageEvent) -> None:
        discarded = self.pending_draft_cache.pop(event.unified_msg_origin, None)
        if discarded is None:
            self._set_text_result(
                event,
                "当前会话没有待丢弃的 draft。",
            )
            return

        self._set_text_result(
            event,
            "当前会话的 draft 已丢弃，capture 上下文仍保留，可继续运行 /wecomdraft draft。",
        )


@star.register(
    "laile_local_worker_semi_auto_demo",
    "OpenAI Codex",
    "Human-in-the-loop AstrBot demo for the local Desktop Worker",
    "0.1.0",
)
class Main(star.Star):
    def __init__(self, context: star.Context) -> None:
        super().__init__(context)
        self.context = context
        self.commands = LocalWorkerSemiAutoCommands(context=context)

    @filter.command_group("wecomdraft")
    def wecomdraft(self) -> None:
        """本地 Desktop Worker 半自动接线 demo。"""

    @filter.permission_type(filter.PermissionType.ADMIN)
    @wecomdraft.command("health")
    async def health(self, event: AstrMessageEvent) -> None:
        """检查本地 worker 健康状态。"""
        await self.commands.health(event)

    @filter.permission_type(filter.PermissionType.ADMIN)
    @wecomdraft.command("scan")
    async def scan(self, event: AstrMessageEvent, limit: int = 10) -> None:
        """读取本地 worker 看到的未读会话。"""
        await self.commands.scan(event, limit)

    @filter.permission_type(filter.PermissionType.ADMIN)
    @wecomdraft.command("inbox")
    async def inbox(self, event: AstrMessageEvent, limit: int = 10) -> None:
        """读取未读会话并缓存为当前会话的 operator inbox。"""
        await self.commands.inbox(event, limit)

    @filter.permission_type(filter.PermissionType.ADMIN)
    @wecomdraft.command("capture")
    async def capture(
        self, event: AstrMessageEvent, conversation_id: GreedyStr
    ) -> None:
        """打开并抓取一个企业微信会话上下文。"""
        await self.commands.capture(event, conversation_id)

    @filter.permission_type(filter.PermissionType.ADMIN)
    @wecomdraft.command("peek")
    async def peek(self, event: AstrMessageEvent, conversation_id: GreedyStr) -> None:
        """只读预览一个会话的最近消息，不生成草稿。"""
        await self.commands.peek(event, conversation_id)

    @filter.permission_type(filter.PermissionType.ADMIN)
    @wecomdraft.command("pickup")
    async def pickup(self, event: AstrMessageEvent, conversation_id: GreedyStr) -> None:
        """一步完成 capture 并生成待确认草稿。"""
        await self.commands.pickup(event, conversation_id)

    @filter.permission_type(filter.PermissionType.ADMIN)
    @wecomdraft.command("draft")
    async def draft(
        self, event: AstrMessageEvent, operator_instruction: GreedyStr = ""
    ) -> None:
        """基于最近一次 capture 生成待确认的回复草稿。"""
        await self.commands.draft(event, operator_instruction)

    @filter.permission_type(filter.PermissionType.ADMIN)
    @wecomdraft.command("edit")
    async def edit(self, event: AstrMessageEvent, reply_text: GreedyStr) -> None:
        """人工改写当前会话最近一次生成的草稿。"""
        await self.commands.edit(event, reply_text)

    @filter.permission_type(filter.PermissionType.ADMIN)
    @wecomdraft.command("send")
    async def send(self, event: AstrMessageEvent) -> None:
        """发送当前会话最近一次生成的草稿。"""
        await self.commands.send(event)

    @filter.permission_type(filter.PermissionType.ADMIN)
    @wecomdraft.command("discard")
    async def discard(self, event: AstrMessageEvent) -> None:
        """丢弃当前会话最近一次生成的草稿。"""
        await self.commands.discard(event)

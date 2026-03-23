from __future__ import annotations

from typing import Any

from astrbot.api import star
from astrbot.api.event import AstrMessageEvent, filter
from astrbot.core.platform.sources.wecom.local_worker import (
    LocalWorkerRequestError,
    LocalWorkerSemiAutoSessionService,
    PendingDraft,
    SemiAutoSessionError,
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


class LocalWorkerSemiAutoCommands:
    def __init__(
        self,
        *,
        context: star.Context | None = None,
        client=None,
        client_factory=None,
        provider_resolver=None,
        service: LocalWorkerSemiAutoSessionService | None = None,
    ) -> None:
        self._context = context
        self._provider_resolver = provider_resolver
        self.service = service or LocalWorkerSemiAutoSessionService(
            client=client,
            client_factory=client_factory,
            draft_generator=generate_reply_draft,
        )
        self.capture_cache = self.service.capture_cache
        self.inbox_cache = self.service.inbox_cache
        self.capture_payload_cache = self.service.capture_payload_cache
        self.pending_draft_cache = self.service.pending_draft_cache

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

    def _set_session_error(
        self, event: AstrMessageEvent, error: SemiAutoSessionError
    ) -> None:
        self._set_text_result(event, str(error))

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

    def _format_inbox_result(self, payload: dict[str, Any]) -> str:
        unread_conversations = payload.get("unreadConversations", [])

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

        return "\n".join(lines)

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

    def _format_draft_result(
        self,
        pending_draft: PendingDraft,
        *,
        provider: Provider,
    ) -> str:
        lines = [
            "Local worker draft ready",
            f"- provider: {self._describe_provider(provider)}",
            f"- conversation_id: {pending_draft.conversation_id or '-'}",
            f"- context_token: {pending_draft.context_token or '-'}",
            f"- draft: {pending_draft.reply_text}",
            "- next: /wecomdraft send | /wecomdraft discard",
        ]
        return "\n".join(lines)

    def _format_edit_result(self, pending_draft: PendingDraft) -> str:
        lines = [
            "Local worker draft edited",
            f"- conversation_id: {pending_draft.conversation_id or '-'}",
            f"- context_token: {pending_draft.context_token or '-'}",
            f"- draft: {pending_draft.reply_text}",
            "- next: /wecomdraft send | /wecomdraft discard",
        ]
        return "\n".join(lines)

    async def health(self, event: AstrMessageEvent) -> None:
        try:
            payload = await self.service.health()
        except ValueError as error:
            self._set_configuration_error(event, error)
            return
        except LocalWorkerRequestError as error:
            self._set_request_error(event, error)
            return

        self._set_text_result(event, format_health_result(payload))

    async def scan(self, event: AstrMessageEvent, limit: int = 10) -> None:
        try:
            payload = await self.service.scan(limit=limit)
        except ValueError as error:
            self._set_configuration_error(event, error)
            return
        except LocalWorkerRequestError as error:
            self._set_request_error(event, error)
            return

        self._set_text_result(event, format_scan_result(payload))

    async def inbox(self, event: AstrMessageEvent, limit: int = 10) -> None:
        try:
            payload = await self.service.load_inbox(
                event.unified_msg_origin,
                limit=limit,
            )
        except ValueError as error:
            self._set_configuration_error(event, error)
            return
        except LocalWorkerRequestError as error:
            self._set_request_error(event, error)
            return

        self._set_text_result(event, self._format_inbox_result(payload))

    async def peek(self, event: AstrMessageEvent, conversation_id: GreedyStr) -> None:
        if not conversation_id.strip():
            self._set_text_result(
                event,
                "用法: /wecomdraft peek <index-or-conversation-id-or-title>",
            )
            return

        try:
            payload = await self.service.peek(
                event.unified_msg_origin,
                conversation_id,
            )
        except ValueError as error:
            self._set_configuration_error(event, error)
            return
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
            payload = await self.service.capture(
                event.unified_msg_origin,
                conversation_id,
            )
        except ValueError as error:
            self._set_configuration_error(event, error)
            return
        except LocalWorkerRequestError as error:
            self._set_request_error(event, error)
            return

        self._set_text_result(event, format_capture_result(payload))

    async def pickup(
        self,
        event: AstrMessageEvent,
        conversation_id: GreedyStr,
        operator_instruction: str = "",
    ) -> None:
        if not conversation_id.strip():
            self._set_text_result(
                event,
                "用法: /wecomdraft pickup <index-or-conversation-id-or-title>",
            )
            return

        provider = self._get_provider(event)
        try:
            pending_draft = await self.service.pickup(
                event.unified_msg_origin,
                conversation_id,
                provider=provider,
                operator_instruction=operator_instruction,
            )
        except ValueError as error:
            self._set_configuration_error(event, error)
            return
        except LocalWorkerRequestError as error:
            self._set_request_error(event, error)
            return
        except SemiAutoSessionError as error:
            self._set_session_error(event, error)
            return
        except Exception as error:
            self._set_text_result(
                event,
                f"Local worker semi-auto draft 生成失败。\n- error: {error}",
            )
            return

        if provider is None:
            self._set_text_result(
                event,
                "当前会话没有可用的对话模型 provider，请先在 AstrBot 中配置 Chat Completion provider。",
            )
            return

        self._set_text_result(
            event,
            self._format_draft_result(pending_draft, provider=provider),
        )

    async def draft(
        self, event: AstrMessageEvent, operator_instruction: GreedyStr = ""
    ) -> None:
        provider = self._get_provider(event)

        try:
            pending_draft = await self.service.draft(
                event.unified_msg_origin,
                provider=provider,
                operator_instruction=operator_instruction,
            )
        except SemiAutoSessionError as error:
            self._set_session_error(event, error)
            return
        except Exception as error:
            self._set_text_result(
                event,
                f"Local worker semi-auto draft 生成失败。\n- error: {error}",
            )
            return

        if provider is None:
            self._set_text_result(
                event,
                "当前会话没有可用的对话模型 provider，请先在 AstrBot 中配置 Chat Completion provider。",
            )
            return

        self._set_text_result(
            event,
            self._format_draft_result(pending_draft, provider=provider),
        )

    async def edit(self, event: AstrMessageEvent, reply_text: GreedyStr) -> None:
        edited_reply_text = reply_text.strip()
        if not edited_reply_text:
            self._set_text_result(
                event,
                "用法: /wecomdraft edit <message-text>",
            )
            return

        try:
            pending_draft = self.service.edit(
                event.unified_msg_origin,
                edited_reply_text,
            )
        except SemiAutoSessionError as error:
            self._set_session_error(event, error)
            return

        self._set_text_result(event, self._format_edit_result(pending_draft))

    async def send(self, event: AstrMessageEvent) -> None:
        try:
            payload = await self.service.send(event.unified_msg_origin)
        except ValueError as error:
            self._set_configuration_error(event, error)
            return
        except LocalWorkerRequestError as error:
            self._set_request_error(event, error)
            return
        except SemiAutoSessionError as error:
            self._set_session_error(event, error)
            return

        self._set_text_result(event, format_reply_result(payload))

    async def discard(self, event: AstrMessageEvent) -> None:
        try:
            self.service.discard(event.unified_msg_origin)
        except SemiAutoSessionError as error:
            self._set_session_error(event, error)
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

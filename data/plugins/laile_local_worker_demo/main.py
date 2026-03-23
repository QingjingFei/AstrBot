import os
from json import JSONDecodeError
from typing import Any

import aiohttp

from astrbot.api import star
from astrbot.api.event import AstrMessageEvent, MessageEventResult, filter
from astrbot.core.star.filter.command import GreedyStr


def normalize_base_url(value: str | None) -> str:
    raw_value = value or os.environ.get("LAILE_WORKER_URL") or "http://127.0.0.1:17831"
    trimmed = raw_value.strip()
    if not trimmed:
        raise ValueError("LAILE_WORKER_URL is required.")
    return trimmed[:-1] if trimmed.endswith("/") else trimmed


def normalize_token(value: str | None) -> str:
    raw_value = value or os.environ.get("LAILE_WORKER_TOKEN") or ""
    trimmed = raw_value.strip()
    if not trimmed:
        raise ValueError("LAILE_WORKER_TOKEN is required.")
    return trimmed


class LocalWorkerRequestError(Exception):
    def __init__(
        self,
        *,
        status_code: int,
        reason: str,
        request_id: str | None = None,
        payload: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(
            f"Local worker request failed with status {status_code}: {reason}"
        )
        self.status_code = status_code
        self.reason = reason
        self.request_id = request_id
        self.payload = payload or {}


async def default_request_impl(method, url, *, headers, json):
    timeout = aiohttp.ClientTimeout(total=20)
    async with aiohttp.ClientSession(timeout=timeout, trust_env=True) as session:
        async with session.request(method, url, headers=headers, json=json) as response:
            try:
                payload = await response.json(content_type=None)
            except (aiohttp.ContentTypeError, JSONDecodeError):
                payload = {}
            return response.status, payload


class LocalWorkerClient:
    def __init__(
        self,
        *,
        base_url: str | None = None,
        token: str | None = None,
        request_impl=default_request_impl,
    ) -> None:
        self.base_url = normalize_base_url(base_url)
        self.token = normalize_token(token)
        self.request_impl = request_impl

    async def request(self, method: str, path: str, body: dict[str, Any] | None = None):
        status_code, payload = await self.request_impl(
            method,
            f"{self.base_url}{path}",
            headers={
                "Authorization": f"Bearer {self.token}",
                "Content-Type": "application/json",
            },
            json=body,
        )

        if status_code < 200 or status_code >= 300:
            raise LocalWorkerRequestError(
                status_code=status_code,
                reason=str(payload.get("reason") or "request-failed"),
                request_id=payload.get("requestId"),
                payload=payload,
            )

        return payload

    async def get_health(self):
        return await self.request("GET", "/v1/health")

    async def scan_unread_conversations(self, *, limit: int | None = None):
        body = {} if limit is None else {"limit": limit}
        return await self.request("POST", "/v1/unread-conversations:scan", body)

    async def capture_conversation(self, conversation_id: str):
        return await self.request(
            "POST",
            "/v1/conversations:capture",
            {"conversationId": conversation_id},
        )

    async def reply_in_conversation(
        self,
        *,
        conversation_id: str,
        reply_text: str,
        expected_context_token: str,
    ):
        return await self.request(
            "POST",
            "/v1/conversations:reply",
            {
                "conversationId": conversation_id,
                "replyText": reply_text,
                "expectedContextToken": expected_context_token,
            },
        )


class LocalWorkerDemoCommands:
    def __init__(self, *, client=None, client_factory=None) -> None:
        self._client = client
        self._client_factory = client_factory or LocalWorkerClient
        self.capture_cache: dict[str, dict[str, Any]] = {}

    def _get_client(self):
        if self._client is None:
            self._client = self._client_factory()
        return self._client

    def _set_text_result(self, event: AstrMessageEvent, text: str) -> None:
        event.set_result(MessageEventResult().message(text).use_t2i(False))

    def _set_configuration_error(
        self, event: AstrMessageEvent, error: Exception
    ) -> None:
        self._set_text_result(
            event,
            "Local worker demo 未配置完成。\n"
            f"- {error}\n"
            "- 请设置环境变量 LAILE_WORKER_URL 和 LAILE_WORKER_TOKEN。",
        )

    def _set_request_error(
        self, event: AstrMessageEvent, error: LocalWorkerRequestError
    ) -> None:
        lines = [
            "Local worker 请求失败。",
            f"- status_code: {error.status_code}",
            f"- reason: {error.reason}",
        ]
        if error.request_id:
            lines.append(f"- request_id: {error.request_id}")
        self._set_text_result(event, "\n".join(lines))

    def _extract_latest_message(self, payload: dict[str, Any]) -> str:
        messages = payload.get("context", {}).get("messages", [])
        if not messages:
            return "(empty)"
        latest_message = messages[-1]
        text = str(latest_message.get("text") or "").strip()
        return text or "(non-text message)"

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

        worker = payload.get("worker", {})
        self._set_text_result(
            event,
            "\n".join(
                [
                    "Local worker health",
                    f"- request_id: {payload.get('requestId', '-')}",
                    f"- status: {payload.get('status', '-')}",
                    f"- transport: {worker.get('transport', '-')}",
                    f"- platform: {worker.get('platform', '-')}",
                    f"- busy: {worker.get('busy', '-')}",
                    f"- safety_mode: {worker.get('safetyMode', '-')}",
                ]
            ),
        )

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

        unread_conversations = payload.get("unreadConversations", [])
        lines = [
            "Local worker unread scan",
            f"- request_id: {payload.get('requestId', '-')}",
            f"- status: {payload.get('status', '-')}",
            f"- count: {len(unread_conversations)}",
        ]

        if unread_conversations:
            lines.append("- conversations:")
            for index, conversation in enumerate(unread_conversations, start=1):
                lines.append(
                    f"  {index}. {conversation.get('name') or '-'} ({conversation.get('conversationId') or '-'})"
                )

        self._set_text_result(event, "\n".join(lines))

    async def capture(
        self, event: AstrMessageEvent, conversation_id: GreedyStr
    ) -> None:
        if not conversation_id.strip():
            self._set_text_result(
                event,
                "用法: /wecomdw capture <conversation-id-or-title>",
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

        self.capture_cache[event.unified_msg_origin] = {
            "conversationId": payload.get("conversationId"),
            "contextToken": payload.get("contextToken"),
            "capturedAt": payload.get("capturedAt"),
        }

        self._set_text_result(
            event,
            "\n".join(
                [
                    "Local worker capture complete",
                    f"- request_id: {payload.get('requestId', '-')}",
                    f"- status: {payload.get('status', '-')}",
                    f"- conversation_id: {payload.get('conversationId', '-')}",
                    f"- context_token: {payload.get('contextToken', '-')}",
                    f"- latest_message: {self._extract_latest_message(payload)}",
                ]
            ),
        )

    async def reply(self, event: AstrMessageEvent, reply_text: GreedyStr) -> None:
        if not reply_text.strip():
            self._set_text_result(event, "用法: /wecomdw reply <message-text>")
            return

        cached_capture = self.capture_cache.get(event.unified_msg_origin)
        if not cached_capture:
            self._set_text_result(
                event,
                "当前会话没有缓存的 capture 上下文，请先运行 /wecomdw capture <conversation-id-or-title>。",
            )
            return

        try:
            client = self._get_client()
        except ValueError as error:
            self._set_configuration_error(event, error)
            return

        try:
            payload = await client.reply_in_conversation(
                conversation_id=str(cached_capture.get("conversationId") or ""),
                reply_text=reply_text.strip(),
                expected_context_token=str(cached_capture.get("contextToken") or ""),
            )
        except LocalWorkerRequestError as error:
            self._set_request_error(event, error)
            return

        self.capture_cache.pop(event.unified_msg_origin, None)
        self._set_text_result(
            event,
            "\n".join(
                [
                    "Local worker reply finished",
                    f"- request_id: {payload.get('requestId', '-')}",
                    f"- status: {payload.get('status', '-')}",
                    f"- conversation_id: {payload.get('conversationId', '-')}",
                ]
            ),
        )


@star.register(
    "laile_local_worker_demo",
    "OpenAI Codex",
    "Minimal AstrBot command demo for the local Desktop Worker",
    "0.1.0",
)
class Main(star.Star):
    def __init__(self, context: star.Context) -> None:
        super().__init__(context)
        self.context = context
        self.commands = LocalWorkerDemoCommands()

    @filter.command_group("wecomdw")
    def wecomdw(self) -> None:
        """本地 Desktop Worker 命令式 demo。"""

    @filter.permission_type(filter.PermissionType.ADMIN)
    @wecomdw.command("health")
    async def health(self, event: AstrMessageEvent) -> None:
        """检查本地 worker 健康状态。"""
        await self.commands.health(event)

    @filter.permission_type(filter.PermissionType.ADMIN)
    @wecomdw.command("scan")
    async def scan(self, event: AstrMessageEvent, limit: int = 10) -> None:
        """读取本地 worker 看到的未读会话。"""
        await self.commands.scan(event, limit)

    @filter.permission_type(filter.PermissionType.ADMIN)
    @wecomdw.command("capture")
    async def capture(
        self, event: AstrMessageEvent, conversation_id: GreedyStr
    ) -> None:
        """打开并抓取一个企业微信会话上下文。"""
        await self.commands.capture(event, conversation_id)

    @filter.permission_type(filter.PermissionType.ADMIN)
    @wecomdw.command("reply")
    async def reply(self, event: AstrMessageEvent, reply_text: GreedyStr) -> None:
        """基于最近一次 capture 的上下文发送回复。"""
        await self.commands.reply(event, reply_text)

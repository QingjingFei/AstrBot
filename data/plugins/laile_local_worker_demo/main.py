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
from astrbot.core.star.filter.command import GreedyStr


class LocalWorkerDemoCommands:
    def __init__(self, *, client=None, client_factory=None) -> None:
        self._client = client
        self._client_factory = client_factory or LocalWorkerClient
        self.capture_cache = CaptureSessionCache()

    def _get_client(self):
        if self._client is None:
            self._client = self._client_factory()
        return self._client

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

        self.capture_cache.store(
            event.unified_msg_origin,
            build_capture_session(payload),
        )
        self._set_text_result(event, format_capture_result(payload))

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
                conversation_id=cached_capture.conversation_id,
                reply_text=reply_text.strip(),
                expected_context_token=cached_capture.context_token,
            )
        except LocalWorkerRequestError as error:
            self._set_request_error(event, error)
            return

        self.capture_cache.pop(event.unified_msg_origin, None)
        self._set_text_result(event, format_reply_result(payload))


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

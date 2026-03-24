from __future__ import annotations

from typing import Any

from quart import g, request

from astrbot.core.core_lifecycle import AstrBotCoreLifecycle
from astrbot.core.platform.sources.wecom.local_worker import (
    LocalWorkerSemiAutoSessionService,
    generate_reply_draft,
    get_default_semi_auto_persistence_path,
)

from .route import Route, RouteContext
from .wecom_local_worker_semi_auto import WecomLocalWorkerSemiAutoRoute


class OpenApiWecomLocalWorkerSemiAutoRoute(WecomLocalWorkerSemiAutoRoute):
    def __init__(
        self,
        context: RouteContext,
        core_lifecycle: AstrBotCoreLifecycle | Any,
        *,
        service: LocalWorkerSemiAutoSessionService | None = None,
    ) -> None:
        Route.__init__(self, context)
        self.core_lifecycle = core_lifecycle
        self.service = service or LocalWorkerSemiAutoSessionService(
            draft_generator=generate_reply_draft,
            persistence_path=get_default_semi_auto_persistence_path(),
        )
        self.routes = {
            "/v1/im/wecom/local-worker/semi-auto/state": ("GET", self.get_state),
            "/v1/im/wecom/local-worker/semi-auto/health": ("POST", self.health),
            "/v1/im/wecom/local-worker/semi-auto/inbox": ("POST", self.inbox),
            "/v1/im/wecom/local-worker/semi-auto/peek": ("POST", self.peek),
            "/v1/im/wecom/local-worker/semi-auto/capture": ("POST", self.capture),
            "/v1/im/wecom/local-worker/semi-auto/pickup": ("POST", self.pickup),
            "/v1/im/wecom/local-worker/semi-auto/draft": ("POST", self.draft),
            "/v1/im/wecom/local-worker/semi-auto/edit": ("POST", self.edit),
            "/v1/im/wecom/local-worker/semi-auto/send": ("POST", self.send),
            "/v1/im/wecom/local-worker/semi-auto/discard": ("POST", self.discard),
        }
        self.register_routes()

    async def get_state(self):
        session_key = self._resolve_session_key(
            {"session_key": request.args.get("session_key")}
        )
        return self._ok(action="state", state=self._build_state(session_key))

    def _resolve_session_key(self, payload: dict[str, Any] | None = None) -> str:
        raw_payload = payload or {}
        raw_key = raw_payload.get("session_key")
        session_key = str(raw_key).strip() if raw_key is not None else ""
        if session_key:
            return session_key
        username = getattr(g, "username", "openapi")
        return f"openapi:wecom-local-worker:{username}"

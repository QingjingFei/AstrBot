from __future__ import annotations

import importlib
import unittest
from types import SimpleNamespace

from quart import Quart, g

from astrbot.core.platform.sources.wecom.local_worker import (
    LocalWorkerRequestError,
    LocalWorkerSemiAutoSessionService,
)
from astrbot.dashboard.routes.route import RouteContext


def load_openapi_route_module():
    try:
        return importlib.import_module(
            "astrbot.dashboard.routes.open_api_wecom_local_worker"
        )
    except ModuleNotFoundError:
        return None


def load_server_module():
    try:
        return importlib.import_module("astrbot.dashboard.server")
    except ModuleNotFoundError:
        return None


class FakeProviderManager:
    def __init__(self, provider=None) -> None:
        self.default_provider = provider
        self.providers = {}

    async def get_provider_by_id(self, provider_id: str):
        return self.providers.get(provider_id)

    def get_using_provider(self, provider_type):
        del provider_type
        return self.default_provider


class FakeClient:
    def __init__(self) -> None:
        self.reply_calls = []
        self.captured_targets = []
        self.last_limit = None

    async def get_health(self):
        return {"requestId": "req-health", "status": "ok"}

    async def scan_unread_conversations(self, limit=None):
        self.last_limit = limit
        return {
            "requestId": "req-inbox",
            "status": "ok",
            "unreadConversations": [
                {"conversationId": "conv-001", "name": "客户A"},
                {"conversationId": "conv-002", "name": "客户B"},
            ],
        }

    async def capture_conversation(self, conversation_id):
        self.captured_targets.append(conversation_id)
        return {
            "requestId": "req-capture",
            "status": "ok",
            "conversationId": conversation_id,
            "capturedAt": "2026-03-23T00:00:00.000Z",
            "contextToken": "ctx-123",
            "context": {
                "messages": [
                    {"role": "customer", "text": "想了解一下价格"},
                ]
            },
        }

    async def reply_in_conversation(
        self,
        *,
        conversation_id,
        reply_text,
        expected_context_token,
    ):
        self.reply_calls.append(
            {
                "conversation_id": conversation_id,
                "reply_text": reply_text,
                "expected_context_token": expected_context_token,
            }
        )
        return {
            "requestId": "req-reply",
            "status": "sent",
            "conversationId": conversation_id,
        }


async def fake_draft_generator(payload, *, provider, operator_instruction=""):
    del provider
    suffix = f" ({operator_instruction})" if operator_instruction else ""
    return f"给 {payload.get('conversationId') or '-'} 的草稿{suffix}"


def build_test_app(*, route_cls, service, provider_manager) -> Quart:
    app = Quart(__name__)

    @app.before_request
    async def inject_user():
        g.username = "api_key:key-001"

    route_cls(
        RouteContext(config={}, app=app),
        SimpleNamespace(provider_manager=provider_manager),
        service=service,
    )
    return app


class OpenApiWecomLocalWorkerRouteTests(unittest.IsolatedAsyncioTestCase):
    async def test_dashboard_and_openapi_semi_auto_routes_can_share_one_app(self) -> None:
        openapi_module = load_openapi_route_module()
        self.assertIsNotNone(openapi_module)
        assert openapi_module is not None

        dashboard_module = importlib.import_module(
            "astrbot.dashboard.routes.wecom_local_worker_semi_auto"
        )

        worker_client = FakeClient()
        service = LocalWorkerSemiAutoSessionService(
            client=worker_client,
            draft_generator=fake_draft_generator,
        )
        app = Quart(__name__)

        @app.before_request
        async def inject_user():
            g.username = "api_key:key-001"

        provider_manager = FakeProviderManager(provider=object())
        dashboard_module.WecomLocalWorkerSemiAutoRoute(
            RouteContext(config={}, app=app),
            SimpleNamespace(provider_manager=provider_manager),
            service=service,
        )
        openapi_module.OpenApiWecomLocalWorkerSemiAutoRoute(
            RouteContext(config={}, app=app),
            SimpleNamespace(provider_manager=provider_manager),
            service=service,
        )

        test_client = app.test_client()
        response = await test_client.get("/api/wecom/local-worker/semi-auto/state")
        payload = await response.get_json()

        self.assertEqual(payload["status"], "ok")
        self.assertEqual(payload["data"]["action"], "state")

    def test_scope_map_covers_openapi_local_worker_paths(self) -> None:
        module = load_server_module()
        self.assertIsNotNone(module)
        assert module is not None

        expected_paths = [
            "/api/v1/im/wecom/local-worker/semi-auto/state",
            "/api/v1/im/wecom/local-worker/semi-auto/health",
            "/api/v1/im/wecom/local-worker/semi-auto/inbox",
            "/api/v1/im/wecom/local-worker/semi-auto/peek",
            "/api/v1/im/wecom/local-worker/semi-auto/capture",
            "/api/v1/im/wecom/local-worker/semi-auto/pickup",
            "/api/v1/im/wecom/local-worker/semi-auto/draft",
            "/api/v1/im/wecom/local-worker/semi-auto/edit",
            "/api/v1/im/wecom/local-worker/semi-auto/send",
            "/api/v1/im/wecom/local-worker/semi-auto/discard",
        ]

        for path in expected_paths:
            self.assertEqual(
                module.AstrBotDashboard._get_required_open_api_scope(path),
                "im",
            )

    async def test_state_inbox_pickup_edit_and_send_share_openapi_session(
        self,
    ) -> None:
        module = load_openapi_route_module()
        self.assertIsNotNone(module)
        assert module is not None

        worker_client = FakeClient()
        service = LocalWorkerSemiAutoSessionService(
            client=worker_client,
            draft_generator=fake_draft_generator,
        )
        app = build_test_app(
            route_cls=module.OpenApiWecomLocalWorkerSemiAutoRoute,
            service=service,
            provider_manager=FakeProviderManager(provider=object()),
        )
        test_client = app.test_client()

        state_res = await test_client.get(
            "/api/v1/im/wecom/local-worker/semi-auto/state"
        )
        state_data = await state_res.get_json()
        self.assertEqual(state_data["status"], "ok")
        self.assertEqual(state_data["data"]["action"], "state")
        self.assertEqual(
            state_data["data"]["state"]["session_key"],
            "openapi:wecom-local-worker:api_key:key-001",
        )

        inbox_res = await test_client.post(
            "/api/v1/im/wecom/local-worker/semi-auto/inbox",
            json={"limit": 2},
        )
        inbox_data = await inbox_res.get_json()
        self.assertEqual(inbox_data["status"], "ok")
        self.assertEqual(worker_client.last_limit, 2)
        self.assertEqual(
            inbox_data["data"]["state"]["inbox"][0]["conversationId"],
            "conv-001",
        )

        pickup_res = await test_client.post(
            "/api/v1/im/wecom/local-worker/semi-auto/pickup",
            json={"target": "2", "operator_instruction": "请简短"},
        )
        pickup_data = await pickup_res.get_json()
        self.assertEqual(pickup_data["status"], "ok")
        self.assertEqual(
            pickup_data["data"]["state"]["pending_draft"]["reply_text"],
            "给 conv-002 的草稿 (请简短)",
        )

        edit_res = await test_client.post(
            "/api/v1/im/wecom/local-worker/semi-auto/edit",
            json={"reply_text": "您好，这是人工改写后的回复。"},
        )
        edit_data = await edit_res.get_json()
        self.assertEqual(edit_data["status"], "ok")
        self.assertEqual(
            edit_data["data"]["state"]["pending_draft"]["reply_text"],
            "您好，这是人工改写后的回复。",
        )

        send_res = await test_client.post(
            "/api/v1/im/wecom/local-worker/semi-auto/send",
            json={},
        )
        send_data = await send_res.get_json()
        self.assertEqual(send_data["status"], "ok")
        self.assertEqual(send_data["data"]["worker"]["status"], "sent")
        self.assertEqual(
            worker_client.reply_calls,
            [
                {
                    "conversation_id": "conv-002",
                    "reply_text": "您好，这是人工改写后的回复。",
                    "expected_context_token": "ctx-123",
                }
            ],
        )

    async def test_state_route_accepts_explicit_session_key_query(self) -> None:
        module = load_openapi_route_module()
        self.assertIsNotNone(module)
        assert module is not None

        service = LocalWorkerSemiAutoSessionService(
            client=FakeClient(),
            draft_generator=fake_draft_generator,
        )
        service.inbox_cache["external-session"] = [
            {"conversationId": "conv-external", "name": "外部会话"}
        ]
        app = build_test_app(
            route_cls=module.OpenApiWecomLocalWorkerSemiAutoRoute,
            service=service,
            provider_manager=FakeProviderManager(provider=object()),
        )
        test_client = app.test_client()

        state_res = await test_client.get(
            "/api/v1/im/wecom/local-worker/semi-auto/state?session_key=external-session"
        )
        state_data = await state_res.get_json()
        self.assertEqual(state_data["status"], "ok")
        self.assertEqual(
            state_data["data"]["state"]["session_key"],
            "external-session",
        )
        self.assertEqual(
            state_data["data"]["state"]["inbox"][0]["conversationId"],
            "conv-external",
        )

    async def test_send_route_returns_structured_local_worker_error_payload(
        self,
    ) -> None:
        module = load_openapi_route_module()
        self.assertIsNotNone(module)
        assert module is not None

        class FailingReplyClient(FakeClient):
            async def reply_in_conversation(
                self,
                *,
                conversation_id,
                reply_text,
                expected_context_token,
            ):
                del conversation_id, reply_text, expected_context_token
                raise LocalWorkerRequestError(
                    status_code=409,
                    reason="context-token-mismatch",
                    request_id="req-stale",
                    payload={
                        "requestId": "req-stale",
                        "reason": "context-token-mismatch",
                    },
                )

        service = LocalWorkerSemiAutoSessionService(
            client=FailingReplyClient(),
            draft_generator=fake_draft_generator,
        )
        app = build_test_app(
            route_cls=module.OpenApiWecomLocalWorkerSemiAutoRoute,
            service=service,
            provider_manager=FakeProviderManager(provider=object()),
        )
        test_client = app.test_client()

        pickup_res = await test_client.post(
            "/api/v1/im/wecom/local-worker/semi-auto/pickup",
            json={"target": "客户A"},
        )
        pickup_data = await pickup_res.get_json()
        self.assertEqual(pickup_data["status"], "ok")

        send_res = await test_client.post(
            "/api/v1/im/wecom/local-worker/semi-auto/send",
            json={},
        )
        send_data = await send_res.get_json()
        self.assertEqual(send_data["status"], "error")
        self.assertEqual(send_data["data"]["action"], "send")
        self.assertEqual(
            send_data["data"]["error"]["code"],
            "local_worker_request_failed",
        )
        self.assertEqual(
            send_data["data"]["error"]["details"]["reason"],
            "context-token-mismatch",
        )
        self.assertEqual(
            send_data["data"]["error"]["details"]["request_id"],
            "req-stale",
        )
        self.assertIsNotNone(send_data["data"]["state"]["pending_draft"])

from __future__ import annotations

import importlib
import unittest
from types import SimpleNamespace

from quart import Quart, g, request

from astrbot.core.platform.sources.wecom.local_worker import (
    LocalWorkerSemiAutoSessionService,
)
from astrbot.dashboard.routes.route import RouteContext


def load_route_module():
    try:
        return importlib.import_module(
            "astrbot.dashboard.routes.wecom_local_worker_semi_auto"
        )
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


class FakeProvider:
    def meta(self):
        return SimpleNamespace(
            id="openai-default",
            type="openai",
            model="gpt-4.1",
        )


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
        g.username = request.headers.get("X-Test-User", "dashboard-admin")

    route_cls(
        RouteContext(config={}, app=app),
        SimpleNamespace(provider_manager=provider_manager),
        service=service,
    )
    return app


class WecomLocalWorkerSemiAutoRouteTests(unittest.IsolatedAsyncioTestCase):
    async def test_state_and_inbox_routes_return_cached_dashboard_state(self) -> None:
        module = load_route_module()
        self.assertIsNotNone(module)
        assert module is not None

        worker_client = FakeClient()
        service = LocalWorkerSemiAutoSessionService(
            client=worker_client,
            draft_generator=fake_draft_generator,
        )
        app = build_test_app(
            route_cls=module.WecomLocalWorkerSemiAutoRoute,
            service=service,
            provider_manager=FakeProviderManager(provider=FakeProvider()),
        )
        test_client = app.test_client()

        state_res = await test_client.get("/api/wecom/local-worker/semi-auto/state")
        state_data = await state_res.get_json()
        self.assertEqual(state_data["status"], "ok")
        self.assertEqual(state_data["data"]["action"], "state")
        self.assertEqual(
            state_data["data"]["state"]["session_key"],
            "dashboard:wecom-local-worker:dashboard-admin",
        )
        self.assertEqual(
            state_data["data"]["state"]["provider"],
            {
                "id": "openai-default",
                "type": "openai",
                "model": "gpt-4.1",
            },
        )
        self.assertEqual(
            state_data["data"]["state"]["durability"],
            {
                "enabled": False,
                "ttl_seconds": 86400,
                "last_updated_at": None,
                "expires_at": None,
                "restored_from_disk": False,
            },
        )
        self.assertEqual(state_data["data"]["state"]["inbox"], [])

        inbox_res = await test_client.post(
            "/api/wecom/local-worker/semi-auto/inbox",
            json={"limit": 2},
        )
        inbox_data = await inbox_res.get_json()
        self.assertEqual(inbox_data["status"], "ok")
        self.assertEqual(inbox_data["data"]["action"], "inbox")
        self.assertEqual(worker_client.last_limit, 2)
        self.assertEqual(len(inbox_data["data"]["state"]["inbox"]), 2)
        self.assertEqual(
            inbox_data["data"]["state"]["inbox"][1]["conversationId"],
            "conv-002",
        )

    async def test_pickup_edit_and_send_routes_share_dashboard_session_state(
        self,
    ) -> None:
        module = load_route_module()
        self.assertIsNotNone(module)
        assert module is not None

        worker_client = FakeClient()
        service = LocalWorkerSemiAutoSessionService(
            client=worker_client,
            draft_generator=fake_draft_generator,
        )
        app = build_test_app(
            route_cls=module.WecomLocalWorkerSemiAutoRoute,
            service=service,
            provider_manager=FakeProviderManager(provider=FakeProvider()),
        )
        test_client = app.test_client()

        pickup_res = await test_client.post(
            "/api/wecom/local-worker/semi-auto/pickup",
            json={
                "target": "客户A",
                "operator_instruction": "请简短",
            },
        )
        pickup_data = await pickup_res.get_json()
        self.assertEqual(pickup_data["status"], "ok")
        self.assertEqual(
            pickup_data["data"]["state"]["pending_draft"]["reply_text"],
            "给 客户A 的草稿 (请简短)",
        )

        edit_res = await test_client.post(
            "/api/wecom/local-worker/semi-auto/edit",
            json={"reply_text": "您好，这是人工修改后的版本。"},
        )
        edit_data = await edit_res.get_json()
        self.assertEqual(edit_data["status"], "ok")
        self.assertEqual(
            edit_data["data"]["state"]["pending_draft"]["reply_text"],
            "您好，这是人工修改后的版本。",
        )

        send_res = await test_client.post(
            "/api/wecom/local-worker/semi-auto/send",
            json={},
        )
        send_data = await send_res.get_json()
        self.assertEqual(send_data["status"], "ok")
        self.assertEqual(send_data["data"]["worker"]["status"], "sent")
        self.assertIsNone(send_data["data"]["state"]["pending_draft"])
        self.assertIsNone(send_data["data"]["state"]["capture"])
        self.assertIsNone(send_data["data"]["state"]["ownership"])
        self.assertEqual(
            [entry["action"] for entry in send_data["data"]["state"]["audit_trail"]],
            ["pickup", "edit", "send"],
        )
        self.assertEqual(
            worker_client.reply_calls,
            [
                {
                    "conversation_id": "客户A",
                    "reply_text": "您好，这是人工修改后的版本。",
                    "expected_context_token": "ctx-123",
                }
            ],
        )

    async def test_draft_route_returns_error_when_no_provider_is_available(
        self,
    ) -> None:
        module = load_route_module()
        self.assertIsNotNone(module)
        assert module is not None

        service = LocalWorkerSemiAutoSessionService(
            client=FakeClient(),
            draft_generator=fake_draft_generator,
        )
        app = build_test_app(
            route_cls=module.WecomLocalWorkerSemiAutoRoute,
            service=service,
            provider_manager=FakeProviderManager(provider=None),
        )
        test_client = app.test_client()

        capture_res = await test_client.post(
            "/api/wecom/local-worker/semi-auto/capture",
            json={"conversation_id": "客户A"},
        )
        capture_data = await capture_res.get_json()
        self.assertEqual(capture_data["status"], "ok")

        draft_res = await test_client.post(
            "/api/wecom/local-worker/semi-auto/draft",
            json={},
        )
        draft_data = await draft_res.get_json()
        self.assertEqual(draft_data["status"], "error")
        self.assertIn("provider", draft_data["message"])
        self.assertEqual(draft_data["data"]["action"], "draft")
        self.assertEqual(
            draft_data["data"]["state"]["session_key"],
            "dashboard:wecom-local-worker:dashboard-admin",
        )
        self.assertEqual(
            draft_data["data"]["error"]["code"],
            "provider_unavailable",
        )

    async def test_validation_errors_include_structured_error_payload(self) -> None:
        module = load_route_module()
        self.assertIsNotNone(module)
        assert module is not None

        service = LocalWorkerSemiAutoSessionService(
            client=FakeClient(),
            draft_generator=fake_draft_generator,
        )
        app = build_test_app(
            route_cls=module.WecomLocalWorkerSemiAutoRoute,
            service=service,
            provider_manager=FakeProviderManager(provider=FakeProvider()),
        )
        test_client = app.test_client()

        peek_res = await test_client.post(
            "/api/wecom/local-worker/semi-auto/peek",
            json={},
        )
        peek_data = await peek_res.get_json()
        self.assertEqual(peek_data["status"], "error")
        self.assertEqual(peek_data["data"]["action"], "peek")
        self.assertEqual(peek_data["data"]["error"]["code"], "missing_key")
        self.assertEqual(
            peek_data["data"]["error"]["details"]["field"],
            "target",
        )
        self.assertEqual(
            peek_data["data"]["state"]["session_key"],
            "dashboard:wecom-local-worker:dashboard-admin",
        )

    async def test_other_dashboard_user_cannot_edit_owned_pending_draft(self) -> None:
        module = load_route_module()
        self.assertIsNotNone(module)
        assert module is not None

        service = LocalWorkerSemiAutoSessionService(
            client=FakeClient(),
            draft_generator=fake_draft_generator,
        )
        app = build_test_app(
            route_cls=module.WecomLocalWorkerSemiAutoRoute,
            service=service,
            provider_manager=FakeProviderManager(provider=FakeProvider()),
        )
        test_client = app.test_client()

        pickup_res = await test_client.post(
            "/api/wecom/local-worker/semi-auto/pickup",
            json={"session_key": "shared-session", "target": "客户A"},
            headers={"X-Test-User": "alice"},
        )
        pickup_data = await pickup_res.get_json()
        self.assertEqual(pickup_data["status"], "ok")
        self.assertEqual(
            pickup_data["data"]["state"]["ownership"]["operator_id"],
            "alice",
        )

        edit_res = await test_client.post(
            "/api/wecom/local-worker/semi-auto/edit",
            json={
                "session_key": "shared-session",
                "reply_text": "您好，这是 Bob 改的。",
            },
            headers={"X-Test-User": "bob"},
        )
        edit_data = await edit_res.get_json()
        self.assertEqual(edit_data["status"], "error")
        self.assertEqual(
            edit_data["data"]["error"]["code"],
            "ownership_conflict",
        )
        self.assertEqual(
            edit_data["data"]["error"]["details"]["owner_operator_id"],
            "alice",
        )

    async def test_duplicate_send_returns_specific_error_code(self) -> None:
        module = load_route_module()
        self.assertIsNotNone(module)
        assert module is not None

        service = LocalWorkerSemiAutoSessionService(
            client=FakeClient(),
            draft_generator=fake_draft_generator,
        )
        app = build_test_app(
            route_cls=module.WecomLocalWorkerSemiAutoRoute,
            service=service,
            provider_manager=FakeProviderManager(provider=FakeProvider()),
        )
        test_client = app.test_client()

        pickup_res = await test_client.post(
            "/api/wecom/local-worker/semi-auto/pickup",
            json={"target": "客户A"},
        )
        pickup_data = await pickup_res.get_json()
        self.assertEqual(pickup_data["status"], "ok")

        send_res = await test_client.post(
            "/api/wecom/local-worker/semi-auto/send",
            json={},
        )
        send_data = await send_res.get_json()
        self.assertEqual(send_data["status"], "ok")

        duplicate_res = await test_client.post(
            "/api/wecom/local-worker/semi-auto/send",
            json={},
        )
        duplicate_data = await duplicate_res.get_json()
        self.assertEqual(duplicate_data["status"], "error")
        self.assertEqual(
            duplicate_data["data"]["error"]["code"],
            "duplicate_send_blocked",
        )

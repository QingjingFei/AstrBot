from __future__ import annotations

import asyncio
import importlib
import json
import tempfile
import unittest
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from quart import Quart, g, request

from astrbot.core.platform.sources.wecom.local_worker import (
    LocalWorkerClient,
    LocalWorkerSemiAutoSessionService,
    build_capture_session,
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


@dataclass
class FakeConversation:
    cid: str
    history: str
    title: str
    persona_id: str | None = None


class FakeConversationManager:
    def __init__(self) -> None:
        self.curr_ids: dict[str, str] = {}
        self.conversations: dict[str, FakeConversation] = {}

    async def get_curr_conversation_id(self, unified_msg_origin: str):
        return self.curr_ids.get(unified_msg_origin)

    async def new_conversation(
        self,
        unified_msg_origin: str,
        platform_id: str | None = None,
        content: list[dict] | None = None,
        title: str | None = None,
        persona_id: str | None = None,
    ) -> str:
        del platform_id
        cid = f"cid-{len(self.curr_ids) + 1}"
        self.curr_ids[unified_msg_origin] = cid
        self.conversations[cid] = FakeConversation(
            cid=cid,
            history=json.dumps(content or []),
            title=title or "",
            persona_id=persona_id,
        )
        return cid

    async def get_conversation(
        self,
        unified_msg_origin: str,
        conversation_id: str,
        create_if_not_exists: bool = False,
    ):
        del unified_msg_origin, create_if_not_exists
        return self.conversations.get(conversation_id)

    async def update_conversation(
        self,
        unified_msg_origin: str,
        conversation_id: str | None = None,
        history: list[dict] | None = None,
        title: str | None = None,
        persona_id: str | None = None,
        token_usage: int | None = None,
    ) -> None:
        del unified_msg_origin, token_usage
        assert conversation_id is not None
        conversation = self.conversations[conversation_id]
        if history is not None:
            conversation.history = json.dumps(history)
        if title is not None:
            conversation.title = title
        if persona_id is not None:
            conversation.persona_id = persona_id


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


def build_test_app(
    *,
    route_cls,
    service,
    provider_manager,
    star_context=None,
    conversation_manager=None,
) -> Quart:
    app = Quart(__name__)

    @app.before_request
    async def inject_user():
        g.username = request.headers.get("X-Test-User", "dashboard-admin")

    route = route_cls(
        RouteContext(config={}, app=app),
        SimpleNamespace(
            provider_manager=provider_manager,
            star_context=star_context,
            conversation_manager=conversation_manager,
        ),
        service=service,
    )
    app.route_under_test = route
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
                "expired": False,
                "expired_at": None,
                "conversation_id": None,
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

        class FakeStarContext:
            def get_using_provider(self, umo=None):
                del umo
                return FakeProvider()

            def get_config(self, umo=None):
                del umo
                return {
                    "provider_settings": {
                        "default_personality": "sales-default",
                    }
                }

        worker_client = FakeClient()
        service = LocalWorkerSemiAutoSessionService(
            client=worker_client,
            draft_generator=fake_draft_generator,
        )
        app = build_test_app(
            route_cls=module.WecomLocalWorkerSemiAutoRoute,
            service=service,
            provider_manager=FakeProviderManager(provider=FakeProvider()),
            star_context=FakeStarContext(),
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
        self.assertEqual(
            pickup_data["data"]["state"]["umo"],
            "wecom_aiworker:FriendMessage:客户A",
        )
        self.assertEqual(
            pickup_data["data"]["state"]["persona_id"],
            "sales-default",
        )
        self.assertEqual(
            pickup_data["data"]["state"]["persona_source"],
            "default",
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

    async def test_state_route_keeps_expired_durability_metadata_for_recovery(
        self,
    ) -> None:
        module = load_route_module()
        self.assertIsNotNone(module)
        assert module is not None

        worker_client = FakeClient()
        now_holder = {
            "value": datetime(2026, 3, 24, 1, 0, tzinfo=timezone.utc)
        }

        def fake_now():
            return now_holder["value"]

        with tempfile.TemporaryDirectory() as temp_dir:
            persistence_path = f"{temp_dir}/semi-auto-state.json"
            service = LocalWorkerSemiAutoSessionService(
                client=worker_client,
                draft_generator=fake_draft_generator,
                persistence_path=persistence_path,
                state_ttl_seconds=60,
                now_factory=fake_now,
            )
            await service.pickup(
                "dashboard:wecom-local-worker:dashboard-admin",
                "客户A",
                provider=object(),
                operator_id="dashboard-admin",
            )
            now_holder["value"] = now_holder["value"] + timedelta(seconds=61)

            app = build_test_app(
                route_cls=module.WecomLocalWorkerSemiAutoRoute,
                service=service,
                provider_manager=FakeProviderManager(provider=FakeProvider()),
            )
            test_client = app.test_client()

            state_res = await test_client.get("/api/wecom/local-worker/semi-auto/state")
            state_data = await state_res.get_json()
            durability = state_data["data"]["state"]["durability"]

            self.assertIsNone(state_data["data"]["state"]["capture"])
            self.assertIsNone(state_data["data"]["state"]["pending_draft"])
            self.assertTrue(durability["expired"])
            self.assertEqual(durability["conversation_id"], "客户A")
            self.assertEqual(durability["ttl_seconds"], 60)
            self.assertIsNotNone(durability["expired_at"])

    async def test_state_route_surfaces_conversation_level_persona_source(
        self,
    ) -> None:
        module = load_route_module()
        self.assertIsNotNone(module)
        assert module is not None

        class FakePersonaManager:
            async def resolve_selected_persona(
                self,
                *,
                umo,
                conversation_persona_id,
                platform_name,
                provider_settings=None,
            ):
                del umo, platform_name
                persona_id = conversation_persona_id or (
                    (provider_settings or {}).get("default_personality")
                )
                return (
                    persona_id,
                    {"prompt": "persona prompt"} if persona_id else None,
                    None,
                    False,
                )

        class FakeStarContext:
            persona_manager = FakePersonaManager()

            def get_using_provider(self, umo=None):
                del umo
                return FakeProvider()

            def get_config(self, umo=None):
                del umo
                return {
                    "provider_settings": {
                        "default_personality": "sales-default",
                    }
                }

        worker_client = FakeClient()
        service = LocalWorkerSemiAutoSessionService(
            client=worker_client,
            draft_generator=fake_draft_generator,
        )
        session_key = "dashboard:wecom-local-worker:dashboard-admin"
        service.capture_payload_cache[session_key] = {
            "requestId": "req-capture",
            "conversationId": "conv-777",
            "name": "VIP 客户",
        }
        service.capture_cache.store(
            session_key,
            build_capture_session(
                {
                    "conversationId": "conv-777",
                    "contextToken": "ctx-777",
                    "capturedAt": "2026-03-23T00:00:00.000Z",
                }
            ),
        )

        conversation_manager = FakeConversationManager()
        conversation_manager.curr_ids["wecom_aiworker:FriendMessage:conv-777"] = "cid-1"
        conversation_manager.conversations["cid-1"] = FakeConversation(
            cid="cid-1",
            history="[]",
            title="VIP 客户",
            persona_id="vip-persona",
        )

        app = build_test_app(
            route_cls=module.WecomLocalWorkerSemiAutoRoute,
            service=service,
            provider_manager=FakeProviderManager(provider=FakeProvider()),
            star_context=FakeStarContext(),
            conversation_manager=conversation_manager,
        )
        test_client = app.test_client()

        state_res = await test_client.get("/api/wecom/local-worker/semi-auto/state")
        state_data = await state_res.get_json()

        self.assertEqual(state_data["status"], "ok")
        self.assertEqual(state_data["data"]["state"]["umo"], "wecom_aiworker:FriendMessage:conv-777")
        self.assertEqual(state_data["data"]["state"]["persona_id"], "vip-persona")
        self.assertEqual(
            state_data["data"]["state"]["persona_source"],
            "conversation",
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

    async def test_pickup_uses_umo_aware_provider_when_global_provider_is_missing(
        self,
    ) -> None:
        module = load_route_module()
        self.assertIsNotNone(module)
        assert module is not None

        class NativeOnlyProvider:
            def __init__(self) -> None:
                self.calls = []

            def meta(self):
                return SimpleNamespace(
                    id="umo-only-provider",
                    type="openai",
                    model="gpt-4.1-mini",
                )

            async def text_chat(
                self,
                prompt=None,
                session_id=None,
                image_urls=None,
                func_tool=None,
                contexts=None,
                system_prompt=None,
                tool_calls_result=None,
                model=None,
                extra_user_content_parts=None,
                **kwargs,
            ):
                del (
                    image_urls,
                    func_tool,
                    tool_calls_result,
                    model,
                    extra_user_content_parts,
                    kwargs,
                )
                self.calls.append(
                    {
                        "prompt": prompt,
                        "session_id": session_id,
                        "contexts": contexts,
                        "system_prompt": system_prompt,
                    }
                )
                return SimpleNamespace(completion_text="请先确认预算和上线时间。")

        class FakePersonaManager:
            async def resolve_selected_persona(
                self,
                *,
                umo,
                conversation_persona_id,
                platform_name,
                provider_settings=None,
            ):
                del umo, conversation_persona_id, platform_name, provider_settings
                return ("sales-default", {"prompt": "你是售前顾问。"}, None, False)

        provider = NativeOnlyProvider()

        class FakeStarContext:
            persona_manager = FakePersonaManager()
            kb_manager = object()

            def get_using_provider(self, umo=None):
                if umo == "wecom_aiworker:FriendMessage:客户A":
                    return provider
                return None

            def get_config(self, umo=None):
                del umo
                return {
                    "provider_settings": {
                        "default_personality": "sales-default",
                    },
                    "kb_names": [],
                }

        worker_client = FakeClient()
        app = build_test_app(
            route_cls=module.WecomLocalWorkerSemiAutoRoute,
            service=None,
            provider_manager=FakeProviderManager(provider=None),
            star_context=FakeStarContext(),
            conversation_manager=FakeConversationManager(),
        )
        route = app.route_under_test
        route.service._client = worker_client
        route.service._client_factory = lambda: worker_client
        test_client = app.test_client()

        pickup_res = await test_client.post(
            "/api/wecom/local-worker/semi-auto/pickup",
            json={"target": "客户A"},
        )
        pickup_data = await pickup_res.get_json()

        self.assertEqual(pickup_data["status"], "ok")
        self.assertEqual(
            pickup_data["data"]["state"]["provider"],
            {
                "id": "umo-only-provider",
                "type": "openai",
                "model": "gpt-4.1-mini",
            },
        )
        self.assertEqual(
            pickup_data["data"]["state"]["pending_draft"]["reply_text"],
            "请先确认预算和上线时间。",
        )
        self.assertEqual(len(provider.calls), 1)
        self.assertEqual(
            provider.calls[0]["session_id"],
            "wecom_aiworker:FriendMessage:客户A",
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

    async def test_inbox_timeout_returns_structured_local_worker_error(self) -> None:
        module = load_route_module()
        self.assertIsNotNone(module)
        assert module is not None

        async def request_impl(method, url, *, headers, json):
            del method, url, headers, json
            raise asyncio.TimeoutError

        service = LocalWorkerSemiAutoSessionService(
            client=LocalWorkerClient(
                base_url="http://127.0.0.1:17831",
                token="dev-token",
                request_impl=request_impl,
            ),
            draft_generator=fake_draft_generator,
        )
        app = build_test_app(
            route_cls=module.WecomLocalWorkerSemiAutoRoute,
            service=service,
            provider_manager=FakeProviderManager(provider=FakeProvider()),
        )
        test_client = app.test_client()

        inbox_res = await test_client.post(
            "/api/wecom/local-worker/semi-auto/inbox",
            json={"limit": 10},
        )
        inbox_data = await inbox_res.get_json()

        self.assertEqual(inbox_res.status_code, 200)
        self.assertEqual(inbox_data["status"], "error")
        self.assertEqual(inbox_data["data"]["action"], "inbox")
        self.assertEqual(
            inbox_data["data"]["error"]["code"],
            "local_worker_request_failed",
        )
        self.assertEqual(
            inbox_data["data"]["error"]["details"]["status_code"],
            504,
        )
        self.assertEqual(
            inbox_data["data"]["error"]["details"]["reason"],
            "request-timeout",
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

from __future__ import annotations

import importlib
import tempfile
import unittest
from datetime import datetime, timedelta, timezone


def load_service_module():
    try:
        return importlib.import_module(
            "astrbot.core.platform.sources.wecom.local_worker.semi_auto_service"
        )
    except ModuleNotFoundError:
        return None


class LocalWorkerSemiAutoSessionServiceTests(unittest.IsolatedAsyncioTestCase):
    async def test_load_inbox_and_peek_keep_capture_state_untouched(self) -> None:
        module = load_service_module()
        self.assertIsNotNone(module)
        assert module is not None

        class FakeClient:
            def __init__(self) -> None:
                self.captured_targets = []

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
                    "requestId": "req-peek",
                    "status": "ok",
                    "conversationId": conversation_id,
                    "capturedAt": "2026-03-23T00:00:00.000Z",
                    "contextToken": "ctx-peek",
                    "context": {"messages": [{"role": "customer", "text": "你好"}]},
                }

        async def fake_draft_generator(payload, *, provider, operator_instruction=""):
            del payload, provider, operator_instruction
            return "unused"

        client = FakeClient()
        service = module.LocalWorkerSemiAutoSessionService(
            client=client,
            draft_generator=fake_draft_generator,
        )

        inbox_payload = await service.load_inbox("session-1", limit=2)
        peek_payload = await service.peek("session-1", "2")

        self.assertEqual(client.last_limit, 2)
        self.assertEqual(client.captured_targets, ["conv-002"])
        self.assertEqual(
            inbox_payload["unreadConversations"][1]["conversationId"],
            "conv-002",
        )
        self.assertEqual(peek_payload["conversationId"], "conv-002")
        self.assertNotIn("session-1", service.capture_cache)
        self.assertNotIn("session-1", service.capture_payload_cache)
        self.assertNotIn("session-1", service.pending_draft_cache)

    async def test_capture_invokes_optional_capture_syncer(self) -> None:
        module = load_service_module()
        self.assertIsNotNone(module)
        assert module is not None

        class FakeClient:
            async def capture_conversation(self, conversation_id):
                return {
                    "requestId": "req-capture",
                    "status": "ok",
                    "conversationId": conversation_id,
                    "capturedAt": "2026-03-23T00:00:00.000Z",
                    "contextToken": "ctx-123",
                    "context": {
                        "messages": [{"role": "customer", "text": "hello"}]
                    },
                }

        sync_calls = []

        async def fake_capture_syncer(payload, client):
            sync_calls.append(
                {
                    "conversation_id": payload.get("conversationId"),
                    "client": client,
                }
            )

        async def fake_draft_generator(payload, *, provider, operator_instruction=""):
            del payload, provider, operator_instruction
            return "unused"

        client = FakeClient()
        service = module.LocalWorkerSemiAutoSessionService(
            client=client,
            draft_generator=fake_draft_generator,
            capture_syncer=fake_capture_syncer,
        )

        await service.capture("session-1", "客户A")

        self.assertEqual(
            sync_calls,
            [{"conversation_id": "客户A", "client": client}],
        )

    async def test_draft_requires_cached_capture_context(self) -> None:
        module = load_service_module()
        self.assertIsNotNone(module)
        assert module is not None

        async def fake_draft_generator(payload, *, provider, operator_instruction=""):
            del payload, provider, operator_instruction
            return "unused"

        service = module.LocalWorkerSemiAutoSessionService(
            client=object(),
            draft_generator=fake_draft_generator,
        )

        with self.assertRaises(module.SemiAutoSessionError) as ctx:
            await service.draft("session-1", provider=object())

        self.assertIn("capture", str(ctx.exception))

    async def test_capture_draft_edit_and_send_round_trip(self) -> None:
        module = load_service_module()
        self.assertIsNotNone(module)
        assert module is not None

        class FakeClient:
            def __init__(self) -> None:
                self.reply_calls = []

            async def capture_conversation(self, conversation_id):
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

        draft_calls = []

        async def fake_draft_generator(payload, *, provider, operator_instruction=""):
            draft_calls.append(
                {
                    "conversation_id": payload.get("conversationId"),
                    "provider": provider,
                    "operator_instruction": operator_instruction,
                }
            )
            return "您好，我们稍后把价格方案发给您。"

        client = FakeClient()
        provider = object()
        service = module.LocalWorkerSemiAutoSessionService(
            client=client,
            draft_generator=fake_draft_generator,
        )

        await service.capture("session-1", "客户A")
        pending_draft = await service.draft(
            "session-1",
            provider=provider,
            operator_id="alice",
            operator_instruction="请简短",
        )
        edited_draft = await service.edit(
            "session-1",
            "您好，这是人工修改后的版本。",
            operator_id="alice",
        )
        reply_payload = await service.send("session-1", operator_id="alice")

        self.assertEqual(pending_draft.reply_text, "您好，我们稍后把价格方案发给您。")
        self.assertEqual(edited_draft.reply_text, "您好，这是人工修改后的版本。")
        self.assertEqual(
            draft_calls,
            [
                {
                    "conversation_id": "客户A",
                    "provider": provider,
                    "operator_instruction": "请简短",
                }
            ],
        )
        self.assertEqual(reply_payload["status"], "sent")
        self.assertEqual(
            client.reply_calls,
            [
                {
                    "conversation_id": "客户A",
                    "reply_text": "您好，这是人工修改后的版本。",
                    "expected_context_token": "ctx-123",
                }
            ],
        )
        self.assertIsNone(service.ownership_cache.get("session-1"))
        self.assertEqual(
            [entry.action for entry in service.audit_trail_cache["session-1"]],
            ["edit", "send"],
        )
        self.assertNotIn("session-1", service.capture_cache)
        self.assertNotIn("session-1", service.capture_payload_cache)
        self.assertNotIn("session-1", service.pending_draft_cache)

    async def test_discard_only_clears_pending_draft(self) -> None:
        module = load_service_module()
        self.assertIsNotNone(module)
        assert module is not None

        class FakeClient:
            async def capture_conversation(self, conversation_id):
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

        async def fake_draft_generator(payload, *, provider, operator_instruction=""):
            del payload, provider, operator_instruction
            return "您好，我们稍后把价格方案发给您。"

        service = module.LocalWorkerSemiAutoSessionService(
            client=FakeClient(),
            draft_generator=fake_draft_generator,
        )

        await service.capture("session-1", "客户A")
        await service.draft("session-1", provider=object(), operator_id="alice")
        discarded = await service.discard("session-1", operator_id="alice")

        self.assertEqual(discarded.reply_text, "您好，我们稍后把价格方案发给您。")
        self.assertIn("session-1", service.capture_cache)
        self.assertIn("session-1", service.capture_payload_cache)
        self.assertNotIn("session-1", service.pending_draft_cache)
        self.assertIsNone(service.ownership_cache.get("session-1"))
        self.assertEqual(
            [entry.action for entry in service.audit_trail_cache["session-1"]],
            ["discard"],
        )

    async def test_pending_draft_owner_blocks_other_operator_mutations(self) -> None:
        module = load_service_module()
        self.assertIsNotNone(module)
        assert module is not None

        class FakeClient:
            async def capture_conversation(self, conversation_id):
                return {
                    "requestId": "req-capture",
                    "status": "ok",
                    "conversationId": conversation_id,
                    "capturedAt": "2026-03-23T00:00:00.000Z",
                    "contextToken": "ctx-123",
                    "context": {"messages": [{"role": "customer", "text": "你好"}]},
                }

        async def fake_draft_generator(payload, *, provider, operator_instruction=""):
            del payload, provider, operator_instruction
            return "您好，我们稍后把价格方案发给您。"

        service = module.LocalWorkerSemiAutoSessionService(
            client=FakeClient(),
            draft_generator=fake_draft_generator,
        )

        await service.capture("session-1", "客户A")
        await service.draft("session-1", provider=object(), operator_id="alice")

        with self.assertRaises(module.SemiAutoSessionError) as ctx:
            await service.edit(
                "session-1",
                "您好，这是另一个操作员修改的版本。",
                operator_id="bob",
            )

        self.assertEqual(ctx.exception.code, "ownership_conflict")
        self.assertEqual(ctx.exception.details["owner_operator_id"], "alice")
        self.assertEqual(
            service.ownership_cache["session-1"].operator_id,
            "alice",
        )

    async def test_send_records_audit_and_blocks_duplicate_submit(self) -> None:
        module = load_service_module()
        self.assertIsNotNone(module)
        assert module is not None

        class FakeClient:
            def __init__(self) -> None:
                self.reply_calls = []

            async def capture_conversation(self, conversation_id):
                return {
                    "requestId": "req-capture",
                    "status": "ok",
                    "conversationId": conversation_id,
                    "capturedAt": "2026-03-23T00:00:00.000Z",
                    "contextToken": "ctx-123",
                    "context": {"messages": [{"role": "customer", "text": "你好"}]},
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
            del payload, provider, operator_instruction
            return "您好，我们稍后把价格方案发给您。"

        client = FakeClient()
        service = module.LocalWorkerSemiAutoSessionService(
            client=client,
            draft_generator=fake_draft_generator,
        )

        pending_draft = await service.pickup(
            "session-1",
            "客户A",
            provider=object(),
            operator_id="alice",
        )
        self.assertEqual(pending_draft.reply_text, "您好，我们稍后把价格方案发给您。")

        await service.edit(
            "session-1",
            "您好，这是人工修改后的版本。",
            operator_id="alice",
        )
        reply_payload = await service.send("session-1", operator_id="alice")

        with self.assertRaises(module.SemiAutoSessionError) as ctx:
            await service.send("session-1", operator_id="alice")

        self.assertEqual(reply_payload["status"], "sent")
        self.assertEqual(ctx.exception.code, "duplicate_send_blocked")
        self.assertEqual(
            [entry.action for entry in service.audit_trail_cache["session-1"]],
            ["pickup", "edit", "send"],
        )
        self.assertIsNone(service.ownership_cache.get("session-1"))

    async def test_reinitialization_restores_persisted_session_state(self) -> None:
        module = load_service_module()
        self.assertIsNotNone(module)
        assert module is not None

        class FakeClient:
            async def scan_unread_conversations(self, limit=None):
                del limit
                return {
                    "requestId": "req-inbox",
                    "status": "ok",
                    "unreadConversations": [
                        {"conversationId": "conv-001", "name": "客户A"},
                    ],
                }

            async def capture_conversation(self, conversation_id):
                return {
                    "requestId": "req-capture",
                    "status": "ok",
                    "conversationId": conversation_id,
                    "capturedAt": "2026-03-23T00:00:00.000Z",
                    "contextToken": "ctx-123",
                    "context": {"messages": [{"role": "customer", "text": "你好"}]},
                }

        async def fake_draft_generator(payload, *, provider, operator_instruction=""):
            del payload, provider, operator_instruction
            return "您好，我们稍后把价格方案发给您。"

        with tempfile.TemporaryDirectory() as temp_dir:
            persistence_path = f"{temp_dir}/semi-auto-state.json"
            service = module.LocalWorkerSemiAutoSessionService(
                client=FakeClient(),
                draft_generator=fake_draft_generator,
                persistence_path=persistence_path,
            )

            await service.load_inbox("session-1", limit=1)
            await service.pickup(
                "session-1",
                "客户A",
                provider=object(),
                operator_id="alice",
            )
            await service.edit(
                "session-1",
                "您好，这是人工修改后的版本。",
                operator_id="alice",
            )

            reloaded_service = module.LocalWorkerSemiAutoSessionService(
                client=FakeClient(),
                draft_generator=fake_draft_generator,
                persistence_path=persistence_path,
            )

            self.assertEqual(reloaded_service.inbox_cache.get("session-1"), None)
            self.assertEqual(
                reloaded_service.capture_cache["session-1"].conversation_id,
                "客户A",
            )
            self.assertEqual(
                reloaded_service.capture_payload_cache["session-1"]["contextToken"],
                "ctx-123",
            )
            self.assertEqual(
                reloaded_service.pending_draft_cache["session-1"].reply_text,
                "您好，这是人工修改后的版本。",
            )
            self.assertEqual(
                reloaded_service.ownership_cache["session-1"].operator_id,
                "alice",
            )
            self.assertEqual(
                [entry.action for entry in reloaded_service.audit_trail_cache["session-1"]],
                ["pickup", "edit"],
            )

    async def test_duplicate_send_guard_survives_service_restart(self) -> None:
        module = load_service_module()
        self.assertIsNotNone(module)
        assert module is not None

        class FakeClient:
            async def capture_conversation(self, conversation_id):
                return {
                    "requestId": "req-capture",
                    "status": "ok",
                    "conversationId": conversation_id,
                    "capturedAt": "2026-03-23T00:00:00.000Z",
                    "contextToken": "ctx-123",
                    "context": {"messages": [{"role": "customer", "text": "你好"}]},
                }

            async def reply_in_conversation(
                self,
                *,
                conversation_id,
                reply_text,
                expected_context_token,
            ):
                del conversation_id, reply_text, expected_context_token
                return {
                    "requestId": "req-reply",
                    "status": "sent",
                    "conversationId": "客户A",
                }

        async def fake_draft_generator(payload, *, provider, operator_instruction=""):
            del payload, provider, operator_instruction
            return "您好，我们稍后把价格方案发给您。"

        with tempfile.TemporaryDirectory() as temp_dir:
            persistence_path = f"{temp_dir}/semi-auto-state.json"
            service = module.LocalWorkerSemiAutoSessionService(
                client=FakeClient(),
                draft_generator=fake_draft_generator,
                persistence_path=persistence_path,
            )

            await service.pickup(
                "session-1",
                "客户A",
                provider=object(),
                operator_id="alice",
            )
            await service.send("session-1", operator_id="alice")

            reloaded_service = module.LocalWorkerSemiAutoSessionService(
                client=FakeClient(),
                draft_generator=fake_draft_generator,
                persistence_path=persistence_path,
            )

            with self.assertRaises(module.SemiAutoSessionError) as ctx:
                await reloaded_service.send("session-1", operator_id="alice")

            self.assertEqual(ctx.exception.code, "duplicate_send_blocked")
            self.assertNotIn("session-1", reloaded_service.capture_cache)
            self.assertNotIn("session-1", reloaded_service.pending_draft_cache)
            self.assertIsNone(reloaded_service.ownership_cache.get("session-1"))
            self.assertEqual(
                [entry.action for entry in reloaded_service.audit_trail_cache["session-1"]],
                ["pickup", "send"],
            )

    async def test_expired_persisted_session_state_is_pruned_on_reload(self) -> None:
        module = load_service_module()
        self.assertIsNotNone(module)
        assert module is not None

        class FakeClient:
            async def capture_conversation(self, conversation_id):
                return {
                    "requestId": "req-capture",
                    "status": "ok",
                    "conversationId": conversation_id,
                    "capturedAt": "2026-03-23T00:00:00.000Z",
                    "contextToken": "ctx-123",
                    "context": {"messages": [{"role": "customer", "text": "你好"}]},
                }

        async def fake_draft_generator(payload, *, provider, operator_instruction=""):
            del payload, provider, operator_instruction
            return "您好，我们稍后把价格方案发给您。"

        now_holder = {
            "value": datetime(2026, 3, 24, 1, 0, tzinfo=timezone.utc)
        }

        def fake_now():
            return now_holder["value"]

        with tempfile.TemporaryDirectory() as temp_dir:
            persistence_path = f"{temp_dir}/semi-auto-state.json"
            service = module.LocalWorkerSemiAutoSessionService(
                client=FakeClient(),
                draft_generator=fake_draft_generator,
                persistence_path=persistence_path,
                state_ttl_seconds=60,
                now_factory=fake_now,
            )

            await service.pickup(
                "session-1",
                "客户A",
                provider=object(),
                operator_id="alice",
            )

            now_holder["value"] = now_holder["value"] + timedelta(seconds=61)
            reloaded_service = module.LocalWorkerSemiAutoSessionService(
                client=FakeClient(),
                draft_generator=fake_draft_generator,
                persistence_path=persistence_path,
                state_ttl_seconds=60,
                now_factory=fake_now,
            )

            self.assertNotIn("session-1", reloaded_service.capture_cache)
            self.assertNotIn("session-1", reloaded_service.pending_draft_cache)
            self.assertIsNone(reloaded_service.get_ownership("session-1"))
            self.assertEqual(reloaded_service.get_audit_trail("session-1"), [])
            self.assertEqual(
                reloaded_service.get_durability("session-1"),
                {
                    "enabled": True,
                    "ttl_seconds": 60,
                    "last_updated_at": "2026-03-24T01:00:00Z",
                    "expires_at": "2026-03-24T01:01:00Z",
                    "restored_from_disk": False,
                    "expired": True,
                    "expired_at": "2026-03-24T01:01:00Z",
                    "conversation_id": "客户A",
                },
            )

    async def test_expired_pending_draft_raises_session_expired(self) -> None:
        module = load_service_module()
        self.assertIsNotNone(module)
        assert module is not None

        class FakeClient:
            async def capture_conversation(self, conversation_id):
                return {
                    "requestId": "req-capture",
                    "status": "ok",
                    "conversationId": conversation_id,
                    "capturedAt": "2026-03-23T00:00:00.000Z",
                    "contextToken": "ctx-123",
                    "context": {"messages": [{"role": "customer", "text": "你好"}]},
                }

        async def fake_draft_generator(payload, *, provider, operator_instruction=""):
            del payload, provider, operator_instruction
            return "您好，我们稍后把价格方案发给您。"

        now_holder = {
            "value": datetime(2026, 3, 24, 1, 0, tzinfo=timezone.utc)
        }

        def fake_now():
            return now_holder["value"]

        with tempfile.TemporaryDirectory() as temp_dir:
            persistence_path = f"{temp_dir}/semi-auto-state.json"
            service = module.LocalWorkerSemiAutoSessionService(
                client=FakeClient(),
                draft_generator=fake_draft_generator,
                persistence_path=persistence_path,
                state_ttl_seconds=60,
                now_factory=fake_now,
            )

            await service.pickup(
                "session-1",
                "客户A",
                provider=object(),
                operator_id="alice",
            )
            now_holder["value"] = now_holder["value"] + timedelta(seconds=61)

            with self.assertRaises(module.SemiAutoSessionError) as ctx:
                await service.send("session-1", operator_id="alice")

            self.assertEqual(ctx.exception.code, "session_expired")
            self.assertEqual(ctx.exception.details["conversation_id"], "客户A")
            self.assertEqual(ctx.exception.details["ttl_seconds"], 60)
            self.assertEqual(ctx.exception.details["required_state"], "pending_draft")

    async def test_expired_pending_draft_reloaded_from_disk_keeps_session_expired(
        self,
    ) -> None:
        module = load_service_module()
        self.assertIsNotNone(module)
        assert module is not None

        class FakeClient:
            async def capture_conversation(self, conversation_id):
                return {
                    "requestId": "req-capture",
                    "status": "ok",
                    "conversationId": conversation_id,
                    "capturedAt": "2026-03-23T00:00:00.000Z",
                    "contextToken": "ctx-123",
                    "context": {"messages": [{"role": "customer", "text": "你好"}]},
                }

        async def fake_draft_generator(payload, *, provider, operator_instruction=""):
            del payload, provider, operator_instruction
            return "您好，我们稍后把价格方案发给您。"

        now_holder = {
            "value": datetime(2026, 3, 24, 1, 0, tzinfo=timezone.utc)
        }

        def fake_now():
            return now_holder["value"]

        with tempfile.TemporaryDirectory() as temp_dir:
            persistence_path = f"{temp_dir}/semi-auto-state.json"
            service = module.LocalWorkerSemiAutoSessionService(
                client=FakeClient(),
                draft_generator=fake_draft_generator,
                persistence_path=persistence_path,
                state_ttl_seconds=60,
                now_factory=fake_now,
            )

            await service.pickup(
                "session-1",
                "客户A",
                provider=object(),
                operator_id="alice",
            )
            now_holder["value"] = now_holder["value"] + timedelta(seconds=61)

            reloaded_service = module.LocalWorkerSemiAutoSessionService(
                client=FakeClient(),
                draft_generator=fake_draft_generator,
                persistence_path=persistence_path,
                state_ttl_seconds=60,
                now_factory=fake_now,
            )

            with self.assertRaises(module.SemiAutoSessionError) as ctx:
                await reloaded_service.send("session-1", operator_id="alice")

            self.assertEqual(ctx.exception.code, "session_expired")
            self.assertEqual(ctx.exception.details["conversation_id"], "客户A")
            self.assertEqual(ctx.exception.details["ttl_seconds"], 60)
            self.assertEqual(ctx.exception.details["required_state"], "pending_draft")

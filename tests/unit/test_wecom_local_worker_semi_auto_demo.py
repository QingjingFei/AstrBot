from __future__ import annotations

import importlib.util
import itertools
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

PLUGIN_MAIN_PATH = (
    Path(__file__).resolve().parents[2]
    / "data"
    / "plugins"
    / "laile_local_worker_semi_auto_demo"
    / "main.py"
)
_MODULE_COUNTER = itertools.count()


def load_plugin_module():
    module_name = f"test_local_worker_semi_auto_demo_{next(_MODULE_COUNTER)}"
    spec = importlib.util.spec_from_file_location(module_name, PLUGIN_MAIN_PATH)
    if spec is None or spec.loader is None:
        raise AssertionError(f"Unable to load plugin module from {PLUGIN_MAIN_PATH}")

    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


class DummyEvent:
    def __init__(self, umo: str = "wecom:friend:test-session") -> None:
        self.unified_msg_origin = umo
        self._result = None

    def set_result(self, result) -> None:
        self._result = result

    def get_result(self):
        return self._result


def get_result_text(event: DummyEvent) -> str:
    result = event.get_result()
    assert result is not None
    return result.get_plain_text(with_other_comps_mark=True)


class LocalWorkerSemiAutoCommandTests(unittest.IsolatedAsyncioTestCase):
    async def test_edit_command_requires_non_empty_message_text(self) -> None:
        module = load_plugin_module()
        commands = module.LocalWorkerSemiAutoCommands(
            client=object(),
            provider_resolver=lambda _: None,
        )
        event = DummyEvent()
        commands.pending_draft_cache[event.unified_msg_origin] = module.PendingDraft(
            conversation_id="conv-001",
            context_token="ctx-001",
            reply_text="原始草稿",
        )

        await commands.edit(event, "   ")

        self.assertIn("用法", get_result_text(event))

    async def test_edit_command_requires_pending_draft(self) -> None:
        module = load_plugin_module()
        commands = module.LocalWorkerSemiAutoCommands(
            client=object(),
            provider_resolver=lambda _: None,
        )
        event = DummyEvent()

        await commands.edit(event, "请先看这个版本")

        self.assertIn("draft", get_result_text(event))

    async def test_peek_command_resolves_inbox_index_without_mutating_caches(
        self,
    ) -> None:
        module = load_plugin_module()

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
                    "context": {
                        "messages": [
                            {"role": "customer", "text": "第一条消息"},
                            {"role": "customer", "text": "第二条消息"},
                        ]
                    },
                }

        client = FakeClient()
        commands = module.LocalWorkerSemiAutoCommands(
            client=client,
            provider_resolver=lambda _: None,
        )
        event = DummyEvent()

        await commands.inbox(event, limit=2)
        await commands.peek(event, "2")

        self.assertEqual(client.captured_targets, ["conv-002"])
        self.assertNotIn(event.unified_msg_origin, commands.capture_payload_cache)
        self.assertNotIn(event.unified_msg_origin, commands.pending_draft_cache)
        self.assertNotIn(event.unified_msg_origin, commands.capture_cache)
        text = get_result_text(event)
        self.assertIn("Local worker peek", text)
        self.assertIn("conv-002", text)
        self.assertIn("第二条消息", text)
        self.assertIn("/wecomdraft pickup <index-or-conversation-id-or-title>", text)

    async def test_inbox_command_caches_scan_results_and_formats_indices(self) -> None:
        module = load_plugin_module()

        class FakeClient:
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

        client = FakeClient()
        commands = module.LocalWorkerSemiAutoCommands(
            client=client,
            provider_resolver=lambda _: None,
        )
        event = DummyEvent()

        await commands.inbox(event, limit=2)

        self.assertEqual(client.last_limit, 2)
        self.assertEqual(
            commands.inbox_cache[event.unified_msg_origin][1]["conversationId"],
            "conv-002",
        )
        text = get_result_text(event)
        self.assertIn("Local worker inbox", text)
        self.assertIn("1. 客户A (conv-001)", text)
        self.assertIn("2. 客户B (conv-002)", text)
        self.assertIn("/wecomdraft pickup <index-or-conversation-id-or-title>", text)

    async def test_pickup_command_captures_and_generates_draft_in_one_step(
        self,
    ) -> None:
        module = load_plugin_module()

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

        class FakeProvider:
            async def text_chat(self, **kwargs):
                self.last_kwargs = kwargs
                return SimpleNamespace(
                    completion_text="您好，我们稍后把价格方案发给您。"
                )

        provider = FakeProvider()
        commands = module.LocalWorkerSemiAutoCommands(
            client=FakeClient(),
            provider_resolver=lambda _: provider,
        )
        event = DummyEvent()

        await commands.pickup(event, "客户A")

        self.assertIn("draft ready", get_result_text(event))
        self.assertIn("您好，我们稍后把价格方案发给您。", get_result_text(event))
        self.assertIn(event.unified_msg_origin, commands.capture_payload_cache)
        self.assertEqual(
            commands.pending_draft_cache[event.unified_msg_origin].reply_text,
            "您好，我们稍后把价格方案发给您。",
        )

    async def test_pickup_command_resolves_latest_inbox_index(self) -> None:
        module = load_plugin_module()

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

        class FakeProvider:
            async def text_chat(self, **kwargs):
                self.last_kwargs = kwargs
                return SimpleNamespace(
                    completion_text="您好，我们稍后把价格方案发给您。"
                )

        client = FakeClient()
        commands = module.LocalWorkerSemiAutoCommands(
            client=client,
            provider_resolver=lambda _: FakeProvider(),
        )
        event = DummyEvent()

        await commands.inbox(event, limit=2)
        await commands.pickup(event, "2")

        self.assertEqual(client.captured_targets, ["conv-002"])
        self.assertIn("draft ready", get_result_text(event))

    async def test_draft_command_builds_preview_and_caches_draft(self) -> None:
        module = load_plugin_module()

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

        class FakeProvider:
            async def text_chat(self, **kwargs):
                self.last_kwargs = kwargs
                return SimpleNamespace(
                    completion_text="您好，我们稍后把价格方案发给您。"
                )

        provider = FakeProvider()
        commands = module.LocalWorkerSemiAutoCommands(
            client=FakeClient(),
            provider_resolver=lambda _: provider,
        )
        event = DummyEvent()

        await commands.capture(event, "客户A")
        await commands.draft(event, "")

        self.assertIn("draft ready", get_result_text(event))
        self.assertIn("您好，我们稍后把价格方案发给您。", get_result_text(event))
        pending_draft = commands.pending_draft_cache[event.unified_msg_origin]
        self.assertEqual(pending_draft.reply_text, "您好，我们稍后把价格方案发给您。")

    async def test_send_command_requires_pending_draft(self) -> None:
        module = load_plugin_module()
        commands = module.LocalWorkerSemiAutoCommands(
            client=object(),
            provider_resolver=lambda _: None,
        )
        event = DummyEvent()

        await commands.send(event)

        self.assertIn("draft", get_result_text(event))

    async def test_edit_command_overrides_pending_draft_before_send(self) -> None:
        module = load_plugin_module()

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

        class FakeProvider:
            async def text_chat(self, **kwargs):
                self.last_kwargs = kwargs
                return SimpleNamespace(
                    completion_text="您好，我们稍后把价格方案发给您。"
                )

        client = FakeClient()
        commands = module.LocalWorkerSemiAutoCommands(
            client=client,
            provider_resolver=lambda _: FakeProvider(),
        )
        event = DummyEvent()

        await commands.capture(event, "客户A")
        await commands.draft(event, "")
        await commands.edit(event, "您好，这是人工修改后的版本。")
        await commands.send(event)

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

    async def test_send_command_uses_cached_draft_and_clears_it(self) -> None:
        module = load_plugin_module()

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

        class FakeProvider:
            async def text_chat(self, **kwargs):
                self.last_kwargs = kwargs
                return SimpleNamespace(
                    completion_text="您好，我们稍后把价格方案发给您。"
                )

        client = FakeClient()
        commands = module.LocalWorkerSemiAutoCommands(
            client=client,
            provider_resolver=lambda _: FakeProvider(),
        )
        event = DummyEvent()

        await commands.capture(event, "客户A")
        await commands.draft(event, "")
        await commands.send(event)

        self.assertEqual(
            client.reply_calls,
            [
                {
                    "conversation_id": "客户A",
                    "reply_text": "您好，我们稍后把价格方案发给您。",
                    "expected_context_token": "ctx-123",
                }
            ],
        )
        self.assertNotIn(event.unified_msg_origin, commands.pending_draft_cache)
        self.assertIn("reply finished", get_result_text(event))

from __future__ import annotations

import importlib
import json
import unittest
from dataclasses import dataclass


def load_bridge_module():
    try:
        return importlib.import_module(
            "astrbot.core.platform.sources.wecom.local_worker.aiworker_umo_bridge"
        )
    except ModuleNotFoundError:
        return None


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
        self.new_calls = []
        self.update_calls = []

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
        cid = f"cid-{len(self.new_calls) + 1}"
        self.new_calls.append(
            {
                "umo": unified_msg_origin,
                "platform_id": platform_id,
                "content": content,
                "title": title,
                "persona_id": persona_id,
            }
        )
        self.curr_ids[unified_msg_origin] = cid
        self.conversations[cid] = FakeConversation(
            cid=cid,
            history=json.dumps(content or []),
            title=title or "",
            persona_id=persona_id,
        )
        return cid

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
        self.update_calls.append(
            {
                "conversation_id": conversation_id,
                "history": history,
                "title": title,
                "persona_id": persona_id,
            }
        )
        conversation = self.conversations[conversation_id]
        if history is not None:
            conversation.history = json.dumps(history)
        if title is not None:
            conversation.title = title
        if persona_id is not None:
            conversation.persona_id = persona_id

    async def get_conversation(
        self,
        unified_msg_origin: str,
        conversation_id: str,
        create_if_not_exists: bool = False,
    ):
        del unified_msg_origin, create_if_not_exists
        return self.conversations.get(conversation_id)


class WecomAiworkerUMOBridgeTests(unittest.IsolatedAsyncioTestCase):
    def test_build_aiworker_umo_uses_friend_message(self) -> None:
        module = load_bridge_module()
        self.assertIsNotNone(module)
        assert module is not None

        self.assertEqual(
            module.build_aiworker_umo("conv_001"),
            "wecom_aiworker:FriendMessage:conv_001",
        )

    def test_build_aiworker_umo_requires_non_blank_conversation_id(self) -> None:
        module = load_bridge_module()
        self.assertIsNotNone(module)
        assert module is not None

        with self.assertRaises(ValueError):
            module.build_aiworker_umo("  ")

    def test_build_openai_history_keeps_repeated_same_text_messages(self) -> None:
        module = load_bridge_module()
        self.assertIsNotNone(module)
        assert module is not None

        history = module.build_openai_history(
            backfill_messages=[
                {"role": "customer", "text": "好的"},
                {"role": "customer", "text": "好的"},
            ],
            capture_messages=[],
        )

        self.assertEqual(
            history,
            [
                {"role": "user", "content": "好的"},
                {"role": "user", "content": "好的"},
            ],
        )

    async def test_sync_capture_payload_persists_backfill_plus_capture_history(self) -> None:
        module = load_bridge_module()
        self.assertIsNotNone(module)
        assert module is not None

        class FakeClient:
            async def backfill_conversation_history(
                self,
                conversation_id,
                *,
                max_scroll_pages=None,
                page_size_hint=None,
            ):
                self.last_call = {
                    "conversation_id": conversation_id,
                    "max_scroll_pages": max_scroll_pages,
                    "page_size_hint": page_size_hint,
                }
                return {
                    "conversationId": conversation_id,
                    "historyBatch": {
                        "messages": [
                            {
                                "messageId": "msg-001",
                                "role": "customer",
                                "text": "older message",
                            }
                        ],
                        "hasMore": False,
                        "scannedPages": 1,
                    },
                }

        manager = FakeConversationManager()
        bridge = module.AiworkerUMOBridge(
            conversation_manager=manager,
            max_scroll_pages=2,
            page_size_hint=30,
        )
        client = FakeClient()

        result = await bridge.sync_capture_payload(
            {
                "conversationId": "conv_001",
                "name": "Alice",
                "context": {
                    "messages": [
                        {"role": "customer", "text": "latest question"},
                        {"role": "agent", "text": "latest answer"},
                    ]
                },
            },
            client=client,
        )

        self.assertEqual(
            result.umo,
            "wecom_aiworker:FriendMessage:conv_001",
        )
        self.assertEqual(result.title, "Alice")
        self.assertTrue(result.backfill_used)
        self.assertEqual(
            json.loads(manager.conversations[result.conversation_cid].history),
            [
                {"role": "user", "content": "older message"},
                {"role": "user", "content": "latest question"},
                {"role": "assistant", "content": "latest answer"},
            ],
        )
        self.assertEqual(
            client.last_call,
            {
                "conversation_id": "conv_001",
                "max_scroll_pages": 2,
                "page_size_hint": 30,
            },
        )

    async def test_sync_capture_payload_falls_back_to_capture_only_when_backfill_fails(
        self,
    ) -> None:
        module = load_bridge_module()
        self.assertIsNotNone(module)
        assert module is not None

        class FakeClient:
            async def backfill_conversation_history(
                self,
                conversation_id,
                *,
                max_scroll_pages=None,
                page_size_hint=None,
            ):
                del conversation_id, max_scroll_pages, page_size_hint
                raise RuntimeError("backfill unavailable")

        manager = FakeConversationManager()
        bridge = module.AiworkerUMOBridge(conversation_manager=manager)

        result = await bridge.sync_capture_payload(
            {
                "conversationId": "conv_002",
                "context": {"messages": [{"role": "customer", "text": "hello"}]},
            },
            client=FakeClient(),
        )

        self.assertFalse(result.backfill_used)
        self.assertEqual(
            json.loads(manager.conversations[result.conversation_cid].history),
            [{"role": "user", "content": "hello"}],
        )

    async def test_sync_capture_payload_skips_rewriting_identical_history_payload(
        self,
    ) -> None:
        module = load_bridge_module()
        self.assertIsNotNone(module)
        assert module is not None

        class FakeClient:
            async def backfill_conversation_history(
                self,
                conversation_id,
                *,
                max_scroll_pages=None,
                page_size_hint=None,
            ):
                del max_scroll_pages, page_size_hint
                return {
                    "conversationId": conversation_id,
                    "historyBatch": {
                        "messages": [
                            {
                                "messageId": "msg-001",
                                "role": "customer",
                                "text": "older message",
                            }
                        ],
                        "hasMore": False,
                        "scannedPages": 1,
                    },
                }

        manager = FakeConversationManager()
        bridge = module.AiworkerUMOBridge(conversation_manager=manager)
        payload = {
            "conversationId": "conv-repeat",
            "name": "Repeat Customer",
            "context": {
                "messages": [
                    {"messageId": "msg-002", "role": "customer", "text": "latest question"},
                    {"messageId": "msg-003", "role": "agent", "text": "latest answer"},
                ]
            },
        }

        first = await bridge.sync_capture_payload(payload, client=FakeClient())
        second = await bridge.sync_capture_payload(payload, client=FakeClient())

        self.assertEqual(first.conversation_cid, second.conversation_cid)
        self.assertEqual(manager.update_calls, [])

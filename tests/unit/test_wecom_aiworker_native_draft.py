from __future__ import annotations

import importlib
import json
import unittest
from dataclasses import dataclass
from types import SimpleNamespace


def load_module():
    try:
        return importlib.import_module(
            "astrbot.core.platform.sources.wecom.local_worker.aiworker_native_draft"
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
    def __init__(self, history: list[dict] | None = None) -> None:
        self.curr_ids: dict[str, str] = {}
        self.conversations: dict[str, FakeConversation] = {}
        self.history = history or []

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
        cid = "cid-1"
        self.curr_ids[unified_msg_origin] = cid
        self.conversations[cid] = FakeConversation(
            cid=cid,
            history=json.dumps(content if content is not None else self.history),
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


class WecomAiworkerNativeDraftTests(unittest.IsolatedAsyncioTestCase):
    async def test_generator_applies_persona_kb_and_native_history(self) -> None:
        module = load_module()
        self.assertIsNotNone(module)
        assert module is not None

        class FakeProvider:
            def __init__(self) -> None:
                self.calls = []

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
                del image_urls, func_tool, tool_calls_result, model, kwargs
                self.calls.append(
                    {
                        "prompt": prompt,
                        "session_id": session_id,
                        "contexts": contexts,
                        "system_prompt": system_prompt,
                        "extra_user_content_parts": extra_user_content_parts,
                    }
                )
                return SimpleNamespace(completion_text="您好，我们会尽快处理。")

        class FakePersonaManager:
            async def resolve_selected_persona(
                self,
                *,
                umo,
                conversation_persona_id,
                platform_name,
                provider_settings=None,
            ):
                del (
                    umo,
                    conversation_persona_id,
                    platform_name,
                    provider_settings,
                )
                return (
                    "sales-default",
                    {
                        "prompt": "你是专业且温和的售前顾问。",
                        "_begin_dialogs_processed": [
                            {"role": "assistant", "content": "您好，很高兴为您服务。"}
                        ],
                    },
                    None,
                    False,
                )

        provider = FakeProvider()
        context = SimpleNamespace(
            persona_manager=FakePersonaManager(),
            kb_manager=object(),
            get_using_provider=lambda umo=None: provider,
            get_config=lambda umo=None: {
                "provider_settings": {"default_personality": "sales-default"},
                "kb_names": ["shared-faq"],
            },
        )
        conversation_manager = FakeConversationManager(
            history=[
                {"role": "user", "content": "请介绍一下价格"},
                {"role": "assistant", "content": "当然可以"},
            ]
        )

        async def fake_retrieve_knowledge_base(query, umo, context):
            del query, umo, context
            return "知识库：标准套餐支持按月订阅。"

        original_retrieve = module.retrieve_knowledge_base
        module.retrieve_knowledge_base = fake_retrieve_knowledge_base
        try:
            generator = module.NativeAiworkerDraftGenerator(
                plugin_context=context,
                conversation_manager=conversation_manager,
            )
            reply_text = await generator(
                {
                    "conversationId": "conv_001",
                    "name": "Alice",
                    "capturedAt": "2026-03-25T10:00:00.000Z",
                },
                provider=None,
                operator_instruction="请简短",
            )
        finally:
            module.retrieve_knowledge_base = original_retrieve

        self.assertEqual(reply_text, "您好，我们会尽快处理。")
        self.assertEqual(len(provider.calls), 1)
        self.assertEqual(
            provider.calls[0]["session_id"],
            "wecom_aiworker:FriendMessage:conv_001",
        )
        self.assertEqual(
            provider.calls[0]["contexts"][0],
            {"role": "assistant", "content": "您好，很高兴为您服务。"},
        )
        self.assertIn("售前顾问", provider.calls[0]["system_prompt"])
        self.assertIn("标准套餐支持按月订阅", provider.calls[0]["system_prompt"])
        self.assertIn("Operator instruction", provider.calls[0]["prompt"])

    async def test_resolve_persona_summary_marks_session_override(self) -> None:
        module = load_module()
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
                del umo, conversation_persona_id, platform_name, provider_settings
                return ("vip-agent", {"prompt": "vip"}, "vip-agent", False)

        context = SimpleNamespace(
            persona_manager=FakePersonaManager(),
            kb_manager=object(),
            get_using_provider=lambda umo=None: None,
            get_config=lambda umo=None: {"provider_settings": {}},
        )
        conversation_manager = FakeConversationManager(history=[])
        generator = module.NativeAiworkerDraftGenerator(
            plugin_context=context,
            conversation_manager=conversation_manager,
        )

        summary = await generator.resolve_persona_summary(
            conversation_id="conv_999",
            display_name="VIP 客户",
        )

        self.assertEqual(summary.persona_id, "vip-agent")
        self.assertEqual(summary.persona_source, "session_override")
        self.assertEqual(summary.title, "VIP 客户")

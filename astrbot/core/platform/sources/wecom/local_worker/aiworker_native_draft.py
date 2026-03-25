from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from astrbot.core.astr_main_agent_resources import retrieve_knowledge_base
from astrbot.core.persona_mgr import DEFAULT_PERSONALITY
from astrbot.core.provider.entities import ProviderRequest
from astrbot.core.provider.provider import Provider

from .aiworker_umo_bridge import build_aiworker_title, build_aiworker_umo
from .drafting import normalize_draft_text

_DEFAULT_MAX_CHARS = 160


def build_aiworker_user_prompt(
    payload: dict[str, Any],
    *,
    operator_instruction: str,
) -> str:
    prompt_parts = [
        "You are drafting a reply for a human Enterprise WeChat operator.",
        "Use the native session history above as the primary conversation context.",
        "Output only the final reply text that could be sent directly.",
        "Keep the tone concise, helpful, and low-risk.",
        (
            "If the context is incomplete, ask one short clarifying question "
            "instead of guessing."
        ),
        f"Conversation ID: {payload.get('conversationId') or '-'}",
        f"Captured At: {payload.get('capturedAt') or '-'}",
    ]
    normalized_instruction = operator_instruction.strip()
    if normalized_instruction:
        prompt_parts.append(f"Operator instruction:\n{normalized_instruction}")
    return "\n\n".join(prompt_parts)


@dataclass(slots=True)
class AiworkerPersonaSummary:
    umo: str
    persona_id: str | None
    persona_source: str | None
    title: str


class NativeAiworkerDraftGenerator:
    def __init__(
        self,
        *,
        plugin_context: Any,
        conversation_manager: Any,
        platform_name: str = "wecom_aiworker",
        max_chars: int = _DEFAULT_MAX_CHARS,
    ) -> None:
        self.plugin_context = plugin_context
        self.conversation_manager = conversation_manager
        self.platform_name = platform_name
        self.max_chars = max_chars

    async def _ensure_conversation(
        self,
        *,
        umo: str,
        title: str,
    ):
        conversation_id = await self.conversation_manager.get_curr_conversation_id(umo)
        if not conversation_id:
            conversation_id = await self.conversation_manager.new_conversation(
                umo,
                platform_id=self.platform_name,
                content=[],
                title=title,
            )
        conversation = await self.conversation_manager.get_conversation(
            umo,
            conversation_id,
            create_if_not_exists=True,
        )
        if conversation is None:
            raise RuntimeError("failed to load aiworker native conversation")
        return conversation

    async def resolve_persona_summary(
        self,
        *,
        conversation_id: str,
        display_name: str | None = None,
    ) -> AiworkerPersonaSummary:
        title = build_aiworker_title(
            conversation_id=conversation_id,
            display_name=display_name,
        )
        umo = build_aiworker_umo(conversation_id)
        conversation = await self._ensure_conversation(umo=umo, title=title)
        provider_settings = (
            self.plugin_context.get_config(umo=umo).get("provider_settings", {})
        )
        (
            persona_id,
            _persona,
            force_applied_persona_id,
            _use_webchat_special_default,
        ) = await self.plugin_context.persona_manager.resolve_selected_persona(
            umo=umo,
            conversation_persona_id=conversation.persona_id,
            platform_name=self.platform_name,
            provider_settings=provider_settings,
        )

        persona_source = None
        if force_applied_persona_id:
            persona_source = "session_override"
        elif conversation.persona_id:
            persona_source = "conversation"
        elif persona_id:
            persona_source = "default"
        return AiworkerPersonaSummary(
            umo=umo,
            persona_id=persona_id,
            persona_source=persona_source,
            title=title,
        )

    async def __call__(
        self,
        payload: dict[str, Any],
        *,
        provider: Provider | None,
        operator_instruction: str = "",
    ) -> str:
        conversation_id = str(payload.get("conversationId") or "").strip()
        if not conversation_id:
            raise ValueError("payload.conversationId is required")

        title = build_aiworker_title(
            conversation_id=conversation_id,
            display_name=payload.get("name"),
        )
        umo = build_aiworker_umo(conversation_id)
        conversation = await self._ensure_conversation(umo=umo, title=title)
        contexts = json.loads(conversation.history or "[]")
        provider_settings = (
            self.plugin_context.get_config(umo=umo).get("provider_settings", {})
        )
        active_provider = provider or self.plugin_context.get_using_provider(umo=umo)
        if active_provider is None:
            raise ValueError("No active provider available for aiworker draft")

        (
            persona_id,
            persona,
            _force_applied_persona_id,
            _use_webchat_special_default,
        ) = await self.plugin_context.persona_manager.resolve_selected_persona(
            umo=umo,
            conversation_persona_id=conversation.persona_id,
            platform_name=self.platform_name,
            provider_settings=provider_settings,
        )
        del persona_id

        req = ProviderRequest(
            prompt=build_aiworker_user_prompt(
                payload,
                operator_instruction=operator_instruction,
            ),
            session_id=umo,
            contexts=contexts,
            conversation=conversation,
            system_prompt=(
                "You help a human operator draft Enterprise WeChat customer-service "
                f"replies. Keep the reply under {self.max_chars} characters."
            ),
        )

        if persona is None:
            persona = DEFAULT_PERSONALITY
        if persona and persona.get("prompt"):
            req.system_prompt += (
                f"\n\n# Persona Instructions\n\n{persona.get('prompt')}\n"
            )
        begin_dialogs = persona.get("_begin_dialogs_processed") if persona else None
        if begin_dialogs:
            req.contexts = [*begin_dialogs, *req.contexts]

        kb_result = await retrieve_knowledge_base(
            query=req.prompt or "",
            umo=umo,
            context=self.plugin_context,
        )
        if kb_result:
            req.system_prompt += (
                f"\n\n[Related Knowledge Base Results]:\n{kb_result}"
            )

        llm_resp = await active_provider.text_chat(
            prompt=req.prompt,
            session_id=req.session_id,
            contexts=req.contexts,
            system_prompt=req.system_prompt,
            model=req.model,
            extra_user_content_parts=req.extra_user_content_parts,
        )
        reply_text = normalize_draft_text(
            llm_resp.completion_text or "",
            max_chars=self.max_chars,
        )
        if not reply_text:
            raise ValueError("LLM returned an empty draft")
        return reply_text

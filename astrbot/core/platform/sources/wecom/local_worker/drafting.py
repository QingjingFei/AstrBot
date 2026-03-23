from __future__ import annotations

import re
from typing import Any

from astrbot.core.provider.provider import Provider

_DEFAULT_MAX_CHARS = 160
_CODE_BLOCK_RE = re.compile(r"```(?:\w+)?\s*(.*?)\s*```", re.DOTALL)


def _build_system_prompt(max_chars: int) -> str:
    return (
        "You help a human operator draft Enterprise WeChat customer-service replies. "
        "Output only the final reply text that could be sent directly. "
        "Use the customer's language when possible. "
        f"Keep the reply under {max_chars} characters. "
        "Do not mention AI, internal systems, or unsupported actions. "
        "Keep the tone concise, helpful, and low-risk."
    )


def _build_transcript(payload: dict[str, Any]) -> str:
    messages = payload.get("context", {}).get("messages", [])
    if not messages:
        return "- (empty)"

    lines = []
    for message in messages:
        role = str(message.get("role") or "unknown").strip() or "unknown"
        text = str(message.get("text") or "").strip() or "[non-text message]"
        lines.append(f"- {role}: {text}")
    return "\n".join(lines)


def _build_user_prompt(
    payload: dict[str, Any],
    *,
    operator_instruction: str,
) -> str:
    prompt_parts = [
        f"Conversation ID: {payload.get('conversationId') or '-'}",
        f"Captured At: {payload.get('capturedAt') or '-'}",
        "Transcript:",
        _build_transcript(payload),
        (
            "Draft one safe reply for the operator to review before sending. "
            "If the context is incomplete, ask one short clarifying question instead of guessing."
        ),
    ]
    if operator_instruction:
        prompt_parts.append(f"Operator instruction:\n{operator_instruction}")
    return "\n\n".join(prompt_parts)


def _strip_wrapping_code(text: str) -> str:
    stripped = text.strip()
    match = _CODE_BLOCK_RE.fullmatch(stripped)
    if match:
        return match.group(1).strip()
    return stripped


def _truncate_text(text: str, max_chars: int) -> str:
    if len(text) <= max_chars:
        return text

    candidate = text[:max_chars]
    for index in range(max_chars - 1, max(0, max_chars - 20) - 1, -1):
        if candidate[index] in "。！？.!?\n；;":
            return candidate[: index + 1].strip()
    return candidate.rstrip("，,、 ")


def normalize_draft_text(text: str, *, max_chars: int = _DEFAULT_MAX_CHARS) -> str:
    cleaned = _strip_wrapping_code(text)
    cleaned = cleaned.strip().strip("`").strip()
    cleaned = re.sub(r"\s+", " ", cleaned)
    cleaned = cleaned.strip().strip("\"'")
    return _truncate_text(cleaned, max_chars)


async def generate_reply_draft(
    payload: dict[str, Any],
    *,
    provider: Provider,
    operator_instruction: str = "",
    max_chars: int = _DEFAULT_MAX_CHARS,
) -> str:
    llm_resp = await provider.text_chat(
        prompt=_build_user_prompt(
            payload,
            operator_instruction=operator_instruction.strip(),
        ),
        system_prompt=_build_system_prompt(max_chars),
    )
    reply_text = normalize_draft_text(
        llm_resp.completion_text or "",
        max_chars=max_chars,
    )
    if not reply_text:
        raise ValueError("LLM returned an empty draft")
    return reply_text

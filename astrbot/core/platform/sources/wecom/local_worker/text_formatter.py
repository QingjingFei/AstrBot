from __future__ import annotations

from typing import Any


def _value_or_dash(value: Any) -> str:
    if value is None:
        return "-"
    if isinstance(value, str) and not value:
        return "-"
    return str(value)


def extract_latest_message(payload: dict[str, Any]) -> str:
    messages = payload.get("context", {}).get("messages", [])
    if not messages:
        return "(empty)"
    latest_message = messages[-1]
    text = str(latest_message.get("text") or "").strip()
    return text or "(non-text message)"


def format_health_result(payload: dict[str, Any]) -> str:
    worker = payload.get("worker", {})
    return "\n".join(
        [
            "Local worker health",
            f"- request_id: {_value_or_dash(payload.get('requestId'))}",
            f"- status: {_value_or_dash(payload.get('status'))}",
            f"- transport: {_value_or_dash(worker.get('transport'))}",
            f"- platform: {_value_or_dash(worker.get('platform'))}",
            f"- busy: {_value_or_dash(worker.get('busy'))}",
            f"- safety_mode: {_value_or_dash(worker.get('safetyMode'))}",
        ]
    )


def format_scan_result(payload: dict[str, Any]) -> str:
    unread_conversations = payload.get("unreadConversations", [])
    lines = [
        "Local worker unread scan",
        f"- request_id: {_value_or_dash(payload.get('requestId'))}",
        f"- status: {_value_or_dash(payload.get('status'))}",
        f"- count: {len(unread_conversations)}",
    ]

    if unread_conversations:
        lines.append("- conversations:")
        for index, conversation in enumerate(unread_conversations, start=1):
            lines.append(
                "  "
                f"{index}. {_value_or_dash(conversation.get('name'))} "
                f"({_value_or_dash(conversation.get('conversationId'))})"
            )

    return "\n".join(lines)


def format_capture_result(payload: dict[str, Any]) -> str:
    return "\n".join(
        [
            "Local worker capture complete",
            f"- request_id: {_value_or_dash(payload.get('requestId'))}",
            f"- status: {_value_or_dash(payload.get('status'))}",
            f"- conversation_id: {_value_or_dash(payload.get('conversationId'))}",
            f"- context_token: {_value_or_dash(payload.get('contextToken'))}",
            f"- latest_message: {extract_latest_message(payload)}",
        ]
    )


def format_reply_result(payload: dict[str, Any]) -> str:
    return "\n".join(
        [
            "Local worker reply finished",
            f"- request_id: {_value_or_dash(payload.get('requestId'))}",
            f"- status: {_value_or_dash(payload.get('status'))}",
            f"- conversation_id: {_value_or_dash(payload.get('conversationId'))}",
        ]
    )

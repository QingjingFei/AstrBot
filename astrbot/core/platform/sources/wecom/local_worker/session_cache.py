from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(slots=True)
class CaptureSession:
    conversation_id: str
    context_token: str
    captured_at: str | None = None

    @classmethod
    def from_payload(cls, payload: dict[str, Any]) -> CaptureSession:
        return cls(
            conversation_id=str(payload.get("conversationId") or ""),
            context_token=str(payload.get("contextToken") or ""),
            captured_at=(
                str(payload.get("capturedAt"))
                if payload.get("capturedAt") is not None
                else None
            ),
        )

    def to_legacy_dict(self) -> dict[str, str | None]:
        return {
            "conversationId": self.conversation_id,
            "contextToken": self.context_token,
            "capturedAt": self.captured_at,
        }

    def __getitem__(self, key: str) -> str | None:
        return self.to_legacy_dict()[key]

    def get(self, key: str, default: Any = None) -> Any:
        return self.to_legacy_dict().get(key, default)


def build_capture_session(payload: dict[str, Any]) -> CaptureSession:
    return CaptureSession.from_payload(payload)


class CaptureSessionCache:
    def __init__(self) -> None:
        self._entries: dict[str, CaptureSession] = {}

    def store(self, session_key: str, session: CaptureSession) -> None:
        self._entries[session_key] = session

    def get(
        self, session_key: str, default: CaptureSession | None = None
    ) -> CaptureSession | None:
        return self._entries.get(session_key, default)

    def pop(
        self, session_key: str, default: CaptureSession | None = None
    ) -> CaptureSession | None:
        return self._entries.pop(session_key, default)

    def __contains__(self, session_key: str) -> bool:
        return session_key in self._entries

    def __getitem__(self, session_key: str) -> CaptureSession:
        return self._entries[session_key]

    def keys(self):
        return self._entries.keys()

from __future__ import annotations

import os
from json import JSONDecodeError
from typing import Any

import aiohttp


def normalize_base_url(value: str | None) -> str:
    raw_value = value or os.environ.get("LAILE_WORKER_URL") or "http://127.0.0.1:17831"
    trimmed = raw_value.strip()
    if not trimmed:
        raise ValueError("LAILE_WORKER_URL is required.")
    return trimmed[:-1] if trimmed.endswith("/") else trimmed


def normalize_token(value: str | None) -> str:
    raw_value = value or os.environ.get("LAILE_WORKER_TOKEN") or ""
    trimmed = raw_value.strip()
    if not trimmed:
        raise ValueError("LAILE_WORKER_TOKEN is required.")
    return trimmed


class LocalWorkerRequestError(Exception):
    def __init__(
        self,
        *,
        status_code: int,
        reason: str,
        request_id: str | None = None,
        payload: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(
            f"Local worker request failed with status {status_code}: {reason}"
        )
        self.status_code = status_code
        self.reason = reason
        self.request_id = request_id
        self.payload = payload or {}


async def default_request_impl(method, url, *, headers, json):
    timeout = aiohttp.ClientTimeout(total=20)
    async with aiohttp.ClientSession(timeout=timeout, trust_env=True) as session:
        async with session.request(method, url, headers=headers, json=json) as response:
            try:
                payload = await response.json(content_type=None)
            except (aiohttp.ContentTypeError, JSONDecodeError):
                payload = {}
            return response.status, payload


class LocalWorkerClient:
    def __init__(
        self,
        *,
        base_url: str | None = None,
        token: str | None = None,
        request_impl=default_request_impl,
    ) -> None:
        self.base_url = normalize_base_url(base_url)
        self.token = normalize_token(token)
        self.request_impl = request_impl

    async def request(self, method: str, path: str, body: dict[str, Any] | None = None):
        status_code, payload = await self.request_impl(
            method,
            f"{self.base_url}{path}",
            headers={
                "Authorization": f"Bearer {self.token}",
                "Content-Type": "application/json",
            },
            json=body,
        )

        if status_code < 200 or status_code >= 300:
            raise LocalWorkerRequestError(
                status_code=status_code,
                reason=str(payload.get("reason") or "request-failed"),
                request_id=payload.get("requestId"),
                payload=payload,
            )

        return payload

    async def get_health(self):
        return await self.request("GET", "/v1/health")

    async def scan_unread_conversations(self, *, limit: int | None = None):
        body = {} if limit is None else {"limit": limit}
        return await self.request("POST", "/v1/unread-conversations:scan", body)

    async def capture_conversation(self, conversation_id: str):
        return await self.request(
            "POST",
            "/v1/conversations:capture",
            {"conversationId": conversation_id},
        )

    async def backfill_conversation_history(
        self,
        conversation_id: str,
        *,
        max_scroll_pages: int | None = None,
        page_size_hint: int | None = None,
    ):
        body: dict[str, Any] = {"conversationId": conversation_id}
        if max_scroll_pages is not None:
            body["maxScrollPages"] = max_scroll_pages
        if page_size_hint is not None:
            body["pageSizeHint"] = page_size_hint
        return await self.request(
            "POST",
            "/v1/conversations:backfill-history",
            body,
        )

    async def reply_in_conversation(
        self,
        *,
        conversation_id: str,
        reply_text: str,
        expected_context_token: str,
    ):
        return await self.request(
            "POST",
            "/v1/conversations:reply",
            {
                "conversationId": conversation_id,
                "replyText": reply_text,
                "expectedContextToken": expected_context_token,
            },
        )

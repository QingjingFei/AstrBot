from __future__ import annotations

import os
from json import JSONDecodeError
from typing import Any

import aiohttp


def normalize_api_base(value: str | None) -> str:
    raw_value = value or os.environ.get("ASTRBOT_API_BASE") or "http://127.0.0.1:6185"
    trimmed = raw_value.strip()
    if not trimmed:
        raise ValueError("ASTRBOT_API_BASE is required.")
    return trimmed[:-1] if trimmed.endswith("/") else trimmed


def normalize_api_key(value: str | None) -> str:
    raw_value = value or os.environ.get("ASTRBOT_API_KEY") or ""
    trimmed = raw_value.strip()
    if not trimmed:
        raise ValueError("ASTRBOT_API_KEY is required.")
    return trimmed


class LocalWorkerOpenAPIRequestError(Exception):
    def __init__(
        self,
        *,
        status_code: int,
        message: str,
        payload: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message
        self.payload = payload or {}


async def default_request_impl(method, url, *, headers, json, params):
    timeout = aiohttp.ClientTimeout(total=20)
    async with aiohttp.ClientSession(timeout=timeout, trust_env=True) as session:
        async with session.request(
            method,
            url,
            headers=headers,
            json=json,
            params=params,
        ) as response:
            try:
                payload = await response.json(content_type=None)
            except (aiohttp.ContentTypeError, JSONDecodeError):
                payload = {}
            return response.status, payload


class LocalWorkerSemiAutoOpenAPIClient:
    def __init__(
        self,
        *,
        api_key: str | None = None,
        api_base: str | None = None,
        session_key: str | None = None,
        request_impl=default_request_impl,
    ) -> None:
        self.api_key = normalize_api_key(api_key)
        self.api_base = normalize_api_base(api_base)
        self.session_key = str(session_key).strip() if session_key is not None else ""
        self.request_impl = request_impl

    def _resolve_session_key(self, session_key: str | None = None) -> str:
        if session_key is not None and str(session_key).strip():
            return str(session_key).strip()
        return self.session_key

    def _build_json_payload(
        self,
        payload: dict[str, Any] | None = None,
        *,
        session_key: str | None = None,
        operator_id: str | None = None,
    ) -> dict[str, Any] | None:
        built_payload = dict(payload or {})
        resolved_session_key = self._resolve_session_key(session_key)
        if resolved_session_key:
            built_payload["session_key"] = resolved_session_key
        if operator_id is not None and str(operator_id).strip():
            built_payload["operator_id"] = str(operator_id).strip()
        return built_payload or None

    def _build_query_params(self, *, session_key: str | None = None) -> dict[str, str]:
        resolved_session_key = self._resolve_session_key(session_key)
        if not resolved_session_key:
            return {}
        return {"session_key": resolved_session_key}

    async def request(
        self,
        method: str,
        path: str,
        *,
        body: dict[str, Any] | None = None,
        params: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        status_code, payload = await self.request_impl(
            method,
            f"{self.api_base}{path}",
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            },
            json=body,
            params=params,
        )

        if status_code < 200 or status_code >= 300:
            raise LocalWorkerOpenAPIRequestError(
                status_code=status_code,
                message=str(payload.get("message") or "OpenAPI request failed"),
                payload=payload,
            )

        if payload.get("status") != "ok":
            raise LocalWorkerOpenAPIRequestError(
                status_code=status_code,
                message=str(payload.get("message") or "OpenAPI request failed"),
                payload=payload,
            )

        return payload.get("data") or {}

    async def get_state(self, *, session_key: str | None = None):
        return await self.request(
            "GET",
            "/api/v1/im/wecom/local-worker/semi-auto/state",
            params=self._build_query_params(session_key=session_key),
        )

    async def health(self, *, session_key: str | None = None):
        return await self.request(
            "POST",
            "/api/v1/im/wecom/local-worker/semi-auto/health",
            body=self._build_json_payload(session_key=session_key),
        )

    async def load_inbox(self, *, limit: int = 10, session_key: str | None = None):
        return await self.request(
            "POST",
            "/api/v1/im/wecom/local-worker/semi-auto/inbox",
            body=self._build_json_payload({"limit": limit}, session_key=session_key),
        )

    async def peek(self, target: str, *, session_key: str | None = None):
        return await self.request(
            "POST",
            "/api/v1/im/wecom/local-worker/semi-auto/peek",
            body=self._build_json_payload({"target": target}, session_key=session_key),
        )

    async def capture(
        self,
        conversation_id: str,
        *,
        session_key: str | None = None,
        operator_id: str | None = None,
    ):
        return await self.request(
            "POST",
            "/api/v1/im/wecom/local-worker/semi-auto/capture",
            body=self._build_json_payload(
                {"conversation_id": conversation_id},
                session_key=session_key,
                operator_id=operator_id,
            ),
        )

    async def pickup(
        self,
        target: str,
        *,
        operator_instruction: str = "",
        provider_id: str | None = None,
        session_key: str | None = None,
        operator_id: str | None = None,
    ):
        payload: dict[str, Any] = {
            "target": target,
            "operator_instruction": operator_instruction,
        }
        if provider_id:
            payload["provider_id"] = provider_id
        return await self.request(
            "POST",
            "/api/v1/im/wecom/local-worker/semi-auto/pickup",
            body=self._build_json_payload(
                payload,
                session_key=session_key,
                operator_id=operator_id,
            ),
        )

    async def draft(
        self,
        *,
        operator_instruction: str = "",
        provider_id: str | None = None,
        session_key: str | None = None,
        operator_id: str | None = None,
    ):
        payload: dict[str, Any] = {"operator_instruction": operator_instruction}
        if provider_id:
            payload["provider_id"] = provider_id
        return await self.request(
            "POST",
            "/api/v1/im/wecom/local-worker/semi-auto/draft",
            body=self._build_json_payload(
                payload,
                session_key=session_key,
                operator_id=operator_id,
            ),
        )

    async def edit(
        self,
        reply_text: str,
        *,
        session_key: str | None = None,
        operator_id: str | None = None,
    ):
        return await self.request(
            "POST",
            "/api/v1/im/wecom/local-worker/semi-auto/edit",
            body=self._build_json_payload(
                {"reply_text": reply_text},
                session_key=session_key,
                operator_id=operator_id,
            ),
        )

    async def send(
        self,
        *,
        session_key: str | None = None,
        operator_id: str | None = None,
    ):
        return await self.request(
            "POST",
            "/api/v1/im/wecom/local-worker/semi-auto/send",
            body=self._build_json_payload(
                session_key=session_key,
                operator_id=operator_id,
            ),
        )

    async def discard(
        self,
        *,
        session_key: str | None = None,
        operator_id: str | None = None,
    ):
        return await self.request(
            "POST",
            "/api/v1/im/wecom/local-worker/semi-auto/discard",
            body=self._build_json_payload(
                session_key=session_key,
                operator_id=operator_id,
            ),
        )

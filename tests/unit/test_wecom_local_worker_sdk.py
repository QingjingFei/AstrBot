from __future__ import annotations

import asyncio
import importlib.util
import itertools
import os
import sys
import unittest
from pathlib import Path

from astrbot.core.platform.sources.wecom.local_worker.client import (
    LocalWorkerClient,
    LocalWorkerRequestError,
)
from astrbot.core.platform.sources.wecom.local_worker.result_mapper import (
    build_local_worker_request_error_result,
)
from astrbot.core.platform.sources.wecom.local_worker.session_cache import (
    CaptureSessionCache,
    build_capture_session,
)
from astrbot.core.platform.sources.wecom.local_worker.text_formatter import (
    format_capture_result,
)

PLUGIN_MAIN_PATH = (
    Path(__file__).resolve().parents[2]
    / "data"
    / "plugins"
    / "laile_local_worker_demo"
    / "main.py"
)
_MODULE_COUNTER = itertools.count()


def load_plugin_module():
    module_name = f"test_local_worker_demo_plugin_{next(_MODULE_COUNTER)}"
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


class LocalWorkerClientTests(unittest.IsolatedAsyncioTestCase):
    async def test_client_raises_structured_error_for_non_2xx(self) -> None:
        async def request_impl(method, url, *, headers, json):
            del method, url, headers, json
            return 409, {
                "requestId": "req-busy",
                "status": "blocked",
                "reason": "worker-busy",
            }

        client = LocalWorkerClient(
            base_url="http://127.0.0.1:17831",
            token="dev-token",
            request_impl=request_impl,
        )

        with self.assertRaises(LocalWorkerRequestError) as ctx:
            await client.capture_conversation("文件传输助手")

        self.assertEqual(ctx.exception.status_code, 409)
        self.assertEqual(ctx.exception.reason, "worker-busy")
        self.assertEqual(ctx.exception.request_id, "req-busy")

    async def test_client_raises_structured_error_for_request_timeout(self) -> None:
        async def request_impl(method, url, *, headers, json):
            del method, url, headers, json
            raise asyncio.TimeoutError

        client = LocalWorkerClient(
            base_url="http://127.0.0.1:17831",
            token="dev-token",
            request_impl=request_impl,
        )

        with self.assertRaises(LocalWorkerRequestError) as ctx:
            await client.scan_unread_conversations(limit=10)

        self.assertEqual(ctx.exception.status_code, 504)
        self.assertEqual(ctx.exception.reason, "request-timeout")
        self.assertIsNone(ctx.exception.request_id)

    async def test_client_can_backfill_conversation_history(self) -> None:
        calls = []

        async def request_impl(method, url, *, headers, json):
            calls.append(
                {
                    "method": method,
                    "url": url,
                    "headers": headers,
                    "json": json,
                }
            )
            return 200, {
                "requestId": "req-backfill",
                "status": "ok",
                "conversationId": "customer-001",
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

        client = LocalWorkerClient(
            base_url="http://127.0.0.1:17831",
            token="dev-token",
            request_impl=request_impl,
        )

        payload = await client.backfill_conversation_history(
            "customer-001",
            max_scroll_pages=2,
            page_size_hint=30,
        )

        self.assertEqual(payload["requestId"], "req-backfill")
        self.assertEqual(
            calls,
            [
                {
                    "method": "POST",
                    "url": "http://127.0.0.1:17831/v1/conversations:backfill-history",
                    "headers": {
                        "Authorization": "Bearer dev-token",
                        "Content-Type": "application/json",
                    },
                    "json": {
                        "conversationId": "customer-001",
                        "maxScrollPages": 2,
                        "pageSizeHint": 30,
                    },
                }
            ],
        )

    async def test_client_reads_timeout_seconds_from_environment(self) -> None:
        async def request_impl(method, url, *, headers, json):
            del method, url, headers, json
            return 200, {"status": "ok"}

        original_timeout = os.environ.get("LAILE_WORKER_REQUEST_TIMEOUT_SECONDS")
        os.environ["LAILE_WORKER_REQUEST_TIMEOUT_SECONDS"] = "75"
        try:
            client = LocalWorkerClient(
                base_url="http://127.0.0.1:17831",
                token="dev-token",
                request_impl=request_impl,
            )
        finally:
            if original_timeout is None:
                os.environ.pop("LAILE_WORKER_REQUEST_TIMEOUT_SECONDS", None)
            else:
                os.environ["LAILE_WORKER_REQUEST_TIMEOUT_SECONDS"] = original_timeout

        self.assertEqual(client.timeout_seconds, 75.0)


class CaptureSessionCacheTests(unittest.TestCase):
    def test_capture_session_cache_round_trip(self) -> None:
        cache = CaptureSessionCache()
        session = build_capture_session(
            {
                "conversationId": "conv-001",
                "contextToken": "ctx-001",
                "capturedAt": "2026-03-23T00:00:00.000Z",
            }
        )

        cache.store("wecom:friend:test-session", session)

        cached = cache.get("wecom:friend:test-session")
        self.assertIsNotNone(cached)
        assert cached is not None
        self.assertEqual(cached.conversation_id, "conv-001")
        self.assertEqual(cached.context_token, "ctx-001")

        popped = cache.pop("wecom:friend:test-session")
        self.assertEqual(popped, session)
        self.assertIsNone(cache.get("wecom:friend:test-session"))

    def test_request_error_result_includes_request_id(self) -> None:
        result = build_local_worker_request_error_result(
            LocalWorkerRequestError(
                status_code=409,
                reason="worker-busy",
                request_id="req-busy",
            )
        )

        text = result.get_plain_text(with_other_comps_mark=True)
        self.assertIn("worker-busy", text)
        self.assertIn("req-busy", text)

    def test_format_capture_result_uses_latest_text_message(self) -> None:
        text = format_capture_result(
            {
                "requestId": "req-capture",
                "status": "ok",
                "conversationId": "文件传输助手",
                "contextToken": "ctx-123",
                "context": {
                    "messages": [
                        {"role": "customer", "text": "你好"},
                        {"role": "agent", "text": "这里是最新消息"},
                    ]
                },
            }
        )

        self.assertIn("Local worker capture complete", text)
        self.assertIn("ctx-123", text)
        self.assertIn("这里是最新消息", text)


class LocalWorkerDemoCommandTests(unittest.IsolatedAsyncioTestCase):
    async def test_capture_command_stores_context_token_for_event_session(self) -> None:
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
                        "conversationId": conversation_id,
                        "messages": [{"role": "customer", "text": "你好"}],
                    },
                }

        commands = module.LocalWorkerDemoCommands(client=FakeClient())
        event = DummyEvent()

        await commands.capture(event, "文件传输助手")

        self.assertEqual(
            commands.capture_cache[event.unified_msg_origin]["conversationId"],
            "文件传输助手",
        )
        self.assertEqual(
            commands.capture_cache[event.unified_msg_origin]["contextToken"],
            "ctx-123",
        )
        self.assertIn("ctx-123", get_result_text(event))

    async def test_reply_command_uses_stored_capture_context(self) -> None:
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
                        "conversationId": conversation_id,
                        "messages": [{"role": "customer", "text": "你好"}],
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

        client = FakeClient()
        commands = module.LocalWorkerDemoCommands(client=client)
        event = DummyEvent()

        await commands.capture(event, "文件传输助手")
        await commands.reply(event, "收到，这是一条测试消息。")

        self.assertEqual(
            client.reply_calls,
            [
                {
                    "conversation_id": "文件传输助手",
                    "reply_text": "收到，这是一条测试消息。",
                    "expected_context_token": "ctx-123",
                }
            ],
        )
        self.assertIn("sent", get_result_text(event))

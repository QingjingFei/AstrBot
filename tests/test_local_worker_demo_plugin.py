import importlib.util
import itertools
import sys
from pathlib import Path

import pytest

PLUGIN_MAIN_PATH = (
    Path(__file__).resolve().parents[1]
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


@pytest.mark.asyncio
async def test_local_worker_client_includes_bearer_auth_and_json_body():
    module = load_plugin_module()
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
            "requestId": "req-scan",
            "status": "ok",
            "unreadConversations": [],
        }

    client = module.LocalWorkerClient(
        base_url="http://127.0.0.1:17831",
        token="dev-token",
        request_impl=request_impl,
    )

    payload = await client.scan_unread_conversations(limit=3)

    assert payload["requestId"] == "req-scan"
    assert calls == [
        {
            "method": "POST",
            "url": "http://127.0.0.1:17831/v1/unread-conversations:scan",
            "headers": {
                "Authorization": "Bearer dev-token",
                "Content-Type": "application/json",
            },
            "json": {"limit": 3},
        }
    ]


@pytest.mark.asyncio
async def test_local_worker_client_raises_structured_error_for_non_2xx():
    module = load_plugin_module()

    async def request_impl(method, url, *, headers, json):
        del method, url, headers, json
        return 409, {
            "requestId": "req-busy",
            "status": "blocked",
            "reason": "worker-busy",
        }

    client = module.LocalWorkerClient(
        base_url="http://127.0.0.1:17831",
        token="dev-token",
        request_impl=request_impl,
    )

    with pytest.raises(module.LocalWorkerRequestError) as exc_info:
        await client.capture_conversation("文件传输助手")

    assert exc_info.value.status_code == 409
    assert exc_info.value.reason == "worker-busy"
    assert exc_info.value.request_id == "req-busy"


@pytest.mark.asyncio
async def test_capture_command_stores_context_token_for_event_session():
    module = load_plugin_module()

    class FakeClient:
        async def capture_conversation(self, conversation_id):
            assert conversation_id == "文件传输助手"
            return {
                "requestId": "req-capture",
                "status": "ok",
                "conversationId": "文件传输助手",
                "capturedAt": "2026-03-23T00:00:00.000Z",
                "contextToken": "ctx-123",
                "context": {
                    "conversationId": "文件传输助手",
                    "messages": [{"role": "customer", "text": "你好"}],
                },
            }

    commands = module.LocalWorkerDemoCommands(client=FakeClient())
    event = DummyEvent()

    await commands.capture(event, "文件传输助手")

    assert commands.capture_cache[event.unified_msg_origin]["conversationId"] == (
        "文件传输助手"
    )
    assert commands.capture_cache[event.unified_msg_origin]["contextToken"] == "ctx-123"
    assert "ctx-123" in get_result_text(event)


@pytest.mark.asyncio
async def test_reply_command_requires_a_prior_capture():
    module = load_plugin_module()
    commands = module.LocalWorkerDemoCommands(client=object())
    event = DummyEvent()

    await commands.reply(event, "收到，这是一条测试消息。")

    assert "capture" in get_result_text(event)


@pytest.mark.asyncio
async def test_reply_command_uses_stored_capture_context():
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

    assert client.reply_calls == [
        {
            "conversation_id": "文件传输助手",
            "reply_text": "收到，这是一条测试消息。",
            "expected_context_token": "ctx-123",
        }
    ]
    assert "sent" in get_result_text(event)


@pytest.mark.asyncio
async def test_scan_command_formats_unread_conversation_summary():
    module = load_plugin_module()

    class FakeClient:
        async def scan_unread_conversations(self, limit=None):
            assert limit == 2
            return {
                "requestId": "req-scan",
                "status": "ok",
                "unreadConversations": [
                    {"conversationId": "customer-001", "name": "Alice"},
                    {"conversationId": "customer-002", "name": "Bob"},
                ],
            }

    commands = module.LocalWorkerDemoCommands(client=FakeClient())
    event = DummyEvent()

    await commands.scan(event, limit=2)

    text = get_result_text(event)
    assert "Alice" in text
    assert "customer-001" in text
    assert "Bob" in text

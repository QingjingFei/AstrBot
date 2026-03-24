from __future__ import annotations

import importlib
import unittest


def load_client_module():
    try:
        return importlib.import_module(
            "astrbot.core.platform.sources.wecom.local_worker.openapi_client"
        )
    except ModuleNotFoundError:
        return None


class LocalWorkerSemiAutoOpenAPIClientTests(unittest.IsolatedAsyncioTestCase):
    async def test_client_includes_api_key_and_session_key(self) -> None:
        module = load_client_module()
        self.assertIsNotNone(module)
        assert module is not None

        calls = []

        async def fake_request_impl(method, url, *, headers, json, params):
            calls.append(
                {
                    "method": method,
                    "url": url,
                    "headers": headers,
                    "json": json,
                    "params": params,
                }
            )
            if url.endswith("/state"):
                return 200, {
                    "status": "ok",
                    "data": {
                        "state": {
                            "session_key": "session-001",
                            "inbox": [],
                            "capture": None,
                            "capture_payload": None,
                            "pending_draft": None,
                        }
                    },
                }
            return 200, {
                "status": "ok",
                "data": {
                    "action": "pickup",
                    "state": {
                        "session_key": "session-001",
                        "pending_draft": {"reply_text": "draft"},
                    },
                },
            }

        client = module.LocalWorkerSemiAutoOpenAPIClient(
            api_key="abk-demo",
            api_base="http://127.0.0.1:6185",
            session_key="session-001",
            request_impl=fake_request_impl,
        )

        state_data = await client.get_state()
        pickup_data = await client.pickup("2", operator_instruction="请简短")
        send_data = await client.send(operator_id="alice")

        self.assertEqual(state_data["state"]["session_key"], "session-001")
        self.assertEqual(pickup_data["state"]["pending_draft"]["reply_text"], "draft")
        self.assertEqual(send_data["state"]["pending_draft"]["reply_text"], "draft")
        self.assertEqual(calls[0]["method"], "GET")
        self.assertEqual(
            calls[0]["url"],
            "http://127.0.0.1:6185/api/v1/im/wecom/local-worker/semi-auto/state",
        )
        self.assertEqual(calls[0]["params"], {"session_key": "session-001"})
        self.assertEqual(
            calls[0]["headers"]["Authorization"],
            "Bearer abk-demo",
        )
        self.assertEqual(calls[1]["json"]["target"], "2")
        self.assertEqual(calls[1]["json"]["session_key"], "session-001")
        self.assertEqual(calls[1]["json"]["operator_instruction"], "请简短")
        self.assertEqual(calls[2]["json"]["session_key"], "session-001")
        self.assertEqual(calls[2]["json"]["operator_id"], "alice")

    async def test_client_raises_on_openapi_error_payload(self) -> None:
        module = load_client_module()
        self.assertIsNotNone(module)
        assert module is not None

        async def fake_request_impl(method, url, *, headers, json, params):
            del method, url, headers, json, params
            return 200, {"status": "error", "message": "Missing key: target"}

        client = module.LocalWorkerSemiAutoOpenAPIClient(
            api_key="abk-demo",
            request_impl=fake_request_impl,
        )

        with self.assertRaises(module.LocalWorkerOpenAPIRequestError) as ctx:
            await client.peek("")

        self.assertIn("Missing key: target", str(ctx.exception))

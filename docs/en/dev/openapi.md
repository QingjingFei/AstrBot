---
outline: deep
---

# AstrBot HTTP API

Starting from v4.18.0, AstrBot provides API Key based HTTP APIs for programmatic access.

## Quick Start

1. Create an API key in WebUI - Settings.
2. Include the API key in request headers:

```http
Authorization: Bearer abk_xxx
```

Also supported:

```http
X-API-Key: abk_xxx
```

3. For chat endpoints, `username` is required:

- `POST /api/v1/chat`: request body must include `username`
- `GET /api/v1/chat/sessions`: query params must include `username`

## Common Endpoints

- `POST /api/v1/chat`: send chat message (SSE stream, server generates UUID when `session_id` is omitted)
- `GET /api/v1/chat/sessions`: list sessions for a specific `username` with pagination
- `GET /api/v1/configs`: list available config files
- `POST /api/v1/file`: upload attachment
- `POST /api/v1/im/message`: proactive message via UMO
- `GET /api/v1/im/bots`: list bot/platform IDs
- `GET /api/v1/im/wecom/local-worker/semi-auto/state`
- `POST /api/v1/im/wecom/local-worker/semi-auto/health`
- `POST /api/v1/im/wecom/local-worker/semi-auto/inbox`
- `POST /api/v1/im/wecom/local-worker/semi-auto/peek`
- `POST /api/v1/im/wecom/local-worker/semi-auto/capture`
- `POST /api/v1/im/wecom/local-worker/semi-auto/pickup`
- `POST /api/v1/im/wecom/local-worker/semi-auto/draft`
- `POST /api/v1/im/wecom/local-worker/semi-auto/edit`
- `POST /api/v1/im/wecom/local-worker/semi-auto/send`
- `POST /api/v1/im/wecom/local-worker/semi-auto/discard`

The WeCom Desktop Worker semi-auto endpoints also require the `im` scope.

## Example

```bash
curl -N 'http://localhost:6185/api/v1/chat' \
  -H 'Authorization: Bearer abk_xxx' \
  -H 'Content-Type: application/json' \
  -d '{"message":"Hello","username":"alice"}'
```

## WeCom Semi-Auto Flow Example

These endpoints expose the same manual-confirmation flow used by the Dashboard and do not hook into the live auto-reply chain.

### Session handling

- If `session_key` is omitted, AstrBot defaults to `openapi:wecom-local-worker:api_key:<key_id>`.
- If your external program manages multiple review flows at once, pass an explicit `session_key`.
- If multiple humans may reuse the same API key and `session_key`, you can pass an explicit `operator_id` on mutating endpoints so AstrBot can apply lightweight ownership checks.
- `GET /state` accepts `session_key` as a query param. The other endpoints accept it in the JSON body.

### Response envelope

All WeCom semi-auto endpoints now use the same application-level envelope:

- Success payloads return `status="ok"` and always include `data.action` + `data.state`.
- Error payloads return `status="error"`, keep the human-readable `message`, and also include `data.action`, `data.state`, and `data.error`.
- `data.error.code` is stable for client-side branching. `data.error.details` carries per-error fields such as `field`, `provider_id`, `status_code`, `reason`, and `request_id`.
- `data.state.ownership` shows who currently owns a pending semi-auto session, and `data.state.audit_trail` keeps the recent `pickup / edit / send / discard` actions for operator-facing tracing.
- `data.state.provider` shows the currently resolved Chat Completion provider summary (`id / type / model`), which is useful when the Dashboard needs to surface which model is backing the manual draft flow.
- `data.state.umo` now exposes the native AstrBot UMO bound to the active WeCom conversation. For private chats it uses the valid runtime form `wecom_aiworker:FriendMessage:<conversationId>`.
- `data.state.persona_id / persona_source` show which persona is currently effective for that UMO, so callers can tell whether the conversation is still on the shared default persona or already has a session override.
- `data.state.durability` summarizes whether persisted semi-auto state is enabled for this session, plus the TTL window and the latest `last_updated_at / expires_at` timestamps used for expiry cleanup.
- When a persisted session has already been pruned by TTL cleanup, `data.state.durability.expired / expired_at / conversation_id` keeps a small recovery hint so callers can still offer a repickup action after refreshing state.
- If a persisted capture/draft state has already been pruned by TTL cleanup, mutating endpoints now return `data.error.code = "session_expired"` so callers can explicitly repick up the conversation instead of treating it as a generic missing-state error.
- Repeated `send` calls on the same finished session now return `data.error.code = "duplicate_send_blocked"` instead of silently racing.

Example success payload:

```json
{
  "status": "ok",
  "message": null,
  "data": {
    "action": "pickup",
    "state": {
      "session_key": "demo-001",
      "inbox": [],
      "provider": {
        "id": "openai-default",
        "type": "openai",
        "model": "gpt-4.1"
      },
      "durability": {
        "enabled": true,
        "ttl_seconds": 86400,
        "last_updated_at": "2026-03-24T02:30:00Z",
        "expires_at": "2026-03-25T02:30:00Z",
        "restored_from_disk": false,
        "expired": false,
        "expired_at": null,
        "conversation_id": null
      },
      "capture": {
        "conversationId": "conv-002",
        "contextToken": "ctx-123",
        "capturedAt": "2026-03-23T00:00:00.000Z"
      },
      "capture_payload": {
        "requestId": "req-capture"
      },
      "pending_draft": {
        "conversation_id": "conv-002",
        "context_token": "ctx-123",
        "reply_text": "Hi, let me confirm the budget and timing first."
      },
      "umo": "wecom_aiworker:FriendMessage:conv-002",
      "persona_id": "sales-default",
      "persona_source": "default"
    },
    "pending_draft": {
      "conversation_id": "conv-002",
      "context_token": "ctx-123",
      "reply_text": "Hi, let me confirm the budget and timing first."
    }
  }
}
```

Example error payload:

```json
{
  "status": "error",
  "message": "Missing key: target",
  "data": {
    "action": "peek",
    "state": {
      "session_key": "demo-001",
      "inbox": [],
      "provider": {
        "id": "openai-default",
        "type": "openai",
        "model": "gpt-4.1"
      },
      "umo": "",
      "persona_id": "",
      "persona_source": "",
      "capture": null,
      "capture_payload": null,
      "pending_draft": null
    },
    "error": {
      "code": "missing_key",
      "details": {
        "field": "target"
      }
    }
  }
}
```

### Typical sequence

1. `POST /inbox` to refresh unread conversations
2. `POST /peek` to preview one conversation without mutating the draft cache
3. `POST /pickup` to run `capture + draft`
4. `POST /edit` for manual rewrite
5. `POST /send` for explicit delivery

### curl example

```bash
curl 'http://localhost:6185/api/v1/im/wecom/local-worker/semi-auto/state?session_key=demo-001' \
  -H 'Authorization: Bearer abk_xxx'

curl 'http://localhost:6185/api/v1/im/wecom/local-worker/semi-auto/inbox' \
  -H 'Authorization: Bearer abk_xxx' \
  -H 'Content-Type: application/json' \
  -d '{"session_key":"demo-001","limit":5}'

curl 'http://localhost:6185/api/v1/im/wecom/local-worker/semi-auto/pickup' \
  -H 'Authorization: Bearer abk_xxx' \
  -H 'Content-Type: application/json' \
  -d '{"session_key":"demo-001","target":"2","operator_instruction":"keep it short"}'

curl 'http://localhost:6185/api/v1/im/wecom/local-worker/semi-auto/edit' \
  -H 'Authorization: Bearer abk_xxx' \
  -H 'Content-Type: application/json' \
  -d '{"session_key":"demo-001","reply_text":"Hi, let me confirm the budget and timing for you first."}'

curl 'http://localhost:6185/api/v1/im/wecom/local-worker/semi-auto/send' \
  -H 'Authorization: Bearer abk_xxx' \
  -H 'Content-Type: application/json' \
  -d '{"session_key":"demo-001"}'
```

### Minimal Python client

```python
import asyncio

from astrbot.core.platform.sources.wecom.local_worker import (
    LocalWorkerSemiAutoOpenAPIClient,
)


async def main():
    client = LocalWorkerSemiAutoOpenAPIClient(
        api_key="abk_xxx",
        api_base="http://127.0.0.1:6185",
        session_key="demo-001",
    )

    await client.load_inbox(limit=5)
    pickup = await client.pickup("2", operator_instruction="keep it short")
    print(pickup["state"]["pending_draft"]["reply_text"])

    await client.edit("Hi, let me confirm the budget and timing for you first.")
    await client.send()


asyncio.run(main())
```

## Full API Reference

Use the interactive docs:

- https://docs.astrbot.app/scalar.html

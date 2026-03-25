---
outline: deep
---

# AstrBot HTTP API

从 v4.18.0 开始，AstrBot 提供基于 API Key 的 HTTP API，开发者可以通过标准 HTTP 请求访问核心能力。

## 快速开始

1. 在 WebUI - 设置中创建 API Key。
2. 在请求头中携带 API Key：

```http
Authorization: Bearer abk_xxx
```

也支持：

```http
X-API-Key: abk_xxx
```

3. 对于对话接口，`username` 为必填参数：

- `POST /api/v1/chat`：请求体必须包含 `username`
- `GET /api/v1/chat/sessions`：查询参数必须包含 `username`

## Scope 权限说明

创建 API Key 时可配置 `scopes`。每个 scope 控制可访问的接口范围：

| Scope | 作用 | 可访问接口 |
| --- | --- | --- |
| `chat` | 调用对话能力、查询对话会话 | `POST /api/v1/chat`、`GET /api/v1/chat/sessions` |
| `config` | 获取可用配置文件列表 | `GET /api/v1/configs` |
| `file` | 上传附件文件，获取 `attachment_id` | `POST /api/v1/file` |
| `im` | 主动发 IM 消息、查询 bot/platform 列表 | `POST /api/v1/im/message`、`GET /api/v1/im/bots` |

如果 API Key 未包含目标接口所需 scope，请求会返回 `403 Insufficient API key scope`。

## 常用接口

**对话类**

调用 AstrBot 内建的 Agent 进行对话交互。支持插件调用、工具调用等能力，与 IM 端对话能力一致。

- `POST /api/v1/chat`：发送对话消息（SSE 流式返回，不传 `session_id` 会自动创建 UUID）
- `GET /api/v1/chat/sessions`：分页获取指定 `username` 的会话
- `GET /api/v1/configs`：获取可用配置文件列表

**文件上传**

- `POST /api/v1/file`：上传附件

**IM 消息发送**

- `POST /api/v1/im/message`：按 UMO 主动发消息
- `GET /api/v1/im/bots`：获取 bot/platform ID 列表

**企微 Desktop Worker 半自动接口**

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

以上接口同样需要 `im` scope。

## `message` 字段格式（重点）

`POST /api/v1/chat` 和 `POST /api/v1/im/message` 的 `message` 字段支持两种格式：

1. 字符串：纯文本消息
2. 数组：消息段（message chain）

### 1. 纯文本格式

```json
{
  "message": "Hello"
}
```

### 2. 消息段数组格式

```json
{
  "message": [
    { "type": "plain", "text": "请看这个文件" },
    { "type": "file", "attachment_id": "9a2f8c72-e7af-4c0e-b352-111111111111" }
  ]
}
```

支持的 `type`：

| type | 必填字段 | 可选字段 | 说明 |
| --- | --- | --- | --- |
| `plain` | `text` | - | 文本段 |
| `reply` | `message_id` | `selected_text` | 引用回复某条消息 |
| `image` | `attachment_id` | - | 图片附件段 |
| `record` | `attachment_id` | - | 音频附件段 |
| `file` | `attachment_id` | - | 通用文件段 |
| `video` | `attachment_id` | - | 视频附件段 |

* reply 消息段目前仅适配 `/api/v1/chat`，不适用于 `POST /api/v1/im/message`。


说明：

- `attachment_id` 来自 `POST /api/v1/file` 上传结果。
- `reply` 不能单独作为唯一内容，至少需要一个有实际内容的段（如 `plain/image/file/...`）。
- 仅 `reply` 或空内容会返回错误。

### Chat API 的 `message` 用法

`POST /api/v1/chat` 额外需要 `username`，可选 `session_id`（不传会自动创建 UUID）。

```json
{
  "username": "alice",
  "session_id": "my_session_001",
  "message": [
    { "type": "plain", "text": "帮我总结这个 PDF" },
    { "type": "file", "attachment_id": "9a2f8c72-e7af-4c0e-b352-111111111111" }
  ],
  "enable_streaming": true
}
```

### IM Message API 的 `message` 用法

`POST /api/v1/im/message` 需要 `umo` + `message`。

```json
{
  "umo": "webchat:FriendMessage:openapi_probe",
  "message": [
    { "type": "plain", "text": "这是主动消息" },
    { "type": "image", "attachment_id": "9a2f8c72-e7af-4c0e-b352-222222222222" }
  ]
}
```

## 示例

```bash
curl -N 'http://localhost:6185/api/v1/chat' \
  -H 'Authorization: Bearer abk_xxx' \
  -H 'Content-Type: application/json' \
  -d '{"message":"Hello","username":"alice"}'
```

## 企微半自动接线示例

这组接口用于复用 AstrBot 内部已经抽好的企微 Desktop Worker 半自动流程，只覆盖人工确认链路，不会触发 live 自动回复。

### 会话与 `session_key`

- 如果不传 `session_key`，服务端会默认使用 `openapi:wecom-local-worker:api_key:<key_id>` 作为缓存键。
- 如果外部程序要同时管理多条半自动会话，建议显式传 `session_key`。
- 如果多个真人操作员会共用同一个 API Key 和 `session_key`，可以在写接口里显式传 `operator_id`，让 AstrBot 做轻量 ownership 校验。
- `GET /state` 支持把 `session_key` 放在 query 参数里，其余接口放在 JSON body 里。

### 返回包裹结构

现在所有企微 semi-auto 接口都使用同一套应用层返回包裹：

- 成功时返回 `status="ok"`，并且始终带上 `data.action` 和 `data.state`。
- 失败时返回 `status="error"`，保留可读的 `message`，同时带上 `data.action`、`data.state`、`data.error`。
- `data.error.code` 用于稳定分支判断；`data.error.details` 会补充 `field`、`provider_id`、`status_code`、`reason`、`request_id` 等细节。
- `data.state.ownership` 用来表示当前待处理半自动会话由谁持有，`data.state.audit_trail` 会保留最近的 `pickup / edit / send / discard` 轨迹，便于操作员排查。
- `data.state.provider` 会返回当前解析到的 Chat Completion provider 摘要（`id / type / model`），方便 Dashboard 明确展示这条人工草稿链路实际使用的是哪个模型。
- `data.state.umo` 会返回当前企微 AI Worker 会话绑定到 AstrBot 原生会话层的 UMO。私聊场景下使用合法运行时格式 `wecom_aiworker:FriendMessage:<conversationId>`。
- `data.state.persona_id / persona_source` 会返回该 UMO 当前实际生效的人格，以及它来自共享默认人格、会话内人格还是会话级 override，方便调用方判断当前草稿走的是哪套 persona 配置。
- `data.state.durability` 会概括当前半自动会话是否启用了持久化状态，以及 TTL 窗口和最近一次 `last_updated_at / expires_at` 时间戳，方便 Dashboard 或外部调用方判断状态是否即将过期。
- 当持久化状态已经被 TTL 清理掉时，`data.state.durability.expired / expired_at / conversation_id` 仍会保留一小段恢复提示，方便调用方在刷新 state 后继续提供“重新接手”入口。
- 如果持久化的 capture / draft 状态已经被 TTL 清理掉，写接口现在会返回 `data.error.code = "session_expired"`，调用方可以明确提示操作员重新接手，而不是把它当成普通的“缺少状态”错误。
- 同一个已完成会话上的重复 `send` 会返回 `data.error.code = "duplicate_send_blocked"`，避免双击误发。

成功返回示例：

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
        "reply_text": "您好，我先帮您确认预算和时间安排。"
      },
      "umo": "wecom_aiworker:FriendMessage:conv-002",
      "persona_id": "sales-default",
      "persona_source": "default"
    },
    "pending_draft": {
      "conversation_id": "conv-002",
      "context_token": "ctx-123",
      "reply_text": "您好，我先帮您确认预算和时间安排。"
    }
  }
}
```

错误返回示例：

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

### 常见调用顺序

1. `POST /inbox` 刷新 unread 列表
2. `POST /peek` 只读预览，确认要处理哪条会话
3. `POST /pickup` 直接 `capture + draft`
4. `POST /edit` 人工改写草稿
5. `POST /send` 显式发送

### curl 示例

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
  -d '{"session_key":"demo-001","target":"2","operator_instruction":"请简短"}'

curl 'http://localhost:6185/api/v1/im/wecom/local-worker/semi-auto/edit' \
  -H 'Authorization: Bearer abk_xxx' \
  -H 'Content-Type: application/json' \
  -d '{"session_key":"demo-001","reply_text":"您好，我先帮您确认预算和时间安排。"}'

curl 'http://localhost:6185/api/v1/im/wecom/local-worker/semi-auto/send' \
  -H 'Authorization: Bearer abk_xxx' \
  -H 'Content-Type: application/json' \
  -d '{"session_key":"demo-001"}'
```

### Python 最小 client

AstrBot 里也提供了一个最小 Python client，可直接给外部脚本 import：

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
    pickup = await client.pickup("2", operator_instruction="请简短")
    print(pickup["state"]["pending_draft"]["reply_text"])

    await client.edit("您好，我先帮您确认预算和时间安排。")
    await client.send()


asyncio.run(main())
```

## 完整 API 文档

交互式 API 文档请查看：

- https://docs.astrbot.app/scalar.html

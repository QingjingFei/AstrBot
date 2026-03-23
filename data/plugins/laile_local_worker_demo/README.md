# laile_local_worker_demo

AstrBot 最小命令式 demo 插件，用来把 AstrBot 控制面接到本机 Desktop Worker。

## Environment

- `LAILE_WORKER_URL`
  - 默认 `http://127.0.0.1:17831`
- `LAILE_WORKER_TOKEN`
  - 必填

## Commands

- `/wecomdw health`
- `/wecomdw scan [limit]`
- `/wecomdw capture <conversation-id-or-title>`
- `/wecomdw reply <message-text>`

`reply` 只会使用当前 AstrBot 会话最近一次 `capture` 缓存下来的 `conversationId/contextToken`，这样可以减少误发风险。

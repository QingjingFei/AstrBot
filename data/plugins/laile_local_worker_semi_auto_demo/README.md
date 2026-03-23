# laile_local_worker_semi_auto_demo

AstrBot 半自动接线 demo 插件，用来在本机 Desktop Worker 抓取到的企业微信会话上生成待确认回复草稿。

## Environment

- `LAILE_WORKER_URL`
  - 默认 `http://127.0.0.1:17831`
- `LAILE_WORKER_TOKEN`
  - 必填

## Commands

- `/wecomdraft health`
- `/wecomdraft scan [limit]`
- `/wecomdraft inbox [limit]`
- `/wecomdraft peek <index-or-conversation-id-or-title>`
- `/wecomdraft capture <conversation-id-or-title>`
- `/wecomdraft pickup <index-or-conversation-id-or-title>`
- `/wecomdraft draft [operator-instruction]`
- `/wecomdraft edit <message-text>`
- `/wecomdraft send`
- `/wecomdraft discard`

`inbox` 会把最近一次未读列表缓存到当前 AstrBot 会话里，随后 `peek` 和 `pickup` 都可以直接接受序号，不必再手动复制 `conversationId`。`peek` 是只读预览，不会生成草稿，也不会改写当前会话的 capture/draft 缓存。`edit` 会直接覆写当前会话最近一次 `draft` 的文本，便于人工改写后再确认发送。`send` 只会发送当前 AstrBot 会话最近一次 `draft` 缓存下来的回复草稿，避免直接走自动发送链路。`discard` 只清理草稿，不清理最近一次 `capture` 上下文，便于重新生成。

# WeCom Semi-Auto Next-Phase Plan

## Document Info

- Date: 2026-03-24
- Scope: Next development phase after finishing the WeCom local worker semi-auto SDK, Dashboard, OpenAPI route, docs, and Python client
- Status: Recommended execution order for the next conversation

## 1. Current State

The following work is already done in AstrBot:

- `7558fe90` `refactor(wecom): extract local worker demo sdk`
- `c3ad04af` `feat(wecom): add semi-auto local worker demo`
- `b4bc1bbe` `feat(wecom): add pickup flow to semi-auto demo`
- `533a7767` `feat(wecom): add operator inbox flow`
- `efa5f61e` `feat(wecom): add read-only peek flow`
- `5245fe99` `feat(wecom): add draft edit flow`
- `ea723277` `refactor(wecom): extract semi-auto session service`
- `86f1ac85` `feat(wecom): add dashboard semi-auto route`
- `fa1e9b3c` `feat(wecom): add dashboard semi-auto console`
- `af73256c` `feat(wecom): add semi-auto openapi route`
- `a2409eb9` `feat(wecom): add semi-auto openapi client docs`

Current capability surface:

- AstrBot internal reusable local worker SDK
- Semi-auto operator service/state machine
- Demo plugin flow
- Dashboard backend + clickable operator page
- OpenAPI route set for semi-auto flow
- Python OpenAPI client for external scripts
- Markdown OpenAPI usage docs

## 2. Main Priority

The next phase should focus on **contract hardening and operational safety**, not on adding more demos.

The highest-value work is:

1. Make the semi-auto contract authoritative and non-drifting.
2. Make send behavior safer under concurrent or repeated operator actions.
3. Make the API/docs/spec surface complete enough for real internal adoption.

In plain terms:

- stop adding new entry points
- stabilize the shared contract
- reduce mis-send risk
- close the gap between route implementation, scope mapping, docs, and API spec

## 3. Recommended Execution Order

### P0. Sync OpenAPI spec / Scalar surface

Current markdown docs are updated, but the interactive spec surface still needs to catch up.

Recommended work:

- Update `/openapi.json`
- Update `/docs/public/openapi.json` if needed by the docs site
- Make sure the new WeCom semi-auto endpoints are visible in the generated/served API spec
- Ensure request/response examples are present for the main flow:
  - `state`
  - `inbox`
  - `pickup`
  - `edit`
  - `send`

Why this matters:

- The route already exists, but discoverability is still incomplete.
- Without spec sync, docs, route, and client can drift.

### P1. Contract hardening

Recommended work:

- Audit all semi-auto endpoints for consistent response shape
- Standardize error payload shape for:
  - missing keys
  - provider resolution failure
  - local worker request failure
  - stale/invalid context token
- Re-check `session_key` semantics:
  - query support for `GET /state`
  - body support for mutating endpoints
  - explicit examples for multi-session callers

Why this matters:

- Dashboard, OpenAPI client, and future external callers are now all using the same flow.
- Contract inconsistency is now a bigger risk than missing features.

### P2. Safety and concurrency

Recommended work:

- Add duplicate-send protection for the same `session_key`
- Add lightweight lock/ownership semantics if two operators act on the same session
- Add minimal audit trail metadata for:
  - `pickup`
  - `edit`
  - `send`
  - `discard`

Why this matters:

- The flow is now close to real usage.
- The main risk is no longer "can we call it", but "can we trust it under real operator behavior".

### P3. Dashboard operator polish

Only after P0-P2.

Recommended work:

- Better confirmation UX before send
- Clearer stale-context failure messaging
- Provider/session_key visibility in UI
- Retry affordances for recoverable worker errors

## 4. Non-Goals For The Next Phase

Do not prioritize these yet:

- real live auto-reply chain
- background automatic sending
- more demo plugins
- unrelated customer-service outbound integration

## 5. Acceptance Criteria For The Next Conversation

The next phase is successful if:

- the WeCom semi-auto endpoints appear in the maintained OpenAPI spec surface
- docs, route, client, and scope expectations match
- the main operator flow has better anti-misfire guarantees
- no unrelated dirty worktree changes are pulled into commits

## 6. Ready-To-Use Handoff Prompt

Use the following prompt in a new conversation:

```text
继续当前 AstrBot 工作，仓库路径：
/Users/freda/Documents/projects/AstrBot

当前这条企微 local worker 半自动链路已经完成这些提交：
- 7558fe90 refactor(wecom): extract local worker demo sdk
- c3ad04af feat(wecom): add semi-auto local worker demo
- b4bc1bbe feat(wecom): add pickup flow to semi-auto demo
- 533a7767 feat(wecom): add operator inbox flow
- efa5f61e feat(wecom): add read-only peek flow
- 5245fe99 feat(wecom): add draft edit flow
- ea723277 refactor(wecom): extract semi-auto session service
- 86f1ac85 feat(wecom): add dashboard semi-auto route
- fa1e9b3c feat(wecom): add dashboard semi-auto console
- af73256c feat(wecom): add semi-auto openapi route
- a2409eb9 feat(wecom): add semi-auto openapi client docs

这一步请做“下一阶段 P0 + P1：先同步 OpenAPI spec / Scalar，再收口半自动接口契约”。

明确要求：
- 不要碰 laile-service
- 不要碰真实 live 自动回复链路
- 不要做新的 demo 插件
- 优先同步：
  - /openapi.json
  - /docs/public/openapi.json
  - WeCom semi-auto endpoints 的 request/response 示例
- 然后收口接口契约：
  - semi-auto 各 endpoint 的返回结构一致性
  - error payload 一致性
  - session_key 语义和示例
  - scope / docs / route / client 一致性
- 尽量保持现有 Dashboard / OpenAPI / client 行为不破坏
- 不要改动 AstrBot 仓库里与此任务无关的现有未提交改动

验证要求：
- 先看 git status，明确区分这次任务文件和仓库里原有未提交改动
- 对改动过的 Python 文件运行：
  - ruff check
  - py_compile
  - 相关 unittest
- 如果改到文档 spec，也做对应的最小校验
- 不把 pytest 作为必须通过项

提交要求：
- 使用 AstrBot 仓库里的 conventional commits 规则
- 只提交这次 spec / contract 收口相关文件

补充上下文：
- 当前工作树里还存在之前没处理的旧改动，不要带进这次提交，尤其是：
  - astrbot/core/platform/sources/wecom/wecom_adapter.py
  - astrbot/dashboard/routes/open_api.py
  - astrbot/dashboard/server.py
  - astrbot/core/customer_service/
  - docs/plans/
  - tests/unit/test_wecom_customer_service_outbound.py
  - 1773396712_sensemind_wecom.png

开始前先检查 git status，然后直接继续做。
```

# WeCom AI Worker UMO Phase 1 Implementation Plan

> **For Claude:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** Map each WeCom AI worker conversation to a stable AstrBot UMO, reuse a shared provider and KB with a default persona plus per-UMO persona override, backfill recent history into native AstrBot conversations, and generate review-only reply drafts through the native persona/KB/history pipeline.

**Architecture:** Add a WeCom AI worker bridge that derives a synthetic-but-valid UMO (`wecom_aiworker:FriendMessage:<conversationId>`), ensures a native conversation exists for that UMO, hydrates it with capture plus backfill history, and uses AstrBot-native persona/provider/KB routing to build drafts. Keep the local worker send step manual-only and isolated from the real live WeCom adapter.

**Tech Stack:** Python, Quart, AstrBot `ConversationManager`, SharedPreferences session rules, local worker HTTP client, Vue Dashboard, `unittest`, `ruff`.

---

### Task 1: Add failing tests for UMO identity and worker backfill

**Files:**
- Create: `tests/unit/test_wecom_aiworker_umo_bridge.py`
- Modify: `tests/unit/test_wecom_dashboard_semi_auto_route.py`
- Modify: `astrbot/core/platform/sources/wecom/local_worker/client.py`

**Step 1: Write the failing tests**

Add tests that prove:
- `conversationId="conv_001"` resolves to `wecom_aiworker:FriendMessage:conv_001`
- invalid/blank conversation IDs are rejected
- `LocalWorkerClient` can call `/v1/conversations:backfill-history`
- route state serialization can surface `umo`, `persona_source`, and `persona_id`

**Step 2: Run test to verify it fails**

Run:

```bash
uv run python -m unittest tests.unit.test_wecom_aiworker_umo_bridge tests.unit.test_wecom_dashboard_semi_auto_route
```

Expected: FAIL because no UMO bridge exists yet and `LocalWorkerClient` lacks backfill support.

**Step 3: Write minimal implementation**

- Add a small helper module for UMO derivation and normalization.
- Extend `LocalWorkerClient` with a `backfill_conversation_history(...)` request wrapper.

**Step 4: Run test to verify it passes**

Run:

```bash
uv run python -m unittest tests.unit.test_wecom_aiworker_umo_bridge tests.unit.test_wecom_dashboard_semi_auto_route
```

Expected: PASS

**Step 5: Commit**

```bash
git add tests/unit/test_wecom_aiworker_umo_bridge.py tests/unit/test_wecom_dashboard_semi_auto_route.py astrbot/core/platform/sources/wecom/local_worker/client.py
git commit -m "feat(wecom): add aiworker umo bridge primitives"
```

### Task 2: Persist capture + backfill history into AstrBot native conversations

**Files:**
- Create: `astrbot/core/platform/sources/wecom/local_worker/aiworker_umo_bridge.py`
- Modify: `astrbot/core/platform/sources/wecom/local_worker/__init__.py`
- Modify: `tests/unit/test_wecom_aiworker_umo_bridge.py`

**Step 1: Write the failing test**

Add tests that prove:
- the bridge creates or reuses the current native conversation for a derived UMO
- capture messages plus backfilled messages are merged into OpenAI-style history
- repeated pickup does not duplicate the same backfilled history payload
- conversation title/display name can use the current contact name without affecting the UMO key

**Step 2: Run test to verify it fails**

Run:

```bash
uv run python -m unittest tests.unit.test_wecom_aiworker_umo_bridge
```

Expected: FAIL because there is no bridge implementation and no history persistence logic.

**Step 3: Write minimal implementation**

- Create a bridge service that:
  - derives UMO from `conversationId`
  - ensures an AstrBot conversation exists via `ConversationManager`
  - converts worker messages into assistant/user history records
  - stores contact display name separately from UMO
  - records a lightweight history fingerprint to avoid duplicate backfill writes

**Step 4: Run test to verify it passes**

Run:

```bash
uv run python -m unittest tests.unit.test_wecom_aiworker_umo_bridge
```

Expected: PASS

**Step 5: Commit**

```bash
git add astrbot/core/platform/sources/wecom/local_worker/aiworker_umo_bridge.py astrbot/core/platform/sources/wecom/local_worker/__init__.py tests/unit/test_wecom_aiworker_umo_bridge.py
git commit -m "feat(wecom): persist aiworker history into native conversations"
```

### Task 3: Replace raw draft generation with a native AI worker draft pipeline

**Files:**
- Create: `astrbot/core/platform/sources/wecom/local_worker/aiworker_draft_pipeline.py`
- Modify: `astrbot/core/platform/sources/wecom/local_worker/semi_auto_service.py`
- Modify: `astrbot/dashboard/routes/wecom_local_worker_semi_auto.py`
- Modify: `tests/unit/test_wecom_local_worker_semi_auto_service.py`
- Modify: `tests/unit/test_wecom_dashboard_semi_auto_route.py`

**Step 1: Write the failing tests**

Add tests that prove:
- `pickup` resolves the UMO and stores it in state
- draft generation reads persona/provider/KB through the UMO-aware native path instead of raw `provider.text_chat(...)`
- default persona fallback works when the UMO has no override
- a specific UMO persona override wins over the default persona
- if backfill fails, pickup falls back to capture-only but still produces a draft

**Step 2: Run test to verify it fails**

Run:

```bash
uv run python -m unittest tests.unit.test_wecom_local_worker_semi_auto_service tests.unit.test_wecom_dashboard_semi_auto_route
```

Expected: FAIL because the current semi-auto service only drafts from capture payload with a direct provider call.

**Step 3: Write minimal implementation**

- Introduce a native draft pipeline wrapper that:
  - accepts UMO + capture/backfill context
  - resolves provider by UMO
  - resolves persona via existing session rules
  - applies KB via existing native retrieval logic
  - returns a single reply draft string for manual review
- Wire `pickup` and `draft` to call the bridge + pipeline.
- Add UMO/persona metadata to route state and API responses.

**Step 4: Run test to verify it passes**

Run:

```bash
uv run python -m unittest tests.unit.test_wecom_local_worker_semi_auto_service tests.unit.test_wecom_dashboard_semi_auto_route
```

Expected: PASS

**Step 5: Commit**

```bash
git add astrbot/core/platform/sources/wecom/local_worker/aiworker_draft_pipeline.py astrbot/core/platform/sources/wecom/local_worker/semi_auto_service.py astrbot/dashboard/routes/wecom_local_worker_semi_auto.py tests/unit/test_wecom_local_worker_semi_auto_service.py tests/unit/test_wecom_dashboard_semi_auto_route.py
git commit -m "feat(wecom): route aiworker drafts through native session pipeline"
```

### Task 4: Surface UMO and persona status in Dashboard with existing override workflow

**Files:**
- Modify: `dashboard/src/views/WecomLocalWorkerPage.vue`
- Modify: `dashboard/src/utils/wecomSemiAutoState.mjs`
- Modify: `dashboard/tests/wecomSemiAutoState.test.mjs`

**Step 1: Write the failing tests**

Add tests that prove:
- the page shows the resolved UMO for the selected conversation
- the page shows current persona ID and whether it is default or overridden
- the page does not add a new inline persona editor in Phase 1
- the page can direct operators to the existing Session Management workflow for rare overrides

**Step 2: Run test to verify it fails**

Run:

```bash
node --test dashboard/tests/wecomSemiAutoState.test.mjs
```

Expected: FAIL because current state formatting does not know about UMO/persona metadata.

**Step 3: Write minimal implementation**

- Extend state normalization for `umo`, `persona_id`, and `persona_source`.
- Show those fields in the right-hand state panel.
- Keep override editing out of the page; only expose the current values and a small pointer to Session Management.

**Step 4: Run test to verify it passes**

Run:

```bash
node --test dashboard/tests/wecomSemiAutoState.test.mjs
```

Expected: PASS

**Step 5: Commit**

```bash
git add dashboard/src/views/WecomLocalWorkerPage.vue dashboard/src/utils/wecomSemiAutoState.mjs dashboard/tests/wecomSemiAutoState.test.mjs
git commit -m "feat(wecom): expose aiworker umo and persona state"
```

### Task 5: Verify docs/spec fit the new state contract

**Files:**
- Modify: `openapi.json`
- Modify: `docs/public/openapi.json`
- Modify: `docs/en/dev/openapi.md`
- Modify: `docs/zh/dev/openapi.md`
- Modify: `tests/unit/test_wecom_local_worker_openapi_spec.py`

**Step 1: Write the failing test**

Add spec assertions that `SemiAutoState` now documents:
- `umo`
- `persona_id`
- `persona_source`

**Step 2: Run test to verify it fails**

Run:

```bash
uv run python -m unittest tests.unit.test_wecom_local_worker_openapi_spec
```

Expected: FAIL because the current spec does not include the new state metadata.

**Step 3: Write minimal implementation**

- Update OpenAPI schemas and response examples.
- Update EN/ZH docs with the new UMO naming rule and override story.

**Step 4: Run test to verify it passes**

Run:

```bash
uv run python -m unittest tests.unit.test_wecom_local_worker_openapi_spec
```

Expected: PASS

**Step 5: Commit**

```bash
git add openapi.json docs/public/openapi.json docs/en/dev/openapi.md docs/zh/dev/openapi.md tests/unit/test_wecom_local_worker_openapi_spec.py
git commit -m "docs(wecom): document aiworker umo state contract"
```

### Task 6: Final verification and branch hygiene

**Files:**
- Verify only the intended WeCom AI worker files are staged for the Phase 1 commit train.

**Step 1: Run targeted verification**

Run:

```bash
uv run python -m unittest tests.unit.test_wecom_aiworker_umo_bridge tests.unit.test_wecom_local_worker_semi_auto_service tests.unit.test_wecom_dashboard_semi_auto_route tests.unit.test_wecom_local_worker_openapi_spec
uv run python -m ruff check astrbot/core/platform/sources/wecom/local_worker astrbot/dashboard/routes/wecom_local_worker_semi_auto.py tests/unit/test_wecom_aiworker_umo_bridge.py tests/unit/test_wecom_local_worker_semi_auto_service.py tests/unit/test_wecom_dashboard_semi_auto_route.py tests/unit/test_wecom_local_worker_openapi_spec.py
uv run python -m py_compile astrbot/core/platform/sources/wecom/local_worker/*.py astrbot/dashboard/routes/wecom_local_worker_semi_auto.py tests/unit/test_wecom_aiworker_umo_bridge.py tests/unit/test_wecom_local_worker_semi_auto_service.py tests/unit/test_wecom_dashboard_semi_auto_route.py tests/unit/test_wecom_local_worker_openapi_spec.py
node --test dashboard/tests/wecomSemiAutoState.test.mjs
cd dashboard && npm run typecheck
```

Expected: PASS

**Step 2: Review staged files**

Run:

```bash
git status --short
git diff --stat --cached
```

Expected: only Phase 1 WeCom AI worker UMO files are staged.

**Step 3: Commit the final integration slice if needed**

```bash
git commit -m "feat(wecom): bridge aiworker sessions into native umos"
```

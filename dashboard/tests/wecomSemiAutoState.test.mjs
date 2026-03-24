import test from 'node:test';
import assert from 'node:assert/strict';

import {
  buildSendConfirmationSummary,
  describeSemiAutoProvider,
  getRecentMessages,
  normalizeSemiAutoState,
  resolveSemiAutoError,
  resolveTrackedConversationId,
  resolveConversationPrimaryText,
  resolveConversationTarget,
} from '../src/utils/wecomSemiAutoState.mjs';

test('normalizeSemiAutoState provides safe defaults for an empty payload', () => {
  assert.deepEqual(normalizeSemiAutoState(undefined), {
    session_key: '',
    inbox: [],
    capture: null,
    capture_payload: null,
    pending_draft: null,
    provider: null,
    ownership: null,
    audit_trail: [],
  });
});

test('normalizeSemiAutoState preserves dashboard state fields', () => {
  const state = {
    session_key: 'dashboard:wecom-local-worker:demo',
    inbox: [{ conversationId: 'conv-001', name: '客户A' }],
    capture: { conversationId: 'conv-001', contextToken: 'ctx-001' },
    capture_payload: { conversationId: 'conv-001' },
    pending_draft: { reply_text: '您好' },
    provider: { id: 'openai-default', type: 'openai', model: 'gpt-4.1' },
    ownership: { operator_id: 'alice', acquired_at: '2026-03-24T00:00:00Z' },
    audit_trail: [{ action: 'pickup', operator_id: 'alice' }],
  };

  assert.deepEqual(normalizeSemiAutoState(state), state);
});

test('getRecentMessages returns the latest messages from a capture payload', () => {
  const capturePayload = {
    context: {
      messages: [
        { role: 'customer', text: '第一条' },
        { role: 'assistant', text: '第二条' },
        { role: 'customer', text: '第三条' },
        { role: 'assistant', text: '第四条' },
      ],
    },
  };

  assert.deepEqual(getRecentMessages(capturePayload), [
    { role: 'assistant', text: '第二条' },
    { role: 'customer', text: '第三条' },
    { role: 'assistant', text: '第四条' },
  ]);
});

test('resolveConversationPrimaryText and target use stable fallback order', () => {
  assert.equal(
    resolveConversationPrimaryText({
      name: '客户A',
      conversationId: 'conv-001',
    }),
    '客户A',
  );
  assert.equal(
    resolveConversationPrimaryText({
      conversationId: 'conv-002',
    }),
    'conv-002',
  );
  assert.equal(resolveConversationPrimaryText({}), '');

  assert.equal(
    resolveConversationTarget({
      name: '客户A',
      conversationId: 'conv-001',
    }),
    'conv-001',
  );
  assert.equal(
    resolveConversationTarget({
      name: '客户OnlyName',
    }),
    '客户OnlyName',
  );
  assert.equal(resolveConversationTarget({}), '');
});

test('describeSemiAutoProvider renders stable provider labels', () => {
  assert.equal(
    describeSemiAutoProvider({
      id: 'openai-default',
      type: 'openai',
      model: 'gpt-4.1',
    }),
    'openai-default · openai · gpt-4.1',
  );
  assert.equal(
    describeSemiAutoProvider({
      id: 'openai-default',
      type: 'openai',
      model: '',
    }),
    'openai-default · openai',
  );
  assert.equal(describeSemiAutoProvider(null), '');
});

test('buildSendConfirmationSummary exposes the operator-facing send snapshot', () => {
  const summary = buildSendConfirmationSummary(
    {
      session_key: 'dashboard:wecom-local-worker:alice',
      capture: { conversationId: 'conv-001' },
      pending_draft: {
        conversation_id: 'conv-001',
        reply_text: '您好，这里是确认后的草稿。',
      },
      provider: { id: 'openai-default', type: 'openai', model: 'gpt-4.1' },
      ownership: { operator_id: 'alice' },
    },
    '您好，这里是修改后的草稿。',
  );

  assert.deepEqual(summary, {
    conversationId: 'conv-001',
    sessionKey: 'dashboard:wecom-local-worker:alice',
    providerLabel: 'openai-default · openai · gpt-4.1',
    ownershipOperatorId: 'alice',
    draftPreview: '您好，这里是修改后的草稿。',
    hasUnsavedChanges: true,
  });
});

test('resolveSemiAutoError marks stale-context worker failures as recoverable', () => {
  const normalized = resolveSemiAutoError({
    response: {
      data: {
        message: 'Local worker request failed: context-token-mismatch',
        data: {
          error: {
            code: 'local_worker_request_failed',
            details: {
              status_code: 409,
              reason: 'context-token-mismatch',
              request_id: 'req-stale',
            },
          },
        },
      },
    },
  });

  assert.deepEqual(normalized, {
    message: 'Local worker request failed: context-token-mismatch',
    code: 'local_worker_request_failed',
    details: {
      status_code: 409,
      reason: 'context-token-mismatch',
      request_id: 'req-stale',
    },
    requestId: 'req-stale',
    isRecoverable: true,
    isStaleContext: true,
    isOwnershipConflict: false,
    isDuplicateSendBlocked: false,
  });
});

test('resolveTrackedConversationId prefers pending draft before capture and preview', () => {
  assert.equal(
    resolveTrackedConversationId(
      {
        pending_draft: { conversation_id: 'conv-draft' },
        capture: { conversationId: 'conv-capture' },
      },
      { conversation_id: 'conv-preview' },
    ),
    'conv-draft',
  );
  assert.equal(
    resolveTrackedConversationId(
      {
        pending_draft: null,
        capture: { conversationId: 'conv-capture' },
      },
      { conversation_id: 'conv-preview' },
    ),
    'conv-capture',
  );
});

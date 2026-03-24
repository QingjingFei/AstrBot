import test from 'node:test';
import assert from 'node:assert/strict';

import {
  getRecentMessages,
  normalizeSemiAutoState,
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
  });
});

test('normalizeSemiAutoState preserves dashboard state fields', () => {
  const state = {
    session_key: 'dashboard:wecom-local-worker:demo',
    inbox: [{ conversationId: 'conv-001', name: '客户A' }],
    capture: { conversationId: 'conv-001', contextToken: 'ctx-001' },
    capture_payload: { conversationId: 'conv-001' },
    pending_draft: { reply_text: '您好' },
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

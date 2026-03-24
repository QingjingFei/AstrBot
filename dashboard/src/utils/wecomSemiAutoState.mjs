export function normalizeSemiAutoState(rawState, fallbackSessionKey = '') {
  return {
    session_key:
      typeof rawState?.session_key === 'string'
        ? rawState.session_key
        : fallbackSessionKey,
    inbox: Array.isArray(rawState?.inbox) ? rawState.inbox : [],
    capture: rawState?.capture ?? null,
    capture_payload: rawState?.capture_payload ?? null,
    pending_draft: rawState?.pending_draft ?? null,
    provider: rawState?.provider ?? null,
    ownership: rawState?.ownership ?? null,
    audit_trail: Array.isArray(rawState?.audit_trail) ? rawState.audit_trail : [],
  };
}

export function describeSemiAutoProvider(provider) {
  if (!provider || typeof provider !== 'object') {
    return '';
  }

  const parts = [provider.id, provider.type, provider.model]
    .map((item) => (typeof item === 'string' ? item.trim() : ''))
    .filter(Boolean);

  return parts.join(' · ');
}

export function buildSendConfirmationSummary(state, draftText) {
  const pendingDraft = state?.pending_draft ?? null;
  const capture = state?.capture ?? null;
  const ownership = state?.ownership ?? null;
  const normalizedDraftText =
    typeof draftText === 'string' ? draftText.trim() : '';
  const pendingReplyText =
    typeof pendingDraft?.reply_text === 'string'
      ? pendingDraft.reply_text.trim()
      : '';

  return {
    conversationId:
      (typeof pendingDraft?.conversation_id === 'string' &&
        pendingDraft.conversation_id.trim()) ||
      (typeof capture?.conversationId === 'string' && capture.conversationId.trim()) ||
      '',
    sessionKey:
      typeof state?.session_key === 'string' ? state.session_key.trim() : '',
    providerLabel: describeSemiAutoProvider(state?.provider),
    ownershipOperatorId:
      typeof ownership?.operator_id === 'string'
        ? ownership.operator_id.trim()
        : '',
    draftPreview: normalizedDraftText || pendingReplyText,
    hasUnsavedChanges: normalizedDraftText !== pendingReplyText,
  };
}

export function resolveSemiAutoError(error) {
  const responseData = error?.response?.data ?? {};
  const errorData = responseData?.data?.error ?? {};
  const details = errorData?.details ?? {};
  const code = typeof errorData?.code === 'string' ? errorData.code : '';
  const requestId =
    typeof details?.request_id === 'string' ? details.request_id : '';
  const reason = typeof details?.reason === 'string' ? details.reason : '';
  const statusCode =
    typeof details?.status_code === 'number' ? details.status_code : null;
  const isStaleContext =
    code === 'local_worker_request_failed' &&
    (reason === 'context-token-mismatch' || statusCode === 409);

  return {
    message:
      responseData?.message ||
      (typeof error?.message === 'string' ? error.message : ''),
    code,
    details,
    requestId,
    isRecoverable:
      code === 'local_worker_request_failed' ||
      code === 'draft_generation_failed',
    isStaleContext,
    isOwnershipConflict: code === 'ownership_conflict',
    isDuplicateSendBlocked: code === 'duplicate_send_blocked',
  };
}

export function resolveTrackedConversationId(state, preview) {
  const pendingConversationId =
    typeof state?.pending_draft?.conversation_id === 'string'
      ? state.pending_draft.conversation_id.trim()
      : '';
  if (pendingConversationId) {
    return pendingConversationId;
  }

  const captureConversationId =
    typeof state?.capture?.conversationId === 'string'
      ? state.capture.conversationId.trim()
      : '';
  if (captureConversationId) {
    return captureConversationId;
  }

  if (typeof preview?.conversation_id === 'string' && preview.conversation_id.trim()) {
    return preview.conversation_id.trim();
  }

  return '';
}

export function getRecentMessages(capturePayload, limit = 3) {
  if (!Array.isArray(capturePayload?.context?.messages)) {
    return [];
  }

  if (limit <= 0) {
    return [];
  }

  return capturePayload.context.messages.slice(-limit);
}

export function resolveConversationPrimaryText(conversation) {
  if (typeof conversation?.name === 'string' && conversation.name.trim()) {
    return conversation.name.trim();
  }

  if (
    typeof conversation?.conversationId === 'string' &&
    conversation.conversationId.trim()
  ) {
    return conversation.conversationId.trim();
  }

  return '';
}

export function resolveConversationTarget(conversation) {
  if (
    typeof conversation?.conversationId === 'string' &&
    conversation.conversationId.trim()
  ) {
    return conversation.conversationId.trim();
  }

  if (typeof conversation?.name === 'string' && conversation.name.trim()) {
    return conversation.name.trim();
  }

  return '';
}

const DEFAULT_DURABILITY = Object.freeze({
  enabled: false,
  ttl_seconds: 86400,
  last_updated_at: null,
  expires_at: null,
  restored_from_disk: false,
  expired: false,
  expired_at: null,
  conversation_id: null,
});

export function normalizeSemiAutoDurability(rawDurability) {
  return {
    enabled:
      typeof rawDurability?.enabled === 'boolean'
        ? rawDurability.enabled
        : DEFAULT_DURABILITY.enabled,
    ttl_seconds:
      Number.isFinite(rawDurability?.ttl_seconds) && rawDurability.ttl_seconds > 0
        ? rawDurability.ttl_seconds
        : DEFAULT_DURABILITY.ttl_seconds,
    last_updated_at:
      typeof rawDurability?.last_updated_at === 'string'
        ? rawDurability.last_updated_at
        : DEFAULT_DURABILITY.last_updated_at,
    expires_at:
      typeof rawDurability?.expires_at === 'string'
        ? rawDurability.expires_at
        : DEFAULT_DURABILITY.expires_at,
    restored_from_disk:
      typeof rawDurability?.restored_from_disk === 'boolean'
        ? rawDurability.restored_from_disk
        : DEFAULT_DURABILITY.restored_from_disk,
    expired:
      typeof rawDurability?.expired === 'boolean'
        ? rawDurability.expired
        : DEFAULT_DURABILITY.expired,
    expired_at:
      typeof rawDurability?.expired_at === 'string'
        ? rawDurability.expired_at
        : DEFAULT_DURABILITY.expired_at,
    conversation_id:
      typeof rawDurability?.conversation_id === 'string'
        ? rawDurability.conversation_id
        : DEFAULT_DURABILITY.conversation_id,
  };
}

export function normalizeSemiAutoState(rawState, fallbackSessionKey = '') {
  return {
    session_key:
      typeof rawState?.session_key === 'string'
        ? rawState.session_key
        : fallbackSessionKey,
    umo: typeof rawState?.umo === 'string' ? rawState.umo : '',
    persona_id:
      typeof rawState?.persona_id === 'string' ? rawState.persona_id : '',
    persona_source:
      typeof rawState?.persona_source === 'string' ? rawState.persona_source : '',
    inbox: Array.isArray(rawState?.inbox) ? rawState.inbox : [],
    capture: rawState?.capture ?? null,
    capture_payload: rawState?.capture_payload ?? null,
    pending_draft: rawState?.pending_draft ?? null,
    durability: normalizeSemiAutoDurability(rawState?.durability),
    provider: rawState?.provider ?? null,
    ownership: rawState?.ownership ?? null,
    audit_trail: Array.isArray(rawState?.audit_trail) ? rawState.audit_trail : [],
  };
}

export function resolveSemiAutoDurabilityStatus(
  state,
  now = Date.now(),
  warningWindowMs = 10 * 60 * 1000,
) {
  const durability = normalizeSemiAutoDurability(state?.durability);
  const hasActiveSession = Boolean(
    state?.capture || state?.pending_draft || state?.ownership,
  );
  const explicitExpired = durability.expired === true;
  const expiresAtMs =
    typeof (durability.expired_at || durability.expires_at) === 'string'
      ? Date.parse(durability.expired_at || durability.expires_at)
      : Number.NaN;
  const hasExpiry = Number.isFinite(expiresAtMs);
  const timeRemainingMs = hasExpiry
    ? Math.max(0, expiresAtMs - now)
    : null;

  let status = 'disabled';
  if (durability.enabled) {
    if (explicitExpired || (hasExpiry && expiresAtMs <= now)) {
      status = 'expired';
    } else if (!hasActiveSession) {
      status = 'idle';
    } else if (
      hasExpiry &&
      timeRemainingMs !== null &&
      timeRemainingMs <= warningWindowMs
    ) {
      status = 'expiring';
    } else if (durability.restored_from_disk) {
      status = 'restored';
    } else {
      status = 'active';
    }
  }

  return {
    ...durability,
    status,
    hasActiveSession,
    hasExpiry,
    timeRemainingMs,
    isExpiring: status === 'expiring',
    isExpired: status === 'expired',
    isRestored: status === 'restored',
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
    isSessionExpired: code === 'session_expired',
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

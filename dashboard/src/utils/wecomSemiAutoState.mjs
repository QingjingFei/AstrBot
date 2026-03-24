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
  };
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

<script setup>
import { computed, onMounted, ref } from 'vue';
import axios from 'axios';

import { useModuleI18n } from '@/i18n/composables';
import {
  buildSendConfirmationSummary,
  describeSemiAutoProvider,
  getRecentMessages,
  normalizeSemiAutoState,
  resolveSemiAutoDurabilityStatus,
  resolveSemiAutoError,
  resolveTrackedConversationId,
  resolveConversationPrimaryText,
  resolveConversationTarget,
} from '@/utils/wecomSemiAutoState.mjs';

const { tm } = useModuleI18n('features/wecom-local-worker-semi-auto');

const API_BASE = '/api/wecom/local-worker/semi-auto';

const sessionState = ref(normalizeSemiAutoState());
const preview = ref(null);
const lastAction = ref('');
const lastWorkerPayload = ref(null);
const busyAction = ref('');
const lastError = ref('');
const lastErrorMeta = ref(null);
const lastFailedAction = ref('');
const lastActionContext = ref({});
const inboxLimit = ref(10);
const operatorInstruction = ref('');
const draftText = ref('');
const sendConfirmDialog = ref(false);
const snackbar = ref({
  show: false,
  color: 'success',
  message: '',
});

const inboxEntries = computed(() =>
  sessionState.value.inbox.map((conversation, index) => ({
    index: index + 1,
    target: resolveConversationTarget(conversation),
    primaryText:
      resolveConversationPrimaryText(conversation) || tm('inbox.unnamed'),
    conversationId: conversation?.conversationId || '',
  })),
);

const activeContext = computed(() => {
  if (preview.value) {
    return {
      mode: 'preview',
      conversationId: preview.value.conversation_id || '',
      contextToken: preview.value.context_token || '',
      capturedAt: '',
      recentMessages: Array.isArray(preview.value.recent_messages)
        ? preview.value.recent_messages
        : [],
    };
  }

  if (sessionState.value.capture) {
    return {
      mode: 'capture',
      conversationId: sessionState.value.capture.conversationId || '',
      contextToken: sessionState.value.capture.contextToken || '',
      capturedAt: sessionState.value.capture.capturedAt || '',
      recentMessages: getRecentMessages(sessionState.value.capture_payload),
    };
  }

  return null;
});

const providerLabel = computed(() =>
  describeSemiAutoProvider(sessionState.value.provider),
);

const personaSourceLabel = computed(() => {
  if (sessionState.value.persona_source === 'session_override') {
    return tm('summary.personaOverride');
  }
  if (sessionState.value.persona_source === 'default') {
    return tm('summary.personaDefault');
  }
  if (sessionState.value.persona_source === 'conversation') {
    return tm('summary.personaConversation');
  }
  return '';
});

const durabilityState = computed(() =>
  resolveSemiAutoDurabilityStatus(sessionState.value),
);

const latestAuditEntry = computed(() => {
  if (!sessionState.value.audit_trail.length) {
    return null;
  }
  return sessionState.value.audit_trail[sessionState.value.audit_trail.length - 1];
});

const recentAuditEntries = computed(() =>
  [...sessionState.value.audit_trail].slice(-4).reverse(),
);

const trackedConversationId = computed(() =>
  resolveTrackedConversationId(sessionState.value, preview.value),
);

const sendConfirmation = computed(() =>
  buildSendConfirmationSummary(sessionState.value, draftText.value),
);

const errorAlertType = computed(() =>
  lastErrorMeta.value?.isStaleContext || lastErrorMeta.value?.isSessionExpired
    ? 'warning'
    : 'error',
);

const durationMinutesRemaining = computed(() => {
  const timeRemainingMs = durabilityState.value.timeRemainingMs;
  if (typeof timeRemainingMs !== 'number') {
    return null;
  }
  return Math.max(1, Math.ceil(timeRemainingMs / 60000));
});

const formatTimestamp = (value) => {
  if (typeof value !== 'string' || !value) {
    return '-';
  }

  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) {
    return value;
  }
  return parsed.toLocaleString();
};

const durabilityAlert = computed(() => {
  switch (durabilityState.value.status) {
    case 'restored':
      return {
        type: 'info',
        icon: 'mdi-history',
        message: tm('durability.restored'),
      };
    case 'expiring':
      return {
        type: 'warning',
        icon: 'mdi-timer-sand',
        message: tm('durability.expiring', {
          minutes: durationMinutesRemaining.value ?? '-',
          expiresAt: formatTimestamp(durabilityState.value.expires_at),
        }),
      };
    case 'expired':
      return {
        type: 'warning',
        icon: 'mdi-timer-alert-outline',
        message: tm('durability.expired'),
      };
    default:
      return null;
  }
});

const lastErrorHint = computed(() => {
  if (lastErrorMeta.value?.isStaleContext) {
    return tm('errors.staleContextHint');
  }

  if (lastErrorMeta.value?.isSessionExpired) {
    return tm('errors.sessionExpiredHint', {
      expiredAt: formatTimestamp(lastErrorMeta.value?.details?.expired_at),
    });
  }

  if (lastErrorMeta.value?.isOwnershipConflict) {
    const ownerId = lastErrorMeta.value?.details?.owner_operator_id || '-';
    return `${tm('errors.ownershipConflictHint')}: ${ownerId}`;
  }

  if (lastErrorMeta.value?.requestId) {
    return `${tm('worker.requestId')}: ${lastErrorMeta.value.requestId}`;
  }

  return '';
});

const canRetryLastAction = computed(
  () =>
    lastErrorMeta.value?.isRecoverable &&
    !lastErrorMeta.value?.isStaleContext &&
    ['inbox', 'peek', 'capture', 'pickup', 'draft'].includes(
      lastFailedAction.value,
    ),
);

const canRecoverStaleContext = computed(
  () => lastErrorMeta.value?.isStaleContext && Boolean(trackedConversationId.value),
);

const expiredRecoveryTarget = computed(() => {
  const errorConversationId =
    typeof lastErrorMeta.value?.details?.conversation_id === 'string'
      ? lastErrorMeta.value.details.conversation_id.trim()
      : '';
  if (errorConversationId) {
    return errorConversationId;
  }

  if (typeof lastActionContext.value?.target === 'string' && lastActionContext.value.target.trim()) {
    return lastActionContext.value.target.trim();
  }

  if (typeof durabilityState.value?.conversation_id === 'string' && durabilityState.value.conversation_id.trim()) {
    return durabilityState.value.conversation_id.trim();
  }

  return trackedConversationId.value;
});

const canRecoverExpiredSession = computed(
  () =>
    (lastErrorMeta.value?.isSessionExpired || durabilityState.value.isExpired) &&
    Boolean(expiredRecoveryTarget.value),
);

const formattedWorkerPayload = computed(() => {
  if (!lastWorkerPayload.value) {
    return '';
  }
  return JSON.stringify(lastWorkerPayload.value, null, 2);
});

const hasPendingDraft = computed(() => Boolean(sessionState.value.pending_draft));

const isBusy = (action) => busyAction.value === action;

const showSnackbar = (message, color = 'success') => {
  snackbar.value = {
    show: true,
    color,
    message,
  };
};

const clearError = () => {
  lastError.value = '';
  lastErrorMeta.value = null;
};

const getUiErrorMessage = (error, fallback) => {
  if (error?.isStaleContext) {
    return tm('errors.staleContext');
  }
  if (error?.isOwnershipConflict) {
    return tm('errors.ownershipConflict');
  }
  if (error?.isDuplicateSendBlocked) {
    return tm('errors.duplicateSendBlocked');
  }
  if (error?.isSessionExpired) {
    return tm('errors.sessionExpired');
  }
  return error?.message || fallback;
};

const updateState = (rawState) => {
  sessionState.value = normalizeSemiAutoState(rawState);
  draftText.value = sessionState.value.pending_draft?.reply_text || '';
};

const requestState = async () => {
  const response = await axios.get(`${API_BASE}/state`);
  if (response.data?.status !== 'ok') {
    throw new Error(response.data?.message || tm('errors.state'));
  }
  return response.data.data?.state;
};

const runAction = async (
  actionName,
  requestFactory,
  {
    successMessageKey = '',
    preservePreview = false,
    requestContext = {},
  } = {},
) => {
  busyAction.value = actionName;
  lastError.value = '';
  lastErrorMeta.value = null;
  lastActionContext.value = requestContext;

  try {
    const response = await requestFactory();
    if (response.data?.status !== 'ok') {
      const requestError = new Error(response.data?.message || tm('errors.generic'));
      requestError.response = {
        data: response.data,
      };
      throw requestError;
    }

    const data = response.data?.data || {};
    updateState(data.state);
    lastAction.value = data.action || actionName;
    lastWorkerPayload.value = data.worker || null;
    preview.value = preservePreview ? data.preview || preview.value : data.preview || null;
    lastFailedAction.value = '';

    if (successMessageKey) {
      showSnackbar(tm(successMessageKey));
    }

    return data;
  } catch (error) {
    const normalizedError = resolveSemiAutoError(error);
    const message = getUiErrorMessage(normalizedError, tm('errors.generic'));
    lastErrorMeta.value = normalizedError;
    lastError.value = message;
    lastFailedAction.value = actionName;
    showSnackbar(message, 'error');
    return null;
  } finally {
    busyAction.value = '';
  }
};

const refreshState = async ({ showToast = false } = {}) => {
  busyAction.value = 'state';
  lastError.value = '';
  try {
    const rawState = await requestState();
    updateState(rawState);
    preview.value = null;
    lastErrorMeta.value = null;
    if (showToast) {
      showSnackbar(tm('feedback.stateRefreshed'));
    }
  } catch (error) {
    const normalizedError = resolveSemiAutoError(error);
    const message = getUiErrorMessage(normalizedError, tm('errors.state'));
    lastErrorMeta.value = normalizedError;
    lastError.value = message;
    showSnackbar(message, 'error');
  } finally {
    busyAction.value = '';
  }
};

const loadInbox = async ({ showToast = true } = {}) =>
  runAction(
    'inbox',
    () =>
      axios.post(`${API_BASE}/inbox`, {
        limit: inboxLimit.value,
      }),
    {
      successMessageKey: showToast ? 'feedback.inboxLoaded' : '',
      preservePreview: true,
      requestContext: {
        limit: inboxLimit.value,
      },
    },
  );

const peekConversation = async (target) =>
  runAction(
    'peek',
    () =>
      axios.post(`${API_BASE}/peek`, {
        target,
      }),
    {
      successMessageKey: 'feedback.previewLoaded',
      requestContext: {
        target,
      },
    },
  );

const captureConversation = async (target) =>
  runAction(
    'capture',
    () =>
      axios.post(`${API_BASE}/capture`, {
        conversation_id: target,
      }),
    {
      successMessageKey: 'feedback.captureLoaded',
      requestContext: {
        target,
      },
    },
  );

const pickupConversation = async (target) =>
  runAction(
    'pickup',
    () =>
      axios.post(`${API_BASE}/pickup`, {
        target,
        operator_instruction: operatorInstruction.value,
      }),
    {
      successMessageKey: 'feedback.draftReady',
      requestContext: {
        target,
      },
    },
  );

const draftReply = async () =>
  runAction(
    'draft',
    () =>
      axios.post(`${API_BASE}/draft`, {
        operator_instruction: operatorInstruction.value,
      }),
    {
      successMessageKey: 'feedback.draftReady',
      requestContext: {
        operatorInstruction: operatorInstruction.value,
      },
    },
  );

const saveDraftEdit = async ({ silent = false } = {}) => {
  if (!draftText.value.trim()) {
    const message = tm('errors.emptyDraft');
    lastError.value = message;
    if (!silent) {
      showSnackbar(message, 'error');
    }
    return false;
  }

  const data = await runAction(
    'edit',
    () =>
      axios.post(`${API_BASE}/edit`, {
        reply_text: draftText.value,
      }),
    {
      successMessageKey: silent ? '' : 'feedback.draftSaved',
    },
  );
  return Boolean(data);
};

const requestSendConfirmation = () => {
  if (!hasPendingDraft.value) {
    const message = tm('errors.noPendingDraft');
    lastError.value = message;
    showSnackbar(message, 'error');
    return;
  }

  sendConfirmDialog.value = true;
};

const sendDraft = async () => {
  sendConfirmDialog.value = false;

  if (
    draftText.value.trim() !==
    (sessionState.value.pending_draft?.reply_text || '').trim()
  ) {
    const saved = await saveDraftEdit({ silent: true });
    if (!saved) {
      return;
    }
  }

  const data = await runAction(
    'send',
    () =>
      axios.post(`${API_BASE}/send`, {}),
    {
      successMessageKey: 'feedback.sent',
    },
  );
  return data;
};

const discardDraft = async () =>
  runAction(
    'discard',
    () =>
      axios.post(`${API_BASE}/discard`, {}),
    {
      successMessageKey: 'feedback.discarded',
      preservePreview: true,
    },
  );

const retryLastRecoverableAction = async () => {
  switch (lastFailedAction.value) {
    case 'inbox':
      return loadInbox({ showToast: false });
    case 'peek':
      if (lastActionContext.value?.target) {
        return peekConversation(lastActionContext.value.target);
      }
      break;
    case 'capture':
      if (lastActionContext.value?.target) {
        return captureConversation(lastActionContext.value.target);
      }
      break;
    case 'pickup':
      if (lastActionContext.value?.target) {
        return pickupConversation(lastActionContext.value.target);
      }
      break;
    case 'draft':
      return draftReply();
    default:
      break;
  }

  const message = tm('errors.retryUnavailable');
  lastError.value = message;
  showSnackbar(message, 'error');
  return null;
};

const recoverFromStaleContext = async () => {
  if (!trackedConversationId.value) {
    const message = tm('errors.noTrackedConversation');
    lastError.value = message;
    showSnackbar(message, 'error');
    return;
  }

  const captured = await captureConversation(trackedConversationId.value);
  if (!captured) {
    return;
  }

  await draftReply();
};

const recoverExpiredSession = async () => {
  if (!expiredRecoveryTarget.value) {
    const message = tm('errors.noTrackedConversation');
    lastError.value = message;
    showSnackbar(message, 'error');
    return;
  }

  await pickupConversation(expiredRecoveryTarget.value);
};

const formatMessageRole = (role) => {
  if (role === 'customer') {
    return tm('messages.customer');
  }
  if (role === 'assistant') {
    return tm('messages.assistant');
  }
  return tm('messages.unknown');
};

const formatMessageText = (message) => {
  const text = typeof message?.text === 'string' ? message.text.trim() : '';
  return text || tm('messages.nonText');
};

const initializePage = async () => {
  await refreshState();
  await loadInbox({ showToast: false });
};

onMounted(() => {
  initializePage();
});
</script>

<template>
  <div class="wecom-semi-auto-page">
    <v-row class="align-center mb-4" dense>
      <v-col cols="12" md="8">
        <h1 class="text-h3 font-weight-bold mb-2">
          <v-icon color="primary" class="me-2">mdi-account-voice</v-icon>
          {{ tm('title') }}
        </h1>
        <p class="text-subtitle-1 text-medium-emphasis mb-0">
          {{ tm('subtitle') }}
        </p>
      </v-col>
      <v-col cols="12" md="4" class="d-flex flex-wrap justify-md-end ga-2">
        <v-btn
          color="primary"
          prepend-icon="mdi-refresh"
          variant="tonal"
          :loading="isBusy('state')"
          @click="refreshState({ showToast: true })"
        >
          {{ tm('actions.refreshState') }}
        </v-btn>
        <v-btn
          color="secondary"
          prepend-icon="mdi-inbox-arrow-down"
          variant="tonal"
          :loading="isBusy('inbox')"
          @click="loadInbox()"
        >
          {{ tm('actions.refreshInbox') }}
        </v-btn>
      </v-col>
    </v-row>

    <v-alert type="info" variant="tonal" class="mb-4">
      {{ tm('providerHint') }}
    </v-alert>

    <v-alert
      v-if="durabilityAlert"
      :type="durabilityAlert.type"
      variant="tonal"
      class="mb-4"
      :icon="durabilityAlert.icon"
    >
      <div class="d-flex flex-column ga-3">
        <div>{{ durabilityAlert.message }}</div>
        <div
          v-if="canRecoverExpiredSession"
          class="d-flex flex-wrap ga-2"
        >
          <v-btn
            size="small"
            color="warning"
            variant="flat"
            prepend-icon="mdi-restore"
            :loading="isBusy('pickup')"
            @click="recoverExpiredSession"
          >
            {{ tm('actions.recoverExpiredSession') }}
          </v-btn>
        </div>
      </div>
    </v-alert>

    <v-card class="mb-4" variant="tonal" color="primary">
      <v-card-text>
        <v-row dense>
          <v-col cols="12" md="5">
            <div class="text-caption text-medium-emphasis">
              {{ tm('summary.sessionKey') }}
            </div>
            <div class="text-body-2 text-break">
              {{ sessionState.session_key || '-' }}
            </div>
          </v-col>
          <v-col cols="12" md="4">
            <div class="text-caption text-medium-emphasis">
              {{ tm('summary.provider') }}
            </div>
            <div class="text-body-2 text-break">
              {{ providerLabel || tm('summary.providerUnavailable') }}
            </div>
          </v-col>
          <v-col cols="12" md="3">
            <div class="text-caption text-medium-emphasis">
              {{ tm('summary.owner') }}
            </div>
            <div class="text-body-2">
              {{ sessionState.ownership?.operator_id || tm('summary.unclaimed') }}
            </div>
          </v-col>
        </v-row>
        <div class="d-flex flex-wrap ga-2 mt-3">
          <v-chip
            v-if="latestAuditEntry"
            size="small"
            color="info"
            variant="tonal"
          >
            {{ tm('summary.latestAction') }}: {{ latestAuditEntry.action }}
          </v-chip>
          <v-chip
            v-if="sessionState.capture?.conversationId"
            size="small"
            color="secondary"
            variant="tonal"
          >
            {{ tm('summary.activeConversation') }}:
            {{ sessionState.capture.conversationId }}
          </v-chip>
          <v-chip
            v-if="sessionState.umo"
            size="small"
            color="primary"
            variant="tonal"
          >
            {{ tm('summary.umo') }}:
            {{ sessionState.umo }}
          </v-chip>
          <v-chip
            v-if="sessionState.persona_id"
            size="small"
            color="info"
            variant="tonal"
          >
            {{ tm('summary.persona') }}:
            {{ sessionState.persona_id }}
            <template v-if="personaSourceLabel">
              · {{ personaSourceLabel }}
            </template>
          </v-chip>
          <v-chip
            v-if="durabilityState.isRestored"
            size="small"
            color="info"
            variant="tonal"
          >
            {{ tm('summary.restoredState') }}
          </v-chip>
          <v-chip
            v-if="durabilityState.isExpiring"
            size="small"
            color="warning"
            variant="tonal"
          >
            {{ tm('summary.expiringSoon', { minutes: durationMinutesRemaining || '-' }) }}
          </v-chip>
        </div>
        <div
          v-if="sessionState.umo"
          class="d-flex flex-wrap align-center ga-2 mt-3 text-caption text-medium-emphasis"
        >
          <span>{{ tm('summary.sessionManagementHint') }}</span>
          <v-btn
            size="small"
            variant="text"
            color="primary"
            prepend-icon="mdi-tune-variant"
            to="/session-management"
          >
            {{ tm('summary.openSessionManagement') }}
          </v-btn>
        </div>
      </v-card-text>
    </v-card>

    <v-alert
      v-if="lastError"
      :type="errorAlertType"
      variant="tonal"
      class="mb-4"
      closable
      @click:close="clearError"
    >
      <div class="d-flex flex-column ga-3">
        <div>{{ lastError }}</div>
        <div v-if="lastErrorHint" class="text-caption text-medium-emphasis">
          {{ lastErrorHint }}
        </div>
        <div class="d-flex flex-wrap ga-2">
          <v-chip
            v-if="lastErrorMeta?.details?.reason"
            size="small"
            color="warning"
            variant="tonal"
          >
            {{ tm('summary.errorReason') }}: {{ lastErrorMeta.details.reason }}
          </v-chip>
          <v-chip
            v-if="lastErrorMeta?.requestId"
            size="small"
            color="info"
            variant="tonal"
          >
            {{ tm('worker.requestId') }}: {{ lastErrorMeta.requestId }}
          </v-chip>
        </div>
        <div
          v-if="canRecoverStaleContext || canRetryLastAction"
          class="d-flex flex-wrap ga-2"
        >
          <v-btn
            v-if="canRecoverStaleContext"
            size="small"
            color="warning"
            variant="flat"
            prepend-icon="mdi-refresh-circle"
            :loading="isBusy('capture') || isBusy('draft')"
            @click="recoverFromStaleContext"
          >
            {{ tm('actions.recoverStaleContext') }}
          </v-btn>
          <v-btn
            v-if="canRecoverExpiredSession && !canRecoverStaleContext"
            size="small"
            color="warning"
            variant="flat"
            prepend-icon="mdi-restore"
            :loading="isBusy('pickup')"
            @click="recoverExpiredSession"
          >
            {{ tm('actions.recoverExpiredSession') }}
          </v-btn>
          <v-btn
            v-if="canRetryLastAction"
            size="small"
            color="secondary"
            variant="tonal"
            prepend-icon="mdi-refresh"
            :loading="Boolean(busyAction)"
            @click="retryLastRecoverableAction"
          >
            {{ tm('actions.retry') }}
          </v-btn>
        </div>
      </div>
    </v-alert>

    <v-row dense>
      <v-col cols="12" lg="4">
        <v-card class="h-100" variant="outlined">
          <v-card-title class="d-flex align-center justify-space-between flex-wrap ga-3">
            <div>
              <div class="text-h5">{{ tm('inbox.title') }}</div>
              <div class="text-caption text-medium-emphasis">
                {{ tm('inbox.help') }}
              </div>
            </div>
            <v-text-field
              v-model.number="inboxLimit"
              type="number"
              min="1"
              max="50"
              hide-details
              density="compact"
              variant="solo-filled"
              class="wecom-inbox-limit"
              :label="tm('inbox.limit')"
            />
          </v-card-title>
          <v-divider />
          <v-list v-if="inboxEntries.length" lines="two">
            <v-list-item
              v-for="entry in inboxEntries"
              :key="`${entry.index}-${entry.target || entry.conversationId}`"
            >
              <template #prepend>
                <v-avatar color="primary" variant="tonal" size="32">
                  {{ entry.index }}
                </v-avatar>
              </template>
              <v-list-item-title>{{ entry.primaryText }}</v-list-item-title>
              <v-list-item-subtitle>
                {{ tm('inbox.idLabel') }}: {{ entry.conversationId || '-' }}
              </v-list-item-subtitle>
              <template #append>
                <div class="d-flex flex-wrap justify-end ga-2">
                  <v-btn
                    size="small"
                    variant="text"
                    color="info"
                    :disabled="!entry.target"
                    :loading="isBusy('peek')"
                    @click="peekConversation(entry.target)"
                  >
                    {{ tm('actions.peek') }}
                  </v-btn>
                  <v-btn
                    size="small"
                    variant="text"
                    color="secondary"
                    :disabled="!entry.target"
                    :loading="isBusy('capture')"
                    @click="captureConversation(entry.target)"
                  >
                    {{ tm('actions.capture') }}
                  </v-btn>
                  <v-btn
                    size="small"
                    variant="tonal"
                    color="primary"
                    :disabled="!entry.target"
                    :loading="isBusy('pickup')"
                    @click="pickupConversation(entry.target)"
                  >
                    {{ tm('actions.pickup') }}
                  </v-btn>
                </div>
              </template>
            </v-list-item>
          </v-list>
          <v-card-text v-else class="text-medium-emphasis">
            {{ tm('inbox.empty') }}
          </v-card-text>
        </v-card>
      </v-col>

      <v-col cols="12" lg="8">
        <v-card class="mb-4" variant="outlined">
          <v-card-title class="d-flex align-center justify-space-between flex-wrap ga-3">
            <div>
              <div class="text-h5">{{ tm('context.title') }}</div>
              <div class="text-caption text-medium-emphasis">
                {{ tm('context.sessionKey') }}: {{ sessionState.session_key || '-' }}
              </div>
            </div>
            <v-chip
              v-if="activeContext"
              :color="activeContext.mode === 'preview' ? 'info' : 'success'"
              variant="tonal"
            >
              {{
                activeContext.mode === 'preview'
                  ? tm('context.previewBadge')
                  : tm('context.captureBadge')
              }}
            </v-chip>
          </v-card-title>
          <v-divider />
          <v-card-text v-if="activeContext">
            <v-row dense class="mb-3">
              <v-col cols="12" md="4">
                <div class="text-caption text-medium-emphasis">
                  {{ tm('context.conversationId') }}
                </div>
                <div class="text-body-1">{{ activeContext.conversationId || '-' }}</div>
              </v-col>
              <v-col cols="12" md="4">
                <div class="text-caption text-medium-emphasis">
                  {{ tm('context.contextToken') }}
                </div>
                <div class="text-body-1">{{ activeContext.contextToken || '-' }}</div>
              </v-col>
              <v-col cols="12" md="4">
                <div class="text-caption text-medium-emphasis">
                  {{ tm('context.capturedAt') }}
                </div>
                <div class="text-body-1">{{ activeContext.capturedAt || '-' }}</div>
              </v-col>
            </v-row>

            <div class="text-subtitle-1 font-weight-medium mb-2">
              {{ tm('messages.title') }}
            </div>
            <v-list
              v-if="activeContext.recentMessages.length"
              class="wecom-message-list"
              lines="two"
            >
              <v-list-item
                v-for="(message, index) in activeContext.recentMessages"
                :key="`${message.role || 'unknown'}-${index}`"
              >
                <template #prepend>
                  <v-chip size="small" variant="tonal" color="primary">
                    {{ formatMessageRole(message.role) }}
                  </v-chip>
                </template>
                <v-list-item-title class="text-wrap">
                  {{ formatMessageText(message) }}
                </v-list-item-title>
              </v-list-item>
            </v-list>
            <div v-else class="text-medium-emphasis">
              {{ tm('messages.empty') }}
            </div>
          </v-card-text>
          <v-card-text v-else class="text-medium-emphasis">
            {{ tm('context.empty') }}
          </v-card-text>
        </v-card>

        <v-card class="mb-4" variant="outlined">
          <v-card-title class="d-flex align-center justify-space-between flex-wrap ga-3">
            <div>
              <div class="text-h5">{{ tm('draft.title') }}</div>
              <div class="text-caption text-medium-emphasis">
                {{ tm('draft.syncHint') }}
              </div>
            </div>
            <div class="d-flex flex-wrap ga-2">
              <v-btn
                color="primary"
                variant="tonal"
                prepend-icon="mdi-text-box-edit-outline"
                :loading="isBusy('draft')"
                @click="draftReply()"
              >
                {{ tm('actions.draft') }}
              </v-btn>
              <v-btn
                color="secondary"
                variant="tonal"
                prepend-icon="mdi-content-save-outline"
                :disabled="!hasPendingDraft"
                :loading="isBusy('edit')"
                @click="saveDraftEdit()"
              >
                {{ tm('actions.saveDraft') }}
              </v-btn>
              <v-btn
                color="success"
                variant="flat"
                prepend-icon="mdi-send"
                :disabled="!hasPendingDraft"
                :loading="isBusy('send')"
                @click="requestSendConfirmation"
              >
                {{ tm('actions.send') }}
              </v-btn>
              <v-btn
                color="error"
                variant="text"
                prepend-icon="mdi-delete-outline"
                :disabled="!hasPendingDraft"
                :loading="isBusy('discard')"
                @click="discardDraft()"
              >
                {{ tm('actions.discard') }}
              </v-btn>
            </div>
          </v-card-title>
          <v-divider />
          <v-card-text>
            <v-text-field
              v-model="operatorInstruction"
              :label="tm('draft.operatorInstruction')"
              :hint="tm('draft.operatorInstructionHint')"
              persistent-hint
              variant="solo-filled"
              flat
              class="mb-4"
            />
            <v-textarea
              v-model="draftText"
              :label="tm('draft.editorLabel')"
              auto-grow
              min-rows="6"
              max-rows="14"
              variant="outlined"
              :placeholder="tm('draft.empty')"
            />
          </v-card-text>
        </v-card>

        <v-card class="mb-4" variant="outlined">
          <v-card-title class="d-flex align-center justify-space-between flex-wrap ga-3">
            <div>
              <div class="text-h5">{{ tm('audit.title') }}</div>
              <div class="text-caption text-medium-emphasis">
                {{ tm('audit.help') }}
              </div>
            </div>
            <v-chip
              v-if="sessionState.ownership?.operator_id"
              color="warning"
              variant="tonal"
            >
              {{ tm('audit.ownerBadge') }}: {{ sessionState.ownership.operator_id }}
            </v-chip>
          </v-card-title>
          <v-divider />
          <v-list v-if="recentAuditEntries.length" lines="two">
            <v-list-item
              v-for="(entry, index) in recentAuditEntries"
              :key="`${entry.action || 'unknown'}-${entry.at || index}`"
            >
              <template #prepend>
                <v-avatar color="info" variant="tonal" size="32">
                  {{ index + 1 }}
                </v-avatar>
              </template>
              <v-list-item-title>
                {{ entry.action || '-' }}
              </v-list-item-title>
              <v-list-item-subtitle>
                {{ tm('audit.by') }} {{ entry.operator_id || '-' }} ·
                {{ entry.conversation_id || '-' }}
              </v-list-item-subtitle>
              <template #append>
                <div class="text-caption text-medium-emphasis">
                  {{ entry.at || '-' }}
                </div>
              </template>
            </v-list-item>
          </v-list>
          <v-card-text v-else class="text-medium-emphasis">
            {{ tm('audit.empty') }}
          </v-card-text>
        </v-card>

        <v-card variant="outlined">
          <v-card-title class="text-h5">
            {{ tm('worker.title') }}
          </v-card-title>
          <v-divider />
          <v-card-text v-if="lastAction || lastWorkerPayload">
            <div class="d-flex flex-wrap ga-2 mb-3">
              <v-chip v-if="lastAction" color="primary" variant="tonal">
                {{ tm('worker.action') }}: {{ lastAction }}
              </v-chip>
              <v-chip
                v-if="lastWorkerPayload?.requestId"
                color="info"
                variant="tonal"
              >
                {{ tm('worker.requestId') }}: {{ lastWorkerPayload.requestId }}
              </v-chip>
              <v-chip
                v-if="lastWorkerPayload?.status"
                color="success"
                variant="tonal"
              >
                {{ tm('worker.status') }}: {{ lastWorkerPayload.status }}
              </v-chip>
            </div>
            <pre class="wecom-worker-json">{{ formattedWorkerPayload }}</pre>
          </v-card-text>
          <v-card-text v-else class="text-medium-emphasis">
            {{ tm('worker.empty') }}
          </v-card-text>
        </v-card>
      </v-col>
    </v-row>

    <v-dialog v-model="sendConfirmDialog" max-width="760">
      <v-card>
        <v-card-title class="text-h5">
          {{ tm('confirm.title') }}
        </v-card-title>
        <v-divider />
        <v-card-text>
          <p class="text-body-1 mb-4">
            {{ tm('confirm.help') }}
          </p>

          <v-row dense class="mb-3">
            <v-col cols="12" md="6">
              <div class="text-caption text-medium-emphasis">
                {{ tm('confirm.conversationId') }}
              </div>
              <div class="text-body-2">{{ sendConfirmation.conversationId || '-' }}</div>
            </v-col>
            <v-col cols="12" md="6">
              <div class="text-caption text-medium-emphasis">
                {{ tm('confirm.provider') }}
              </div>
              <div class="text-body-2">{{ sendConfirmation.providerLabel || '-' }}</div>
            </v-col>
            <v-col cols="12" md="6">
              <div class="text-caption text-medium-emphasis">
                {{ tm('confirm.sessionKey') }}
              </div>
              <div class="text-body-2 text-break">
                {{ sendConfirmation.sessionKey || '-' }}
              </div>
            </v-col>
            <v-col cols="12" md="6">
              <div class="text-caption text-medium-emphasis">
                {{ tm('confirm.owner') }}
              </div>
              <div class="text-body-2">
                {{ sendConfirmation.ownershipOperatorId || tm('summary.unclaimed') }}
              </div>
            </v-col>
          </v-row>

          <v-alert
            v-if="sendConfirmation.hasUnsavedChanges"
            type="warning"
            variant="tonal"
            class="mb-4"
          >
            {{ tm('confirm.unsavedChanges') }}
          </v-alert>

          <div class="text-caption text-medium-emphasis mb-2">
            {{ tm('confirm.previewLabel') }}
          </div>
          <v-sheet rounded border class="pa-3 bg-grey-lighten-5">
            <div class="text-body-2 text-pre-wrap">
              {{ sendConfirmation.draftPreview || tm('draft.empty') }}
            </div>
          </v-sheet>
        </v-card-text>
        <v-card-actions class="px-4 pb-4">
          <v-spacer />
          <v-btn variant="text" @click="sendConfirmDialog = false">
            {{ tm('confirm.cancel') }}
          </v-btn>
          <v-btn
            color="success"
            variant="flat"
            prepend-icon="mdi-send"
            :loading="isBusy('send')"
            @click="sendDraft"
          >
            {{ tm('confirm.confirmSend') }}
          </v-btn>
        </v-card-actions>
      </v-card>
    </v-dialog>

    <v-snackbar v-model="snackbar.show" :color="snackbar.color" :timeout="2500">
      {{ snackbar.message }}
    </v-snackbar>
  </div>
</template>

<style scoped>
.wecom-semi-auto-page {
  padding: 8px;
}

.wecom-inbox-limit {
  max-width: 140px;
}

.wecom-message-list {
  background: transparent;
  border: 1px solid rgba(99, 102, 241, 0.12);
  border-radius: 12px;
}

.wecom-worker-json {
  margin: 0;
  padding: 16px;
  white-space: pre-wrap;
  word-break: break-word;
  border-radius: 12px;
  background: rgba(15, 23, 42, 0.04);
  font-size: 12px;
  line-height: 1.5;
}
</style>

import axios from 'axios';
import { parseNDJSONStream } from './ndjson';
import { logger } from './utils/logger';

/**
 * Note on security: AUTH_VALUE is read from import.meta.env.VITE_MEERO_API_KEY.
 * In client browser builds, this value is bundled into JavaScript and sent in HTTP headers.
 * This is intended strictly for local-first desktop deployments.
 */
export const API_URL = typeof window !== 'undefined' && window.location.pathname.startsWith('/ui/') ? window.location.origin : (import.meta.env.VITE_API_URL || 'http://127.0.0.1:8000');
export const AUTH_VALUE = import.meta.env.VITE_MEERO_API_KEY || '';
const authHeaders = AUTH_VALUE ? { 'x-meero-api-key': AUTH_VALUE } : {};

export const API_TIMEOUTS = Object.freeze({
  health: 3_000,
  command: 45_000,
  voice: 120_000,
});

export const apiClient = axios.create({
  baseURL: API_URL,
  headers: authHeaders,
  withCredentials: true,
});

export class ApiError extends Error {
  constructor(message, { status = null, detail = null, code = 'unknown', reachable = true, retryable = false, cause = null } = {}) {
    super(message, { cause });
    this.name = code === 'cancelled' ? 'AbortError' : 'ApiError';
    this.status = status;
    this.detail = detail;
    this.code = code;
    this.reachable = reachable;
    this.retryable = retryable;
  }
}

const backendDetail = (data) => {
  const detail = data?.detail;
  if (typeof detail === 'string') return { detail, code: data?.code || null };
  if (detail && typeof detail === 'object') {
    return { detail: detail.message || detail.detail || JSON.stringify(detail), code: detail.code || data?.code || null };
  }
  return { detail: null, code: data?.code || null };
};

export const toApiError = (error, fallback = 'Request failed.') => {
  if (error instanceof ApiError) return error;
  const status = error?.response?.status ?? null;
  const reachedServer = status !== null;
  const backend = backendDetail(error?.response?.data);
  const rawCode = String(error?.code || '').toLowerCase();
  const cancelled = rawCode === 'err_canceled' || error?.name === 'AbortError';
  const timeout = rawCode === 'econnaborted' || rawCode === 'etimedout';
  const code = cancelled ? 'cancelled' : timeout ? 'timeout' : backend.code || (reachedServer ? `http_${status}` : 'offline');
  const message = backend.detail || (cancelled ? 'Request cancelled.' : timeout ? 'Request timed out.' : fallback);
  return new ApiError(message, {
    status,
    detail: backend.detail,
    code,
    reachable: reachedServer,
    retryable: !cancelled && (!reachedServer || status === 429 || status >= 500),
    cause: error,
  });
};

const errorFromResponse = async (response, fallback) => {
  let data = null;
  try { data = await response.json(); } catch { /* response need not be JSON */ }
  const backend = backendDetail(data);
  return new ApiError(backend.detail || fallback, {
    status: response.status,
    detail: backend.detail,
    code: backend.code || `http_${response.status}`,
    reachable: true,
    retryable: response.status === 429 || response.status >= 500,
  });
};

export const createCommandId = () => {
  if (globalThis.crypto?.randomUUID) return globalThis.crypto.randomUUID();
  return `${Date.now()}-${Math.random().toString(36).slice(2)}`;
};

const getSessionId = () => {
  if (typeof window === 'undefined') return 'default';
  const key = 'meero.session_id';
  let sessionId = window.sessionStorage.getItem(key);
  if (!sessionId) {
    sessionId = createCommandId();
    window.sessionStorage.setItem(key, sessionId);
  }
  return sessionId;
};

const isBackendUnavailableError = (error) => {
  const message = String(error?.message || '').toLowerCase();
  const code = String(error?.code || '').toLowerCase();
  return (
    message.includes('network error') ||
    message.includes('connection refused') ||
    message.includes('connection reset') ||
    code === 'err_network' ||
    code === 'econnrefused' ||
    code === 'econnreset'
  );
};

const notifyServerReachable = (reachable) => {
  if (typeof window === 'undefined') return;
  window.dispatchEvent(new CustomEvent('meero:server-reachable', { detail: { reachable } }));
};

const notifyAuthRequired = (required) => {
  if (typeof window === 'undefined') return;
  window.dispatchEvent(new CustomEvent('meero:auth-required', { detail: { required } }));
};

const csrfToken = () => typeof window === 'undefined'
  ? ''
  : window.sessionStorage.getItem('meero.csrf_token') || '';

const withCsrf = (options = {}) => {
  const token = csrfToken();
  return token ? { ...options, headers: { ...options.headers, 'x-csrf-token': token } } : options;
};

const fetchAuthHeaders = (headers = {}) => {
  const token = csrfToken();
  return token ? { ...headers, 'x-csrf-token': token } : headers;
};

export const login = async (password) => {
  try {
    const response = await apiClient.post('/auth/login', { password }, { timeout: API_TIMEOUTS.health });
    if (response.data?.csrf_token && typeof window !== 'undefined') {
      window.sessionStorage.setItem('meero.csrf_token', response.data.csrf_token);
    }
    notifyServerReachable(true);
    notifyAuthRequired(false);
    return response.data;
  } catch (error) {
    const apiError = toApiError(error, 'Login failed.');
    notifyServerReachable(apiError.reachable);
    throw apiError;
  }
};

export const getAuthSession = async () => {
  try {
    const response = await apiClient.get('/auth/session', { timeout: API_TIMEOUTS.health });
    notifyServerReachable(true);
    notifyAuthRequired(false);
    return response.data;
  } catch (error) {
    const apiError = toApiError(error, 'Session check failed.');
    if (apiError.status === 401) notifyAuthRequired(true);
    notifyServerReachable(apiError.reachable);
    throw apiError;
  }
};

export const logout = async () => {
  try {
    const response = await apiClient.post('/auth/logout', {}, withCsrf({ timeout: API_TIMEOUTS.health }));
    return response.data;
  } finally {
    if (typeof window !== 'undefined') window.sessionStorage.removeItem('meero.csrf_token');
  }
};

export const sendCommand = async (command, options = {}) => {
  try {
    const response = await apiClient.post('/command', {
      command,
      mode: options.mode || 'voice',
      command_id: options.commandId || createCommandId(),
      session_id: options.sessionId || getSessionId(),
      approval_token: options.approvalToken || null,
    }, withCsrf({ timeout: API_TIMEOUTS.command, signal: options.signal }));
    notifyServerReachable(true);
    logger.log("[API] /command completed");
    return response.data;
  } catch (error) {
    logger.error("command_request_failed");
    const apiError = toApiError(error, 'Command request failed.');
    if (apiError.status === 401) notifyAuthRequired(true);
    notifyServerReachable(apiError.reachable);
    throw apiError;
  }
};

export const streamCommand = async (command, options = {}, onEvent) => {
  const response = await fetch(`${API_URL}/command/stream`, {
    method: 'POST',
    headers: fetchAuthHeaders({
      'Content-Type': 'application/json',
      ...authHeaders,
    }),
    body: JSON.stringify({
      command,
      mode: options.mode || 'voice',
      command_id: options.commandId || createCommandId(),
      session_id: options.sessionId || getSessionId(),
      approval_token: options.approvalToken || null,
    }),
    credentials: 'include',
    signal: options.signal,
  });

  if (!response.ok) {
    notifyServerReachable(true);
    if (response.status === 401) notifyAuthRequired(true);
    throw await errorFromResponse(response, 'Command request failed.');
  }
  notifyServerReachable(true);

  await parseNDJSONStream(response.body, onEvent, { inactivityMs: options.inactivityMs || 45_000 });
};

export const sendVoiceCommand = async (audio, options = {}) => {
  const form = new FormData();
  form.append('audio', audio, 'command.wav');
  form.append('synthesize', String(options.synthesize ?? true));
  form.append('command_id', options.commandId || createCommandId());
  form.append('session_id', options.sessionId || getSessionId());
  if (options.approvalToken) form.append('approval_token', options.approvalToken);
  try {
    const requestOptions = withCsrf({ timeout: API_TIMEOUTS.voice });
    if (options.signal) requestOptions.signal = options.signal;
    const response = await apiClient.post('/voice-command', form, requestOptions);
    notifyServerReachable(true);
    return response.data;
  } catch (error) {
    logger.error("voice_request_failed");
    const apiError = toApiError(error, 'Local voice processing failed.');
    if (apiError.status === 401) notifyAuthRequired(true);
    notifyServerReachable(apiError.reachable);
    throw apiError;
  }
};

export const streamVoiceCommand = async (audio, options = {}, onEvent) => {
  const form = new FormData();
  form.append('audio', audio, 'command.wav');
  form.append('synthesize', String(options.synthesize ?? true));
  form.append('audio_mode', options.audioMode || 'chunked');
  if (options.fastAck) form.append('fast_ack', 'true');
  form.append('command_id', options.commandId || createCommandId());
  form.append('session_id', options.sessionId || getSessionId());
  if (options.approvalToken) form.append('approval_token', options.approvalToken);

  const headers = fetchAuthHeaders({ ...authHeaders });

  const response = await fetch(`${API_URL}/voice-command/stream`, {
    method: 'POST',
    headers,
    body: form,
    credentials: 'include',
    signal: options.signal,
  });

  if (!response.ok) {
    notifyServerReachable(true);
    if (response.status === 401) notifyAuthRequired(true);
    throw await errorFromResponse(response, 'Failed to stream voice command.');
  }
  notifyServerReachable(true);

  await parseNDJSONStream(response.body, onEvent, { inactivityMs: options.inactivityMs || 30_000 });
};

export const detectLocalWakeWord = async (audio, options = {}) => {
  const form = new FormData();
  form.append('audio', audio, 'wake.wav');
  const response = await fetch(`${API_URL}/voice/wake-word`, {
    method: 'POST',
    headers: fetchAuthHeaders({ ...authHeaders }),
    body: form,
    credentials: 'include',
    signal: options.signal,
  });
  if (!response.ok) {
    notifyServerReachable(true);
    if (response.status === 401) notifyAuthRequired(true);
    throw await errorFromResponse(response, 'Wake detection failed.');
  }
  notifyServerReachable(true);
  return response.json();
};

export const cancelVoiceTurn = async (commandId, options = {}) => {
  if (!commandId) return false;
  const response = await fetch(`${API_URL}/voice-turns/${encodeURIComponent(commandId)}/cancel`, {
    method: 'POST',
    headers: fetchAuthHeaders({ 'Content-Type': 'application/json', ...authHeaders }),
    body: JSON.stringify({ session_id: options.sessionId || getSessionId() }),
    credentials: 'include',
    signal: options.signal,
  });
  if (response.status === 404) return false;
  if (!response.ok) throw await errorFromResponse(response, 'Voice cancellation failed.');
  return true;
};

export const streamVoiceSynthesis = async (text, onEvent, options = {}) => {
  const response = await fetch(`${API_URL}/voice/synthesize/stream`, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      ...fetchAuthHeaders(authHeaders),
    },
    credentials: 'include',
    signal: options.signal,
    body: JSON.stringify({
      text,
      audio_mode: options.audioMode || 'chunked',
      fast_ack: Boolean(options.fastAck),
    }),
  });

  if (!response.ok) {
    if (response.status === 401) notifyAuthRequired(true);
    throw await errorFromResponse(response, 'Failed to stream synthesis.');
  }
  await parseNDJSONStream(response.body, onEvent, { inactivityMs: options.inactivityMs || 30_000 });
};

export const getHealth = async () => {
  try {
    const response = await apiClient.get('/debug/health', { timeout: API_TIMEOUTS.health });
    notifyServerReachable(true);
    return { ...response.data, detailed: true };
  } catch (debugError) {
    if (!isBackendUnavailableError(debugError)) {
      logger.log("debug_health_unavailable");
    }
    try {
      const response = await apiClient.get('/health', { timeout: API_TIMEOUTS.health });
      notifyServerReachable(true);
      return { ...response.data, detailed: false };
    } catch (error) {
      if (!isBackendUnavailableError(error)) {
        logger.error("health_request_failed");
      }
      notifyServerReachable(!isBackendUnavailableError(error));
      return null;
    }
  }
};

export const getSettings = async () => {
  try {
    const response = await apiClient.get('/settings', { timeout: API_TIMEOUTS.health });
    notifyServerReachable(true);
    return response.data;
  } catch (error) {
    if (!isBackendUnavailableError(error)) {
      logger.error("settings_request_failed");
    }
    notifyServerReachable(!isBackendUnavailableError(error));
    return {};
  }
};

export const getModelStatus = async () => {
  try {
    const response = await apiClient.get('/model/status', { timeout: API_TIMEOUTS.health });
    notifyServerReachable(true);
    notifyAuthRequired(false);
    return response.data;
  } catch (error) {
    if (error?.response?.status === 401) {
      notifyAuthRequired(true);
    }
    if (!isBackendUnavailableError(error)) {
      logger.error("model_status_request_failed");
    }
    notifyServerReachable(!isBackendUnavailableError(error));
    return null;
  }
};

export const saveSettings = async (settings) => {
  try {
    const response = await apiClient.post('/settings', settings, withCsrf({ timeout: API_TIMEOUTS.command }));
    notifyServerReachable(true);
    return response.data;
  } catch (error) {
    if (!isBackendUnavailableError(error)) {
      logger.error("settings_save_failed");
    }
    notifyServerReachable(!isBackendUnavailableError(error));
    return { status: "error" };
  }
};

export const exportMemory = async (options = {}) => {
  try {
    const sessionId = options.sessionId || getSessionId();
    const response = await apiClient.get('/memory', {
      params: { session_id: sessionId },
      timeout: API_TIMEOUTS.command,
    });
    return response.data;
  } catch {
    logger.error("memory_export_failed");
    return null;
  }
};

export const clearMemory = async (options = {}) => {
  try {
    const sessionId = options.sessionId || getSessionId();
    const response = await apiClient.delete(
      '/memory',
      withCsrf({
        params: { session_id: sessionId },
        timeout: API_TIMEOUTS.command,
      }),
    );
    return response.data;
  } catch {
    logger.error("memory_clear_failed");
    return { status: "error" };
  }
};

export const getGovernanceSummary = async () => {
  try {
    const response = await apiClient.get('/governance/summary', {
      timeout: API_TIMEOUTS.health,
    });
    notifyServerReachable(true);
    return response.data;
  } catch (error) {
    if (error?.response?.status === 401) {
      notifyAuthRequired(true);
    }
    return null;
  }
};

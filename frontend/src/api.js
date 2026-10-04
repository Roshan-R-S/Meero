import axios from 'axios';
import { logger } from './utils/logger';

/**
 * Note on security: AUTH_VALUE is read from import.meta.env.VITE_MEERO_API_KEY.
 * In client browser builds, this value is bundled into JavaScript and sent in HTTP headers.
 * This is intended strictly for local-first desktop deployments.
 */
export const API_URL = import.meta.env.VITE_API_URL || 'http://localhost:8000';
export const AUTH_VALUE = import.meta.env.VITE_MEERO_API_KEY || '';

// Global timeout to protect UI from indefinite backend stalls
if (axios?.defaults) {
  axios.defaults.timeout = 10000;
}

const authHeaders = AUTH_VALUE ? { 'x-meero-api-key': AUTH_VALUE } : {};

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

export const sendCommand = async (command, options = {}) => {
  try {
    const response = await axios.post(`${API_URL}/command`, {
      command,
      mode: options.mode || 'voice',
      command_id: options.commandId || createCommandId(),
      session_id: options.sessionId || getSessionId(),
      approval_token: options.approvalToken || null,
    }, { headers: authHeaders });
    notifyServerReachable(true);
    logger.log("[API] /command completed");
    return response.data;
  } catch {
    logger.error("command_request_failed");
    notifyServerReachable(false);
    return { response: "I cannot reach the server.", action_status: "failed" };
  }
};

export const sendVoiceCommand = async (audio, options = {}) => {
  const form = new FormData();
  form.append('audio', audio, 'command.wav');
  form.append('synthesize', String(options.synthesize ?? true));
  form.append('command_id', options.commandId || createCommandId());
  form.append('session_id', options.sessionId || getSessionId());
  if (options.approvalToken) form.append('approval_token', options.approvalToken);
  try {
    const requestOptions = { headers: authHeaders };
    if (options.signal) requestOptions.signal = options.signal;
    const response = await axios.post(`${API_URL}/voice-command`, form, requestOptions);
    notifyServerReachable(true);
    return response.data;
  } catch (error) {
    logger.error("voice_request_failed");
    notifyServerReachable(false);
    throw new Error(error.response?.data?.detail || "Local voice processing failed.");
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

  const headers = { ...authHeaders };

  const response = await fetch(`${API_URL}/voice-command/stream`, {
    method: 'POST',
    headers,
    body: form,
    signal: options.signal,
  });

  if (!response.ok) {
    notifyServerReachable(false);
    throw new Error(`HTTP ${response.status}: Failed to stream voice command`);
  }
  notifyServerReachable(true);

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';

  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    const lines = buffer.split('\n');
    buffer = lines.pop() || '';

    for (const line of lines) {
      const trimmed = line.trim();
      if (!trimmed) continue;
      try {
        const event = JSON.parse(trimmed);
        onEvent?.(event);
      } catch {
        logger.error('voice_stream_event_parse_failed');
      }
    }
  }

  if (buffer.trim()) {
    try {
      const event = JSON.parse(buffer.trim());
      onEvent?.(event);
    } catch {
      // ignore trailing incomplete chunk
    }
  }
};

export const detectLocalWakeWord = async (audio, options = {}) => {
  const form = new FormData();
  form.append('audio', audio, 'wake.wav');
  const response = await fetch(`${API_URL}/voice/wake-word`, {
    method: 'POST',
    headers: { ...authHeaders },
    body: form,
    signal: options.signal,
  });
  if (!response.ok) {
    notifyServerReachable(false);
    throw new Error(`HTTP ${response.status}: Wake detection failed`);
  }
  notifyServerReachable(true);
  return response.json();
};

export const cancelVoiceTurn = async (commandId, options = {}) => {
  if (!commandId) return false;
  const response = await fetch(`${API_URL}/voice-turns/${encodeURIComponent(commandId)}/cancel`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', ...authHeaders },
    body: JSON.stringify({ session_id: options.sessionId || getSessionId() }),
    signal: options.signal,
  });
  if (response.status === 404) return false;
  if (!response.ok) throw new Error(`HTTP ${response.status}: Voice cancellation failed`);
  return true;
};
export const streamVoiceSynthesis = async (text, onEvent, options = {}) => {
  const response = await fetch(`${API_URL}/voice/synthesize/stream`, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      ...authHeaders,
    },
    body: JSON.stringify({
      text,
      audio_mode: options.audioMode || 'chunked',
      fast_ack: Boolean(options.fastAck),
    }),
  });

  if (!response.ok) {
    throw new Error(`HTTP ${response.status}: Failed to stream synthesis`);
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';

  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    const lines = buffer.split('\n');
    buffer = lines.pop() || '';

    for (const line of lines) {
      const trimmed = line.trim();
      if (!trimmed) continue;
      try {
        const event = JSON.parse(trimmed);
        onEvent?.(event);
      } catch {
        logger.error('voice_stream_event_parse_failed');
      }
    }
  }
};

export const getHealth = async () => {
  try {
    const response = await axios.get(`${API_URL}/debug/health`, { headers: authHeaders });
    notifyServerReachable(true);
    return { ...response.data, detailed: true };
  } catch (debugError) {
    if (!isBackendUnavailableError(debugError)) {
      logger.log("debug_health_unavailable");
    }
    try {
      const response = await axios.get(`${API_URL}/health`);
      notifyServerReachable(true);
      return { ...response.data, detailed: false };
    } catch (error) {
      if (!isBackendUnavailableError(error)) {
        logger.error("health_request_failed");
      }
      notifyServerReachable(false);
      return null;
    }
  }
};

export const getSettings = async () => {
  try {
    const response = await axios.get(`${API_URL}/settings`, { headers: authHeaders });
    notifyServerReachable(true);
    return response.data;
  } catch (error) {
    if (!isBackendUnavailableError(error)) {
      logger.error("settings_request_failed");
    }
    notifyServerReachable(false);
    return {};
  }
};

export const getModelStatus = async () => {
  try {
    const response = await axios.get(`${API_URL}/model/status`, { headers: authHeaders });
    notifyServerReachable(true);
    return response.data;
  } catch (error) {
    if (!isBackendUnavailableError(error)) {
      logger.error("model_status_request_failed");
    }
    notifyServerReachable(false);
    return null;
  }
};

export const saveSettings = async (settings) => {
  try {
    const response = await axios.post(`${API_URL}/settings`, settings, { headers: authHeaders });
    notifyServerReachable(true);
    return response.data;
  } catch (error) {
    if (!isBackendUnavailableError(error)) {
      logger.error("settings_save_failed");
    }
    notifyServerReachable(false);
    return { status: "error" };
  }
};

export const exportMemory = async () => {
  try {
    const response = await axios.get(`${API_URL}/memory`, { headers: authHeaders });
    return response.data;
  } catch {
    logger.error("memory_export_failed");
    return null;
  }
};

export const clearMemory = async () => {
  try {
    const response = await axios.delete(`${API_URL}/memory`, { headers: authHeaders });
    return response.data;
  } catch {
    logger.error("memory_clear_failed");
    return { status: "error" };
  }
};

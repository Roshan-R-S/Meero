import { useCallback, useEffect, useRef } from "react";
import { API_URL, AUTH_VALUE, streamVoiceSynthesis } from "../api";
import { logger } from "../utils/logger";
import { AudioChunkQueue } from "./useVoicePipeline";

const FIRST_AUDIO_CHUNK_TIMEOUT_MS = 1800;

/**
 * Hook for TTS output.
 * - When localVoiceEnabled=true: streams audio from /voice/synthesize/stream.
 * - If local synthesis stalls past FIRST_AUDIO_CHUNK_TIMEOUT_MS or errors, falls back
 *   only to an explicitly local browser voice. Never replay a partially spoken reply.
 */
const useSpeechSynthesis = (setState, onComplete, voiceConfig = {}, localVoiceEnabled = false) => {
  const synth = useRef(null);
  const currentUtterance = useRef(null);
  const audioRef = useRef(null);
  const chunkQueueRef = useRef(null);
  const streamAbortRef = useRef(null);

  useEffect(() => {
    if (typeof window !== "undefined") {
      synth.current = window.speechSynthesis;
    }
  }, []);

  const _playBrowserTTS = useCallback(
    (text) => {
      if (!synth.current && typeof window !== "undefined") {
        synth.current = window.speechSynthesis;
      }
      if (!synth.current) {
        setState("idle");
        return;
      }

      if (synth.current.speaking) synth.current.cancel();

      setState("speaking");
      const utterance = new SpeechSynthesisUtterance(text);

      const voices = synth.current.getVoices?.() || [];
      const preferredVoice = voices.find((v) => v.lang?.startsWith("en") && v.localService === true);
      if (localVoiceEnabled && !preferredVoice) {
        setState("idle");
        return;
      }
      currentUtterance.current = utterance;
      if (preferredVoice) utterance.voice = preferredVoice;

      utterance.pitch = voiceConfig.pitch ?? 1.0;
      utterance.rate = voiceConfig.rate ?? 1.0;

      utterance.onerror = () => {
        if (currentUtterance.current === utterance) setState("idle");
      };
      utterance.onend = () => {
        if (currentUtterance.current !== utterance) return;
        currentUtterance.current = null;
        logger.log("[TTS] Browser speech finished -> triggering onComplete");
        setState("idle");
        if (onComplete) onComplete();
      };

      synth.current.speak(utterance);
    },
    [setState, onComplete, voiceConfig.pitch, voiceConfig.rate, localVoiceEnabled],
  );

  const _playLocalXTTS = useCallback(
    async (text) => {
      setState("speaking");
      let receivedChunk = false;

      if (streamAbortRef.current) {
        streamAbortRef.current.abort();
        streamAbortRef.current = null;
      }
      if (chunkQueueRef.current) {
        chunkQueueRef.current.stop();
        chunkQueueRef.current = null;
      }
      if (audioRef.current) {
        URL.revokeObjectURL(audioRef.current.src);
        audioRef.current.pause();
        audioRef.current = null;
      }

      const controller = new AbortController();
      streamAbortRef.current = controller;
      const hasBrowserSpeech =
        Boolean(synth.current?.getVoices?.().some((v) => v.lang?.startsWith("en") && v.localService === true));
      let firstChunkTimer = null;
      if (hasBrowserSpeech) {
        firstChunkTimer = setTimeout(() => {
          if (!receivedChunk) {
            controller.abort();
          }
        }, FIRST_AUDIO_CHUNK_TIMEOUT_MS);
      }

      try {
        const queue = new AudioChunkQueue(
          () => setState("speaking"),
          () => {
            logger.log("[TTS] XTTS playback finished -> triggering onComplete");
            setState("idle");
            if (onComplete) onComplete();
          },
        );
        chunkQueueRef.current = queue;

        await streamVoiceSynthesis(
          text,
          (event) => {
            if (streamAbortRef.current !== controller || controller.signal.aborted) return;
            if (event.type === "audio_chunk" && event.audio_base64) {
              if (!receivedChunk && firstChunkTimer) {
                clearTimeout(firstChunkTimer);
                firstChunkTimer = null;
              }
              receivedChunk = true;
              queue.enqueue(event.audio_base64, event.mime_type || "audio/wav");
            } else if (event.type === "done") {
              queue.markDone();
            } else if (event.type === "error") {
              throw new Error(event.message || "TTS stream error");
            }
          },
          { signal: controller.signal },
        );

        if (!receivedChunk) {
          throw new Error("No audio chunks received from stream");
        }
      } catch {
        if (firstChunkTimer) {
          clearTimeout(firstChunkTimer);
          firstChunkTimer = null;
        }
        if (streamAbortRef.current !== controller) return;
        if (chunkQueueRef.current) {
          chunkQueueRef.current.stop();
          chunkQueueRef.current = null;
        }
        if (receivedChunk) {
          setState("idle");
          return;
        }
        if (hasBrowserSpeech) {
          _playBrowserTTS(text);
          return;
        }
        logger.error("tts_streaming_synthesis_failed");
        try {
          const headers = { "Content-Type": "application/json" };
          if (AUTH_VALUE) headers["x-meero-api-key"] = AUTH_VALUE;
          const csrf = typeof window !== "undefined" ? window.sessionStorage.getItem("meero.csrf_token") || "" : "";
          if (csrf) headers["x-csrf-token"] = csrf;

          const res = await fetch(`${API_URL}/voice/synthesize`, {
            method: "POST",
            headers,
            credentials: "include",
            signal: controller.signal,
            body: JSON.stringify({ text }),
          });

          if (!res.ok) throw new Error(`TTS HTTP ${res.status}`);

          const blob = await res.blob();
          if (streamAbortRef.current !== controller) return;
          const url = URL.createObjectURL(blob);

          if (audioRef.current) {
            URL.revokeObjectURL(audioRef.current.src);
        audioRef.current.pause();
            audioRef.current = null;
          }

          const audio = new Audio(url);
          audioRef.current = audio;

          audio.onended = () => {
            URL.revokeObjectURL(url);
            audioRef.current = null;
            logger.log("[TTS] XTTS playback finished -> triggering onComplete");
            setState("idle");
            if (onComplete) onComplete();
          };

          audio.onerror = () => {
            URL.revokeObjectURL(url);
            audioRef.current = null;
            logger.error("tts_audio_playback_failed");
            _playBrowserTTS(text);
          };

          await audio.play();
        } catch {
          if (streamAbortRef.current !== controller) return;
          logger.error("tts_fallback_synthesis_failed");
          _playBrowserTTS(text);
        }
      }
    },
    [setState, onComplete, _playBrowserTTS],
  );

  const speak = useCallback(
    (text) => {
      if (localVoiceEnabled) {
        _playLocalXTTS(text);
      } else {
        _playBrowserTTS(text);
      }
    },
    [localVoiceEnabled, _playLocalXTTS, _playBrowserTTS],
  );

  const cancel = useCallback(() => {
    if (streamAbortRef.current) {
      streamAbortRef.current.abort();
      streamAbortRef.current = null;
    }
    currentUtterance.current = null;
    // Cancel browser TTS
    if (synth.current && synth.current.speaking) {
      synth.current.cancel();
    }
    // Cancel streamed audio queue
    if (chunkQueueRef.current) {
      chunkQueueRef.current.stop();
      chunkQueueRef.current = null;
    }
    // Cancel XTTS audio
    if (audioRef.current) {
      URL.revokeObjectURL(audioRef.current.src);
      audioRef.current.pause();
      audioRef.current = null;
    }
    setState("idle");
  }, [setState]);

  return { speak, cancel };
};

export default useSpeechSynthesis;

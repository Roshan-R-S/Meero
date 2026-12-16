import { useCallback, useEffect, useRef, useState } from "react";
import { cancelVoiceTurn, createCommandId, sendVoiceCommand, streamVoiceCommand } from "../api";
import { logger } from "../utils/logger";
import useAudioRecorder from "./useAudioRecorder";
import useVAD from "./useVAD";

export class AudioChunkQueue {
  constructor(onPlaybackStart, onPlaybackEnd) {
    this.queue = [];
    this.isPlaying = false;
    this.onPlaybackStart = onPlaybackStart;
    this.onPlaybackEnd = onPlaybackEnd;
    this.isDoneEmitted = false;
    this.currentAudio = null;
    this.currentUrl = null;
    this.currentIsObjectUrl = false;
    this.generation = 0;
    this.endNotified = false;
  }

  enqueue(audioBase64, mimeType = "audio/wav") {
    if (!audioBase64) return;
    this.queue.push({ audioBase64, mimeType });
    this._playNext();
  }

  markDone() {
    this.isDoneEmitted = true;
    this._finishIfDone();
  }

  _notifyEnd() {
    if (this.endNotified) return;
    this.endNotified = true;
    this.onPlaybackEnd?.();
  }

  _finishIfDone() {
    if (this.isDoneEmitted && !this.isPlaying && !this.currentAudio && this.queue.length === 0) {
      this._notifyEnd();
    }
  }

  _releaseCurrent({ pause = false } = {}) {
    const audio = this.currentAudio;
    if (audio) {
      audio.onended = null;
      audio.onerror = null;
      if (pause) {
        try { audio.pause(); } catch { /* Browser media cleanup is best effort. */ }
      }
    }
    if (this.currentIsObjectUrl && this.currentUrl && typeof URL !== "undefined" && typeof URL.revokeObjectURL === "function") {
      URL.revokeObjectURL(this.currentUrl);
    }
    this.currentAudio = null;
    this.currentUrl = null;
    this.currentIsObjectUrl = false;
  }

  _playNext() {
    if (this.currentAudio) return;
    if (this.queue.length === 0) {
      this.isPlaying = false;
      this._finishIfDone();
      return;
    }

    if (!this.isPlaying) {
      this.isPlaying = true;
      this.onPlaybackStart?.();
    }

    const item = this.queue.shift();
    const generation = this.generation;
    try {
      let url;
      let isObjectUrl = false;
      if (typeof URL !== "undefined" && typeof URL.createObjectURL === "function") {
        try {
          const byteChars = atob(item.audioBase64);
          const byteNumbers = new Uint8Array(byteChars.length);
          for (let index = 0; index < byteChars.length; index += 1) {
            byteNumbers[index] = byteChars.charCodeAt(index);
          }
          const blob = new Blob([byteNumbers], { type: item.mimeType || "audio/wav" });
          url = URL.createObjectURL(blob);
          isObjectUrl = true;
        } catch {
          url = `data:${item.mimeType || "audio/wav"};base64,${item.audioBase64}`;
        }
      } else {
        url = `data:${item.mimeType || "audio/wav"};base64,${item.audioBase64}`;
      }

      const audio = new Audio(url);
      this.currentAudio = audio;
      this.currentUrl = url;
      this.currentIsObjectUrl = isObjectUrl;
      const continuePlayback = () => {
        if (generation !== this.generation || audio !== this.currentAudio) return;
        this._releaseCurrent();
        this._playNext();
      };
      audio.onended = continuePlayback;
      audio.onerror = () => {
        logger.error("audio_playback_error");
        continuePlayback();
      };
      audio.play().catch(() => {
        logger.error("audio_playback_rejected");
        continuePlayback();
      });
    } catch {
      logger.error("audio_playback_setup_failed");
      this._releaseCurrent();
      this._playNext();
    }
  }

  stop() {
    this.generation += 1;
    this.queue = [];
    this.isPlaying = false;
    this.isDoneEmitted = true;
    this._releaseCurrent({ pause: true });
    this._notifyEnd();
  }
}

export default function useVoicePipeline({ onResult, approvalToken, setState, onPartial }) {
  const recorder = useAudioRecorder();
  const { vadReady, startVAD, stopVAD, processAudioChunk } = useVAD();
  const [processing, setProcessing] = useState(false);
  const [error, setError] = useState("");
  const resultRef = useRef(onResult);
  const partialRef = useRef(onPartial);
  const abortControllerRef = useRef(null);
  const audioQueueRef = useRef(null);
  const activeCommandIdRef = useRef(null);
  const turnEpochRef = useRef(0);

  useEffect(() => { resultRef.current = onResult; }, [onResult]);
  useEffect(() => { partialRef.current = onPartial; }, [onPartial]);
  useEffect(() => () => {
    abortControllerRef.current?.abort();
    audioQueueRef.current?.stop();
  }, []);

  const finishTurn = useCallback((epoch) => {
    if (epoch !== turnEpochRef.current) return;
    activeCommandIdRef.current = null;
    setState?.("idle");
  }, [setState]);

  const cancelTurn = useCallback(async ({ cancelRecording = true } = {}) => {
    const commandId = activeCommandIdRef.current;
    turnEpochRef.current += 1;
    abortControllerRef.current?.abort();
    abortControllerRef.current = null;
    audioQueueRef.current?.stop();
    audioQueueRef.current = null;
    activeCommandIdRef.current = null;
    stopVAD();
    if (cancelRecording && recorder.recording) {
      await recorder.cancelRecording();
    }
    setProcessing(false);
    setState?.("idle");
    if (commandId) {
      void cancelVoiceTurn(commandId).catch(() => {
        // The turn may already have finished; local playback has still stopped.
        logger.log("voice_turn_cancel_unavailable");
      });
    }
  }, [recorder, setState, stopVAD]);

  const submitAudio = useCallback(async (audio) => {
    setState?.("processing");
    stopVAD();
    const commandId = createCommandId();
    const epoch = turnEpochRef.current + 1;
    turnEpochRef.current = epoch;
    const controller = new AbortController();
    abortControllerRef.current?.abort();
    abortControllerRef.current = controller;
    activeCommandIdRef.current = commandId;
    audioQueueRef.current?.stop();

    const queue = new AudioChunkQueue(
      () => { if (epoch === turnEpochRef.current) setState?.("speaking"); },
      () => finishTurn(epoch),
    );
    audioQueueRef.current = queue;

    if (typeof streamVoiceCommand === "function") {
      let streamHandled = false;
      try {
        let currentTranscript = "";
        await streamVoiceCommand(
          audio,
          { approvalToken, commandId, audioMode: "chunked", fastAck: false, signal: controller.signal },
          async (event) => {
            if (epoch !== turnEpochRef.current || controller.signal.aborted) return;
            streamHandled = true;
            if (event.type === "transcript") {
              currentTranscript = event.text || "";
            } else if (event.type === "text_delta") {
              partialRef.current?.(event.text || "");
            } else if (event.type === "text_final") {
              const finalOutcome = {
                transcript: event.transcript || currentTranscript || "",
                response: event.response,
                action_status: event.action_status,
                sentiment: event.sentiment,
                command_id: event.command_id || commandId,
                approval_token: event.approval_token,
                suggested_action: event.suggested_action || null,
                metadata: event.metadata || {},
                streaming: true,
              };
              await resultRef.current?.(finalOutcome);
            } else if (event.type === "audio_chunk") {
              queue.enqueue(event.audio_base64, event.mime_type);
            } else if (event.type === "done") {
              queue.markDone();
            } else if (event.type === "error") {
              logger.error("voice_stream_event_failed");
              setError(event.message || "Voice stream error");
              queue.markDone();
            }
          },
        );
        if (streamHandled || controller.signal.aborted) return;
      } catch (voiceError) {
        if (streamHandled || controller.signal.aborted || voiceError?.name === "AbortError") return;
        logger.error("voice_stream_connection_failed");
      }
    }

    if (controller.signal.aborted || epoch !== turnEpochRef.current) return;
    try {
      const result = await sendVoiceCommand(audio, { approvalToken, commandId, signal: controller.signal });
      if (controller.signal.aborted || epoch !== turnEpochRef.current) return;
      await resultRef.current?.(result);
      if (result.audio_base64) {
        queue.enqueue(result.audio_base64, result.audio_mime_type);
        queue.markDone();
      } else {
        finishTurn(epoch);
      }
    } catch (voiceError) {
      if (controller.signal.aborted || voiceError?.name === "AbortError") return;
      setError(voiceError?.message || "Local voice processing failed.");
      finishTurn(epoch);
    } finally {
      if (abortControllerRef.current === controller) abortControllerRef.current = null;
    }
  }, [approvalToken, finishTurn, setState, stopVAD]);

  const startListening = useCallback(async () => {
    setError("");
    try {
      if (recorder.recording) return;
      await cancelTurn({ cancelRecording: false });
      setState?.("listening");
      const startResult = await startVAD();
      const isVadReady = Boolean(startResult ?? vadReady);
      await recorder.startRecording({
        onStop: async (audio) => {
          setProcessing(true);
          try {
            await submitAudio(audio);
          } finally {
            setProcessing(false);
          }
        },
        processAudioChunk: isVadReady ? processAudioChunk : undefined,
      });
    } catch (voiceError) {
      setError(voiceError?.message || "Local voice processing failed.");
      setState?.("idle");
    }
  }, [cancelTurn, processAudioChunk, recorder, setState, startVAD, submitAudio, vadReady]);

  const toggleRecording = useCallback(async () => {
    if (!recorder.recording) {
      await startListening();
      return;
    }
    setError("");
    setProcessing(true);
    try {
      const audio = await recorder.stopRecording();
      await submitAudio(audio);
    } catch (voiceError) {
      setError(voiceError?.message || "Local voice processing failed.");
    } finally {
      setProcessing(false);
    }
  }, [recorder, startListening, submitAudio]);

  return {
    ...recorder,
    processing,
    error,
    toggleRecording,
    startListening,
    cancelTurn,
    micEnergyLevel: recorder.recording ? recorder.micEnergyLevel : 0,
    vadReady,
  };
}
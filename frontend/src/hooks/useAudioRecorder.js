import { useCallback, useRef, useState } from "react";
import { localAudioCaptureSupported } from "../utils/speechSupport";

// ── RMS fallback thresholds (used when VAD ONNX model is not available) ────
const RMS_SILENCE_THRESHOLD = 0.006;
const RMS_SILENCE_TIMEOUT_MS = 1000;

// ── VAD-based end-of-speech thresholds ──────────────────────────────────────
// Generous window so brief pauses between words don't prematurely end speech.
const VAD_SILENCE_TIMEOUT_MS = 650;
const VAD_SPEECH_PROB_THRESHOLD = 0.5;
const VAD_SILENCE_PROB_THRESHOLD = 0.35;

// ── WAV encoding helpers ─────────────────────────────────────────────────────
const writeString = (view, offset, value) => {
  for (let index = 0; index < value.length; index += 1) {
    view.setUint8(offset + index, value.charCodeAt(index));
  }
};

export const encodeWav = (samples, sampleRate) => {
  const buffer = new ArrayBuffer(44 + samples.length * 2);
  const view = new DataView(buffer);
  writeString(view, 0, "RIFF");
  view.setUint32(4, 36 + samples.length * 2, true);
  writeString(view, 8, "WAVE");
  writeString(view, 12, "fmt ");
  view.setUint32(16, 16, true);
  view.setUint16(20, 1, true);
  view.setUint16(22, 1, true);
  view.setUint32(24, sampleRate, true);
  view.setUint32(28, sampleRate * 2, true);
  view.setUint16(32, 2, true);
  view.setUint16(34, 16, true);
  writeString(view, 36, "data");
  view.setUint32(40, samples.length * 2, true);
  samples.forEach((sample, index) => {
    const clamped = Math.max(-1, Math.min(1, sample));
    view.setInt16(44 + index * 2, clamped < 0 ? clamped * 0x8000 : clamped * 0x7fff, true);
  });
  return new Blob([view], { type: "audio/wav" });
};

export const resample = (samples, inputRate, outputRate = 16000) => {
  if (inputRate === outputRate) return samples;
  const outputLength = Math.max(1, Math.round(samples.length * outputRate / inputRate));
  const output = new Float32Array(outputLength);
  for (let index = 0; index < outputLength; index += 1) {
    const sourceIndex = index * inputRate / outputRate;
    const lower = Math.floor(sourceIndex);
    const upper = Math.min(lower + 1, samples.length - 1);
    const mix = sourceIndex - lower;
    output[index] = samples[lower] * (1 - mix) + samples[upper] * mix;
  }
  return output;
};

/** Compute smoothed RMS energy (0–1) for the given buffer. */
const computeRms = (buffer) => {
  let sumSquares = 0;
  for (let i = 0; i < buffer.length; i += 1) {
    sumSquares += buffer[i] * buffer[i];
  }
  return Math.sqrt(sumSquares / Math.max(1, buffer.length));
};

export default function useAudioRecorder() {
  const [recording, setRecording] = useState(false);
  const [micEnergyLevel, setMicEnergyLevel] = useState(0);

  const contextRef = useRef(null);
  const processorRef = useRef(null);
  const streamRef = useRef(null);
  const chunksRef = useRef([]);
  const onStopRef = useRef(null);

  // Speech detection state
  const hasVoiceRef = useRef(false);
  const lastVoiceAtRef = useRef(0);
  const stoppingRef = useRef(false);
  const lastEnergyUpdateRef = useRef(0);

  // VAD integration — optional; when provided, replaces RMS heuristic
  const processAudioChunkRef = useRef(null); // (samples: Float32Array) => Promise<number|null>
  const onVADFrameRef = useRef(null);        // (probability: number) => void

  const cleanup = useCallback(async () => {
    processorRef.current?.disconnect();
    streamRef.current?.getTracks().forEach((track) => track.stop());
    await contextRef.current?.close?.();
    processorRef.current = null;
    streamRef.current = null;
    contextRef.current = null;
    onStopRef.current = null;
    processAudioChunkRef.current = null;
    onVADFrameRef.current = null;
    hasVoiceRef.current = false;
    lastVoiceAtRef.current = 0;
    stoppingRef.current = false;
    setRecording(false);
    setMicEnergyLevel(0);
  }, []);

  const finalizeRecording = useCallback(async () => {
    const sampleRate = contextRef.current?.sampleRate || 16000;
    const length = chunksRef.current.reduce((total, chunk) => total + chunk.length, 0);
    const samples = new Float32Array(length);
    let offset = 0;
    chunksRef.current.forEach((chunk) => {
      samples.set(chunk, offset);
      offset += chunk.length;
    });
    await cleanup();
    if (!samples.length) throw new Error("No audio was captured.");
    return encodeWav(resample(samples, sampleRate), 16000);
  }, [cleanup]);

  const stopRecording = useCallback(async () => {
    if (!streamRef.current && !contextRef.current) throw new Error("Recorder is not active.");
    return finalizeRecording();
  }, [finalizeRecording]);

  const startRecording = useCallback(async ({
    onStop,
    processAudioChunk, // VAD: (Float32Array) => Promise<number|null>
    onVADFrame,        // VAD: (probability: number) => void
  } = {}) => {
    if (!localAudioCaptureSupported()) throw new Error("Local audio capture is unavailable.");

    const stream = await navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1 } });
    const AudioContext = window.AudioContext || window.webkitAudioContext;
    const context = new AudioContext({ sampleRate: 16000 });
    if (context.state === "suspended") {
      await context.resume();
    }
    const source = context.createMediaStreamSource(stream);
    const processor = context.createScriptProcessor(4096, 1, 1);

    chunksRef.current = [];
    onStopRef.current = onStop || null;
    processAudioChunkRef.current = processAudioChunk || null;
    onVADFrameRef.current = onVADFrame || null;
    hasVoiceRef.current = false;
    lastVoiceAtRef.current = 0;
    stoppingRef.current = false;

    const usingVAD = Boolean(processAudioChunk);
    const silenceTimeoutMs = usingVAD ? VAD_SILENCE_TIMEOUT_MS : RMS_SILENCE_TIMEOUT_MS;

    processor.onaudioprocess = (event) => {
      const input = event.inputBuffer.getChannelData(0);
      chunksRef.current.push(new Float32Array(input));

      // Always compute RMS for mic energy visualization
      const rms = computeRms(input);
      const now = Date.now();
      if (now - lastEnergyUpdateRef.current >= 150) {
        lastEnergyUpdateRef.current = now;
        // Smooth energy level for visual display (clamp to 0–1)
        setMicEnergyLevel((prev) => prev * 0.7 + Math.min(1, rms / 0.05) * 0.3);
      }

      if (stoppingRef.current) return;

      if (usingVAD) {
        // ── VAD-based speech detection ──
        // Run async but don't await (fire-and-forget); we use the callback
        // to update state. stoppingRef guards against double-stop.
        const vadSamples = context.sampleRate === 16000
          ? new Float32Array(input)
          : resample(input, context.sampleRate, 16000);
        processAudioChunkRef.current?.(vadSamples).then((avgProb) => {
          if (stoppingRef.current) return;

          if (avgProb === null) {
            // VAD model not ready or inference unavailable -> graceful RMS fallback
            if (rms >= RMS_SILENCE_THRESHOLD) {
              hasVoiceRef.current = true;
              lastVoiceAtRef.current = now;
              return;
            }
            if (hasVoiceRef.current && now - lastVoiceAtRef.current >= RMS_SILENCE_TIMEOUT_MS) {
              stoppingRef.current = true;
              const autoStop = onStopRef.current;
              void finalizeRecording()
                .then((audio) => autoStop?.(audio))
                .catch(() => {});
            }
            return;
          }

          // Notify visualizer
          onVADFrameRef.current?.(avgProb);

          const nowAsync = Date.now();
          if (avgProb >= VAD_SPEECH_PROB_THRESHOLD) {
            hasVoiceRef.current = true;
            lastVoiceAtRef.current = nowAsync;
          } else if (
            hasVoiceRef.current &&
            avgProb < VAD_SILENCE_PROB_THRESHOLD &&
            nowAsync - lastVoiceAtRef.current >= silenceTimeoutMs
          ) {
            stoppingRef.current = true;
            const autoStop = onStopRef.current;
            void finalizeRecording()
              .then((audio) => autoStop?.(audio))
              .catch(() => { /* Auto-stop failures handled by manual stop path */ });
          }
        }).catch(() => { /* VAD inference errors are non-fatal */ });
      } else {
        // ── RMS fallback (original behaviour) ──
        if (rms >= RMS_SILENCE_THRESHOLD) {
          hasVoiceRef.current = true;
          lastVoiceAtRef.current = now;
          return;
        }

        if (!hasVoiceRef.current || stoppingRef.current) return;
        if (now - lastVoiceAtRef.current < silenceTimeoutMs) return;

        stoppingRef.current = true;
        const autoStop = onStopRef.current;
        void finalizeRecording()
          .then((audio) => autoStop?.(audio))
          .catch(() => { /* Auto-stop failures are handled by the manual stop path. */ });
      }
    };

    source.connect(processor);
    processor.connect(context.destination);
    contextRef.current = context;
    processorRef.current = processor;
    streamRef.current = stream;
    setRecording(true);
  }, [finalizeRecording]);

  const cancelRecording = useCallback(async () => {
    chunksRef.current = [];
    await cleanup();
  }, [cleanup]);

  return {
    supported: localAudioCaptureSupported(),
    recording,
    micEnergyLevel,
    startRecording,
    stopRecording,
    cancelRecording,
  };
}

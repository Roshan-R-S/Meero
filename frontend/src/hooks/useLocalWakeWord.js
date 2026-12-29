import { useEffect, useRef } from "react";
import { detectLocalWakeWord } from "../api";
import { encodeWav, resample } from "./useAudioRecorder";

const TARGET_SAMPLE_RATE = 16000;
const CAPTURE_SECONDS = 1.6;

const joinSamples = (chunks) => {
  const length = chunks.reduce((total, chunk) => total + chunk.length, 0);
  const samples = new Float32Array(length);
  let offset = 0;
  chunks.forEach((chunk) => {
    samples.set(chunk, offset);
    offset += chunk.length;
  });
  return samples;
};

/**
 * Native wake-word capture.  Audio is only encoded for the local API and is
 * discarded after each short Vosk grammar check; it is never logged or saved.
 */
export default function useLocalWakeWord({ enabled, onWake, intervalMs = 1000 }) {
  const wakeRef = useRef(onWake);
  const lastWake = useRef(0);
  useEffect(() => { wakeRef.current = onWake; }, [onWake]);

  useEffect(() => {
    if (!enabled || typeof navigator === "undefined" || !navigator.mediaDevices?.getUserMedia) return undefined;

    let disposed = false;
    let checking = false;
    let lastCheckAt = 0;
    let stream = null;
    let context = null;
    let processor = null;
    let source = null;
    let requestController = null;
    let chunks = [];

    const cleanup = () => {
      disposed = true;
      requestController?.abort();
      processor?.disconnect();
      source?.disconnect();
      stream?.getTracks().forEach((track) => track.stop());
      void context?.close?.();
      chunks = [];
    };

    const start = async () => {
      try {
        stream = await navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1 } });
        if (disposed) {
          stream.getTracks().forEach((track) => track.stop());
          return;
        }
        const AudioContext = window.AudioContext || window.webkitAudioContext;
        if (!AudioContext) return;
        context = new AudioContext({ sampleRate: TARGET_SAMPLE_RATE });
        if (context.state === "suspended") await context.resume();
        source = context.createMediaStreamSource(stream);
        processor = context.createScriptProcessor(4096, 1, 1);

        processor.onaudioprocess = (event) => {
          if (disposed) return;
          chunks.push(new Float32Array(event.inputBuffer.getChannelData(0)));
          const maxSamples = Math.ceil(context.sampleRate * CAPTURE_SECONDS);
          let stored = chunks.reduce((total, chunk) => total + chunk.length, 0);
          while (stored > maxSamples && chunks.length > 1) {
            stored -= chunks.shift().length;
          }

          const now = Date.now();
          if (checking || stored < context.sampleRate / 2 || now - lastCheckAt < intervalMs) return;
          lastCheckAt = now;
          checking = true;
          requestController?.abort();
          requestController = new AbortController();
          const snapshot = joinSamples(chunks);
          const wav = encodeWav(resample(snapshot, context.sampleRate, TARGET_SAMPLE_RATE), TARGET_SAMPLE_RATE);
          void detectLocalWakeWord(wav, { signal: requestController.signal })
            .then((result) => {
              if (disposed || !result?.detected || Date.now() - lastWake.current < 2000) return;
              lastWake.current = Date.now();
              cleanup();
              wakeRef.current?.();
            })
            .catch((error) => {
              // A cancelled or temporarily unavailable local check simply
              // waits for the next interval; never expose microphone text.
              if (error?.name !== "AbortError") return;
            })
            .finally(() => { checking = false; });
        };

        source.connect(processor);
        processor.connect(context.destination);
      } catch {
        cleanup();
      }
    };

    void start();
    return cleanup;
  }, [enabled, intervalMs]);
}

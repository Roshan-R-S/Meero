import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import useHealthSettings from "./useHealthSettings";
import useLocalWakeWord from "./useLocalWakeWord";
import useSpeechRecognition from "./useSpeechRecognition";
import useSpeechSynthesis from "./useSpeechSynthesis";
import useVoicePipeline from "./useVoicePipeline";
import { browserSpeechRecognitionSupported } from "../utils/speechSupport";

export default function useVoiceController({
  booting = false,
  handleCommand,
  handleLocalVoiceResult,
  handlePartialVoiceText,
  interruptVoiceState,
  modelStatus,
  pendingApprovalToken,
  setState,
  speakRef,
  state,
}) {
  const browserWakeSourceRef = useRef(false);
  const cancelSpeechRef = useRef(null);
  const handleCommandRef = useRef(null);
  const interruptTurnRef = useRef(() => {});
  const [ariaResponse, setAriaResponse] = useState("");

  const {
    isConversing,
    isConversingRef,
    toggleListen,
    recognitionRef,
    wakeWordEnabled,
    setWakeWordEnabled,
    startActiveListening,
    recognitionError,
  } = useSpeechRecognition(
    (text) => handleCommandRef.current?.(text),
    state,
    setState,
    () => {
      cancelSpeechRef.current?.();
      interruptTurnRef.current?.();
    },
    { wakeSourceRef: browserWakeSourceRef },
  );

  const healthSettings = useHealthSettings({ wakeWordEnabled, setWakeWordEnabled, booting });
  const {
    voicePitch,
    voiceRate,
    localVoiceEnabled,
    browserSpeechFallbackEnabled,
  } = healthSettings;

  const { speak, cancel: cancelSpeech } = useSpeechSynthesis(
    setState,
    useCallback(() => {
      if (isConversingRef.current) {
        setTimeout(() => {
          try {
            recognitionRef.current.start();
          } catch {
            // Recognition may already be active.
          }
        }, 150);
      } else if (wakeWordEnabled && browserWakeSourceRef.current) {
        startActiveListening();
      }
    }, [isConversingRef, recognitionRef, startActiveListening, wakeWordEnabled]),
    { rate: voiceRate, pitch: voicePitch },
    localVoiceEnabled,
  );

  const {
    recording: localRecording,
    processing: localVoiceProcessing,
    error: localVoiceError,
    supported: localCaptureSupported,
    toggleRecording: toggleLocalRecording,
    startListening: startLocalVoiceListening,
    cancelTurn: cancelLocalVoiceTurn,
    micEnergyLevel,
    vadReady,
  } = useVoicePipeline({
    onResult: handleLocalVoiceResult,
    onPartial: handlePartialVoiceText,
    approvalToken: pendingApprovalToken,
    setState,
  });

  const localVoiceAvailable = Boolean(
    localVoiceEnabled && modelStatus?.voice?.stt?.available && localCaptureSupported,
  );
  const localWakeAvailable = Boolean(localVoiceAvailable && modelStatus?.voice?.wake_word?.available);

  const handleLocalWake = useCallback(() => {
    cancelSpeechRef.current?.();
    void (async () => {
      await cancelLocalVoiceTurn({ cancelRecording: false });
      await startLocalVoiceListening();
    })();
  }, [cancelLocalVoiceTurn, startLocalVoiceListening]);

  useLocalWakeWord({
    enabled: wakeWordEnabled && localWakeAvailable && !localRecording && state !== "listening",
    onWake: handleLocalWake,
  });

  useEffect(() => {
    interruptTurnRef.current = () => {
      void cancelLocalVoiceTurn();
      interruptVoiceState();
    };
    return () => { interruptTurnRef.current = () => {}; };
  }, [cancelLocalVoiceTurn, interruptVoiceState]);

  useLayoutEffect(() => {
    browserWakeSourceRef.current = Boolean(browserSpeechFallbackEnabled && !localWakeAvailable);
  }, [browserSpeechFallbackEnabled, localWakeAvailable]);

  useEffect(() => {
    speakRef.current = (text) => {
      try {
        setAriaResponse(text);
        setTimeout(() => setAriaResponse(""), 150);
      } catch {
        // Ignore aria-live update failures.
      }
      speak(text);
    };
    cancelSpeechRef.current = cancelSpeech;
    handleCommandRef.current = handleCommand;
    return () => {
      speakRef.current = null;
      cancelSpeechRef.current = null;
      handleCommandRef.current = null;
    };
  }, [cancelSpeech, handleCommand, speak, speakRef]);

  return {
    ...healthSettings,
    ariaResponse,
    isConversing,
    localRecording,
    localVoiceAvailable,
    localVoiceError,
    localVoiceProcessing,
    localWakeAvailable,
    micEnergyLevel,
    recognitionError,
    setAriaResponse,
    speechSupported: browserSpeechRecognitionSupported(),
    toggleListen,
    toggleLocalRecording,
    vadReady,
    wakeWordEnabled,
    setWakeWordEnabled,
  };
}

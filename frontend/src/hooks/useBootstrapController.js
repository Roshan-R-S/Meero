import { useCallback, useEffect, useRef, useState } from "react";
import { getModelStatus } from "../api";

export default function useBootstrapController() {
  const [booting, setBooting] = useState(true);
  const [bootError, setBootError] = useState(false);
  const [bootRetryKey, setBootRetryKey] = useState(0);
  const [loadingText, setLoadingText] = useState("INITIALIZING SYSTEM CORE...");
  const [serverReachable, setServerReachable] = useState(true);
  const [authRequired, setAuthRequired] = useState(false);
  const [ggufMissing, setGgufMissing] = useState(false);
  const [neuralError, setNeuralError] = useState(false);
  const [modelStatus, setModelStatus] = useState(null);
  const pollingPausedRef = useRef(false);

  useEffect(() => {
    let polling = true;
    let failedChecks = 0;
    let interval = null;
    pollingPausedRef.current = false;

    const checkStatus = async () => {
      if (!polling || pollingPausedRef.current) return;
      const status = await getModelStatus();
      if (!polling) return;
      if (!status) {
        failedChecks += 1;
        if (failedChecks >= 3) {
          setBootError(true);
          pollingPausedRef.current = true;
          if (interval) clearInterval(interval);
        }
        return;
      }

      failedChecks = 0;
      setBootError(false);
      setModelStatus(status);
      const neuralStatus = status.neural_net?.status;
      const neuralFailed = neuralStatus === "error";
      const neuralReady = !status.neural_net?.enabled || status.neural_net?.loaded || neuralFailed;
      const llmReady = !status.gguf_llm?.enabled || status.gguf_llm?.loaded || status.gguf_llm?.status === "error";
      const llmMissing = status.gguf_llm?.status === "missing";
      setNeuralError(neuralFailed);
      setGgufMissing(llmMissing);

      if (!neuralReady && !llmReady) setLoadingText("LOADING NEURAL NET & GGUF MODEL...");
      else if (!neuralReady) setLoadingText("LOADING NEURAL NET...");
      else if (!llmReady) setLoadingText(llmMissing ? "GGUF MODEL MISSING..." : "LOADING GGUF MODEL...");

      if (neuralReady && llmReady) {
        setBooting(false);
        polling = false;
        if (interval) clearInterval(interval);
      }
    };

    checkStatus();
    interval = setInterval(checkStatus, 2000);
    return () => {
      polling = false;
      if (interval) clearInterval(interval);
    };
  }, [bootRetryKey]);

  useEffect(() => {
    const reachHandler = (event) => setServerReachable(Boolean(event.detail?.reachable));
    const authHandler = (event) => setAuthRequired(Boolean(event.detail?.required));
    window.addEventListener("meero:server-reachable", reachHandler);
    window.addEventListener("meero:auth-required", authHandler);
    return () => {
      window.removeEventListener("meero:server-reachable", reachHandler);
      window.removeEventListener("meero:auth-required", authHandler);
    };
  }, []);

  const retryConnection = useCallback(() => {
    setBootError(false);
    setAuthRequired(false);
    pollingPausedRef.current = false;
    setLoadingText("RECONNECTING TO LOCAL SERVER...");
    setBootRetryKey((value) => value + 1);
  }, []);

  const enterLimitedMode = useCallback(() => setBooting(false), []);
  const continueWithoutLlm = useCallback(() => {
    setGgufMissing(false);
    setBooting(false);
  }, []);

  const bootProgress = !modelStatus
    ? 25
    : 25
      + (modelStatus.neural_net?.loaded || modelStatus.neural_net?.status === "error" ? 35 : 0)
      + (modelStatus.gguf_llm?.loaded || modelStatus.gguf_llm?.status === "missing" ? 40 : 0);

  return {
    authRequired,
    booting,
    bootError,
    loadingText,
    serverReachable,
    ggufMissing,
    neuralError,
    modelStatus,
    bootProgress,
    retryConnection,
    enterLimitedMode,
    continueWithoutLlm,
  };
}

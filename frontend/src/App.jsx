import { AnimatePresence } from "framer-motion";
import { MessagesSquare, Settings } from "lucide-react";
import { lazy, Suspense, useCallback, useEffect, useRef, useState } from "react";
import Background from "./components/Background";
import ConfirmationCard from "./components/ConfirmationCard";
import ErrorBoundary from "./components/ErrorBoundary";
import HistoryPanel from "./components/HistoryPanel";
import HologramOverlay from "./components/HologramOverlay";
import LoginModal from "./components/LoginModal";
import SettingsPanel from "./components/SettingsPanel";
import StatusBanner from "./components/StatusBanner";
import SubtitleBar from "./components/SubtitleBar";
import VoiceControls from "./components/VoiceControls";
import useBootstrapController from "./hooks/useBootstrapController";
import useConversationController from "./hooks/useConversationController";
import useMessages from "./hooks/useMessages";
import { useTheme } from "./hooks/useTheme";
import useVoiceController from "./hooks/useVoiceController";
import useVoiceTurnMachine from "./hooks/useVoiceTurnMachine";
import "./index.css";
import { playStartup } from "./utils/sound";

const AssistantOrb = lazy(() => import("./components/AssistantOrb"));

function App() {
  const { theme } = useTheme();
  const { state, setState, interrupt: interruptVoiceState } = useVoiceTurnMachine();
  const { messages, addMessages, clearMessages } = useMessages();
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [historyMobileOpen, setHistoryMobileOpen] = useState(false);
  const speakRef = useRef(null);
  const {
    confirmationSubmitting,
    handleCommand,
    handleConfirmation,
    handleLocalVoiceResult,
    handlePartialVoiceText,
    handleTypedSubmit,
    lastMetadata,
    pendingApprovalToken,
    pendingConfirmationCommand,
    sentiment,
    setStatusNotice,
    setTypedCommand,
    showTransientStatusNotice,
    statusNotice,
    streamingResponse,
    typedCommand,
  } = useConversationController({ addMessages, setState, speakRef });

  const {
    authRequired,
    booting,
    bootError,
    loadingText,
    serverReachable,
    ggufMissing,
    modelStatus,
    bootProgress,
    retryConnection,
    enterLimitedMode,
    continueWithoutLlm,
  } = useBootstrapController();

  const {
    apiHealth,
    ariaResponse,
    browserSpeechFallbackEnabled,
    isConversing,
    lastHealthCheckedAt,
    localRecording,
    localVoiceAvailable,
    localVoiceEnabled,
    localVoiceError,
    localVoiceProcessing,
    localWakeAvailable,
    micEnabled,
    micEnergyLevel,
    recognitionError,
    refreshHealth,
    saveAssistantSettings,
    setAriaResponse,
    setBrowserSpeechFallbackEnabled,
    setLocalVoiceEnabled,
    setMicEnabled,
    setShowHistory,
    setTextInputEnabled,
    setTextOutputEnabled,
    setVoicePitch,
    setVoiceRate,
    setWakeWordEnabled,
    showHistory,
    speechSupported,
    textInputEnabled,
    textOutputEnabled,
    toggleListen,
    toggleLocalRecording,
    vadReady,
    voicePitch,
    voiceRate,
    wakeWordEnabled,
  } = useVoiceController({
    booting,
    handleCommand,
    handleLocalVoiceResult,
    handlePartialVoiceText,
    interruptVoiceState,
    modelStatus,
    pendingApprovalToken,
    setState,
    speakRef,
    state,
  });

  useEffect(() => {
    const storage = typeof window !== "undefined" ? window.localStorage : null;
    const hasInteracted = storage?.getItem?.("hasInteracted");
    const handleFirstClick = () => {
      playStartup();
      storage?.setItem?.("hasInteracted", "true");
      window.removeEventListener("click", handleFirstClick);
    };

    // Web Audio API requires user interaction to start
    if (!hasInteracted) {
      window.addEventListener("click", handleFirstClick);
    }
    return () => {
      window.removeEventListener("click", handleFirstClick);
    };
  }, []);

  // -- SPEECH HOOKS --
  // Refs to break circular dependency: handleCommand → speak → recognition
  const tryReconnect = useCallback(async () => {
    // Trigger a health refresh which will also emit reachable events
    try { await refreshHealth(); } catch { /* ignore */ }
  }, [refreshHealth]);

  const copyMessage = useCallback(async (text) => {
    try {
      if (!navigator.clipboard?.writeText) {
        throw new Error("Clipboard unavailable");
      }
      await navigator.clipboard?.writeText(text);
      setStatusNotice("Copied response.");
    } catch {
      setStatusNotice("Could not copy response.");
    }
  }, [setStatusNotice]);

  const handleClearMessages = useCallback(() => {
    setHistoryMobileOpen(false);
    clearMessages();
  }, [clearMessages]);

  const handleShowHistoryChange = useCallback((show) => {
    setShowHistory(show);
    if (!show) setHistoryMobileOpen(false);
  }, [setShowHistory]);

  const handleSettingsSave = useCallback(async (overrides) => {
    const validOverrides =
      overrides && typeof overrides === "object" && !overrides.nativeEvent && !overrides._reactName
        ? overrides
        : {};
    const result = await saveAssistantSettings(validOverrides);
    if (result.status === "ok") {
      showTransientStatusNotice("Settings saved.");
    } else {
      setStatusNotice("Could not save settings.");
    }
  }, [saveAssistantSettings, setStatusNotice, showTransientStatusNotice]);

  if (booting) {
    return (
      <div className="flex flex-col items-center justify-center min-h-screen bg-black text-white font-orbitron overflow-hidden p-6 text-center">
        <div
          className="text-4xl font-bold tracking-[0.4em] animate-pulse border-b-2 pb-2 mb-3"
          style={{
            color: "var(--th-primary)",
            borderColor: "var(--th-primary)",
            textShadow: "0 0 20px var(--th-primary-glow)",
          }}
        >
          {theme.boot?.title || "MEERO"}
        </div>
        <p className="font-mono text-xs tracking-widest text-neutral-400 mb-6 uppercase">
          {theme.boot?.subtitle || "NEURAL DESKTOP ASSISTANT"}
        </p>

        {/* Tactical Boot Progress Bar */}
        <div className="w-64 h-1.5 bg-neutral-900 border border-neutral-800 rounded-full overflow-hidden mb-4">
          <div
            className="h-full transition-all duration-500 rounded-full"
            style={{ width: `${bootProgress}%`, background: "var(--th-primary)" }}
          />
        </div>

        <div
          className="font-mono text-xs tracking-widest uppercase animate-pulse"
          style={{ color: "var(--th-text-dim)" }}
        >
          {loadingText}
        </div>
        {bootError && (
          <div className="mt-8 w-[min(28rem,calc(100vw-2rem))] rounded-2xl border border-red-400/35 bg-red-950/25 p-5 text-center shadow-[0_0_32px_rgba(239,68,68,0.16)]">
            <p className="text-sm font-semibold text-red-300">Meero cannot reach the local server.</p>
            <p className="mt-2 text-xs leading-relaxed" style={{ color: "var(--th-text-dim)" }}>
              You can retry the connection or open the interface in limited mode.
            </p>
            <div className="mt-4 grid grid-cols-2 gap-2">
              <button
                type="button"
                onClick={enterLimitedMode}
                className="rounded-lg border px-3 py-2 text-xs transition hover:brightness-125"
                style={{ borderColor: "var(--th-border)", color: "var(--th-text)" }}
              >
                Limited mode
              </button>
              <button
                type="button"
                onClick={retryConnection}
                className="rounded-lg px-3 py-2 text-xs font-semibold text-black transition hover:brightness-110 active:scale-95"
                style={{ background: "var(--th-primary)" }}
              >
                Retry connection
              </button>
            </div>
          </div>
        )}
        {ggufMissing && (
          <div className="mt-8 flex flex-col items-center gap-4 animate-in fade-in zoom-in duration-500">
            <div className="text-red-500 text-sm tracking-widest">
              GGUF Model file could not be found locally.
            </div>
            <button
              onClick={continueWithoutLlm}
              className="px-6 py-2 border-2 border-red-500 text-red-500 hover:bg-red-500 hover:text-black transition-colors uppercase tracking-widest font-bold"
            >
              Continue without LLM
            </button>
          </div>
        )}
        <LoginModal open={authRequired} onSuccess={retryConnection} />
      </div>
    );
  }

  return (
    <div className="min-h-screen text-white font-sans overflow-hidden flex flex-col items-center justify-center p-4 relative">
      {/* Screen-reader live region for TTS responses */}
      <div aria-live="polite" aria-atomic="true" className="sr-only" data-testid="aria-response">{ariaResponse}</div>
      <Background />
      <HologramOverlay state={state} lastMetadata={lastMetadata} />

      {(!serverReachable || statusNotice || recognitionError || localVoiceError) && (
        <StatusBanner
          serverReachable={serverReachable}
          notice={statusNotice || recognitionError || localVoiceError}
          transient={!recognitionError && !localVoiceError && statusNotice !== "Please answer yes or no."}
          onRetry={tryReconnect}
        />
      )}

      {showHistory && (
        <HistoryPanel
          messages={messages}
          mobileOpen={historyMobileOpen}
          onClear={handleClearMessages}
          onCopy={copyMessage}
          onMobileClose={() => setHistoryMobileOpen(false)}
        />
      )}

      {showHistory && messages.length > 0 && (
        <button
          type="button"
          onClick={() => setHistoryMobileOpen(true)}
          aria-label="Open conversation history"
          title="Open conversation history"
          className="absolute left-4 top-4 z-30 grid h-10 w-10 place-items-center rounded-full border bg-black/45 backdrop-blur transition hover:bg-white/10 md:hidden"
          style={{ borderColor: "var(--th-border)", color: "var(--th-text)" }}
        >
          <MessagesSquare size={18} />
        </button>
      )}

      <button
        onClick={() => setSettingsOpen(true)}
        aria-label="Open settings"
        title="Open settings"
        className="absolute right-4 top-4 z-50 grid h-10 w-10 place-items-center rounded-full border bg-black/45 backdrop-blur transition hover:bg-white/10"
        style={{ borderColor: "var(--th-border)", color: "var(--th-text)" }}
      >
        <Settings size={18} />
      </button>

      <AnimatePresence>
        {settingsOpen && (
          <SettingsPanel
            key="settings-panel"
            apiHealth={apiHealth}
            lastHealthCheckedAt={lastHealthCheckedAt}
            localWakeAvailable={localWakeAvailable}
            modelStatus={modelStatus}
            onClose={() => setSettingsOpen(false)}
            onRefreshHealth={refreshHealth}
            onSave={handleSettingsSave}
            setVoicePitch={setVoicePitch}
            setVoiceRate={setVoiceRate}
            setWakeWordEnabled={setWakeWordEnabled}
            setMicEnabled={setMicEnabled}
            setTextOutputEnabled={setTextOutputEnabled}
            setShowHistory={handleShowHistoryChange}
            setTextInputEnabled={setTextInputEnabled}
            voicePitch={voicePitch}
            voiceRate={voiceRate}
            wakeWordEnabled={wakeWordEnabled}
            micEnabled={micEnabled}
            textOutputEnabled={textOutputEnabled}
            showHistory={showHistory}
            textInputEnabled={textInputEnabled}
            localVoiceEnabled={localVoiceEnabled}
            browserSpeechFallbackEnabled={browserSpeechFallbackEnabled}
            setLocalVoiceEnabled={setLocalVoiceEnabled}
            setBrowserSpeechFallbackEnabled={setBrowserSpeechFallbackEnabled}
          />
        )}
      </AnimatePresence>

      <ConfirmationCard
        key={pendingApprovalToken || "confirmation"}
        command={pendingConfirmationCommand}
        disabled={confirmationSubmitting}
        onCancel={() => handleConfirmation(false)}
        onConfirm={() => handleConfirmation(true)}
        onAnnounce={setAriaResponse}
      />

      {/* Tactical Center */}
      <div className="w-full max-w-lg flex flex-col items-center justify-center min-h-[calc(100dvh-2rem)] md:min-h-0 gap-4 px-4 py-8 pb-[env(safe-area-inset-bottom,1rem)] relative z-10">
        {/* Header */}
        <div className="text-center z-30 mb-2">
          <h1
            className="text-2xl font-orbitron font-bold tracking-[0.2em] transition-colors"
            style={{
              color: "var(--th-primary)",
              textShadow: "0 0 12px var(--th-primary-glow)",
            }}
          >
            {theme.assistantName || "MEERO"}
          </h1>
        </div>

        {/* Visualizer - Center Stage */}
        <div className="flex-1 flex items-center justify-center w-full min-h-[260px] max-h-[440px] relative z-20">
          <ErrorBoundary>
            <Suspense fallback={<div className="h-[260px] w-full" aria-label="Loading visualizer" />}>
              <AssistantOrb state={state} sentiment={sentiment} micEnergyLevel={micEnergyLevel} />
            </Suspense>
          </ErrorBoundary>
        </div>

        <SubtitleBar
          messages={messages}
          enabled={textOutputEnabled}
          assistantName={theme.assistantName || "MEERO"}
          streamingText={streamingResponse}
        />

        <VoiceControls
          browserFallbackEnabled={browserSpeechFallbackEnabled}
          browserSpeechSupported={speechSupported}
          localVoiceAvailable={localVoiceAvailable}
          localVoiceEnabled={localVoiceEnabled}
          micEnabled={micEnabled}
          onBrowserToggle={toggleListen}
          onLocalToggle={toggleLocalRecording}
          onTypedSubmit={handleTypedSubmit}
          processing={state === "processing" || localVoiceProcessing}
          recording={localRecording}
          setTypedCommand={setTypedCommand}
          state={state}
          textInputEnabled={textInputEnabled}
          typedCommand={typedCommand}
          vadReady={vadReady}
          wakeWordEnabled={wakeWordEnabled}
          setWakeWordEnabled={setWakeWordEnabled}
          micEnergyLevel={micEnergyLevel}
        />
      </div>

      {/* Minimal State Indicator (desktop only to prevent mobile overlay clipping) */}
      <div
        className="hidden md:flex absolute bottom-12 flex-col items-center gap-1 font-mono text-[10px] tracking-widest uppercase transition-colors pointer-events-none z-10"
        style={{ color: "var(--th-text-dim)" }}
      >
        <span>
          {wakeWordEnabled && (localWakeAvailable || browserSpeechFallbackEnabled)
            ? "● WAKE ACTIVE"
            : `${state.toUpperCase()} MODE`}
        </span>
        {isConversing && (
          <span className="animate-pulse" style={{ color: "var(--th-primary)" }}>
            ● CONTINUOUS LOOP
          </span>
        )}
        {wakeWordEnabled && (localWakeAvailable || browserSpeechFallbackEnabled) && (
          <span className="text-emerald-400 animate-pulse">
            ● LISTENING FOR WAKE WORD
          </span>
        )}
      </div>
      <LoginModal open={authRequired} onSuccess={retryConnection} />
    </div>
  );
}

export default App;

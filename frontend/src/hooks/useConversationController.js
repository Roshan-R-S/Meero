import { useCallback, useEffect, useRef, useState } from "react";
import { sendCommand, streamCommand } from "../api";
import {
  playConfirmationRequired,
  playError,
  playProcessing,
  playSuccess,
} from "../utils/sound";

const YES_WORDS = new Set(["yes", "y", "yeah", "yep", "ok", "okay", "confirm", "proceed", "do it"]);
const NO_WORDS = new Set(["no", "n", "nope", "cancel", "stop", "don't", "do not"]);
const ERROR_STATUSES = new Set(["denied", "failed", "timed_out", "rate_limited"]);

export const commandErrorMessage = (error) => {
  if (error?.code === "cancelled") return "Request cancelled.";
  if (error?.code === "timeout") return "The request timed out. Please try again.";
  if (error?.reachable === false) return "I cannot reach the local Meero service.";
  if (error?.status === 401) return "Authentication failed. Check the local API credentials.";
  if (error?.status === 403) return error.detail || "That action is not authorized.";
  if (error?.status === 422) return error.detail || "The request was not valid.";
  if (error?.status === 429) return "Too many requests. Please wait and try again.";
  if (error?.status >= 500) return "The Meero service encountered an internal error.";
  return error?.detail || error?.message || "The command could not be completed.";
};

export default function useConversationController({ addMessages, setState, speakRef }) {
  const [sentiment, setSentiment] = useState("neutral");
  const [pendingConfirmationCommand, setPendingConfirmationCommand] = useState(null);
  const [pendingApprovalToken, setPendingApprovalToken] = useState(null);
  const [confirmationSubmitting, setConfirmationSubmitting] = useState(false);
  const [typedCommand, setTypedCommand] = useState("");
  const [statusNotice, setStatusNotice] = useState("");
  const [streamingResponse, setStreamingResponse] = useState("");
  const [lastMetadata, setLastMetadata] = useState(null);
  const statusNoticeTimerRef = useRef(null);

  const showTransientStatusNotice = useCallback((message) => {
    clearTimeout(statusNoticeTimerRef.current);
    setStatusNotice(message);
    if (!message) return;
    statusNoticeTimerRef.current = setTimeout(() => setStatusNotice(""), 5000);
  }, []);

  const handleCommand = useCallback(async (text, options = null) => {
    if (!text.trim()) return;
    setStatusNotice("");
    const userText = text.trim();
    const normalized = userText.toLowerCase();

    if (pendingApprovalToken) {
      if (YES_WORDS.has(normalized)) {
        if (confirmationSubmitting) return;
        setConfirmationSubmitting(true);
        setState("processing");
        playProcessing();
        const confirmPayload = { approvalToken: pendingApprovalToken };
        if (options?.mode) confirmPayload.mode = options.mode;
        let confirmData;
        try {
          confirmData = await sendCommand("yes", confirmPayload);
        } catch (error) {
          setStatusNotice(commandErrorMessage(error));
          setState("idle");
          playError();
          setConfirmationSubmitting(false);
          return;
        }
        setConfirmationSubmitting(false);
        setPendingApprovalToken(null);
        setPendingConfirmationCommand(null);
        if (confirmData.sentiment) setSentiment(confirmData.sentiment);
        if (ERROR_STATUSES.has(confirmData.action_status)) {
          setStatusNotice(confirmData.response);
        } else {
          showTransientStatusNotice("Action confirmed.");
        }
        addMessages([
          { role: "user", text: normalized },
          {
            role: "assistant",
            text: confirmData.response,
            suggestedAction: confirmData.suggested_action || null,
          },
        ]);
        speakRef.current?.(confirmData.response);
        return;
      }

      if (NO_WORDS.has(normalized)) {
        setPendingApprovalToken(null);
        setPendingConfirmationCommand(null);
        setStatusNotice("Action cancelled.");
        speakRef.current?.("Action cancelled.");
        return;
      }

      setStatusNotice("Please answer yes or no.");
      speakRef.current?.("Please say yes to continue or no to cancel.");
      return;
    }

    setState("processing");
    playProcessing();
    setStreamingResponse("Thinking...");

    let data = null;
    let streamedDelta = false;
    try {
      if (typeof streamCommand === "function") {
        let finalPayload = null;
        await streamCommand(userText, options || {}, (event) => {
          if (event.type === "text_delta" && event.text) {
            if (!streamedDelta) {
              streamedDelta = true;
              setStreamingResponse(event.text);
            } else {
              setStreamingResponse((prev) => prev + event.text);
            }
          } else if (event.type === "text_final") {
            finalPayload = event;
          }
        });
        data = finalPayload;
      } else {
        data = options ? await sendCommand(userText, options) : await sendCommand(userText);
      }
      if (!data) {
        data = options ? await sendCommand(userText, options) : await sendCommand(userText);
      }
    } catch (error) {
      if (error?.status === 404 || error?.status === 405) {
        try {
          data = options ? await sendCommand(userText, options) : await sendCommand(userText);
        } catch (fallbackError) {
          setStreamingResponse("");
          const message = commandErrorMessage(fallbackError);
          playError();
          setStatusNotice(message);
          setState("idle");
          addMessages([
            { role: "user", text: userText },
            { role: "assistant", text: message },
          ]);
          return;
        }
      } else {
        setStreamingResponse("");
        const message = commandErrorMessage(error);
        playError();
        setStatusNotice(message);
        setState("idle");
        addMessages([
          { role: "user", text: userText },
          { role: "assistant", text: message },
        ]);
        return;
      }
    }
    setStreamingResponse("");
    if (data.metadata) setLastMetadata(data.metadata);
    if (data.action_status === "confirmation_required" && data.approval_token) {
      setPendingApprovalToken(data.approval_token);
      setPendingConfirmationCommand(userText);
      playConfirmationRequired();
    } else if (ERROR_STATUSES.has(data.action_status)) {
      playError();
      setStatusNotice(data.response);
    } else {
      playSuccess();
    }
    if (data.sentiment) setSentiment(data.sentiment);
    addMessages([
      { role: "user", text: userText },
      {
        role: "assistant",
        text: data.response,
        suggestedAction: data.suggested_action || null,
        citations: Array.isArray(data.metadata?.citations) ? data.metadata.citations : [],
        streamed: streamedDelta,
      },
    ]);
    speakRef.current?.(data.response);
  }, [
    addMessages,
    confirmationSubmitting,
    pendingApprovalToken,
    setState,
    showTransientStatusNotice,
    speakRef,
  ]);

  const handlePartialVoiceText = useCallback((delta) => {
    if (!delta) return;
    setStreamingResponse((prev) => prev + delta);
  }, []);

  const handleLocalVoiceResult = useCallback(async (data) => {
    setStreamingResponse("");
    if (data.metadata) setLastMetadata(data.metadata);
    if (data.action_status === "confirmation_required" && data.approval_token) {
      setPendingApprovalToken(data.approval_token);
      setPendingConfirmationCommand((prev) => prev || data.transcript || "this action");
      playConfirmationRequired();
    } else if (data.action_status !== "confirmation_required") {
      setPendingApprovalToken(null);
      setPendingConfirmationCommand(null);
    }
    if (data.sentiment) setSentiment(data.sentiment);
    if ([...ERROR_STATUSES, "cancelled"].includes(data.action_status)) {
      playError();
      setStatusNotice(data.response);
    } else if (data.action_status !== "confirmation_required" && data.response) {
      playSuccess();
      showTransientStatusNotice(data.response);
    }
    addMessages([
      { role: "user", text: data.transcript || "Voice command" },
      {
        role: "assistant",
        text: data.response,
        suggestedAction: data.suggested_action || null,
        citations: Array.isArray(data.metadata?.citations) ? data.metadata.citations : [],
      },
    ]);
    if (!data.streaming) setState(data.audio_base64 ? "speaking" : "idle");
  }, [addMessages, setState, showTransientStatusNotice]);

  const handleTypedSubmit = useCallback((event) => {
    event.preventDefault();
    const command = typedCommand.trim();
    if (!command) return;
    setTypedCommand("");
    void handleCommand(command);
  }, [handleCommand, typedCommand]);

  const handleConfirmation = useCallback((confirmed) => {
    void handleCommand(confirmed ? "yes" : "no");
  }, [handleCommand]);

  useEffect(() => () => clearTimeout(statusNoticeTimerRef.current), []);

  return {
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
  };
}

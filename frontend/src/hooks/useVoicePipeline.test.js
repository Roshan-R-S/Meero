import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import useVoicePipeline from "./useVoicePipeline";

const mocks = vi.hoisted(() => ({
  cancelVoiceTurn: vi.fn(),
  createCommandId: vi.fn(),
  sendVoiceCommand: vi.fn(),
  streamVoiceCommand: vi.fn(),
  recorder: {
    supported: true,
    recording: false,
    micEnergyLevel: 0,
    startRecording: vi.fn(),
    stopRecording: vi.fn(),
    cancelRecording: vi.fn(),
  },
  vad: {
    vadReady: true,
    startVAD: vi.fn().mockResolvedValue(undefined),
    stopVAD: vi.fn(),
    processAudioChunk: vi.fn().mockResolvedValue(0.8),
  },
}));

vi.mock("../api", () => ({
  cancelVoiceTurn: mocks.cancelVoiceTurn,
  createCommandId: mocks.createCommandId,
  sendVoiceCommand: mocks.sendVoiceCommand,
  streamVoiceCommand: mocks.streamVoiceCommand,
}));

vi.mock("./useAudioRecorder", () => ({
  default: () => mocks.recorder,
}));

vi.mock("./useVAD", () => ({
  default: () => mocks.vad,
}));

let audioInstances;
let originalAudio;

class MockAudio {
  constructor(source) {
    this.source = source;
    this.play = vi.fn().mockResolvedValue(undefined);
    this.pause = vi.fn();
    audioInstances.push(this);
  }
}

describe("useVoicePipeline", () => {
  beforeEach(() => {
    originalAudio = globalThis.Audio;
    globalThis.Audio = MockAudio;
    vi.spyOn(URL, "createObjectURL").mockImplementation(() => "blob:meero-test");
    audioInstances = [];
    mocks.recorder.recording = false;
    mocks.recorder.micEnergyLevel = 0;
    mocks.recorder.startRecording.mockReset();
    mocks.recorder.stopRecording.mockReset();
    mocks.recorder.cancelRecording.mockReset();
    mocks.vad.vadReady = true;
    mocks.vad.startVAD.mockReset().mockResolvedValue(undefined);
    mocks.vad.stopVAD.mockReset();
    mocks.vad.processAudioChunk.mockReset().mockResolvedValue(0.8);
    mocks.createCommandId.mockReset().mockReturnValue("voice-command-id");
    mocks.cancelVoiceTurn.mockReset().mockResolvedValue(true);
    mocks.sendVoiceCommand.mockReset();
    mocks.streamVoiceCommand.mockReset().mockRejectedValue(new Error("fallback to sendVoiceCommand"));
  });

  afterEach(() => {
    vi.restoreAllMocks();
    globalThis.Audio = originalAudio;
    vi.clearAllMocks();
  });

  test("submits auto-stopped audio, delivers the result, and plays returned audio", async () => {
    const audio = new Blob(["wav"], { type: "audio/wav" });
    const response = {
      response: "Done.",
      audio_base64: "UklGRg==",
      audio_mime_type: "audio/wav",
    };
    const onResult = vi.fn();
    const setState = vi.fn();
    mocks.sendVoiceCommand.mockResolvedValue(response);
    mocks.recorder.startRecording.mockImplementation(async ({ onStop }) => {
      await onStop(audio);
    });
    const { result } = renderHook(() =>
      useVoicePipeline({
        onResult,
        approvalToken: "opaque-token",
        setState,
      }),
    );

    await act(async () => {
      await result.current.toggleRecording();
    });

    const streamOptions = mocks.streamVoiceCommand.mock.calls[0][1];
    expect(streamOptions.commandId).toEqual(expect.any(String));
    expect(mocks.sendVoiceCommand).toHaveBeenCalledWith(
      audio,
      expect.objectContaining({
        approvalToken: "opaque-token",
        commandId: streamOptions.commandId,
      }),
    );
    expect(onResult).toHaveBeenCalledWith(response);
    expect(setState).toHaveBeenCalledWith("speaking");
    expect(audioInstances[0].source).toBe("blob:meero-test");
    const played = URL.createObjectURL.mock.calls[0][0];
    expect(played.type).toBe("audio/wav");
    expect(played.size).toBe(4);
    expect(audioInstances[0].play).toHaveBeenCalledOnce();
    expect(result.current.processing).toBe(false);

    await act(async () => {
      audioInstances[0].onended();
      await Promise.resolve();
    });
    expect(setState).toHaveBeenLastCalledWith("idle");
  });

  test("starts VAD session before starting the recorder when vadReady", async () => {
    mocks.recorder.startRecording.mockResolvedValue(undefined);
    const { result } = renderHook(() =>
      useVoicePipeline({ onResult: vi.fn(), setState: vi.fn() }),
    );

    await act(async () => {
      await result.current.toggleRecording();
    });

    expect(mocks.vad.startVAD).toHaveBeenCalledOnce();
    expect(mocks.recorder.startRecording).toHaveBeenCalledWith(
      expect.objectContaining({
        processAudioChunk: mocks.vad.processAudioChunk,
      }),
    );
  });

  test("passes undefined processAudioChunk to recorder when VAD is not ready", async () => {
    // Override VAD to be not ready for this test
    mocks.vad.vadReady = false;
    mocks.recorder.startRecording.mockResolvedValue(undefined);

    const { result } = renderHook(() =>
      useVoicePipeline({ onResult: vi.fn(), setState: vi.fn() }),
    );

    await act(async () => {
      await result.current.toggleRecording();
    });

    // recorder should be called without VAD integration
    const callArgs = mocks.recorder.startRecording.mock.calls[0][0];
    expect(callArgs.processAudioChunk).toBeUndefined();
    expect(callArgs.onVADFrame).toBeUndefined();

    // Restore for other tests
    mocks.vad.vadReady = true;
  });

  test("submits manually stopped audio without entering speaking state when audio is absent", async () => {
    const audio = new Blob(["wav"], { type: "audio/wav" });
    const setState = vi.fn();
    mocks.recorder.recording = true;
    mocks.recorder.stopRecording.mockResolvedValue(audio);
    mocks.sendVoiceCommand.mockResolvedValue({ response: "Done.", audio_base64: null });
    const { result } = renderHook(() =>
      useVoicePipeline({ onResult: vi.fn(), setState }),
    );

    await act(async () => {
      await result.current.toggleRecording();
    });

    expect(mocks.recorder.stopRecording).toHaveBeenCalledOnce();
    expect(mocks.sendVoiceCommand).toHaveBeenCalledWith(
      audio,
      expect.objectContaining({ approvalToken: undefined, commandId: expect.any(String) }),
    );
    expect(setState).toHaveBeenNthCalledWith(1, "processing");
    expect(setState).toHaveBeenLastCalledWith("idle");
    expect(result.current.processing).toBe(false);
  });

  test("exposes vadReady from the VAD hook", () => {
    const { result } = renderHook(() =>
      useVoicePipeline({ onResult: vi.fn(), setState: vi.fn() }),
    );
    expect(result.current.vadReady).toBe(true);
  });

  test("exposes a stable local voice error", async () => {
    mocks.recorder.startRecording.mockRejectedValue(
      new Error("Local voice processing failed."),
    );
    const { result } = renderHook(() =>
      useVoicePipeline({ onResult: vi.fn(), setState: vi.fn() }),
    );

    await act(async () => {
      await result.current.toggleRecording();
    });

    expect(result.current.error).toBe("Local voice processing failed.");
    expect(result.current.processing).toBe(false);
  });

  test("submits audio via streamVoiceCommand and plays streamed audio chunks", async () => {
    const audio = new Blob(["wav"], { type: "audio/wav" });
    const onResult = vi.fn();
    const setState = vi.fn();

    mocks.streamVoiceCommand.mockImplementation(async (_audio, _opts, onEvent) => {
      await onEvent({ type: "transcript", text: "what time is it" });
      await onEvent({
        type: "text_final",
        transcript: "what time is it",
        response: "The time is 11:30 AM.",
        action_status: "success",
      });
      await onEvent({
        type: "audio_chunk",
        index: 0,
        total: 1,
        audio_base64: "UklGRg==",
        mime_type: "audio/wav",
      });
      await onEvent({ type: "done" });
    });

    mocks.recorder.startRecording.mockImplementation(async ({ onStop }) => {
      await onStop(audio);
    });

    const { result } = renderHook(() =>
      useVoicePipeline({ onResult, setState }),
    );

    await act(async () => {
      await result.current.toggleRecording();
    });

    expect(mocks.streamVoiceCommand).toHaveBeenCalledOnce();
    expect(onResult).toHaveBeenCalledWith(
      expect.objectContaining({ response: "The time is 11:30 AM." }),
    );
    expect(setState).toHaveBeenCalledWith("speaking");
  });
  test("interrupts active local playback and cancels the matching server turn", async () => {
    const audio = new Blob(["wav"], { type: "audio/wav" });
    mocks.streamVoiceCommand.mockImplementation(async (_audio, _opts, onEvent) => {
      await onEvent({ type: "text_final", transcript: "hello", response: "Hello.", action_status: "succeeded" });
      await onEvent({ type: "audio_chunk", audio_base64: "UklGRg==", mime_type: "audio/wav" });
      await onEvent({ type: "done" });
    });
    mocks.recorder.startRecording.mockImplementation(async ({ onStop }) => onStop(audio));
    const { result } = renderHook(() => useVoicePipeline({ onResult: vi.fn(), setState: vi.fn() }));

    await act(async () => { await result.current.toggleRecording(); });
    await act(async () => { await result.current.cancelTurn(); });

    expect(audioInstances[0].pause).toHaveBeenCalledOnce();
    expect(mocks.cancelVoiceTurn).toHaveBeenCalledWith("voice-command-id");
  });
});


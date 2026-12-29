import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import useSpeechSynthesis from "./useSpeechSynthesis";

let spokenUtterance;

class MockSpeechSynthesisUtterance {
  constructor(text) {
    this.text = text;
  }
}

describe("useSpeechSynthesis", () => {
  beforeEach(() => {
    spokenUtterance = null;
    window.speechSynthesis = {
      speaking: false,
      cancel: vi.fn(),
      getVoices: vi.fn(() => [{lang:"en-US",localService:true}]),
      speak: vi.fn((utterance) => {
        spokenUtterance = utterance;
      }),
    };
    window.SpeechSynthesisUtterance = MockSpeechSynthesisUtterance;
    globalThis.SpeechSynthesisUtterance = MockSpeechSynthesisUtterance;
  });

  afterEach(() => {
    delete window.speechSynthesis;
    delete window.SpeechSynthesisUtterance;
    delete globalThis.SpeechSynthesisUtterance;
    vi.clearAllMocks();
  });

  test("calls the recognition-restart callback after speech completes", () => {
    const setState = vi.fn();
    const restartRecognition = vi.fn();
    const { result } = renderHook(() =>
      useSpeechSynthesis(setState, restartRecognition),
    );

    act(() => result.current.speak("Ready."));
    act(() => spokenUtterance.onend());

    expect(setState).toHaveBeenCalledWith("speaking");
    expect(setState).toHaveBeenCalledWith("idle");
    expect(restartRecognition).toHaveBeenCalledOnce();
  });

  test("never sends local replies to a remote browser voice", async () => {
    window.speechSynthesis.getVoices.mockReturnValue([{lang:"en-US",localService:false,default:true}]);
    vi.stubGlobal("fetch",vi.fn().mockRejectedValue(new Error("offline")));
    const { result } = renderHook(() => useSpeechSynthesis(vi.fn(),vi.fn(),{},true));
    await act(async () => { result.current.speak("Private."); });
    expect(window.speechSynthesis.speak).not.toHaveBeenCalled();
    vi.unstubAllGlobals();
  });

  test("falls back immediately to browser speech when local synthesis stream fails", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockRejectedValue(new Error("tts offline")),
    );
    const setState = vi.fn();
    const { result } = renderHook(() =>
      useSpeechSynthesis(setState, vi.fn(), {}, true),
    );

    await act(async () => {
      result.current.speak("Hello there.");
      await Promise.resolve();
      await Promise.resolve();
    });

    expect(window.speechSynthesis.speak).toHaveBeenCalledTimes(1);
    expect(spokenUtterance?.text).toBe("Hello there.");
    vi.unstubAllGlobals();
  });
});

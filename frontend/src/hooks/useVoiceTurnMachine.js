import { useCallback, useRef, useState } from "react";

const TRANSITIONS = {
  idle: new Set(["listening", "processing"]),
  listening: new Set(["idle", "processing"]),
  processing: new Set(["idle", "listening", "speaking"]),
  speaking: new Set(["idle", "listening", "processing"]),
};

/** Keep browser voice UI in one monotonic, interruption-safe turn lifecycle. */
export default function useVoiceTurnMachine(initialState = "idle") {
  const [state, setStateValue] = useState(initialState);
  const stateRef = useRef(initialState);

  const setState = useCallback((next) => {
    setStateValue((current) => {
      const candidate = typeof next === "function" ? next(current) : next;
      if (candidate === current || TRANSITIONS[current]?.has(candidate)) {
        stateRef.current = candidate;
        return candidate;
      }
      return current;
    });
  }, []);

  const interrupt = useCallback(() => setState("idle"), [setState]);

  return { state, setState, stateRef, interrupt };
}

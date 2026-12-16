// Simple Sci-Fi Sound Synthesizer using Web Audio API
// AudioContext is lazily created on first use to avoid browser autoplay policy warnings.

let audioCtx = null;

const getAudioCtx = () => {
  const Ctx = typeof window !== "undefined" ? (window.AudioContext || window.webkitAudioContext) : null;
  if (!Ctx) return null;
  if (!audioCtx) {
    audioCtx = new Ctx();
  }
  // Resume if suspended (browsers suspend until user gesture)
  if (audioCtx.state === "suspended") {
    void audioCtx.resume?.().catch?.(() => {});
  }
  return audioCtx;
};

const playTone = (freq, type, duration, delay = 0) => {
  try {
    const ctx = getAudioCtx();
    if (!ctx?.createOscillator || !ctx?.createGain) return;
    const osc = ctx.createOscillator();
    const gain = ctx.createGain();

    osc.type = type;
    osc.frequency.setValueAtTime(freq, ctx.currentTime + delay);

    gain.gain.setValueAtTime(0.1, ctx.currentTime + delay);
    gain.gain.exponentialRampToValueAtTime(0.001, ctx.currentTime + delay + duration);

    osc.connect(gain);
    gain.connect(ctx.destination);

    osc.start(ctx.currentTime + delay);
    osc.stop(ctx.currentTime + delay + duration);
  } catch {
    // Web Audio feedback is best-effort.
  }
};

export const playStartup = () => {
  try {
    const ctx = getAudioCtx();
    if (!ctx?.createOscillator || !ctx?.createGain) return;
    const osc = ctx.createOscillator();
    const gain = ctx.createGain();

    osc.frequency.setValueAtTime(100, ctx.currentTime);
    osc.frequency.exponentialRampToValueAtTime(800, ctx.currentTime + 1);

    gain.gain.setValueAtTime(0, ctx.currentTime);
    gain.gain.linearRampToValueAtTime(0.2, ctx.currentTime + 0.5);
    gain.gain.exponentialRampToValueAtTime(0.01, ctx.currentTime + 1.5);

    osc.connect(gain);
    gain.connect(ctx.destination);

    osc.start();
    osc.stop(ctx.currentTime + 1.5);
  } catch {
    // Web Audio feedback is best-effort.
  }
};

export const playListeningStart = () => {
    // Classic "Homing" chirp
    playTone(800, 'sine', 0.1);
    playTone(1200, 'sine', 0.1, 0.1);
};

export const playListeningStop = () => {
    // Confirmation "Done" chirp
    playTone(1200, 'sine', 0.1);
    playTone(600, 'sine', 0.1, 0.1);
};

export const playProcessing = () => {
    // Computational noise
    for (let i = 0; i < 3; i++) {
        playTone(400 + Math.random() * 200, 'square', 0.05, i * 0.08);
    }
};

export const playSuccess = () => {
  // Harmonious chord
  playTone(440, 'sine', 0.5);
  playTone(554, 'sine', 0.5); // C#
  playTone(659, 'sine', 0.5); // E
};

export const playConfirmationRequired = () => {
  try {
    const ctx = getAudioCtx();
    if (!ctx?.createOscillator || !ctx?.createGain) return;
    const now = ctx.currentTime;
    [440, 554.37].forEach((freq, i) => {
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.type = "triangle";
      osc.frequency.setValueAtTime(freq, now + i * 0.1);
      gain.gain.setValueAtTime(0.1, now + i * 0.1);
      gain.gain.exponentialRampToValueAtTime(0.001, now + i * 0.1 + 0.15);
      osc.connect(gain);
      gain.connect(ctx.destination);
      osc.start(now + i * 0.1);
      osc.stop(now + i * 0.1 + 0.15);
    });
  } catch {
    // Web Audio feedback is best-effort.
  }
};

export const playError = () => {
  try {
    const ctx = getAudioCtx();
    if (!ctx?.createOscillator || !ctx?.createGain) return;
    const now = ctx.currentTime;
    const osc = ctx.createOscillator();
    const gain = ctx.createGain();
    osc.type = "sawtooth";
    osc.frequency.setValueAtTime(150, now);
    osc.frequency.exponentialRampToValueAtTime(80, now + 0.2);
    gain.gain.setValueAtTime(0.12, now);
    gain.gain.exponentialRampToValueAtTime(0.001, now + 0.25);
    osc.connect(gain);
    gain.connect(ctx.destination);
    osc.start(now);
    osc.stop(now + 0.25);
  } catch {
    // Web Audio feedback is best-effort.
  }
};

export const playWakeWordDetected = () => {
  try {
    const ctx = getAudioCtx();
    if (!ctx?.createOscillator || !ctx?.createGain) return;
    const now = ctx.currentTime;
    const osc = ctx.createOscillator();
    const gain = ctx.createGain();
    osc.type = "sine";
    osc.frequency.setValueAtTime(880, now);
    osc.frequency.exponentialRampToValueAtTime(1320, now + 0.08);
    gain.gain.setValueAtTime(0.08, now);
    gain.gain.exponentialRampToValueAtTime(0.001, now + 0.15);
    osc.connect(gain);
    gain.connect(ctx.destination);
    osc.start(now);
    osc.stop(now + 0.15);
  } catch {
    // Web Audio feedback is best-effort.
  }
};

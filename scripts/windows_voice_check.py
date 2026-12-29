"""Offline synthetic speech loopback. No microphone or speaker access."""

import argparse
import io
import json
import sys
import time
from pathlib import Path

import numpy as np
import soundfile as sf

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from backend.voice.stt_service import STTService
from backend.voice.tts_service import TTSService


def convert(audio):
    pcm, sr = sf.read(io.BytesIO(audio), dtype="float32")
    if pcm.ndim > 1:
        pcm = pcm.mean(axis=1)
    x = np.arange(len(pcm))
    samples = np.interp(np.arange(0, len(pcm), sr / 16000), x, pcm)
    wav = io.BytesIO()
    sf.write(wav, samples, 16000, format="WAV", subtype="PCM_16")
    return wav


def probe(stt, tts):
    model = stt._get_vosk_model()
    vocab = {
        w: model.vosk_model_find_word(w) >= 0 for w in ["hey", "meero", "miro", "mirror", "nero"]
    }
    aliases = ["hey " + w for w in ("meero", "miro", "mirror", "nero") if vocab[w]]
    print(json.dumps(dict(vocabulary=vocab)))
    passed = True
    for text in [
        "hey meero",
        "hey miro",
        "hey mirror",
        "hey nero",
        "hey hero",
        "hello",
        "what time is it",
        "hey",
        "play music",
        "thank you",
    ]:
        audio = convert(tts.synthesize(text)).getvalue()
        match = stt.transcribe_keywords(audio, ("hey meero",)) == "hey meero"
        passed &= match == (text in ("hey meero", "hey miro"))
        print(
            json.dumps(
                dict(
                    synthetic=text,
                    free=stt.transcribe(audio),
                    grammar=stt.transcribe_keywords(audio, tuple(aliases)),
                    detected=match,
                )
            )
        )
    return int(not passed)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--count", type=int, default=100)
    parser.add_argument("--wake-probe", action="store_true")
    args = parser.parse_args()
    if args.count < 1:
        parser.error("count must be positive")
    texts = ("what time is it", "open notepad", "what is the date", "hello", "tell me a joke")
    tts = TTSService("sapi")
    stt = STTService("vosk")
    if args.wake_probe:
        return probe(stt, tts)
    synth = []
    recognize = []
    correct = 0
    for index in range(args.count):
        text = texts[index % len(texts)]
        start = time.perf_counter()
        audio = tts.synthesize(text)
        synth.append(time.perf_counter() - start)
        wav = convert(audio)
        start = time.perf_counter()
        recognized = stt.transcribe(wav.getvalue())
        recognize.append(time.perf_counter() - start)
        correct += text == recognized.strip().lower()

    def p95(times):
        return float(np.percentile(times[1:] or times, 95))

    print(
        json.dumps(
            dict(
                count=args.count,
                exact=correct,
                sapi_median=float(np.median(synth[1:] or synth)),
                sapi_p95=p95(synth),
                vosk_p95=p95(recognize),
            )
        )
    )
    return int(
        correct != args.count
        or np.median(synth[1:] or synth) > 0.5
        or max(p95(synth), p95(recognize)) > 2
    )


if __name__ == "__main__":
    raise SystemExit(main())

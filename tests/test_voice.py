import io
import json
import subprocess
import sys
import time
import types
import wave
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

import backend.app as app_module
from backend.schemas import CommandOutcome
from backend.voice.audio_utils import AudioValidationError, validate_wav_bytes
from backend.voice.conversational_stream import execute_conversational_stream
from backend.voice.stt_service import STTService, STTUnavailableError
from backend.voice.tts_service import TTSService, TTSUnavailableError
from backend.voice.turn_state import VoiceTurnRegistry
from backend.voice.voice_pipeline import LocalVoicePipeline
from backend.voice.wake_word import LocalWakeWordDetector
from core.action_result import CancellationToken


def wav_bytes(*, seconds=0.1, sample_rate=16000, channels=1, sample_width=2):
    output = io.BytesIO()
    with wave.open(output, "wb") as wav_file:
        wav_file.setnchannels(channels)
        wav_file.setsampwidth(sample_width)
        wav_file.setframerate(sample_rate)
        wav_file.writeframes(b"\x00" * int(seconds * sample_rate * channels * sample_width))
    return output.getvalue()


def test_audio_validation_accepts_bounded_mono_pcm_wav():
    info = validate_wav_bytes(wav_bytes())
    assert info.channels == 1
    assert info.sample_rate == 16000


@pytest.mark.parametrize(
    "audio",
    [
        b"",
        b"not-a-wav",
        wav_bytes(channels=2),
        wav_bytes(sample_rate=8000),
        wav_bytes(sample_width=1),
    ],
)
def test_audio_validation_rejects_invalid_audio(audio):
    with pytest.raises(AudioValidationError):
        validate_wav_bytes(audio)


def test_audio_validation_rejects_configured_size_and_duration_limits(monkeypatch):
    monkeypatch.setattr("config.VOICE_MAX_UPLOAD_BYTES", 20)
    with pytest.raises(AudioValidationError, match="size limit"):
        validate_wav_bytes(wav_bytes())

    monkeypatch.setattr("config.VOICE_MAX_UPLOAD_BYTES", 10 * 1024 * 1024)
    monkeypatch.setattr("config.VOICE_MAX_DURATION_SECONDS", 0.01)
    with pytest.raises(AudioValidationError, match="duration limit"):
        validate_wav_bytes(wav_bytes(seconds=0.1))


class FakeSTT:
    provider = "fake"

    def __init__(self, transcript="what time is it"):
        self.transcript = transcript

    def status(self):
        return {"provider": "fake", "available": True}

    def transcribe(self, _audio):
        return self.transcript


class FakeTTS:
    provider = "fake"

    def status(self):
        return {"provider": "fake", "available": True}

    def synthesize(self, _text):
        return b"RIFFfake"


class UnavailableTTS(FakeTTS):
    def synthesize(self, _text):
        raise TTSUnavailableError("Fake provider is unavailable")


class TimeoutTTS(FakeTTS):
    def synthesize(self, _text):
        raise TTSUnavailableError("Fake provider timed out")


class UnavailableSTT(FakeSTT):
    def transcribe(self, _audio):
        raise STTUnavailableError("Fake STT is unavailable")


def test_voice_pipeline_uses_same_command_gateway():
    calls = []
    pipeline = LocalVoicePipeline(FakeSTT(), FakeTTS())

    result = pipeline.execute(
        wav_bytes(),
        lambda text, **kwargs: calls.append((text, kwargs)) or CommandOutcome("Done", "success"),
    )

    assert calls[0][0] == "what time is it"
    assert calls[0][1]["mode"] == "local_voice"
    assert isinstance(result.outcome, CommandOutcome)
    assert result.audio == b"RIFFfake"
    assert [step["stage"] for step in result.outcome.metadata["decision_trace"]] == ["stt", "tts"]


def test_voice_confirmation_requires_spoken_yes():
    pipeline = LocalVoicePipeline(FakeSTT("maybe"), FakeTTS())
    result = pipeline.execute(
        wav_bytes(),
        lambda *_args, **_kwargs: pytest.fail("command must not execute"),
        pending_command="close spotify",
    )
    assert result.outcome.action_status == "confirmation_required"
    assert result.audio == b"RIFFfake"
    assert [step["stage"] for step in result.outcome.metadata["decision_trace"]] == [
        "stt",
        "voice_confirmation",
        "tts",
    ]


def test_voice_confirmation_cancellation_is_synthesized():
    pipeline = LocalVoicePipeline(FakeSTT("no"), FakeTTS())
    result = pipeline.execute(
        wav_bytes(),
        lambda *_args, **_kwargs: pytest.fail("command must not execute"),
        pending_command="close spotify",
    )

    assert result.outcome.action_status == "cancelled"
    assert result.audio == b"RIFFfake"
    assert result.outcome.metadata["decision_trace"][1]["status"] == "cancelled"


def test_voice_confirmation_executes_only_after_spoken_yes():
    calls = []
    pipeline = LocalVoicePipeline(FakeSTT("yes"), FakeTTS())
    pipeline.execute(
        wav_bytes(),
        lambda text, **kwargs: calls.append((text, kwargs)) or CommandOutcome("Done", "success"),
        pending_command="close spotify",
    )
    assert calls[0][1]["confirm"] is True
    assert calls[0][1]["pending_command"] == "close spotify"


def test_voice_trace_wraps_orchestrator_trace_and_excludes_private_text():
    private_transcript = "private spoken command"
    private_response = "private response text"
    pipeline = LocalVoicePipeline(FakeSTT(private_transcript), FakeTTS())
    outcome = CommandOutcome(
        private_response,
        "success",
        metadata={"decision_trace": [{"stage": "safety", "status": "allowed"}]},
    )

    result = pipeline.execute(wav_bytes(), lambda *_args, **_kwargs: outcome)

    trace = result.outcome.metadata["decision_trace"]
    assert [step["stage"] for step in trace] == ["stt", "safety", "tts"]
    assert trace[0]["provider"] == "fake"
    assert private_transcript not in json.dumps(trace)
    assert private_response not in json.dumps(trace)


def test_voice_trace_marks_disabled_and_unavailable_tts():
    disabled = LocalVoicePipeline(FakeSTT(), FakeTTS()).execute(
        wav_bytes(),
        lambda *_args, **_kwargs: CommandOutcome("Done", "success"),
        synthesize=False,
    )
    unavailable = LocalVoicePipeline(FakeSTT(), UnavailableTTS()).execute(
        wav_bytes(),
        lambda *_args, **_kwargs: CommandOutcome("Done", "success"),
    )

    assert disabled.outcome.metadata["decision_trace"][-1]["status"] == "skipped"
    assert unavailable.outcome.metadata["decision_trace"][-1]["status"] == "unavailable"
    assert unavailable.audio is None

    timed_out = LocalVoicePipeline(FakeSTT(), TimeoutTTS()).execute(
        wav_bytes(),
        lambda *_args, **_kwargs: CommandOutcome("Done", "success"),
    )
    assert timed_out.outcome.metadata["decision_trace"][-1]["reason"] == "timeout"


def test_voice_pipeline_rejects_empty_transcript_before_command_execution():
    pipeline = LocalVoicePipeline(FakeSTT(""), FakeTTS())

    with pytest.raises(ValueError, match="No speech was recognized"):
        pipeline.execute(
            wav_bytes(),
            lambda *_args, **_kwargs: pytest.fail("command must not execute"),
        )


def _make_vosk_model_dir(tmp_path):
    model_path = tmp_path / "vosk-model"
    for name in ("am", "conf", "graph"):
        (model_path / name).mkdir(parents=True)
    return model_path


def test_vosk_model_is_cached_but_recognizer_is_per_request(monkeypatch, tmp_path):
    loads = []
    recognizers = []

    class FakeModel:
        def __init__(self, path):
            loads.append(path)

    class FakeRecognizer:
        def __init__(self, model, sample_rate):
            recognizers.append((model, sample_rate))

        def AcceptWaveform(self, _chunk):
            return True

        def FinalResult(self):
            return '{"text": "hello"}'

    monkeypatch.setitem(
        sys.modules,
        "vosk",
        types.SimpleNamespace(Model=FakeModel, KaldiRecognizer=FakeRecognizer),
    )
    monkeypatch.setattr(
        "config.VOSK_MODEL_PATH",
        str(_make_vosk_model_dir(tmp_path)),
    )
    service = STTService("vosk")

    assert service.transcribe(wav_bytes()) == "hello"
    assert service.transcribe(wav_bytes()) == "hello"
    assert len(loads) == 1
    assert len(recognizers) == 2


def test_whisper_model_is_cached_across_transcriptions(monkeypatch, tmp_path):
    loads = []

    class Segment:
        text = " hello "

    class FakeWhisperModel:
        def __init__(self, path, **kwargs):
            loads.append((path, kwargs))

        def transcribe(self, _path, **_kwargs):
            return [Segment()], None

    model_path = tmp_path / "whisper-model"
    model_path.mkdir()
    monkeypatch.setitem(
        sys.modules,
        "faster_whisper",
        types.SimpleNamespace(WhisperModel=FakeWhisperModel),
    )
    monkeypatch.setattr("config.WHISPER_MODEL_PATH", str(model_path))
    service = STTService("faster-whisper")

    assert service.transcribe(wav_bytes()) == "hello"
    assert service.transcribe(wav_bytes()) == "hello"
    assert len(loads) == 1


def test_vosk_concurrent_initialization_loads_once(monkeypatch, tmp_path):
    loads = []

    class FakeModel:
        def __init__(self, _path):
            loads.append("load")
            time.sleep(0.02)

    monkeypatch.setitem(
        sys.modules,
        "vosk",
        types.SimpleNamespace(Model=FakeModel, KaldiRecognizer=object),
    )
    monkeypatch.setattr(
        "config.VOSK_MODEL_PATH",
        str(_make_vosk_model_dir(tmp_path)),
    )
    service = STTService("vosk")

    with ThreadPoolExecutor(max_workers=4) as executor:
        models = list(executor.map(lambda _index: service._get_vosk_model(), range(4)))

    assert len(loads) == 1
    assert all(model is models[0] for model in models)


def test_failed_vosk_initialization_can_retry(monkeypatch, tmp_path):
    attempts = []

    class RetryModel:
        def __init__(self, _path):
            attempts.append("attempt")
            if len(attempts) == 1:
                raise RuntimeError("load failed")

    monkeypatch.setitem(
        sys.modules,
        "vosk",
        types.SimpleNamespace(Model=RetryModel, KaldiRecognizer=object),
    )
    monkeypatch.setattr(
        "config.VOSK_MODEL_PATH",
        str(_make_vosk_model_dir(tmp_path)),
    )
    service = STTService("vosk")

    with pytest.raises(RuntimeError, match="load failed"):
        service._get_vosk_model()
    assert service._get_vosk_model() is not None
    assert len(attempts) == 2


def test_stt_status_does_not_load_model(monkeypatch, tmp_path):
    loads = []

    class FakeModel:
        def __init__(self, _path):
            loads.append("load")

    monkeypatch.setitem(
        sys.modules,
        "vosk",
        types.SimpleNamespace(Model=FakeModel, KaldiRecognizer=object),
    )
    monkeypatch.setattr("config.VOSK_MODEL_PATH", str(_make_vosk_model_dir(tmp_path)))

    assert STTService("vosk").status()["available"] is True
    assert loads == []


def test_piper_timeout_uses_configured_deadline(monkeypatch, tmp_path):
    model_path = tmp_path / "voice.onnx"
    model_path.write_bytes(b"model")
    monkeypatch.setattr("config.PIPER_MODEL_PATH", str(model_path))
    monkeypatch.setattr("config.VOICE_TTS_TIMEOUT_SECONDS", 7)
    monkeypatch.setattr("backend.voice.tts_service.shutil.which", lambda _name: "piper")

    def timeout(*_args, **kwargs):
        raise subprocess.TimeoutExpired("piper", kwargs["timeout"])

    monkeypatch.setattr("backend.voice.tts_service.subprocess.run", timeout)

    with pytest.raises(TTSUnavailableError, match="timed out"):
        TTSService._piper("hello")


def test_sapi_timeout_uses_configured_deadline(monkeypatch):
    monkeypatch.setattr("config.VOICE_TTS_TIMEOUT_SECONDS", 4)
    monkeypatch.setattr(TTSService, "_sapi_supported", staticmethod(lambda: True))

    def timeout(*_args, **kwargs):
        raise subprocess.TimeoutExpired("powershell", kwargs["timeout"])

    monkeypatch.setattr("backend.voice.tts_service.subprocess.run", timeout)

    with pytest.raises(TTSUnavailableError, match="timed out"):
        TTSService._sapi("hello")


def test_voice_transcribe_endpoint_is_local_and_protected(monkeypatch):
    monkeypatch.setattr(
        app_module,
        "voice_pipeline",
        LocalVoicePipeline(FakeSTT("hello"), FakeTTS()),
    )
    monkeypatch.setattr(app_module.config, "MEERO_API_KEY", "voice-key")
    client = TestClient(app_module.app)

    unauthorized = client.post(
        "/voice/transcribe",
        files={"audio": ("voice.wav", wav_bytes(), "audio/wav")},
    )
    assert unauthorized.status_code == 401

    response = client.post(
        "/voice/transcribe",
        files={"audio": ("voice.wav", wav_bytes(), "audio/wav")},
        headers={"x-meero-api-key": "voice-key"},
    )
    assert response.status_code == 200
    assert response.json()["transcript"] == "hello"


def test_voice_endpoint_rejects_remote_requests(monkeypatch):
    monkeypatch.setattr(
        app_module,
        "voice_pipeline",
        LocalVoicePipeline(FakeSTT("hello"), FakeTTS()),
    )
    monkeypatch.setattr(app_module.config, "MEERO_API_KEY", "")
    remote_client = TestClient(app_module.app, client=("203.0.113.10", 5000))

    response = remote_client.post(
        "/voice/transcribe",
        files={"audio": ("voice.wav", wav_bytes(), "audio/wav")},
    )

    assert response.status_code == 403


def test_voice_transcribe_endpoint_returns_safe_unavailable_response(monkeypatch):
    monkeypatch.setattr(
        app_module,
        "voice_pipeline",
        LocalVoicePipeline(UnavailableSTT(), FakeTTS()),
    )
    monkeypatch.setattr(app_module.config, "MEERO_API_KEY", "")
    client = TestClient(app_module.app)

    response = client.post(
        "/voice/transcribe",
        files={"audio": ("voice.wav", wav_bytes(), "audio/wav")},
    )

    assert response.status_code == 503
    assert response.json()["detail"] == "Fake STT is unavailable"
    assert response.json()["error_id"] == response.headers["x-request-id"]


def test_voice_command_empty_transcript_returns_stable_validation_error(monkeypatch):
    monkeypatch.setattr(
        app_module,
        "voice_pipeline",
        LocalVoicePipeline(FakeSTT(""), FakeTTS()),
    )
    monkeypatch.setattr(app_module.config, "MEERO_API_KEY", "")
    client = TestClient(app_module.app)

    response = client.post(
        "/voice-command",
        files={"audio": ("voice.wav", wav_bytes(), "audio/wav")},
    )

    assert response.status_code == 400
    assert response.json()["detail"] == "No speech was recognized"
    assert response.json()["error_id"] == response.headers["x-request-id"]


def test_voice_command_preserves_schema_and_returns_text_when_tts_is_unavailable(monkeypatch):
    monkeypatch.setattr(
        app_module,
        "voice_pipeline",
        LocalVoicePipeline(FakeSTT("what time is it"), UnavailableTTS()),
    )
    monkeypatch.setattr(app_module.config, "MEERO_API_KEY", "")
    client = TestClient(app_module.app)

    response = client.post(
        "/voice-command",
        files={"audio": ("voice.wav", wav_bytes(), "audio/wav")},
    )

    assert response.status_code == 200
    payload = response.json()
    assert set(payload) == {
        "transcript",
        "response",
        "action_status",
        "sentiment",
        "pending_command",
        "command_id",
        "approval_token",
        "suggested_action",
        "metadata",
        "audio_base64",
        "audio_mime_type",
    }
    assert payload["transcript"] == "what time is it"
    assert payload["response"]
    assert payload["audio_base64"] is None
    assert payload["audio_mime_type"] is None
    assert payload["metadata"]["decision_trace"][-1]["status"] == "unavailable"


def test_voice_command_synthesize_false_skips_tts(monkeypatch):
    monkeypatch.setattr(
        app_module,
        "voice_pipeline",
        LocalVoicePipeline(FakeSTT("what time is it"), FakeTTS()),
    )
    monkeypatch.setattr(app_module.config, "MEERO_API_KEY", "")
    client = TestClient(app_module.app)

    response = client.post(
        "/voice-command",
        data={"synthesize": "false"},
        files={"audio": ("voice.wav", wav_bytes(), "audio/wav")},
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["audio_base64"] is None
    assert payload["metadata"]["decision_trace"][-1] == {
        "stage": "tts",
        "status": "skipped",
        "provider": "fake",
        "reason": "disabled",
    }


def test_split_text_into_chunks():
    from backend.voice.tts_service import split_text_into_chunks

    assert split_text_into_chunks("") == []
    assert split_text_into_chunks("Hello world.") == ["Hello world."]

    long_text = (
        "Hello Roshan! Today the weather in Chennai is sunny and warm. "
        "The current temperature is 28 degrees celsius with gentle breeze. "
        "Have a wonderful and productive day ahead."
    )
    chunks = split_text_into_chunks(long_text, min_chars=50, max_chars=120)
    assert len(chunks) >= 2
    for c in chunks:
        assert len(c) > 0


def test_voice_command_stream_ndjson_events(monkeypatch):
    monkeypatch.setattr(
        app_module,
        "voice_pipeline",
        LocalVoicePipeline(FakeSTT("what time is it"), FakeTTS()),
    )
    monkeypatch.setattr(app_module.config, "MEERO_API_KEY", "")
    client = TestClient(app_module.app)

    response = client.post(
        "/voice-command/stream",
        data={"synthesize": "true", "audio_mode": "chunked"},
        files={"audio": ("voice.wav", wav_bytes(), "audio/wav")},
    )

    assert response.status_code == 200
    assert "application/x-ndjson" in response.headers.get("content-type", "")

    lines = [json.loads(line) for line in response.text.strip().split("\n") if line.strip()]
    types = [line["type"] for line in lines]

    assert "trace" in types
    assert "transcript" in types
    assert "text_final" in types
    assert "audio_chunk" in types
    assert "done" in types

    # Check transcript content
    transcript_event = next(item for item in lines if item["type"] == "transcript")
    assert transcript_event["text"] == "what time is it"

    # Check privacy: trace items must not contain command transcript or response
    traces = [item for item in lines if item["type"] == "trace"]
    trace_dump = json.dumps(traces)
    assert "what time is it" not in trace_dump


def test_voice_synthesize_stream_ndjson_events(monkeypatch):
    monkeypatch.setattr(
        app_module,
        "voice_pipeline",
        LocalVoicePipeline(FakeSTT(), FakeTTS()),
    )
    monkeypatch.setattr(app_module.config, "MEERO_API_KEY", "")
    client = TestClient(app_module.app)

    response = client.post(
        "/voice/synthesize/stream",
        json={"text": "Test synthesis text for streaming", "audio_mode": "chunked"},
    )

    assert response.status_code == 200
    assert "application/x-ndjson" in response.headers.get("content-type", "")

    lines = [json.loads(line) for line in response.text.strip().split("\n") if line.strip()]
    types = [line["type"] for line in lines]

    assert "audio_chunk" in types
    assert "done" in types


class KeywordSTT(FakeSTT):
    def __init__(self, transcript="hey meero"):
        super().__init__(transcript)
        self.phrases = None

    def transcribe_keywords(self, _audio, phrases):
        self.phrases = phrases
        return self.transcript


def test_local_wake_detector_uses_local_keyword_grammar_without_recording_text():
    stt = KeywordSTT("background noise hey meero")
    detection = LocalWakeWordDetector(stt, phrases=("hey meero",)).detect(wav_bytes())

    assert detection.detected is True
    assert stt.phrases == ("hey meero",)
    assert detection.provider == "fake"


def test_conversational_stream_overlaps_text_and_sentence_audio():
    pipeline = LocalVoicePipeline(FakeSTT("tell me something"), FakeTTS())

    def command(_transcript, **kwargs):
        kwargs["on_text_delta"]("First sentence. ")
        kwargs["on_text_delta"]("Second sentence.")
        return CommandOutcome("First sentence. Second sentence.", "succeeded")

    events = list(execute_conversational_stream(pipeline, wav_bytes(), command))
    event_types = [event["type"] for event in events]

    assert event_types.count("text_delta") == 2
    assert "audio_chunk" in event_types
    assert event_types.index("audio_chunk") < event_types.index("text_final")
    assert event_types[-1] == "done"


def test_conversational_stream_honours_turn_cancellation_before_inference():
    token = CancellationToken()
    token.cancel()
    events = list(
        execute_conversational_stream(
            LocalVoicePipeline(FakeSTT(), FakeTTS()),
            wav_bytes(),
            lambda *_args, **_kwargs: pytest.fail("command must not execute"),
            cancellation_token=token,
        )
    )

    assert events[0]["action_status"] == "cancelled"
    assert events[-1] == {"type": "done"}


def test_voice_turn_cancel_endpoint_targets_the_matching_session(monkeypatch):
    registry = VoiceTurnRegistry()
    turn = registry.start(
        command_id="voice-turn-123", session_id="voice-session", client_identity="testclient"
    )
    monkeypatch.setattr(app_module, "_voice_turns", registry)
    monkeypatch.setattr(app_module.config, "MEERO_API_KEY", "")
    client = TestClient(app_module.app)

    response = client.post(
        "/voice-turns/voice-turn-123/cancel", json={"session_id": "voice-session"}
    )

    assert response.status_code == 200
    assert response.json()["status"] == "cancelled"
    assert turn.cancellation.is_cancelled()


def test_voice_command_and_stream_do_not_execute_pending_command_on_spoken_no(monkeypatch):
    monkeypatch.setattr(app_module.config, "MEERO_API_KEY", "")
    monkeypatch.setattr(app_module.config, "LOCAL_DESKTOP_MODE", True)
    monkeypatch.setattr(app_module.config, "WEB_SAFE_MODE", False)
    monkeypatch.setattr(app_module.config, "APP_CLOSE_ALLOWLIST", ("notepad",))
    monkeypatch.setattr(
        app_module,
        "voice_pipeline",
        LocalVoicePipeline(FakeSTT("no"), FakeTTS()),
    )
    token = app_module._approval_store.issue(
        command="close notepad", session_id="voice-sec", client_identity="testclient"
    ).token
    client = TestClient(app_module.app)

    resp = client.post(
        "/voice-command",
        data={"approval_token": token, "session_id": "voice-sec"},
        files={"audio": ("voice.wav", wav_bytes(), "audio/wav")},
    )
    assert resp.status_code == 200
    assert resp.json()["action_status"] == "cancelled"

    token2 = app_module._approval_store.issue(
        command="close notepad", session_id="voice-sec", client_identity="testclient"
    ).token
    stream_resp = client.post(
        "/voice-command/stream",
        data={"approval_token": token2, "session_id": "voice-sec"},
        files={"audio": ("voice.wav", wav_bytes(), "audio/wav")},
    )
    assert stream_resp.status_code == 200
    events = [json.loads(line) for line in stream_resp.text.strip().split("\n") if line.strip()]
    final_evt = next(evt for evt in events if evt["type"] == "text_final")
    assert final_evt["action_status"] == "cancelled"

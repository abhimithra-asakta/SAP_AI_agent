"""Voice: audio decoding, input checks and the /transcribe endpoint's error path (no Whisper model needed)."""
import io
import sys
import threading
import time
import wave
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from agent import speech  # noqa: E402


def wav_bytes(seconds=1.0, rate=44_100, freq=440.0) -> bytes:
    t = np.arange(int(seconds * rate)) / rate
    pcm = (0.3 * np.sin(2 * np.pi * freq * t) * 32767).astype(np.int16)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate); w.writeframes(pcm.tobytes())
    return buf.getvalue()


def test_decode_resamples_to_16k_mono():
    samples = speech.decode(wav_bytes(seconds=1.0, rate=44_100))
    assert samples.dtype == np.float32 and abs(len(samples) - 16_000) < 200
    assert 0.2 < np.abs(samples).max() <= 1.0


@pytest.mark.parametrize("audio, message", [(b"", "no audio"), (b"x" * 2000, "could not read"),
                                            (b"0" * (11 * 1024 * 1024), "too long")])
def test_bad_audio_is_rejected(audio, message):
    with pytest.raises(speech.AudioError) as e:
        speech.transcribe(audio)
    assert message in str(e.value)


def test_too_long_recording(monkeypatch):
    monkeypatch.setattr(speech.config, "MAX_AUDIO_SECONDS", 1)
    with pytest.raises(speech.AudioError) as e:
        speech.transcribe(wav_bytes(seconds=2.0))
    assert "too long" in str(e.value)


def test_vocabulary_hint_has_our_terms():
    hint = speech.vocabulary_hint()
    assert all(w in hint for w in ("APSPDCL", "DGVCL", "Kadapa", "kVA", "crore"))


def test_transcribe_endpoint_returns_400_for_bad_audio():
    from fastapi.testclient import TestClient
    from agent.api import app
    client = TestClient(app)                     # no `with`: skips the start-up warm-up
    r = client.post("/transcribe", files={"audio": ("q.webm", b"not audio" * 300, "audio/webm")})
    assert r.status_code == 400 and "could not read" in r.json()["detail"]


def test_wake_mode_uses_fast_model_and_wake_word_hint(monkeypatch):
    seen = {}

    class FakeModel:
        def transcribe(self, samples, **kw):
            seen.update(kw)
            info = type("Info", (), {"language": "en", "duration": 1.0})()
            return [type("Seg", (), {"text": " Wake up bot"})()], info

    monkeypatch.setattr(speech, "_model", lambda size: seen.setdefault("size", size) and FakeModel())
    out = speech.transcribe(wav_bytes(seconds=1.0), wake=True)
    assert out["text"] == "Wake up bot" and out["wake"] and out["live"]
    assert seen["size"] == speech.config.WHISPER_LIVE_MODEL
    assert seen["initial_prompt"] == speech.config.WAKE_HINT and seen["beam_size"] == 1 and seen["without_timestamps"]


def test_live_caption_is_skipped_while_whisper_is_busy(monkeypatch):
    monkeypatch.setattr(speech, "_model", lambda size: pytest.fail("Whisper should not run"))
    monkeypatch.setattr(speech, "_WHISPER", speech.JobQueue())
    speech._WHISPER.acquire(speech.QUESTION)     # another transcription in progress
    out = speech.transcribe(wav_bytes(seconds=1.0), live=True)
    assert out["text"] == "" and out["skipped"]


def test_live_caption_leaves_out_the_cut_off_last_word(monkeypatch):
    seen = []

    class FakeModel:
        def transcribe(self, samples, **kw):
            info = type("Info", (), {"language": "en", "duration": 1.0})()
            return [type("Seg", (), {"text": " Show me the top fi"})()], info

    monkeypatch.setattr(speech, "_model", lambda size: seen.append(size) or FakeModel())
    assert speech.transcribe(wav_bytes(), live=True)["text"] == "Show me the top"
    assert speech.transcribe(wav_bytes())["text"] == "Show me the top fi"       # the final text is complete
    assert speech.transcribe(wav_bytes(), stop=True)["text"] == "Show me the top fi"
    assert seen == [speech.config.WHISPER_CAPTION_MODEL, speech.config.WHISPER_MODEL, speech.config.WHISPER_LIVE_MODEL]


def test_stop_goes_first_and_is_never_skipped(monkeypatch):
    """With Whisper busy, a waiting "stop" clip runs before a question and a wake clip that came earlier."""
    order = []

    class FakeModel:
        def transcribe(self, samples, **kw):
            order.append(kw["initial_prompt"])
            info = type("Info", (), {"language": "en", "duration": 1.0})()
            return [type("Seg", (), {"text": "Stop."})()], info

    monkeypatch.setattr(speech, "_model", lambda size: FakeModel())
    queue = speech.JobQueue()
    monkeypatch.setattr(speech, "_WHISPER", queue)
    queue.acquire(speech.QUESTION)
    threads = []
    for n, kw in enumerate(({"wake": True}, {}, {"stop": True}), start=1):
        threads.append(threading.Thread(target=speech.transcribe, args=(wav_bytes(seconds=0.2),), kwargs=kw))
        threads[-1].start()
        deadline = time.time() + 10
        while len(queue._waiting) < n and time.time() < deadline:
            time.sleep(0.01)
    assert not queue.try_acquire()               # captions do not jump the queue
    queue.release()
    for t in threads:
        t.join(timeout=10)
    assert order == [None, speech.vocabulary_hint(), speech.config.WAKE_HINT]
    assert queue.try_acquire()                   # free again afterwards


def test_page_never_uses_the_browser_speech_service():
    page = (Path(speech.__file__).parent / "static" / "index.html").read_text(encoding="utf-8")
    assert "SpeechRecognition" not in page       # Chrome's sends the audio to Google


@pytest.mark.parametrize("heard, fixed", [
    ("Top 5 customers in FI 2025-26.", "Top 5 customers in FY 2025-26."),
    ("Revenue for F.Y. 2025-26", "Revenue for FY 2025-26"),
    ("Sales in F Y 2025", "Sales in FY 2025"),
    ("Revenue for FY 2025-26", "Revenue for FY 2025-26"),
    ("Five customers in Fiji", "Five customers in Fiji"),
])
def test_fy_spellings_are_fixed(heard, fixed):
    assert speech.tidy(heard) == fixed

"""Speech to text on this machine with faster-whisper: no audio leaves the company.

The browser or phone records a short clip (webm/ogg/mp4/wav); `transcribe()` returns the text. The clip is
decoded in memory with PyAV (installed with faster-whisper) into 16 kHz mono samples, so no ffmpeg install
is needed. We decode it ourselves because faster-whisper's own decoder passes an option PyAV 19 removed.
Our vocabulary (customer short names, KDP, kVA, lakh/crore) is given to Whisper as a hint so it spells
those words the way the rest of the agent expects.
"""
import heapq
import io
import itertools
import os
import threading
import time
from functools import lru_cache

import re

import numpy as np
import yaml

from . import config


class AudioError(ValueError):
    pass


# Whisper uses every CPU core; two jobs at once take far longer than one after the other (a 4 s job
# took 38 s when live captions overlapped it). So jobs queue here, and a live caption is skipped
# instead of waiting, because it is only a preview. Among waiting jobs "stop" goes first, then questions,
# then wake-word clips; a running job is never interrupted.
class JobQueue:
    """A lock whose waiters are served by priority (lowest number first), then in order of arrival."""

    def __init__(self):
        self._cond = threading.Condition()
        self._busy = False
        self._waiting: list = []
        self._order = itertools.count()

    def try_acquire(self) -> bool:
        with self._cond:
            if self._busy or self._waiting:
                return False
            self._busy = True
            return True

    def acquire(self, priority: int) -> None:
        with self._cond:
            me = (priority, next(self._order))
            heapq.heappush(self._waiting, me)
            self._cond.wait_for(lambda: not self._busy and self._waiting[0] == me)
            heapq.heappop(self._waiting)
            self._busy = True

    def release(self) -> None:
        with self._cond:
            self._busy = False
            self._cond.notify_all()


STOP, QUESTION, WAKE = 0, 1, 2
_WHISPER = JobQueue()


@lru_cache(maxsize=3)
def _model(size: str):
    from faster_whisper import WhisperModel           # imported here: only the voice feature needs it
    return WhisperModel(size, device="cpu", compute_type="int8", cpu_threads=os.cpu_count() or 4)


@lru_cache(maxsize=1)
def vocabulary_hint() -> str:
    """A short sentence full of our terms. Whisper treats it as preceding text and copies their spelling."""
    g = yaml.safe_load((config.KNOWLEDGE_DIR / "glossary.yaml").read_text(encoding="utf-8"))
    aliases = [a["alias"] for a in g.get("aliases", [])]
    terms = ["KDP", "Kadapa", "kVA", "MVA", "lakh", "crore", "FY 2025-26", "Q1", "Q4", "debit note", "credit note",
             "amorphous", "CRGO", "star rating", "export", "domestic", "Andhra Pradesh", "Telangana", "Gujarat"]
    return "Sales questions about " + ", ".join(terms + aliases) + "."


SAMPLE_RATE = 16_000


def decode(audio: bytes) -> np.ndarray:
    """Any browser/phone recording (webm, ogg, mp4/m4a, wav) -> float32 mono samples at 16 kHz."""
    import av
    chunks = []
    resampler = av.AudioResampler(format="s16", layout="mono", rate=SAMPLE_RATE)
    with av.open(io.BytesIO(audio), mode="r") as container:
        for frame in container.decode(audio=0):
            frame.pts = None
            for out in resampler.resample(frame):
                chunks.append(out.to_ndarray().reshape(-1))
        for out in resampler.resample(None):
            chunks.append(out.to_ndarray().reshape(-1))
    if not chunks:
        raise AudioError("the recording has no sound")
    return np.concatenate(chunks).astype(np.float32) / 32768.0


# Ways Whisper writes "FY" before a year ("FI 2025-26", "F Y 2025", "F.Y. 2025-26"); the rest of the agent
# reads FY, so a misspelt one sent simple questions the slow way.
_FY = re.compile(r"\b(?:F\.? ?[IY]\.?|Effie|FYI)\s*(?=(?:20)?\d{2}\b|\d{4})", re.I)


def tidy(text: str) -> str:
    return _FY.sub("FY ", text).replace("FY  ", "FY ")


def warm_up() -> None:
    _model(config.WHISPER_MODEL)
    _model(config.WHISPER_LIVE_MODEL)
    _model(config.WHISPER_CAPTION_MODEL)


def transcribe(audio: bytes, live: bool = False, wake: bool = False, stop: bool = False) -> dict:
    """live=True: the recording so far, while the user is still speaking. Uses the smallest model so the
    words can follow the voice; the final call (live=False) uses the accurate model.
    stop=True: a short clip heard while the assistant is speaking, checked for "stop". Fast model, first in
    the queue and never skipped.
    wake=True: a short clip heard while the page waits for "Wake up bot". Fast model, with only the wake
    word as the hint: without it Whisper heard half of noisy test clips as "Wake up, boss" or "Wait a
    minute", with it 12 of 12, and no false wakes on other speech or noise."""
    short = wake or stop                          # short clips: fast model, always transcribed
    live = live or short
    if not audio:
        raise AudioError("no audio received")
    if len(audio) > config.MAX_AUDIO_BYTES:
        raise AudioError("recording too long; keep questions under a minute")
    t0 = time.time()
    try:
        samples = decode(audio)
        if len(samples) / SAMPLE_RATE > config.MAX_AUDIO_SECONDS:
            raise AudioError("recording too long; keep questions under a minute")
        if live and not short:
            if not _WHISPER.try_acquire():
                return {"text": "", "live": True, "wake": False, "skipped": True, "language": None,
                        "audio_seconds": round(len(samples) / SAMPLE_RATE, 1), "seconds": 0.0}
        else:
            _WHISPER.acquire(STOP if stop else WAKE if wake else QUESTION)
        try:
            model = _model(config.WHISPER_LIVE_MODEL if short else
                           config.WHISPER_CAPTION_MODEL if live else config.WHISPER_MODEL)
            segments, info = model.transcribe(
                samples,
                language=config.WHISPER_LANGUAGE or None,
                initial_prompt=config.WAKE_HINT if wake else None if stop else vocabulary_hint(),
                beam_size=1,                           # greedy: same words as a 5-way search here, 20% faster
                without_timestamps=True,
                vad_filter=True,                       # drop silence at the start and end
                condition_on_previous_text=False,
            )
            text = tidy(" ".join(s.text.strip() for s in segments).strip())   # decoding happens here, inside the lock
            if live and not short:
                # The recording so far usually stops in the middle of a word, and Whisper turns the cut-off
                # word into another one ("top fi-" became a swear word). Show it once it is complete.
                text = " ".join(text.split()[:-1])
        finally:
            _WHISPER.release()
    except AudioError:
        raise
    except Exception as e:                        # undecodable or empty audio
        raise AudioError(f"could not read the recording ({type(e).__name__})") from e
    return {"text": text, "live": live, "wake": wake, "language": info.language, "audio_seconds": round(info.duration, 1),
            "seconds": round(time.time() - t0, 1)}

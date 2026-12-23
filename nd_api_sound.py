# SPDX-License-Identifier: GPL-3.0-or-later
"""Short local approval cues. Never play a path from a request or launcher config."""
from functools import lru_cache
from io import BytesIO
from math import exp, sin, tau
from pathlib import Path
import os
import struct
import tempfile
from threading import Lock, Thread
import time
import wave

MAX_BYTES = 4 * 1024 * 1024
MAX_SECONDS = 10


def _wav(rate, channels, width, frames):
    buffer = BytesIO()
    with wave.open(buffer, "wb") as stream:
        stream.setparams((channels, width, rate, 0, "NONE", ""))
        stream.writeframes(frames)
    return buffer.getvalue()


@lru_cache(maxsize=1)
def chime():
    rate = 24000
    def note(t, pitch):
        if t <= 0:
            return 0
        return min(t / .014, 1) * exp(-11 * t) * sin(tau * pitch * t)
    data = bytearray()
    for i in range(int(.42 * rate)):
        t = i / rate
        level = (note(t, 587.33) + .8 * note(t - .115, 880)) * min(1, (.42 - t) / .04)
        data.extend(struct.pack("<h", round(3600 * level)))
    return _wav(rate, 1, 2, data)


def read_sound(path):
    """Bound input before parsing. Keep PCM only, discard metadata and trailing chunks."""
    with path.open("rb") as f:
        data = f.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError("size")
    try:
        with wave.open(BytesIO(data), "rb") as stream:
            channels, width, rate, n, codec, _ = stream.getparams()
            if (codec != "NONE" or channels not in (1, 2) or width not in (1, 2)
                    or not 8000 <= rate <= 96000 or not 0 < n <= MAX_SECONDS * rate):
                raise ValueError("format")
            pcm = stream.readframes(n)
            if len(pcm) != n * channels * width:
                raise ValueError("length")
    except (EOFError, wave.Error, struct.error) as exc:
        raise ValueError("wav") from exc
    return _wav(rate, channels, width, pcm)


class ApprovalSound:
    def __init__(self, directory):
        self.path = directory / "approval.wav"
        self.custom = None
        self.busy = Lock()
        self.next_alert = 0
        try:
            self.custom = read_sound(self.path)
        except (OSError, ValueError):
            pass  # Missing or damaged profile audio falls back to the built-in cue.

    def select(self, source):
        data = read_sound(source)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        f = tempfile.NamedTemporaryFile(dir=self.path.parent, delete=False)
        tmp = Path(f.name)
        try:
            with f:
                f.write(data)
            os.replace(tmp, self.path)
        finally:
            tmp.unlink(missing_ok=True)
        self.custom = data

    def reset(self):
        self.path.unlink(missing_ok=True)
        self.custom = None

    def play(self, failed, *, preview=False):
        now = time.monotonic()
        if not preview and now < self.next_alert:
            return
        if not self.busy.acquire(blocking=False):
            return
        if not preview:
            self.next_alert = now + 3
        sound = self.custom

        def worker():
            try:
                import winsound
                winsound.PlaySound(sound or chime(), winsound.SND_MEMORY | winsound.SND_NODEFAULT)
            except (ImportError, RuntimeError, OSError):
                failed()
            finally:
                self.busy.release()

        try:
            Thread(target=worker, daemon=True).start()
        except RuntimeError:
            self.busy.release()
            failed()

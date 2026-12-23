# SPDX-License-Identifier: GPL-3.0-or-later
from io import BytesIO
from pathlib import Path
from struct import iter_unpack
import sys
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import wave

from nd_api_sound import ApprovalSound, MAX_BYTES, _wav, chime, read_sound


class SoundTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.source = Path(temp.name) / "сигнал.wav"
        self.profile = Path(temp.name) / "profile"
        self.sound = ApprovalSound(self.profile)

    def test_chime(self):
        with wave.open(BytesIO(chime())) as f:
            self.assertEqual(f.getparams()[:4], (1, 2, 24000, 10080))
            samples = [s for s, in iter_unpack("<h", f.readframes(f.getnframes()))]
        self.assertTrue(1000 < max(map(abs, samples)) < 5000)
        self.assertEqual(samples[0], 0)
        self.assertLess(abs(samples[-1]), 2)

    def test_copy_and_reset(self):
        data = _wav(44100, 2, 1, b"\x80" * 8820)
        self.source.write_bytes(data + b"metadata")
        self.sound.select(self.source)
        self.source.unlink()
        self.assertEqual(ApprovalSound(self.profile).custom, data)
        self.sound.reset()
        self.assertIsNone(ApprovalSound(self.profile).custom)
        self.assertFalse(self.sound.path.exists())

    def test_bad_files_do_not_replace_good_audio(self):
        self.source.write_bytes(chime())
        self.sound.select(self.source)
        for data in (b"", b"RIFF", b"hello", chime()[:-20], b"0" * (MAX_BYTES+1),
                     _wav(8000, 1, 2, b""), _wav(8000, 1, 1, bytes(80001)),
                     _wav(48000, 3, 2, bytes(600)), _wav(44100, 1, 3, bytes(300)),
                     _wav(4800, 1, 2, bytes(200)), _wav(192000, 1, 2, bytes(200))):
            self.source.write_bytes(data)
            with self.assertRaises(ValueError):
                self.sound.select(self.source)
            self.assertEqual(read_sound(self.sound.path), chime())
        self.sound.path.write_bytes(b"corrupt")
        self.assertIsNone(ApprovalSound(self.profile).custom)

    def test_replace_failure_keeps_previous_selection(self):
        self.source.write_bytes(chime())
        with patch("nd_api_sound.os.replace", side_effect=PermissionError):
            with self.assertRaises(PermissionError):
                self.sound.select(self.source)
        self.assertEqual(list(self.profile.iterdir()), [])
        self.assertIsNone(self.sound.custom)

    def test_audio_thread_throttles_and_does_not_overlap(self):
        started, finish = Event(), Event()
        failed = Mock()
        def hold(*args):
            started.set()
            finish.wait(3)
        win = SimpleNamespace(PlaySound=Mock(side_effect=hold), SND_MEMORY=4, SND_NODEFAULT=2)
        with patch.dict(sys.modules, winsound=win):
            self.sound.play(failed)
            self.assertTrue(started.wait(2))
            self.sound.play(failed, preview=True)
            finish.set()
            self.assertTrue(self.sound.busy.acquire(timeout=2))
            self.sound.busy.release()
            self.sound.play(failed)
            win.PlaySound.assert_called_once_with(chime(), 6)
            failed.assert_not_called()
            win.PlaySound.side_effect = RuntimeError
            self.sound.play(failed, preview=True)
            self.assertTrue(self.sound.busy.acquire(timeout=2))
            self.sound.busy.release()
            failed.assert_called_once_with()

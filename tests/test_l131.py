# SPDX-License-Identifier: GPL-3.0-or-later
"""Bounded MCP output and safe keyboard confirmation."""
import base64
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import Mock
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import nd_generation_contract as gc
from nd_mcp import Session, Failure, INLINE_BYTES, INLINE_JSON


class ResultTests(unittest.TestCase):
    def media(self, n, mime="image/png", **meta):
        bridge = Mock()
        raw = base64.b64encode(bytes(n)).decode("ascii")
        data = dict(file=dict(bytes=n, mime=mime, sha256="0"*64), base64=raw, **meta)
        bridge.call.return_value = data
        reply = Session(bridge).call_tool("comfyui_result", {})
        bridge.call.assert_called_once()
        self.assertEqual(data["base64"], raw)
        text = json.loads(reply["content"][0]["text"])
        self.assertNotIn("base64", text)
        self.assertEqual(text["file"], data["file"])
        return text, reply["content"]

    def test_small_and_threshold(self):
        for size in (INLINE_BYTES-1, INLINE_BYTES):
            data, blocks = self.media(size)
            self.assertNotIn("chunked", data)
            self.assertEqual(len(blocks), 2)
            self.assertEqual(len(base64.b64decode(blocks[1]["data"])), size)
            self.assertLess(len(json.dumps(blocks)), INLINE_JSON)

    def test_large_files(self):
        for n in (INLINE_BYTES+1, gc.MAX_FILE-1, gc.MAX_FILE):
            for mime in ("image/png","audio/flac","video/mp4"):
                with self.subTest(n=n, mime=mime):
                    data, blocks = self.media(n,mime)
                    self.assertEqual(len(blocks),1)
                    self.assertIs(data["chunked"],True)
                    self.assertEqual((data["next_offset"],data["chunk_bytes"]),(0,gc.CHUNK))
                    self.assertLess(len(json.dumps(blocks)),1024)

    def test_reject_too_large(self):
        with self.assertRaisesRegex(Failure,"oversized"):
            self.media(gc.MAX_FILE+1)

    def test_escaped_metadata_counts(self):
        data, blocks = self.media(INLINE_BYTES, note="中"*190000)
        self.assertTrue(data["chunked"])
        self.assertEqual(len(blocks),1)

    def test_replay_and_offset(self):
        bridge = Mock()
        raw = dict(file=dict(bytes=gc.MAX_FILE,mime="image/png"),base64="YQ==",offset=0,next_offset=1)
        bridge.call.return_value = raw
        session = Session(bridge)
        for i in range(2):
            res = session.call_tool("comfyui_result",dict(offset=0))
            self.assertEqual(json.loads(res["content"][0]["text"]),raw)
        with self.assertRaisesRegex(Failure,"invalid_result"):
            session.call_tool("comfyui_result",{})


class ConfirmationTests(unittest.TestCase):
    def test_dialog_keys(self):
        subprocess.run([sys.executable,"-B",str(Path(__file__).resolve())],
                       cwd=Path(__file__).resolve().parents[1],
                       env=dict(os.environ,QT_QPA_PLATFORM="offscreen"),check=True,timeout=35)


if __name__=="__main__":
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
    from PySide6.QtCore import Qt, QEvent
    from PySide6.QtGui import QKeyEvent
    from PySide6.QtWidgets import QApplication, QDialogButtonBox, QPlainTextEdit, QVBoxLayout
    from PySide6.QtTest import QTest
    from nd_connection_qt import ConfirmationDialog
    app=QApplication([])
    for action in (QDialogButtonBox.Yes,QDialogButtonBox.Ok):
        for key in [Qt.Key_Return,Qt.Key_Enter,Qt.Key_Escape,"back","close","mouse","tab","repeat"]:
            d=ConfirmationDialog()
            layout=QVBoxLayout(d)
            preview=QPlainTextEdit()
            preview.setReadOnly(True)
            layout.addWidget(preview)
            buttons=QDialogButtonBox(action|QDialogButtonBox.Cancel)
            layout.addWidget(buttons)
            d.setup_actions(buttons,action,preview)
            d.show()
            app.processEvents()
            assert preview.hasFocus() and d.cancel.isDefault() and not d.affirmative.isDefault()
            if key=="tab":
                for _ in range(3):
                    QTest.keyClick(app.focusWidget(),Qt.Key_Tab)
                    if d.affirmative.hasFocus():break
                assert d.affirmative.hasFocus()
                QTest.keyClick(d.affirmative,Qt.Key_Return)
            elif key=="repeat":
                app.sendEvent(preview,QKeyEvent(QEvent.KeyPress,Qt.Key_Return,Qt.NoModifier,"\r",True))
                assert d.isVisible()
                d.close()
            elif key=="back":
                QTest.keyClick(preview,Qt.Key_Tab)
                QTest.keyClick(app.focusWidget(),Qt.Key_Backtab)
                assert preview.hasFocus()
                QTest.keyClick(preview,Qt.Key_Return)
            elif key=="mouse":QTest.mouseClick(d.affirmative,Qt.LeftButton)
            elif key=="close":d.close()
            else:QTest.keyClick(preview,key)
            assert not d.isVisible() and d.result()==int(key in ("tab","mouse")), key
            d.deleteLater()
    print("PASS keyboard and mouse")

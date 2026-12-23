# SPDX-License-Identifier: GPL-3.0-or-later
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from nd_api_qt import ApiControl
from nd_operations import build_id
import nd_editor


class EditorSetup(unittest.TestCase):
    def setUp(self):
        d = TemporaryDirectory()
        self.addCleanup(d.cleanup)
        root = Path(d.name)
        (root / "ComfyUI/custom_nodes").mkdir(parents=True)
        self.root = root
        self.target = SimpleNamespace(build_id=build_id(root))
        self.w = SimpleNamespace(root=root, running=False,
                                 operations=SimpleNamespace(target=self.target))
        self.c = dict(build=self.target.build_id, revoked=False, modes={"editor.open": "allow"})
        self.control = SimpleNamespace(window=self.w, listener=True, tr=str,
                                       hub=SimpleNamespace(clients=lambda: [self.c]))

    def test_grants_are_scoped_to_active_build(self):
        for change in [dict(revoked=True), dict(build="other"), dict(modes={"editor.read":"deny"}),
                       dict(modes={"graph.read":"allow"})]:
            original = self.c.copy()
            self.c.update(change)
            ApiControl.prepare_editor(self.control)
            self.assertFalse(nd_editor.location(self.root).exists())
            self.c.update(original)
        self.control.listener = None
        ApiControl.prepare_editor(self.control, launching=True)
        self.assertFalse(nd_editor.location(self.root).exists())

    def test_running_defers_until_next_start_and_rechecks_access(self):
        self.w.running = True
        self.c["modes"] = {"editor.read": "ask"}
        ApiControl.prepare_editor(self.control)
        self.assertFalse(nd_editor.installed(self.root))
        self.assertEqual(self.control.editor_state[1], "pending")
        self.c["revoked"] = True
        ApiControl.prepare_editor(self.control, launching=True)
        self.assertFalse(nd_editor.installed(self.root))
        self.c["revoked"] = False
        ApiControl.prepare_editor(self.control, launching=True)
        self.assertTrue(nd_editor.installed(self.root))
        self.assertEqual(self.c["modes"], {"editor.read": "ask"})

    def test_setup_is_idempotent_and_preserves_local_edits(self):
        ApiControl.prepare_editor(self.control)
        self.assertTrue(nd_editor.installed(self.root))
        file = nd_editor.location(self.root) / "__init__.py"
        modified = file.stat().st_mtime_ns
        ApiControl.prepare_editor(self.control)
        self.assertEqual(modified, file.stat().st_mtime_ns)
        file.write_bytes(b"# customized")
        ApiControl.prepare_editor(self.control, launching=True)
        self.assertEqual(self.control.editor_state[1], "failed")
        self.assertEqual(file.read_bytes(), b"# customized")

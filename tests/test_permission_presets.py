# SPDX-License-Identifier: GPL-3.0-or-later
"""Local templates must never act as a grant on their own."""
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

import nd_permission_presets as presets
from nd_api import ApiError, Hub, SCOPES, Snapshot, Target, policy, uid
from nd_i18n import TRANSLATIONS
from nd_mcp import TOOLS, scope
from nd_service_contract import RIGHTS, WRITE


class PresetTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.snap = Snapshot(Target(uid(), uid()), "test")
        self.hub = Hub(self.root, self.snap)
        self.addCleanup(lambda: self.hub.close())
        self.hub.set_online(True)
        self.sets = presets.templates()

    def test_coverage_and_modes(self):
        self.assertEqual(self.sets.keys(), presets.BUILTINS.keys())
        self.assertEqual(len(self.sets), 13)
        for name, modes in self.sets.items():
            self.assertEqual(set(modes), set(SCOPES))
            self.assertEqual(policy(modes), modes)
            for text in presets.BUILTINS[name]:
                for lang in ("en", "zh"):
                    self.assertIn(text, TRANSLATIONS[lang])
        for name, mode in [("none","deny"), ("ask","ask"), ("full","allow")]:
            self.assertEqual(set(self.sets[name].values()), {mode})
        self.assertEqual(self.sets["basic"], policy({k:"allow" for k in
                         ("build.read", "workflows.read", "diagnostics.read")}))

    def test_read_does_not_launch_code_or_monitor(self):
        modes = self.sets["read"]
        for k in ("runtime.start", "runtime.stop", "runtime.restart", "monitor.read", "monitor.cancel",
                  "environment.check", "download.pause", "download.resume", "download.cancel"):
            self.assertEqual(modes[k], "deny")
        for op in WRITE:
            self.assertEqual(modes[RIGHTS[op]], "deny")
        for k in ("model_files.read", "workflows.read", "node.trash", "backup.compare", "runtime.connect"):
            self.assertEqual(modes[k], "allow")

    def test_control_is_limited_to_comfyui(self):
        control = self.sets["control"]
        extra = {k for k, v in control.items() if self.sets["read"][k] != v}
        self.assertEqual(extra, {"runtime.start", "runtime.stop", "runtime.restart", "monitor.read", "monitor.cancel"})
        self.assertTrue(all(control[k]=="allow" for k in extra))
        self.assertEqual(control["environment.check"],"deny")

    def test_assisted_does_not_autogrant_writes(self):
        modes = self.sets["assisted"]
        self.assertEqual(modes["environment.check"], "ask")
        for action in WRITE:
            self.assertEqual(modes[RIGHTS[action]], "ask")
        for k in ("runtime.start", "runtime.restart", "runtime.stop", "download.cancel"):
            self.assertEqual(modes[k], "ask")
        for k in ("monitor.read","monitor.cancel","model_files.read","backup.compare"):
            self.assertEqual(modes[k], "allow")
        _, key = self.hub.create("Agent", modes)
        with self.assertRaisesRegex(ApiError, "approval_required"):
            self.hub.request(key, uid(), self.snap.target, "environment_check", {})
        self.assertEqual(len(self.hub.pending()), 1)
        self.assertFalse(self.hub.service.active)

    def test_store_local_across_restart_and_client_removal(self):
        client, secret = self.hub.create("Other", self.sets["full"])
        key = presets.save(self.hub, "  Мой   Codex   试用 ", self.sets["control"])
        self.assertEqual(key, "мой codex 试用")
        raw = self.hub.db.execute("SELECT * FROM permission_presets").fetchone()
        self.assertNotIn(secret, str(tuple(raw)))
        self.assertNotIn(client, str(tuple(raw)))
        self.assertEqual(json.loads(raw["modes"]), self.sets["control"])
        self.hub.delete_clients([client])
        self.hub.close()
        self.hub = Hub(self.root, self.snap)
        self.assertEqual(presets.saved(self.hub)[key], ("Мой Codex 试用",self.sets["control"]))
        other = Hub(self.root/"another", self.snap)
        self.addCleanup(other.close)
        self.assertFalse(presets.saved(other))

    def test_template_is_a_copy_not_an_assignment(self):
        key = presets.save(self.hub,"Lab",self.sets["read"])
        client, secret = self.hub.create("A",presets.saved(self.hub)[key][1])
        before = self.hub.clients()
        with self.assertRaises(FileExistsError):
            presets.save(self.hub, "LAB ", self.sets["full"])
        self.assertEqual(presets.saved(self.hub)[key][1], self.sets["read"])
        presets.save(self.hub, "LAB", self.sets["full"], overwrite=True)
        self.assertEqual(presets.saved(self.hub)[key][1], self.sets["full"])
        presets.delete(self.hub,"lab")
        self.assertEqual(presets.saved(self.hub), {})
        self.assertEqual(self.hub.clients(),before)
        with self.assertRaisesRegex(ApiError,"forbidden"):
            self.hub.request(secret,uid(),self.snap.target,"environment_check",{})

    def test_missing_future_scopes_denied_and_invalid_rows_skipped(self):
        with self.hub.db:
            for key, raw in [("bad","bad"), ("empty","[]"), ("future",'{"future.scope":"allow"}'),
                             ("corrupt",'{"build.read":"yes"}'),("good",'{"runtime.read":"allow"}')]:
                self.hub.db.execute("INSERT INTO permission_presets VALUES(?,?,?)",(key,key,raw))
        rows = presets.saved(self.hub)
        self.assertEqual(set(rows), {"good"})
        self.assertEqual(rows["good"][1], policy({"runtime.read":"allow"}))

    def test_validate_before_write(self):
        for name in (None, " ", "x"*49, "<em>x", "nd4_test", "x\nx", "test\u202e"):
            with self.assertRaises(ValueError):
                presets.save(self.hub, name, {})
        for modes in ([], {"unknown":"allow"}, {"node.script":"forbidden"}):
            with self.assertRaises(ValueError):
                presets.save(self.hub,"valid",modes)
        self.assertFalse(presets.saved(self.hub))
        presets.save(self.hub, "Full", {"monitor.cancel":"allow"})
        self.assertEqual(presets.saved(self.hub)["full"][1]["monitor.cancel"], "deny")
        self.assertEqual(set(presets.templates()["full"].values()), {"allow"})

    def test_no_remote_preset_management(self):
        self.assertFalse(any("preset" in k for k in TOOLS))
        for name, modes in self.sets.items():
            _, key = self.hub.create(name, modes)
            info = self.hub.request(key,uid(),self.snap.target,"info",{})[1]
            self.assertEqual(info["permissions"],{k:v for k,v in modes.items() if v!="deny"})
            self.assertNotIn("presets", info)
            count = sum(scope(op) in info["permissions"] for op,_ in TOOLS.values())
            self.assertEqual(count, {"editor":46,"free_graph":45,"graphs":11,"observe":31,"create":40,"maintain":54,"none":0,"basic":5,"read":25,"control":32,"assisted":69,
                                     "ask":69,"full":69}[name])

    def test_migration_is_additive(self):
        self.hub.create("Original",self.sets["basic"])
        before=self.hub.clients()
        self.hub.close()
        with sqlite3.connect(self.root/"access.sqlite3") as db:
            db.execute("DROP TABLE permission_presets")
        db.close()
        self.hub=Hub(self.root,self.snap)
        self.assertEqual(self.hub.clients(),before)
        self.assertFalse(presets.saved(self.hub))

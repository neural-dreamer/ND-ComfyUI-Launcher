# SPDX-License-Identifier: GPL-3.0-or-later
import hashlib
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

import nd_modelpaths as mp
import nd_resolution as R
import nd_inspection as inspection
from nd_api import Snapshot, Target, build_id, uid, Hub


class ResolutionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.c = self.root / "ComfyUI"
        self.local = self.c / "models/vae"
        self.a, self.b = self.root / "A", self.root / "B"
        self.y = self.c / "extra_model_paths.yaml"
        self.m = dict(name="sub/x.safetensors", folder="vae")
        self.nodes = self.c / "custom_nodes"
        self.site = self.root / "python_embeded/Lib/site-packages"
        self.workflows = self.c / "user/default/workflows"
        for d in (self.local, self.a, self.b):
            (d / "sub").mkdir(parents=True)
        for d in (self.nodes, self.site, self.workflows, self.root / "utils"):
            d.mkdir(parents=True)
        self.y.write_text("lib:\n  base_path: ..\n  vae: A\n  vae: B\n")
        self.snap = Snapshot(Target(build_id(self.root), uid()), "1.3.3", root=self.root)

    def probe(self, **kwargs):
        return R.Catalog(self.c, **kwargs).lookup(self.m)

    def test_repeat_and_relative_path(self):
        (self.a / "x.safetensors").write_bytes(b"other")
        self.assertEqual(self.probe()["status"], "missing")
        (self.a / self.m["name"]).write_bytes(b"one")
        state = self.probe()
        self.assertEqual((state["status"], state["priority"]), ("found", 2))
        self.assertTrue(state["repeated"])
        rendered = mp.render("x", "x", str(self.root), [("vae", ["A"]), ("vae", ["B"])])
        rendered = "\n".join(rendered)
        self.assertEqual(rendered.count("vae:"), 1)
        self.assertEqual(len(mp.entry_paths(mp.parse(rendered, str(self.c))[0])), 2)

    def test_runtime_priority_and_hash(self):
        for d, data in [(self.a, b"aaa"), (self.b, b"bbb")]:
            (d / self.m["name"]).write_bytes(data)
        live = {"vae": [str(self.b), str(self.a)]}
        state = self.probe(live=live)
        self.assertEqual(state["status"], "multiple")
        self.assertEqual(Path(state["matches"][0]["path"]), self.b / self.m["name"])
        self.assertTrue(state["different"])
        self.m["sha256"] = hashlib.sha256(b"aaa").hexdigest()
        self.assertEqual(self.probe(live=live)["status"], "different")
        self.m.update(size=20, sha256=None)
        self.assertEqual(self.probe()["status"], "different")

    def test_hardlink_is_one_object(self):
        a = self.a / self.m["name"]
        a.write_bytes(b"x")
        os.link(a, self.b / self.m["name"])
        self.assertEqual(self.probe()["status"], "found")

    def test_alias_and_default_order(self):
        self.y.write_text("test:\n  is_default: true\n  clip: |\n    ../A\n    ../B\n")
        self.m["folder"] = "text_encoders"
        (self.b / self.m["name"]).touch()
        self.assertEqual(self.probe()["priority"], 1)
        self.assertEqual([p.name for p, _, _ in R.Catalog(self.c).roots("unet")], ["unet", "diffusion_models"])

    def test_offline_share_no_creation(self):
        self.y.write_text("offline:\n  vae: ../offline\n")
        self.assertEqual(self.probe()["status"], "unavailable")
        self.assertFalse((self.root/"offline").exists())

    def test_deadline(self):
        start = time.monotonic()
        with patch.object(R, "_probe", side_effect=lambda *_: time.sleep(.4)):
            self.assertEqual(self.probe(timeout=.025)["status"], "unavailable")
        self.assertLess(time.monotonic() - start, .32)

    def test_pending_yaml(self):
        sig = R.signature(self.c)
        self.y.write_text("lib:\n  vae: ../B\n")
        (self.b / self.m["name"]).touch()
        self.assertEqual(self.probe(live={"vae": [str(self.local)]}, launched=sig)["status"], "restart")
        self.assertEqual(self.probe(live={"vae": [str(self.b)]}, launched=R.signature(self.c))["status"], "found")

    def test_legacy_runtime(self):
        snap = Snapshot(self.snap.target, "1", "ready", root=self.root,
                        local=inspection.LocalState(pid=1, port=1))
        raw = {"/models": ["vae"], "/models/vae": [self.m["name"]], "/object_info": {"K": {}}}
        with patch.object(inspection, "_managed", side_effect=lambda s,i,r,n:raw.get(r)):
            cat, deps = inspection.context(snap)
            self.assertEqual(cat.lookup(self.m)["status"], "review")
            self.assertEqual(deps.check({"1": {"class_type": "K"}})[0]["status"], "found")

    def test_packages_and_nested_graph(self):
        d = self.nodes / "Demo"
        d.mkdir()
        (d/"pyproject.toml").write_text('[project]\nname="Demo"\nversion="1.3.0"')
        nested = dict(type="K", properties=dict(cnr_id="Demo"))
        graph = dict(nodes=[], definitions=dict(subgraphs=[dict(nodes=[], definitions=dict(
            subgraphs=[dict(nodes=[nested])]))]))
        def status(objects=None, imports=()):
            return R.Dependencies(self.root, objects, imports).check(graph)[0]["status"]
        self.assertEqual(status(), "review")
        self.assertEqual(status({"K": {}}), "found")
        self.assertEqual(status({"Other": {}}), "class_missing")
        self.assertEqual(status(None, {"demo": "failed"}), "import_failed")
        nested["properties"]["ver"] = "1.0.0"
        self.assertEqual(status(), "different")
        (d/"requirements.txt").write_text("missing-pkg>=1.0")
        self.assertEqual(status(), "library_missing")
        d.rename(self.nodes/"Demo.disabled")
        self.assertEqual(status(), "disabled")
        d.mkdir()
        self.assertEqual(status(), "conflict")
        nested["properties"] = dict(cnr_id="another")
        self.assertEqual(status(), "package_missing")

    def test_ndesc_match(self):
        self.assertEqual(R.card_match({"a/x":[1]}, {"x":[1]}, "a/x", 2), ("exact", 1))
        self.assertEqual(R.card_match({}, {"x":[1]}, "a/x", 2), ("ambiguous", None))
        self.assertEqual(R.card_match({}, {"x":[1]}, "a/x", 1), ("name", 1))
        self.assertEqual(R.card_match({"a/x":[1,2]}, {}, "a/x", 1), ("ambiguous", None))

    def test_read_scopes(self):
        (self.b / self.m["name"]).touch()
        graph = dict(nodes=[dict(type="K", properties=dict(models=[self.m]))])
        (self.workflows/"test.json").write_text(json.dumps(graph))
        hub = Hub(self.root/"db", self.snap)
        self.addCleanup(hub.close)
        hub.set_online(True)
        for extra in [False,True]:
            rights = {"workflows.read":"allow"}
            if extra:
                rights.update({"models.read":"allow", "packages.read":"allow"})
            _, key = hub.create("reader", rights)
            _, result = hub.request(key, uid(), self.snap.target, "workflows", {})
            self.assertNotIn(str(self.root), str(result))
            item = result["data"]["items"][0]
            self.assertEqual("models" in item, extra)
            self.assertEqual("classes" in item, extra)
            if extra:
                self.assertEqual(item["models"][0]["status"], self.probe()["status"])
                self.assertFalse(item["automation_verified"])

    def test_no_write_and_revalidation(self):
        p = R.Planner(R.Catalog(self.c))
        m = dict(folder="vae", name="new/file.safetensors", size=12)
        j = p.choose(m, saved=self.a, once=self.b)
        self.assertEqual(j["folder"], self.b/"new")
        self.assertFalse(j["folder"].exists())
        self.assertTrue(R.still_valid(j))
        with self.assertRaises(ValueError):
            p.choose(m, saved=self.b)
        with self.assertRaises(ValueError):
            p.choose(m, saved=self.root)
        for name in ("../escape", r"C:\outside", "NUL", "x:stream", "//host/name"):
            with self.assertRaises(ValueError):
                p.choose(dict(m, name=name))

    def test_reserve_and_preferences(self):
        def volume(path):
            if path.is_relative_to(self.a):
                return 1, 32*1024**2
            return 2, 64*1024**2
        m = dict(self.m, size=12*1024**2)
        with patch.object(R, "volume", side_effect=volume):
            p = R.Planner(R.Catalog(self.c))
            self.assertEqual(p.choose(m, manager=[self.a])["device"], 1)
            with self.assertRaises(ValueError):
                p.choose(dict(m, name="y"), saved=self.a)
            self.assertEqual(p.choose(dict(m, name="z"))["device"], 2)
            with self.assertRaises(ValueError):
                R.Planner(R.Catalog(self.c)).choose(m, saved=self.a, cli=True)

    def test_unwritable_pin(self):
        with patch.object(R, "_writable", return_value=False):
            with self.assertRaises(ValueError):
                R.Planner(R.Catalog(self.c)).choose(self.m, saved=self.a)

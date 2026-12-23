# SPDX-License-Identifier: GPL-3.0-or-later
import json
from pathlib import Path
import tempfile
import unittest

import nd_resolution as R


def node(kind, **inputs):
    return dict(class_type=kind, inputs=inputs)


def switch(flag):
    return {"1": node("VAELoader", vae_name="a.safetensors"),
            "2": node("VAELoader", vae_name="b.safetensors"),
            "3": node("ComfySwitchNode", switch=flag, on_true=["1", 0], on_false=["2", 0]),
            "4": node("SaveImage", images=["3", 0])}


def roles(w):
    return {m["name"]: m["role"] for m in R.model_rows(w)}


class DependencyRoles(unittest.TestCase):
    def test_flip_and_shared_input(self):
        a, b = "a.safetensors", "b.safetensors"
        self.assertEqual(roles(switch(True)), {a:"required", b:"disabled"})
        self.assertEqual(roles(switch(False)), {a:"disabled", b:"required"})
        w = switch(False)
        self.assertEqual(R.model_rows(w)[1]["reasons"][0]["gate"], "3.switch")
        w["5"] = node("PreviewImage", images=["1", 0])
        self.assertEqual(roles(w), {a:"required", b:"required"})

    def test_unknown_flag(self):
        w = switch(["5", 0])
        w["5"] = node("CustomFlag")
        self.assertEqual(set(roles(w).values()), {"uncertain"})
        w["5"] = node("PrimitiveBoolean", value=True)
        self.assertEqual(roles(w), roles(switch(True)))

    def test_stack_and_processing(self):
        stack = [dict(name="x.safetensors", on=True), dict(name="y.safetensors", on=False)]
        w = {"1": node("NDLoraStack", stack=json.dumps(stack)),
             "2": node("LLMTextProcessor", model="language.gguf", enable_processing=False)}
        self.assertEqual(roles(w)["x.safetensors"], "enabled")
        self.assertEqual(roles(w)["y.safetensors"], "disabled")
        self.assertEqual(roles(w)["language.gguf"], "disabled")
        self.assertEqual(len(R.model_rows(w)), 3)
        w["1"]["inputs"]["stack"] = "{"
        self.assertEqual(roles(w)["(unresolved)"], "uncertain")

    def test_proxy_and_ui(self):
        group = dict(id="group", inputs=[dict(name="vae_name")],
                     nodes=[dict(id=5, type="VAELoader", inputs=[dict(name="vae_name", link=1)],
                                 widgets_values=["old.safetensors"])], links=[[1,-10,0,5,0]])
        raw = dict(version=.4, nodes=[dict(id=1, type="group", widgets_values=["live.safetensors"],
                   properties=dict(nd_ui_src=dict(uid="w")))], definitions=dict(subgraphs=[group]),
                   extra=dict(nd_ui=dict(widgets=[dict(slots=dict(a=dict(src="w",name="vae_name")))])))
        live, old = R.model_rows(raw)
        self.assertEqual(live["name"], "live.safetensors")
        self.assertEqual(live["reasons"], [dict(node="1:5", via="1", origin="proxy",
                                               field="vae_name", role="required", nd_ui=True)])
        self.assertEqual(old["role"], "alternative")
        raw["extra"] = {"nd_ui": ["bad"]}
        self.assertNotIn("nd_ui", R.model_rows(raw)[0]["reasons"][0])

    def test_no_note_promotion(self):
        raw = dict(nodes=[dict(id=1,type="VAELoader",widgets_values=["x.safetensors"]),
                          dict(id=2,type="Note",widgets_values=[
                              "**vae**\n[x](https://huggingface.co/a/b/resolve/main/x.safetensors)"])])
        active, other = R.model_rows(raw, dict(models=[dict(name="z.safetensors",folder="vae",url="https://example.org")]))
        self.assertEqual([r["origin"] for r in active["reasons"]], ["loader","note"])
        self.assertEqual(other["role"], "documentation")
        for m in (active, other):
            self.assertFalse(R.can_offer(m, dict(status="missing", pending=False)))

    def test_catalog_and_recheck(self):
        active, off = R.installation_rows([switch(True)])
        for item in (active, off):
            item["sources"] = [dict(url="https://huggingface.co/o/r/resolve/main/"+item["name"],
                                    kind="file",remote=item["name"],origin="loader")]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            local = root / "models/vae"
            local.mkdir(parents=True)
            cfg = root / "extra_model_paths.yaml"
            cfg.write_text("lib:\n  vae: ./offline\n")
            state = R.Catalog(root).lookup(active)
            self.assertEqual(state["status"], "unavailable")
            self.assertFalse(R.can_offer(active, state))
            cfg.unlink()
            c = R.Catalog(root)
            self.assertTrue(R.can_offer(active, c.lookup(active)))
            self.assertFalse(R.can_offer(off, c.lookup(off)))
            (local / active["name"]).write_bytes(b"test")
            self.assertEqual(R.Catalog(root).lookup(active)["status"], "found")

    def test_unknown_and_private_paths(self):
        raw = {"1": node("VAELoader", vae_name="D:/private/x.safetensors"),
               "2": node("OtherLoader", model_name="test.safetensors")}
        self.assertNotIn("private", json.dumps(R.model_rows(raw)))
        self.assertEqual(set(roles(raw).values()), {"uncertain"})

    def test_mixed_bundle(self):
        items = R.installation_rows([switch(True), switch(False)])
        self.assertEqual(len(items), 2)
        for item in items:
            self.assertEqual(item["role"], "required")
            self.assertEqual({r["role"] for r in item["reasons"]}, {"required","disabled"})

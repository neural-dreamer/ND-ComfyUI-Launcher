# SPDX-License-Identifier: GPL-3.0-or-later
import base64
from pathlib import Path
import json
from dataclasses import replace
from unittest.mock import patch
import test_catalog
import nd_api as api
import nd_library as lib
from nd_graphs import digest, sha


class Library(test_catalog.unittest.TestCase):
    setUp = test_catalog.CatalogTests.setUp
    call = test_catalog.CatalogTests.call

    def fixture(self):
        d = lib.folder(self.root)
        d.mkdir(parents=True)
        doc = dict(version=0.4, nodes=[dict(id=1,type="EmptyImage",pos=[10,10],size=[200,220],
                   properties={"models":[dict(name="krea.safetensors",directory="vae")]} )],
                   links=[],extra=dict(test="x"*36500))
        raw=json.dumps(doc).encode()
        (d/"Krea2.json").write_bytes(raw)
        return raw,sha(raw)

    def test_import_download_and_undo(self):
        raw,v=self.fixture()
        self.assertEqual(self.call("template_search",query="kReA")["data"]["items"],["Krea2.json"])
        a=self.call("template_read",template="Krea2.json")["data"]
        self.assertEqual(a["models"][0]["directory"],"vae")
        b=self.call("template_read",template="Krea2.json",offset=a["next_offset"],version=v)["data"]
        self.assertEqual(base64.b64decode(a["base64"])+base64.b64decode(b["base64"]),raw)
        self.assertEqual(sha(raw),a["sha256"])
        p=dict(id=api.uid(),template="Krea2.json",version=v,title="Krea")
        saved=self.call("workflow_edit",edit=p)["data"]
        self.assertEqual(self.call("workflow_edit",edit=p)["data"],saved)
        self.assertTrue((self.w/saved["path"]).exists())
        self.call("workflow_edit",edit=dict(id=api.uid(),mode="undo",previous=p["id"]))
        self.assertFalse((self.w/saved["path"]).exists())
        self.assertEqual((lib.folder(self.root)/"Krea2.json").read_bytes(),raw)

    def test_restrict_source(self):
        raw,v=self.fixture()
        for name in ("../Krea2.json","C:bad.json","CON.json","x.txt","a/b.json"):
            with self.assertRaises(lib.Refused):
                lib.template(self.root,name)
        p=dict(id=api.uid(),template="Krea2.json",version="f"*64)
        self.assertIn("version_changed",self.call("workflow_edit",edit=p)["reasons"])
        self.hub.change(self.client,"permissions",{"graph.edit":"allow","workflows.read":"allow"})
        with self.assertRaises(api.ApiError):
            self.hub.request(self.key,api.uid(),self.snap.target,"workflow_edit",dict(edit=p))
        self.assertFalse(list(self.w.iterdir()))

    def test_link_and_stale_template(self):
        import os
        raw,v=self.fixture()
        p=lib.folder(self.root)/"Krea2.json"
        p.write_bytes(raw+b" ")
        self.assertIn("version_changed",self.call("template_read",template=p.name,version=v,offset=1)["reasons"])
        os.link(p,p.with_name("alias.json"))
        self.assertIn("linked_template",self.call("template_read",template=p.name)["reasons"])

    def test_metadata(self):
        meta={"modelspec.architecture":"Krea2","source":"https://huggingface.co/a/b?token=secret",
              "ss_training_comment":"secret"}
        raw=json.dumps({"__metadata__":meta}).encode()
        (self.a/"model.safetensors").write_bytes(len(raw).to_bytes(8,"little")+raw)
        key=self.call("find_models",query="model.safetensors")["data"]["items"][0]["model_id"]
        self.assertEqual(self.call("model_metadata",model_id=key)["data"]["metadata"],{"modelspec.architecture":"Krea2"})
        self.assertEqual(self.call("model_sources",model_id=key)["data"]["sources"],["https://huggingface.co/a/b"])

    def test_browser_once(self):
        self.hub.publish(replace(self.snap,state="ready",process_id=api.uid(),local=replace(self.snap.local,pid=1)))
        calls=[]
        self.hub.request_editor=calls.append
        p=dict(id=api.uid(),mode="editor_open")
        for _ in range(2):
            self.assertEqual(self.call("workflow_edit",edit=p)["data"]["state"],"browser_requested")
        self.assertEqual(len(calls),1)
        self.assertFalse(self.call("editor_status")["data"]["connected"])

    def test_nested_loader_mcp(self):
        self.hub.publish(replace(self.snap,state="ready",process_id=api.uid()))
        folder=self.a/"Family"/"set"
        folder.mkdir(parents=True)
        (folder/"a.safetensors").write_bytes(b"fixture")
        item=self.call("find_models",kind="vae")["data"]["items"][0]
        self.assertEqual(item["path"],"Family/set/a.safetensors")
        self.assertEqual(item["loader_name"],str(Path(item["path"])))
        exact=r"Family\set\a.safetensors"
        schema={"VAELoader":{"input":{"required":{"vae_name":[[exact]]}}}}
        old=dict(nodes=[dict(id=1,type="VAELoader",widgets_values=[item["path"]])],links=[])
        (self.w/"old.json").write_text(json.dumps(old))
        with patch("nd_generation.LiveServer.request",return_value=schema):
            result=self.call("workflow_validate",path="old.json",version=digest(old))
            self.assertIn("model_choice_mismatch",result["data"]["warnings"])
            op=dict(op="set",id=1,index=0,value=item["path"])
            spec=dict(path="old.json",version=digest(old),operations=[op])
            preview=self.call("workflow_edit",edit=dict(spec,id=api.uid(),mode="preview"))
            self.assertEqual(preview["data"]["state"],"preview")
            saved=self.call("workflow_edit",edit=dict(spec,id=api.uid()))["data"]
            self.assertEqual(json.loads((self.w/saved["path"]).read_text())["nodes"][0]["widgets_values"],[exact])
            report=self.call("workflow_validate",path=saved["path"],version=saved["version"])
            self.assertTrue(report["data"]["compatible"])
            self.assertEqual(json.loads((self.w/"old.json").read_text()),old)
        self.hub.change(self.client,"permissions",dict.fromkeys(("graph.read","packages.read","graph.edit"),"allow"))
        with patch("nd_generation.LiveServer.request",return_value=schema) as request:
            self.call("workflow_edit",edit=dict(id=api.uid(),operations=[dict(op="add",type="VAELoader",id=1,widgets=[item["path"]])]))
            request.assert_not_called()

    def test_live(self):
        raw,v=self.fixture()
        (self.w/"test.json").write_bytes(raw)
        v=digest(json.loads(raw))
        self.hub.publish(replace(self.snap,state="ready",process_id=api.uid()))
        with patch("nd_generation.LiveServer.request",return_value={"EmptyImage":{"input":{"required":{"width":["INT",{"min":1}]}}}}) as get:
            self.assertEqual(self.call("node_search",query="empty")["data"]["items"],["EmptyImage"])
            self.assertEqual(self.call("node_schema",node="EmptyImage")["data"]["items"][0]["min"],1)
            self.assertTrue(self.call("workflow_validate",path="test.json",version=v)["data"]["compatible"])
            self.assertTrue(all(c.args==("/object_info",) for c in get.call_args_list))

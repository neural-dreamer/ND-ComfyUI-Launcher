# SPDX-License-Identifier: GPL-3.0-or-later
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import base64
import json
import tempfile
import unittest
from unittest.mock import patch

import nd_api as api
from nd_graphs import digest, sha
from nd_workflow_edit import transform


def graph():
    return [dict(op="add",id=1,type="EmptyImage",pos=[10,10]),
            dict(op="add",id=2,type="ImageInvert",pos=[330,10]),
            dict(op="add",id=3,type="PreviewImage",pos=[650,10]),
            {"op":"connect","source":1,"out":0,"target":2,"in":0},
            {"op":"connect","source":2,"out":0,"target":3,"in":0}]


class WorkflowEdit(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root=Path(tmp.name)
        self.snap=api.Snapshot(api.Target(api.build_id(root),api.uid()),"test",root=root)
        self.folder=root/"ComfyUI/user/default/workflows"
        self.h=api.Hub(root/"private",self.snap)
        self.addCleanup(self.h.close)
        self.h.set_online(True)
        self.full=dict.fromkeys(api.SCOPES,"allow")
        self.cid,self.key=self.h.create("Editor",self.full)
        _,self.other=self.h.create("Other",self.full)

    def call(self,p,key=None,rid=None):
        return self.h.request(key or self.key,rid or api.uid(),self.snap.target,"workflow_edit",{"edit":p})[1]

    def edit(self,**kw):
        result=self.call(dict(id=api.uid(),**kw))
        self.assertEqual(result["status"],"ok",result)
        return result["data"]

    def test_empty_preview_and_copy(self):
        self.assertEqual(self.edit(mode="preview",operations=graph())["links"],2)
        self.assertFalse(self.folder.exists())
        r=self.edit(title="../bad",local=True)
        self.assertEqual(r["nodes"],0)
        f=self.folder/r["path"]
        self.assertEqual(f.resolve().parent,self.folder)
        self.assertEqual(r["uri"],f.as_uri())
        original=f.read_bytes()
        copy=self.edit(path=r["path"],version=r["version"],operations=graph())
        self.assertNotEqual(copy["path"],r["path"])
        self.assertEqual(f.read_bytes(),original)
        self.assertNotIn("uri",copy)

    def test_long_generated_name_roundtrip(self):
        from nd_inventory import workflows, workflow_label, label
        name = "ND-Example-Image-Lab-Delta-1f3a0c767bc3.json"
        self.assertEqual(label(name), "[hidden]")
        self.assertEqual(workflow_label(name), name)
        for title in ("Example-Image-Lab-Delta", "Long-Workflow-Description-" * 2,
                      "a"*50, "secret-key-example", "test" + "1"*10):
            saved = self.edit(title=title, operations=graph())
            path = saved["path"]
            self.assertEqual(workflow_label(path), path)
            if title.startswith(("Example-", "Long-")):
                self.assertIn(title, path)
            issues = set()
            workflows(self.snap, issues, path)
            self.assertNotIn("workflow_not_found", issues)
            self.assertTrue((self.folder/path).is_file())
        for private in ("hf_Example-Image-Lab-Delta", "token", "x"*40, "1234567890",
                        "Example-Long-Workflow-With-api-key-Value", "Workflow-sk-Another-Example"):
            self.assertEqual(workflow_label("ND-"+private+"-aabbccddeeff.json"), "[hidden]")
        self.assertEqual(workflow_label("z"*40+".json"), "[hidden]")

    def test_node_operations(self):
        doc=transform(None,graph()+[dict(op="move",id=1,pos=[-30,40]),dict(op="style",id=1,color="#00aaff",title="A"),
            dict(op="set",id=1,index=0,value=256),dict(op="group",nodes=[1,2],title="Group"),
            dict(op="note",id=4,text="Memo")])
        n=doc["nodes"][0]
        self.assertEqual((n["pos"],n["title"],n["color"],n["widgets_values"][0]),([-30,40],"A","#00aaff",256))
        self.assertGreater(doc["nodes"][3]["pos"][0],900)
        self.assertEqual(len(doc["groups"]),1)
        edited=transform(doc,[{"op":"disconnect","target":3,"in":0},dict(op="remove",id=2)])
        self.assertEqual(edited["links"],[])
        self.assertEqual(edited["nodes"][0]["outputs"][0]["links"],[])
        self.assertEqual(len(doc["links"]),2)

    def test_subgraph_pins(self):
        doc=transform(None,graph()+[dict(op="subgraph",nodes=[2],id=4,title="Adjust")])
        g=doc["definitions"]["subgraphs"][0]
        self.assertEqual(doc["nodes"][-1]["type"],g["id"])
        self.assertEqual([x["origin_id"] for x in g["links"]],[-10,2])
        self.assertEqual([x["target_id"] for x in g["links"]],[2,-20])
        self.assertEqual([x[1:4] for x in doc["links"]],[[1,0,4],[4,0,3]])
        self.assertEqual(g["inputs"][0]["linkIds"],[g["links"][0]["id"]])

    def test_bad_batch_never_partially_saves(self):
        for op in [graph()[0],graph()[3],dict(op="move",id=1,pos=[True,0]),
                   dict(op="style",id=1,color="url()"),dict(op="remove",id=44)]:
            self.assertEqual(self.call(dict(id=api.uid(),operations=graph()+[op]))["status"],"unavailable")
        self.assertFalse(self.folder.exists())

    def test_path_traversal_and_opaque_command(self):
        for path in ("../Private.json","c:/Work.json","//share/Doc.json"):
            self.assertEqual(self.call(dict(id=api.uid(),path=path,version="0"*64))["reasons"],["invalid_path"])
        for p in (dict(mode="undo"),dict(path="My.json"),dict(active=False),
                  dict(operations=[dict(op="script")]),dict(operations=[dict(op="add",file="output")])):
            with self.assertRaises(api.ApiError):
                self.call(dict(id=api.uid(),**p))

    def test_version_conflict_and_lossless_undo(self):
        r=self.edit(operations=graph())
        file=self.folder/r["path"]
        file.write_text(json.dumps(json.loads(file.read_bytes()),indent=3),encoding="utf8")
        original=file.read_bytes()
        r2=self.edit(mode="replace",path=r["path"],version=r["version"],operations=[dict(op="remove",id=2)])
        self.assertEqual(self.call(dict(id=api.uid(),path=r["path"],version=r["version"]))["reasons"],["version_changed"])
        self.assertEqual(self.edit(mode="undo",previous=r2["id"])["state"],"undone")
        self.assertEqual(file.read_bytes(),original)

    def test_undo_does_not_touch_external_edits(self):
        r=self.edit()
        file=self.folder/r["path"]
        file.write_bytes(file.read_bytes()+b" ")
        self.assertEqual(self.call(dict(id=api.uid(),mode="undo",previous=r["id"]))["reasons"],["version_changed"])
        self.assertTrue(file.exists())

    def test_client_and_intent(self):
        p=dict(id=api.uid(),operations=graph())
        with ThreadPoolExecutor(3) as pool:
            results=list(pool.map(lambda k:self.call(p,k)["data"],[self.key,self.key,self.other]))
        self.assertEqual(results[0],results[1])
        self.assertNotEqual(results[1]["path"],results[2]["path"])
        self.assertEqual(len(list(self.folder.glob("*.json"))),2)
        self.assertEqual(self.call(dict(p,title="Changed"))["reasons"],["request_conflict"])

    def test_undo_private_and_replay(self):
        r=self.edit()
        p=dict(mode="undo",id=api.uid(),previous=r["id"])
        self.assertEqual(self.call(p,self.other)["reasons"],["unknown_edit"])
        self.assertEqual(self.call(p)["data"],self.call(p)["data"])
        self.assertFalse((self.folder/r["path"]).exists())

    def test_closed_browser(self):
        data=self.edit(show=True)
        self.assertEqual(data["editor"],"editor_not_connected")
        self.assertTrue((self.folder/data["path"]).exists())

    def test_explicit_rights(self):
        r=self.edit()
        _,minimal=self.h.create("Create",{"graph.edit":"allow"})
        for p in (dict(local=True),dict(show=True),dict(mode="undo",previous=r["id"]),
                  dict(mode="read",path=r["path"],version=r["version"])):
            with self.assertRaisesRegex(api.ApiError,"forbidden"):
                self.call(dict(id=api.uid(),**p),minimal)
        _,old=self.h.create("Legacy",{"graph.read":"allow","graph.execute":"allow","graph.text":"allow"})
        with self.assertRaisesRegex(api.ApiError,"forbidden"):
            self.call(dict(id=api.uid()),old)

    def test_changed_active_tab(self):
        doc=transform(None,graph())
        with patch("nd_editor.capture",side_effect=[(doc,"old"),(doc,"new")]):
            self.assertEqual(self.call(dict(id=api.uid(),active=True,version=digest(doc)))["reasons"],["version_changed"])
        self.assertFalse(self.folder.exists())

    def test_revoked_during_read(self):
        doc=transform(None,graph())
        def capture(snap):
            self.h.change(self.cid,"permissions",{})
            return doc,"token"
        with patch("nd_editor.capture",side_effect=capture),self.assertRaises(api.ApiError):
            self.call(dict(id=api.uid(),active=True,version=digest(doc)))
        self.assertFalse(self.folder.exists())

    def test_ask_is_bound_to_body(self):
        self.h.change(self.cid,"permissions",dict(self.full,**{"graph.edit":"ask"}))
        p=dict(id=api.uid(),operations=[dict(op="note",id=5,text="PRIVATE-CONTENT")])
        rid=api.uid()
        with self.assertRaisesRegex(api.ApiError,"approval_required"):
            self.call(p,rid=rid)
        self.assertNotIn("PRIVATE-CONTENT",str(self.h.pending()))
        self.h.decide(self.cid,rid,True)
        with self.assertRaisesRegex(api.ApiError,"request_conflict"):
            self.call(dict(p,operations=[]),rid=rid)
        self.assertEqual(self.call(p,rid=rid)["data"]["nodes"],1)

    def test_read_large_and_binding(self):
        data=self.edit(operations=[dict(op="note",text="A"*40500,id=1)])
        raw=b""
        while True:
            part=self.edit(mode="read",path=data["path"],version=data["version"],offset=len(raw))
            raw+=base64.b64decode(part["base64"])
            if part["next_offset"] is None:
                break
        self.assertEqual(sha(raw),data["version"])
        self.assertEqual(raw,(self.folder/data["path"]).read_bytes())

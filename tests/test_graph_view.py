# SPDX-License-Identifier: GPL-3.0-or-later
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import nd_api as api
import nd_editor
import nd_graph_view as view
from nd_catalog_contract import valid


def fixture():
    note=dict(id=5,type="Note",title="Twin",properties=dict(alias="Alias",description="SECRET"),
              pos=[20,25],size=[10,15],widgets_values=["SECRET"+"猫"*4200,3,{"a":"SECRET"}])
    sub=dict(id="loader",name="Loader",nodes=[note],links=[
        dict(origin_id=-10,origin_slot=0,target_id=5,target_slot=0),
        dict(origin_id=5,origin_slot=0,target_id=-20,target_slot=0)])
    return dict(nodes=[dict(id=1,type="Source"),dict(id=2,type="Reroute"),
        dict(id=7,type="loader",pos=[12,12],size=[40,40],color="#123"),
        dict(id=8,type="loader"),dict(id=9,type="Sink")],
        definitions=dict(subgraphs=[sub]),groups=[
        dict(id=1,title="Outer",bounding=[0,0,100,100]),
        dict(id=2,title="Inner",bounding=[10,10,60,60])],
        links=[[1,1,1,2,0],[2,2,0,7,0],[3,7,0,9,0]])


class GraphTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.path=self.root/"ComfyUI/user/default/workflows/Graph.json"
        self.path.parent.mkdir(parents=True)
        self.path.write_text(json.dumps(fixture()),encoding="utf8")
        self.snap=api.Snapshot(api.Target(api.build_id(self.root),api.uid()),"test",root=self.root)
        self.hub=api.Hub(self.root/"db",self.snap)
        self.addCleanup(self.hub.close)
        self.hub.set_online(True)
        self.cid,self.key=self.hub.create("Test",{"graph.read":"allow","graph.text":"allow"})

    def request(self,op="workflow_graph",**args):
        if op!="editor_graph" and "active" not in args:
            args.setdefault("path","Graph.json")
        return self.hub.request(self.key,api.uid(),self.snap.target,op,args)[1]

    def test_search_and_trace(self):
        rows=self.request(query="tWiN")["data"]
        self.assertEqual([x["node"] for x in rows["items"]],["7/5","8/5"])
        item=self.request(group="outer",query="alias")["data"]["items"]
        self.assertEqual(len(item),1)
        self.assertEqual(item[0]["ancestors"],["@1","@2","7"])
        self.assertEqual(self.request(group="inner",query="note")["data"]["items"],item)
        for key,sources in [("7/5",["7","2","1"]),("9",["7","7/5"])]:
            fields=self.request(node=key)["data"]["items"]
            self.assertEqual([x["node"] for x in fields[1]["sources"]],sources)
        self.assertEqual(self.request(node="7")["data"]["items"][0]["color"],"#123")

    def test_private_content_and_paging(self):
        self.assertEqual(self.request(query="SECRET")["data"]["total"],0)
        data=self.request(node="7/5")["data"]
        self.assertNotIn("SECRET",str(data))
        self.assertIn(3,[x.get("value") for x in data["items"]])
        args=dict(version=data["version"],node="7/5",limit=1)
        text=[]
        while True:
            page=self.request("workflow_text",**args)["data"]
            text.extend(x["text"] for x in page["items"] if x["name"]=="widgets_values.0")
            if page["next_offset"] is None:
                break
            args["offset"]=page["next_offset"]
        self.assertEqual("".join(text),"SECRET"+"猫"*4200)
        self.path.write_text('{"nodes":[]}')
        self.assertIn("version_changed",self.request("workflow_text",**args)["reasons"])

    def test_permissions_and_approval(self):
        args=dict(node="7/5",version=self.request()["data"]["version"])
        with self.assertRaises(api.ApiError):
            self.request("workflow_text",active=True,**args)
        self.hub.change(self.cid,"permissions",{"graph.read":"ask","graph.text":"allow"})
        rid=api.uid()
        def read():
            return self.hub.request(self.key,rid,self.snap.target,"workflow_text",dict(args,path="Graph.json"))
        with self.assertRaises(api.ApiError) as pending:
            read()
        self.assertEqual(pending.exception.code,"approval_required")
        self.assertTrue(self.hub.decide(self.cid,rid,True))
        self.assertIn("SECRET",str(read()))
        self.hub.change(self.cid,"permissions",{"graph.read":"allow"})
        with self.assertRaises(api.ApiError):
            self.request("workflow_text",**args)
        self.hub.db.execute("UPDATE clients SET modes=modes WHERE id=?",(self.cid,))
        with self.assertRaises(api.ApiError):
            self.request()

    def test_editor_independent(self):
        self.hub.change(self.cid,"permissions",{"editor.read":"allow","graph.text":"allow"})
        self.assertIn("editor_not_connected",self.request("editor_graph")["reasons"])
        with patch("nd_editor.current",return_value=fixture()):
            data=self.request("editor_graph",query="alias")["data"]
            self.assertEqual(data["total"],2)
            args=dict(node="7/5",version=data["version"])
            self.assertIn("SECRET",str(self.request("workflow_text",active=True,**args)))
            with self.assertRaises(api.ApiError):
                self.request("workflow_text",**args)

    def test_api_and_limits(self):
        self.path.write_text(json.dumps({"prompt":{"a":{"class_type":"A","inputs":{"text":"SECRET"}},
            "b":{"class_type":"B","inputs":{"in":["a",0]}}}}))
        data=self.request(limit=1)["data"]
        self.assertEqual((data["format"],data["next_offset"]),("api",1))
        self.assertNotIn("SECRET",str(self.request(node="a")))
        self.assertEqual(self.request(node="b")["data"]["items"][1]["sources"],[dict(node="a",slot=0)])
        self.assertIn("invalid_offset",self.request(offset=2,version=data["version"])["reasons"])
        with patch.object(view,"MAX_BYTES",16):
            self.assertIn("graph_too_large",self.request()["reasons"])
        self.assertIn("node_missing",self.request(node="c")["reasons"])

    def test_invalid_inputs(self):
        args=dict(node="7/5",version="a"*64)
        for case in [args,dict(args,active=False),dict(args,active=True,path="a.json")]:
            self.assertFalse(valid("workflow_text",case))
        for params in [dict(offset=1),dict(node="2",query="a"),dict(limit=101),dict(offset=True)]:
            self.assertFalse(valid("workflow_graph",dict(params,path="Graph.json")))
        for path in ["../test.json","C:/a.json","aux.json","a.txt","a//b.json"]:
            with self.assertRaises(view.Invalid):
                view.saved(self.root,path)
        for doc in [dict(nodes=[dict(id=1)]*2),dict(nodes=[],links=[[]]),{"bad":1},None]:
            with self.assertRaises(view.Invalid):
                view.Graph(doc)

    def test_editor_install(self):
        (self.root/"ComfyUI/custom_nodes").mkdir()
        nd_editor.install(self.root)
        self.assertTrue(nd_editor.installed(self.root))
        nd_editor.install(self.root)
        (nd_editor.location(self.root)/"__init__.py").write_text("changed")
        self.assertFalse(nd_editor.installed(self.root))
        with self.assertRaises(FileExistsError):
            nd_editor.install(self.root)

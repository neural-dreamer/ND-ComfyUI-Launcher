# SPDX-License-Identifier: GPL-3.0-or-later
import copy
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from nd_api import Hub, SCOPES, Snapshot, Target, build_id, uid
from nd_generation import LiveServer, TEMPLATES
from nd_graphs import Refused,digest
import nd_user_graph as user
import nd_access as access
import nd_generation_contract as gc


class WorkflowAccess(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name).resolve()
        folder=self.root/"ComfyUI/user/default/workflows"
        folder.mkdir(parents=True)
        self.file=folder/"test.json"
        self.file.write_bytes((TEMPLATES/"solid.json").read_bytes())
        self.snap=Snapshot(Target(build_id(self.root),uid()),"testing",root=self.root)
        self.h=Hub(self.root/"private",self.snap)
        self.addCleanup(self.h.close)
        self.h.set_online(True)
        self.one,self.key=self.h.create("One",dict.fromkeys(SCOPES,"allow"))
        self.other,self.key2=self.h.create("Other",dict.fromkeys(SCOPES,"allow"))
        self.store=self.h.generation
        self.doc,self.graph=user.analyze(self.root,self.file.name)
        self.policy=dict(keys=["width"],bounds=dict(width=[96,256]))
        self.ticket=self.register(self.policy)

    def register(self,policy):
        return self.store.register(self.one,"user","delegate",workflow=self.file.name,
                                   policy=policy,daily=1,hours=None,budget=None)

    def api(self,op="check",key=None,**kw):
        args={"ticket":self.ticket,**kw}
        return self.h.request(key or self.key,uid(),self.snap.target,"comfyui_"+op,args)[1]

    def test_preview(self):
        with patch.object(LiveServer,"check",return_value="0.49.3"),patch.object(LiveServer,"request") as send:
            before=self.file.read_bytes()
            info=self.api(parameters={"width":192})
            self.assertEqual(info["used"],0)
            self.assertEqual(info["used_today"],0)
            self.assertEqual(info["preview"]["outputs"],1)
            self.assertEqual(list(info["contract"]["controls"]),["width"])
            self.assertEqual(self.api(parameters={"width":264})["reason"],"limit_width")
            self.assertEqual(self.api(parameters={"height":128})["reason"],"field_not_allowed")
            self.assertEqual(self.api(key=self.key2)["reason"],"not_granted")
            self.assertEqual(self.file.read_bytes(),before)
            send.assert_not_called()

    def test_policy_lifecycle(self):
        self.store.profile("Test",self.policy)
        self.assertEqual(self.store.profiles()["Test"],self.policy)
        self.store.profile("Test",dict(keys=[]))
        self.assertFalse(self.store.profiles()["Test"]["keys"])
        self.store.profile("Test")
        self.assertFalse(self.store.profiles())
        self.store.manage(self.one,self.ticket,paused=True,hours=24,daily=2)
        self.assertEqual(self.api()["reason"],"paused")
        self.store.manage(self.one,self.ticket,paused=False,hours=None,daily=None)
        self.assertIsNone(self.store.list(self.one)[0]["expires"])
        self.store.revise(self.one,self.ticket,dict(keys=["color"]),digest(self.doc))
        self.assertEqual(self.store.grant(self.one,self.ticket)["policy"]["keys"],["color"])
        self.store.remove(self.one,self.ticket)
        self.assertEqual(self.api()["reason"],"not_granted")

    def test_day_and_expiry(self):
        row=dict(events=[[86399,"first_reserved"],[86400,"round2_reserved"],[86401,"round2_accepted"]])
        self.assertEqual(access.usage(row,86399),1)
        self.assertEqual(access.usage(row,86400),1)
        self.assertEqual(access.usage(row,172800),0)
        with self.h.db:
            self.h.db.execute("UPDATE generation_tickets SET expires=1")
        self.assertEqual(self.api()["reason"],"not_granted")

    def test_simultaneous(self):
        kwargs=dict(iteration=1,parameters={"width":192},graph_sha256=self.doc["graph_sha256"])
        barrier=threading.Barrier(2)
        def submit(i):
            barrier.wait()
            return self.api("run",**kwargs)
        def reply(path,**options):
            return {"prompt_id":options["json"]["prompt_id"]}
        with patch.object(LiveServer,"check",return_value="0.49.3"),patch.object(LiveServer,"request",side_effect=reply) as send, \
             patch.object(LiveServer,"locate",return_value=("running",None)),ThreadPoolExecutor(2) as pool:
            results=list(pool.map(submit,range(2)))
            self.assertEqual(send.call_count,1,results)
            self.assertEqual({r.get("used") for r in results},{1},results)
            self.assertEqual(self.api("run",**dict(kwargs,iteration=2,previous_sha256="0"*64))["reason"],"daily_limit")
            self.assertEqual(self.api("run",**dict(kwargs,parameters={"width":128}))["reason"],"already_reserved")
            self.assertEqual(send.call_args.kwargs["json"]["prompt"]["1"]["inputs"]["width"],192)

    def test_change(self):
        other=copy.deepcopy(self.graph)
        other["1"]["inputs"]["width"]=256
        self.file.write_text(json.dumps(other))
        doc,graph=user.analyze(self.root,self.file.name)
        self.assertIn("width",access.diff(access.baseline(self.doc,self.graph),doc,graph)["changed"])
        self.assertEqual(self.api()["reason"],"contract_changed")
        with self.assertRaises(Refused):
            self.store.revise(self.one,self.ticket,self.policy,digest(self.doc))

    def test_schema(self):
        for v in (1,[],None):
            self.assertFalse(gc.valid("comfyui_check",dict(ticket=self.ticket,parameters=dict(multi_variant=v))))
        self.assertFalse(gc.valid("comfyui_check",dict(parameters={})))
        self.assertFalse(gc.valid("comfyui_check",dict(ticket=self.ticket,parameters=dict(loras=[{"name":"a"}]))))
        self.assertTrue(gc.valid("comfyui_check",dict(ticket=self.ticket,parameters=dict(loras=[dict(name="a",on=True,sm=.1,sc=.1)]))))
        with self.assertRaises(Refused):
            self.register(dict(keys=["height"],bounds=dict(height=[256,128])))

    def test_nested(self):
        sub=dict(id="group",inputs=[],outputs=[dict(name="image")],nodes=[
            dict(id=1,type="EmptyImage",widgets_values=[128,128,1,0],outputs=[{}])],
            links=[dict(id=9,origin_id=1,origin_slot=0,target_id=-20,target_slot=0)])
        nodes=[]
        links=[]
        for i in (3,5):
            nodes.extend([dict(id=i,type="group",outputs=[{}]),dict(id=i+1,type="SaveImage",
                inputs=[dict(name="images",link=i)],widgets_values=["out"])])
            links.append([i,i,0,i+1,0])
        self.file.write_text(json.dumps(dict(version=.4,nodes=nodes,links=links,definitions=dict(subgraphs=[sub]))))
        doc,g=user.analyze(self.root,self.file.name)
        fields=access.describe(doc,g)
        self.assertEqual(fields["p5:1__width"]["id"],"5:1.width")
        policy=access.seal(self.root,doc,g,dict(keys=["p5:1__width"]))
        _,out,_=access.prepare(self.root,access.project(doc,g,policy),g,policy,{"p5:1__width":256})
        self.assertEqual(out["5:1"]["inputs"]["width"],256)
        self.assertEqual(out["3:1"]["inputs"]["width"],128)

    def test_ui(self):
        doc=self.doc
        self.file.write_text(json.dumps(dict(version=.4,nodes=[
            dict(id=1,type="EmptyImage",widgets_values=[128,128,1,0]),
            dict(id=2,type="SaveImage",inputs=[dict(name="images",link=1)],widgets_values=["out"])],
            links=[[1,1,0,2,0]])))
        d,g=user.analyze(self.root,self.file.name)
        self.assertEqual(set(access.describe(d,g)),set(doc["controls"]))
        self.assertEqual(access.preset(access.describe(d,g),"image"),["width","height"])

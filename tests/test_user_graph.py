# SPDX-License-Identifier: GPL-3.0-or-later
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from nd_api import Hub, Snapshot, Target, uid, build_id, SCOPES, ApiError
from nd_generation import LiveServer, TEMPLATES, tone
from nd_graphs import Refused, digest
import nd_generation_contract as gc
import nd_user_graph as user


class Workflows(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.folder = self.root/"ComfyUI/user/default/workflows"
        self.folder.mkdir(parents=True)
        self.path = self.folder/"job.json"
        self.path.write_bytes((TEMPLATES/"solid.json").read_bytes())

    def read(self, alternatives=None):
        return user.analyze(self.root,self.path.name,alternatives)

    def store(self, graph):
        self.path.write_text(json.dumps(graph),encoding="utf8")

    def moss(self):
        graph=json.loads((TEMPLATES/"Moss.json").read_text())
        for idx,field,folder in (("1","unet_name","diffusion_models"),("2","clip_name","text_encoders"),
                                 ("3","vae_name","vae")):
            base=self.root/"ComfyUI/models"/folder
            base.mkdir(parents=True)
            (base/graph[idx]["inputs"][field]).write_bytes(b"stub")
        self.store(graph)
        return graph

    def test_fixed_paths(self):
        for path in ("../job.json","/job.json","http://x/file.json","job.txt","C:\\x.json"):
            with self.assertRaises(Refused):
                user.analyze(self.root,path)
        self.path.write_text('{"1":{},"1":{}}')
        with self.assertRaisesRegex(Refused,"duplicate_key"):
            self.read()

    def test_nd(self):
        self.path.write_bytes((TEMPLATES/"reference.workflow.json").read_bytes())
        doc,graph=self.read()
        self.assertEqual(doc["nd_ui"],["colors"])
        self.assertEqual(doc["reference"]["type"],"PNG")
        with self.assertRaises(Refused):
            user.bind(doc,graph,{},"safe",None)
        fixed=user.bind(doc,graph,{"colors":12},"safe","nd-123.png")
        self.assertEqual(fixed[doc["reference"]["node"]]["inputs"]["image"],"nd-123.png")
        self.assertNotEqual(graph,fixed)

    def test_malformed(self):
        for node,key,value in [("2","image",["2",0]),("2","image",["1",1]),("1","width",True),
                               ("1","batch_size",5),("3","path","evil"),("3","images",["4",0])]:
            graph=json.loads((TEMPLATES/"solid.json").read_text())
            graph[node]["inputs"][key]=value
            self.store(graph)
            with self.assertRaises(Refused):
                self.read()

    def test_nonstandard_and_disconnected(self):
        for kind in ("PrivateNode","ImageInvert"):
            graph=json.loads((TEMPLATES/"solid.json").read_text())
            graph["10"]=dict(class_type=kind,inputs={})
            self.store(graph)
            with self.assertRaises(Refused):
                self.read()

    def test_model_choices_and_prompt(self):
        self.moss()
        other=self.root/"ComfyUI/models/diffusion_models/other.safetensors"
        choices={"model":[other.name]}
        with self.assertRaisesRegex(Refused,"missing_model"):
            self.read(choices)
        other.write_bytes(b"x")
        doc,graph=self.read(choices)
        self.assertNotIn("default",doc["controls"]["positive"])
        self.assertNotIn(str(self.root),str(doc))
        bound=user.bind(doc,graph,dict(model=other.name,positive="детали",negative="noise",seed=12,
                                      width=640,height=768,steps=14,cfg=1.9,denoise=.9,
                                      scheduler="simple",sampler_name="euler"),"safe",None)
        self.assertEqual(bound["4"]["inputs"]["text"],"детали")
        self.assertEqual(bound["5"]["inputs"]["text"],"noise")
        self.assertEqual(bound["1"]["inputs"]["unet_name"],other.name)
        self.assertEqual(bound["9"]["inputs"]["filename_prefix"],"safe-9")
        for bad in [dict(model="other"),dict(color=1),dict(width=520),dict(positive="x"*4097)]:
            with self.assertRaises(Refused):
                user.bind(doc,graph,bad,"safe",None)
        other.write_bytes(b"changed")
        self.assertNotEqual(digest(doc),digest(self.read(choices)[0]))

    def test_lora(self):
        graph=self.moss()
        base=self.root/"ComfyUI/models/loras"
        base.mkdir()
        (base/"fine.safetensors").write_bytes(b"stub")
        graph["10"]=dict(class_type="LoraLoader",inputs=dict(model=["1",0],clip=["2",0],
                         lora_name="fine.safetensors",strength_model=1.,strength_clip=1.))
        graph["7"]["inputs"]["model"]=["10",0]
        for key in ("4","5"):
            graph[key]["inputs"]["clip"]=["10",1]
        self.store(graph)
        doc,graph=self.read()
        changed=user.bind(doc,graph,dict(lora="fine.safetensors",strength_model=-.2,strength_clip=.35),"safe",None)
        self.assertEqual(changed["10"]["inputs"]["strength_clip"],.35)
        with self.assertRaises(Refused):
            user.bind(doc,graph,dict(strength_model=3),"safe",None)

    def test_media(self):
        user.validate_audio(tone())
        with self.assertRaises(Refused):
            user.validate_audio(tone()[:-4])
        with self.assertRaises(Refused):
            user.png_info(tone())

    def test_wire(self):
        data=dict(ticket=uid(),graph_sha256="a"*64,iteration=1,parameters={})
        self.assertTrue(gc.valid("comfyui_run",data))
        for change in (dict(iteration=True),dict(iteration=2),dict(previous_sha256="0"*64),dict(reuse_image=True),
                       dict(iteration=gc.MAX_ITERATION+1,previous_sha256="f"*64),dict(parameters=dict(cfg=float("nan"))),
                       dict(parameters=dict(positive="\0")),dict(parameters=dict(width=100))):
            self.assertFalse(gc.valid("comfyui_run",{**data,**change}))
        for stage in ["first","round2","round8","round9","round10","round12345","final"]:
            self.assertTrue(gc.valid("comfyui_result",dict(ticket=uid(),stage=stage,index=1,offset=0)))
        for offset in (True,-1,2**40):
            self.assertFalse(gc.valid("comfyui_result",dict(ticket=uid(),stage="first",index=1,offset=offset)))

    def connect(self):
        self.snap=Snapshot(Target(build_id(self.root),uid()),"test",root=self.root)
        self.h=Hub(self.root/"private",self.snap)
        self.h.set_online(True)


    def setup_owner(self,mode):
        self.connect()
        self.addCleanup(lambda: self.h.close())
        self.client,self.key=self.h.create("One",dict.fromkeys(SCOPES,"allow"))
        self.ticket=self.h.generation.register(self.client,"user",mode,workflow=self.path.name,budget=2)
        self.args=dict(ticket=self.ticket,iteration=1,parameters={},graph_sha256=self.read()[0]["graph_sha256"])

    def run_job(self,args,rid=None):
        return self.h.request(self.key,rid or uid(),self.snap.target,"comfyui_run",args)[1]

    def test_approval_private(self):
        self.moss()
        self.setup_owner("confirm")
        rid=uid()
        self.args.update(parameters=dict(positive="private prompt",negative="private negative"))
        with self.assertRaisesRegex(ApiError,"approval_required"):
            self.run_job(self.args,rid)
        self.assertNotIn("private prompt","\n".join(self.h.db.iterdump()))
        self.assertEqual(self.h.approval_context[self.client,rid][2],self.args)
        self.assertTrue(self.h.decide(self.client,rid,True))
        self.assertEqual(len(self.h.approval_context[self.client,rid]),2)
        with self.assertRaisesRegex(ApiError,"request_conflict"):
            self.run_job(dict(self.args,parameters=dict(positive="other")),rid)

    def test_optional_limits_reopen_and_revoke(self):
        self.setup_owner("delegate")
        reg=self.h.generation
        ids={}
        for hours in (None,39):
            for budget in (None,17):
                ticket=reg.register(self.client,"user","delegate",workflow=self.path.name,hours=hours,budget=budget)
                ids[ticket]=(hours,budget)
        reg.increase(self.client,self.ticket,103)
        self.assertEqual(reg.grant(self.client,self.ticket)["budget"],103)
        reg.increase(self.client,self.ticket,None)
        with self.assertRaises(Refused):
            reg.increase(self.client,self.ticket,104)
        self.h.close()
        self.connect()
        reg=self.h.generation
        listing=reg.list(self.client)
        json.dumps(listing,allow_nan=False)
        self.assertEqual(len(listing),5)
        for row in listing:
            t=row["ticket"]
            if t not in ids:
                self.assertIsNone(row["budget"])
                continue
            hours,limit=ids[t]
            self.assertEqual(row["expires"] is None,hours is None)
            self.assertEqual(row["budget"],limit)
            reg.remove(self.client,t)
            with self.assertRaisesRegex(Refused,"not_granted"):
                reg.grant(self.client,t)

    def test_stage_numbers(self):
        for stage in ("round0","round1","round09","round2x","round10\n","round-3","round","round٢",None,[]):
            self.assertFalse(gc.valid("comfyui_cancel",dict(ticket=uid(),stage=stage)))
        self.assertEqual(list(gc.stages({"round10":1,"first":1,"round9":1,"round12":1,"round2":1})),
                         ["first","round2","round9","round10","round12"])
        self.assertTrue(gc.valid("comfyui_run",dict(ticket=uid(),graph_sha256="a"*64,iteration=19,
                            previous_sha256="f"*64,parameters={})))

    def test_unlimited_still_checks_previous_result_and_owner(self):
        self.setup_owner("generate")
        self.h.generation.increase(self.client,self.ticket,None)
        args=dict(self.args,iteration=9,previous_sha256="f"*64)
        with self.assertRaisesRegex(ApiError,"approval_required"):
            self.run_job(args)
        self.h.generation.remove(self.client,self.ticket)
        t=self.h.generation.register(self.client,"user","delegate",workflow=self.path.name,hours=None,budget=None)
        self.assertEqual(self.run_job(dict(args,ticket=t))["reason"],"previous_result_required")

    def test_owner_duration(self):
        import time
        self.setup_owner("confirm")
        store=self.h.generation
        for hours in (1,7,37,720):
            ticket=store.register(self.client,"user","confirm",workflow=self.path.name,hours=hours)
            row=next(r for r in store.list(self.client) if r["ticket"]==ticket)
            self.assertAlmostEqual(row["expires"]-time.time(),3600*hours,delta=3)
        for value in (0,True,gc.MAX_HOURS+1,"4",2.5):
            with self.assertRaisesRegex(Refused,"invalid_duration"):
                store.register(self.client,"user","confirm",workflow=self.path.name,hours=value)
        self.assertEqual(len(store.list(self.client)),5)

    def test_owner_controls(self):
        self.setup_owner("generate")
        self.assertEqual(self.run_job(self.args)["reason"],"not_managed")
        with self.assertRaisesRegex(ApiError,"approval_required"):
            self.run_job(dict(self.args,iteration=2,previous_sha256="a"*64))
        self.assertEqual(self.run_job(dict(self.args,iteration=3,previous_sha256="f"*64))["reason"],"budget_exhausted")
        for b in (0,True,gc.MAX_ITERATION+1):
            with self.assertRaises(Refused):
                self.h.generation.register(self.client,"user","delegate",workflow=self.path.name,budget=b)

    def test_model_paths_require_restart(self):
        from dataclasses import replace
        self.moss()
        self.setup_owner("delegate")
        self.h.snapshot=replace(self.snap,state="ready",local=replace(self.snap.local,yaml_signature="changed"))
        self.assertEqual(self.run_job(self.args)["reason"],"model_paths_changed_restart_required")

    def test_changed_workflow(self):
        self.setup_owner("delegate")
        doc,graph=self.read()
        graph["1"]["inputs"]["color"]=4
        self.store(graph)
        self.assertEqual(self.run_job(self.args)["reason"],"contract_changed")
        with self.assertRaisesRegex(Refused,"contract_changed"):
            self.h.generation.register(self.client,"user","generate",workflow=self.path.name,expected=digest(doc))

    def test_reconnect_does_not_resubmit(self):
        self.setup_owner("delegate")
        with patch.object(LiveServer,"check",return_value="0.48.0"), \
             patch.object(LiveServer,"request",side_effect=TimeoutError()) as send, \
             patch.object(LiveServer,"locate",return_value=("unconfirmed",None)):
            self.assertEqual(self.run_job(self.args)["reason"],"unconfirmed")
            self.h.close()
            self.connect()
            report=self.run_job(self.args)
            self.assertEqual(report["remaining"],1)
            self.assertEqual(report["first"]["state"],"unconfirmed")
            self.assertEqual(self.run_job(dict(self.args,parameters=dict(color=3)))["reason"],"already_reserved")
            self.assertEqual(self.run_job(dict(self.args,iteration=2,previous_sha256="f"*64))["reason"],"previous_result_required")
            self.assertEqual(send.call_count,1)

    def test_budget_owner_and_expiry(self):
        self.setup_owner("delegate")
        reg=self.h.generation
        before=reg.list(self.client)[0]
        for bad in (2,1,gc.MAX_ITERATION+1,True):
            with self.assertRaises(Refused):
                reg.increase(self.client,self.ticket,bad)
        with self.assertRaises(Refused):
            reg.increase(uid(),self.ticket,8)
        reg.increase(self.client,self.ticket,8)
        after=reg.list(self.client)[0]
        self.assertEqual(before["expires"],after["expires"])
        self.assertEqual(after["budget"],8)
        with self.h.db:
            self.h.db.execute("UPDATE generation_tickets SET expires=0")
        with self.assertRaises(Refused):
            reg.history(self.client,self.ticket)

    def test_history_budget_after_reconnect(self):
        self.setup_owner("delegate")
        with patch.object(LiveServer,"check",return_value="0.48.0"), \
             patch.object(LiveServer,"request",side_effect=TimeoutError()) as send, \
             patch.object(LiveServer,"locate",return_value=("unconfirmed",None)):
            self.assertEqual(self.run_job(self.args)["reason"],"unconfirmed")
            self.h.generation.increase(self.client,self.ticket,5)
            self.h.close()
            self.connect()
            stages,halted=self.h.generation.history(self.client,self.ticket)
            self.assertFalse(halted)
            self.assertEqual(len(stages),1)
            self.assertFalse(stages[0]["accepted"])
            self.assertEqual(self.run_job(self.args)["remaining"],4)
            self.assertEqual(send.call_count,1)

    def test_fixed_template_cannot_be_extended(self):
        self.setup_owner("delegate")
        reg=self.h.generation
        ticket=reg.register(self.client,"solid","delegate")
        with self.assertRaises(Refused):
            reg.increase(self.client,ticket,2)
        with self.assertRaises(Refused):
            reg.thumbnail(self.client,ticket,"b"*64)

    def test_media_lengths(self):
        from nd_graph_media import timing
        items=[dict(video_seconds=1.0),dict(mime="audio/flac",samples=48000,sample_rate=48000)]
        self.assertEqual(timing(items)["warnings"],[])
        self.assertEqual(timing(items,5.25)["warnings"],["media_duration_mismatch"])
        self.assertEqual(timing(items[1:]),{})

    def test_interface_class(self):
        from nd_resolution import Dependencies
        items=Dependencies(self.root,{"SaveImage":{}}).check(dict(nodes=[dict(type="NDUI"),dict(type="Absent")]))
        self.assertEqual([(x["name"],x["status"]) for x in items],[("Absent","class_missing")])

    def test_overlap_without_cuda(self):
        from nd_envcheck import package_warnings
        row=dict(candidates=[dict(name="a"),dict(name="b")],cuda=False)
        self.assertEqual(package_warnings(dict(onnxruntime=row,cv2=row)),
            ["onnxruntime_overlap","cv2_overlap","onnxruntime_cuda_unavailable"])

    def test_external_port_never_started_over(self):
        import nd_runtime_io as io
        with patch.object(io,"listener",return_value=(7,1)),patch.object(io,"fetch") as fetch:
            self.assertEqual(io.probe(8188),("port_busy",None))
            fetch.assert_not_called()
        with patch.object(io,"listener",side_effect=[(7,1),(8,1)]),patch.object(io,"fetch",side_effect=[
            dict(system=dict(comfyui_version="0.48.0"),devices=[]),dict(exec_info=dict(queue_remaining=0))]):
            self.assertEqual(io.probe(8188,external=True),("unverified_process",None))

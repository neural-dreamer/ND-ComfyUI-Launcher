# SPDX-License-Identifier: GPL-3.0-or-later
import json
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import nd_api as api
import nd_free_graph as session
from nd_generation import LiveServer
from nd_graphs import digest, Refused


class FreeGraph(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root=Path(tmp.name)
        self.snap=api.Snapshot(api.Target(api.build_id(root),api.uid()),"test","ready",api.uid(),root)
        self.h=api.Hub(root/"private",self.snap)
        self.addCleanup(self.h.close)
        self.h.set_online(True)
        self.modes=dict.fromkeys(api.SCOPES,"allow")
        self.client,self.key=self.h.create("one",self.modes)
        _,self.other=self.h.create("two",self.modes)
        self.path=root/"ComfyUI/user/default/workflows/First.json"
        self.path.parent.mkdir(parents=True)
        self.graph={"1":dict(class_type="EmptyImage",inputs=dict(width=64,height=64,batch_size=1,color=0)),
                    "2":dict(class_type="SaveImage",inputs=dict(images=["1",0],filename_prefix="../unsafe")),
                    "3":dict(class_type="Unrelated",inputs=dict(url="unused"))}
        self.p=dict(id=api.uid(),output="2",path=self.path.name,
                    changes=[dict(node="1",parameter="color",value=42)])
        self.save()
        spec=["INT",{"min":1,"max":1024}]
        self.objects={"EmptyImage":dict(input=dict(required=dict(width=spec,height=spec,batch_size=spec,
                                                                   color=["INT",{"min":0,"max":16777215}])),
                                         output=["IMAGE"],output_node=False),
                      "SaveImage":dict(input=dict(required=dict(images=["IMAGE"],filename_prefix=["STRING"])),
                                       output=[],output_node=True)}
        self.posts=[]
        self.disconnect=False
        self.queue=[]
        patcher=patch.object(LiveServer,"request",side_effect=self.handle)
        patcher.start()
        self.addCleanup(patcher.stop)

    def save(self):
        self.path.write_text(json.dumps(self.graph),encoding="utf8")
        self.p["version"]=digest(self.graph)

    def handle(self,path,**kw):
        if path=="/object_info":
            return self.objects
        if path=="/system_stats":
            return {"system":{"comfyui_version":getattr(self,"version","0.49.3")}}
        if path=="/prompt" and "json" not in kw:
            return getattr(self,"queue_info",{"exec_info":{"queue_remaining":0}})
        if path=="/prompt":
            args=kw["json"]
            self.posts.append(args)
            self.queue.append([0,args["prompt_id"],args["prompt"],{"client_id":args["client_id"]}])
            if self.disconnect:
                raise TimeoutError()
            return {"prompt_id":args["prompt_id"]}
        if path.startswith("/history/"):
            return {}
        if path=="/queue":
            return dict(queue_running=[],queue_pending=self.queue)
        raise AssertionError(path)

    def request(self,op,args,key=None):
        return self.h.request(key or self.key,api.uid(),self.snap.target,"comfyui_"+op,args)[1]

    def prepare(self,key=None):
        data=self.request("check",dict(prepare=self.p),key)
        self.assertEqual(data["status"],"ok",data)
        return dict(ticket=data["ticket"],graph_sha256=data["contract"]["graph_sha256"],parameters={},iteration=1)

    def test_auto_output(self):
        self.p.update(output="auto",auto_editor=True)
        self.assertEqual(self.request("check",dict(prepare=self.p))["contract"]["output"],"2")
        self.assertFalse(self.posts)
        self.graph["4"]=deepcopy(self.graph["2"])
        self.save()
        self.p["id"]=api.uid()
        self.assertEqual(self.request("check",dict(prepare=self.p))["reason"],"multiple_outputs")

    def test_editor_recovery(self):
        self.background_fixture()
        self.p["auto_editor"]=True
        raw=deepcopy(self.graph)
        self.h.request_editor=lambda guard:guard()
        def opened(snap,tab,doc,title,guard):
            raw.update(doc)
            return "opened"
        with patch("nd_editor.capture",side_effect=[session.view.Invalid("editor_tab_unavailable"),({}, "tab")]), patch("nd_editor.open_copy",side_effect=opened), patch("nd_editor.current",return_value=raw):
            result=session.editor_copy(self.h,self.snap,self.p,lambda:None)
            self.assertTrue(result["active"])
            self.assertEqual(result["version"],digest(raw))
            self.assertEqual(self.graph,json.loads(self.path.read_text()))
        with patch("nd_editor.capture",return_value=({}, "tab")),patch("nd_editor.open_copy",return_value="opened"),patch("nd_editor.current",return_value={}):
            with self.assertRaisesRegex(Refused,"editor_binding_changed"):
                session.editor_copy(self.h,self.snap,self.p,lambda:None)
        self.assertFalse(self.posts)

    def test_nested_auto_output(self):
        self.background_fixture()
        g=session.view.Graph(self.graph)
        self.assertEqual(session.select_output(g,"auto"),"7/2")
        with self.assertRaisesRegex(Refused,"output_missing") as detail:
            session.select_output(g,"7")
        self.assertEqual(detail.exception.diagnostic["outputs"],["7/2"])
        g.rows["7"]["mode"]=4
        with self.assertRaisesRegex(Refused,"output_missing"):
            session.select_output(g,"auto")

    def test_float_queue_history_and_image(self):
        from PIL import Image
        import base64
        self.graph["1"]["inputs"]["strength"]=1
        self.objects["EmptyImage"]["input"]["required"]["strength"]=["FLOAT"]
        self.save()
        a=self.prepare()
        ticket=dict(ticket=a["ticket"])
        self.assertEqual(self.request("run",a)["first"]["state"],"queued")
        row=deepcopy(self.queue[0])
        args=row[2]["1"]["inputs"]
        self.assertIs(type(args["strength"]),float)
        self.assertIs(type(args["color"]),int)
        args["strength"]=1.0
        self.queue=[row]
        self.assertEqual(self.request("status",ticket)["first"]["state"],"queued")
        name=row[2]["2"]["inputs"]["filename_prefix"]+"_00001_.png"
        out=self.snap.root/"ComfyUI/output"/name
        out.parent.mkdir(exist_ok=True)
        Image.new("RGB",(64,64)).save(out)
        result=dict(ticket,stage="first",index=1)
        hist=dict(prompt=row,status=dict(completed=True,status_str="success",messages=[]),
                  outputs={"2":dict(images=[dict(type="output",subfolder="",filename=name)])})
        with patch.object(LiveServer,"request",return_value={row[1]:hist}),patch.object(LiveServer,"verify"):
            args["strength"]=0.75
            self.assertEqual(self.request("result",result)["reason"],"prompt_payload_mismatch")
            args["strength"]=1.0
            pid=row[1]
            row[1]="wrong"
            self.assertEqual(self.request("status",ticket)["reason"],"prompt_id_mismatch")
            row[1]=pid
            row[3]["client_id"]="another"
            self.assertEqual(self.request("result",result)["reason"],"ambiguous_owner")
            row[3]["client_id"]=self.posts[0]["client_id"]
            hist["outputs"]["2"]["images"][0]["filename"]="another.png"
            self.assertEqual(self.request("result",result)["reason"],"unexpected_output")
            hist["outputs"]["2"]["images"][0]["filename"]=name
            self.assertEqual(self.request("status",ticket)["first"]["state"],"finished")
            for _ in range(2):
                self.assertEqual(base64.b64decode(self.request("result",result)["base64"]),out.read_bytes())
            self.assertEqual(self.request("status",ticket)["first"]["state"],"verified")
        self.assertEqual(len(self.posts),1)

    def background_fixture(self):
        from nd_workflow_edit import transform
        self.graph=transform(None,[
            dict(op="add",id=1,type="EmptyImage",widgets=[64,64,1,0],outputs=[dict(name="IMAGE",type="IMAGE")]),
            dict(op="add",id=2,type="SaveImage",widgets=["out"],inputs=[dict(name="images",type="IMAGE")]),
            {"op":"connect","source":1,"out":0,"target":2,"in":0},
            dict(op="subgraph",id=5,title="Inner",nodes=[1]),
            dict(op="subgraph",id=6,title="Outer",nodes=[5]),
            dict(op="subgraph",id=7,title="Sink",nodes=[2])])
        self.p.update(output="7/2",changes=[dict(node="6/5/1",parameter="color",value=42)])
        self.save()

    def test_background_nested(self):
        self.background_fixture()
        with patch("nd_editor.current",side_effect=AssertionError("editor accessed")):
            a=self.prepare()
            self.assertEqual(self.request("run",a)["first"]["state"],"queued")
        graph=self.posts[0]["prompt"]
        self.assertEqual(graph["7:2"]["inputs"]["images"],["6:5:1",0])
        self.assertEqual(graph["6:5:1"]["inputs"]["color"],42)
        self.assertEqual(len(self.posts),1)

    def test_background_bad_interface(self):
        self.background_fixture()
        self.graph["definitions"]["subgraphs"][0]["links"][0]["target_slot"]=42
        self.save()
        self.assertNotEqual(self.request("check",dict(prepare=self.p))["status"],"ok")
        self.assertFalse(self.posts)

    def test_diagnostic(self):
        self.objects["SaveImage"]["input"]["required"]["codec"]=["STRING"]
        err=self.request("check",dict(prepare=self.p))
        self.assertEqual(err["reason"],"schema_changed")
        self.assertEqual(err["diagnostic"],dict(node="2",node_type="SaveImage",parameter="codec",
                                                expected="STRING",actual="missing"))
        self.assertNotIn("unsafe",str(err))
        self.assertFalse(self.posts)

    def test_h3_reference(self):
        self.graph["1"]=dict(class_type="NDH3MediaLoader",inputs=dict(media_state='{"items":[]}'))
        self.objects["NDH3MediaLoader"]=dict(input=dict(required=dict(media_state=["STRING"])),
                                              output=["IMAGE"],output_node=False)
        self.p["changes"]=[dict(node="1",parameter="reference_image",value=True)]
        self.save()
        result=self.request("check",dict(prepare=self.p))
        self.assertEqual(result["status"],"ok",result)
        self.assertEqual(result["contract"]["references"],[dict(node="1",input="media_state",type="PNG")])
        name="nd-"+"a"*32+".png"
        self.assertEqual(json.loads(session.media_reference(name))["items"][0]["file"],name)
        with self.assertRaises(Refused):
            session.media_reference("../"+name)
        from PIL import Image
        from io import BytesIO
        from nd_graphs import sha
        from base64 import b64encode
        buf=BytesIO()
        Image.new("RGB",(64,96)).save(buf,"PNG")
        data=buf.getvalue()
        (self.snap.root/"ComfyUI/input").mkdir(exist_ok=True)
        a=self.prepare()
        def send(**kw):
            return self.request("input",dict(ticket=a["ticket"],role="1",**kw))
        with patch.object(LiveServer,"verify"):
            fid=send(transfer="begin",bytes=len(data),sha256=sha(data))["file_id"]
            self.assertEqual(send(transfer="chunk",file_id=fid,offset=0,base64=b64encode(data).decode(),
                                  chunk_sha256=sha(data))["next_offset"],len(data))
            self.assertEqual(send(transfer="finish",file_id=fid)["state"],"ready")
            self.assertEqual(self.request("run",a)["first"]["state"],"queued")
        state=json.loads(self.posts[0]["prompt"]["1"]["inputs"]["media_state"])
        self.assertEqual(state["items"][0]["file"],"nd-"+fid+".png")

    def test_editor_branch(self):
        from types import SimpleNamespace
        g=SimpleNamespace(format="ui")
        body=dict(self.graph)
        body["@invalid"]={}
        self.assertEqual(set(session.executable({},g,{"output":body},"2")),{"1","2"})
        body["2"]["inputs"]["images"]=["@invalid",0]
        with self.assertRaises(Refused) as exc:
            session.executable({},g,{"output":body},"2")
        self.assertEqual(str(exc.exception),"invalid_node")

    def test_named_timeline(self):
        from nd_workflow_edit import sync_named_widget
        node=dict(type="H3Timeline",widgets_values=[None]*17+[15,False],widgets_values_named={"duration_seconds":12})
        sync_named_widget(node,17,12)
        self.assertEqual(node["widgets_values_named"]["duration_seconds"],15)

    def test_h3_auto_add_requires_explicit_change(self):
        args=dict(base_folder="Project",auto_add=True,preview_filename="preview",export_filename_prefix="export")
        graph={"1":dict(class_type="H3Timeline",inputs=args),"2":dict(class_type=session.H3,
               inputs=dict(base_folder="Project",clip=["1",0]))}
        objects={"H3Timeline":dict(input=dict(required={k:["BOOLEAN" if k=="auto_add" else "STRING"] for k in args}),
                 output=["IMAGE"],output_node=False),session.H3:dict(input=dict(required=dict(
                 base_folder=["STRING"],clip=["IMAGE"])),output=[],output_node=True)}
        with self.assertRaisesRegex(Refused,"timeline_auto_add"):
            session.validate_graph(graph,"2",objects,None)
        session.validate_graph(graph,"2",objects,None,[dict(parameter="auto_add",targets=["1"],value=True)])

    def test_timeline_clip(self):
        self.graph["4"]=dict(class_type="H3Timeline",inputs=dict(
            base_folder="Project/Test",preview_filename="preview",export_filename_prefix="export",
            duration_seconds=2.0,upscaling=False,sequence="",auto_add=False))
        self.objects["H3Timeline"]=dict(input=dict(required={
            k:["BOOLEAN" if isinstance(v,bool) else "FLOAT" if isinstance(v,float) else "STRING"]
            for k,v in self.graph["4"]["inputs"].items()}),output=["IMAGE"],output_node=False)
        self.graph["2"]["inputs"]["images"]=["4",0]
        self.p["changes"]=[dict(node="4",parameter="upscaling",value=True),
                           dict(node="4",parameter="duration_seconds",value=1.0)]
        self.save()
        result=self.request("check",dict(prepare=self.p))
        self.assertEqual(result["status"],"ok",result)
        self.assertTrue(result["contract"]["timelines"][0]["upscaling"])
        self.assertFalse(self.graph["4"]["inputs"]["upscaling"])
        self.p.update(id=api.uid(),changes=[dict(node="4",parameter="base_folder",value="../test")])
        self.assertEqual(self.request("check",dict(prepare=self.p))["reason"],"protected_input")

    def test_vhs_preparation(self):
        self.graph["2"]=dict(class_type=session.VHS,inputs=dict(images=["1",0],filename_prefix="ignored",
            format="video/h264-mp4",crf=14,save_output=False,save_metadata=True))
        self.objects[session.VHS]=dict(input=dict(required=dict(images=["IMAGE"],filename_prefix=["STRING"],
            format=[["video/h264-mp4"]],save_output=["BOOLEAN"])),output_node=True,output=["VHS_FILENAMES"])
        self.save()
        a=self.prepare()
        self.assertEqual(self.request("run",a)["first"]["state"],"queued")
        args=self.posts[0]["prompt"]["2"]["inputs"]
        self.assertTrue(args["save_output"])
        self.assertFalse(args["save_metadata"])
        self.assertTrue(args["filename_prefix"].startswith("nd-"))

    def test_multiple_videos(self):
        item=dict(prefix="nd-private",manifest={"1":"Project/Test"})
        spec=dict(output="2",video_stages=["2","1"],format="mp4")
        h=dict(outputs={"2":{"gifs":[dict(type="output",filename="nd-private-2_00001-audio.mp4")]},
                        "1":{"videos":[dict(type="output",filename="nd-private-1_00001.mp4",subfolder="Project/Test")]}})
        self.assertEqual([v[0] for v in session.media_files(h,spec,item)],["2","1"])
        for folder in ("../other","Project/Test/..","C:/other"):
            h["outputs"]["1"]["videos"][0]["subfolder"]=folder
            with self.assertRaises(Refused): session.media_files(h,spec,item)

    def test_h3_stages(self):
        self.graph["2"]=dict(class_type=session.H3,inputs=dict(images=["1",0],filename_prefix="ignored",
            base_folder="Project/Test"))
        self.objects[session.H3]=dict(input=dict(required=dict(images=["IMAGE"],filename_prefix=["STRING"],
            base_folder=["STRING"])),output_node=True,output=["STRING","IMAGE","AUDIO"])
        self.graph["5"]=dict(class_type=session.VHS,inputs=dict(images=["2",1],filename_prefix="ignored",
            format="video/h264-mp4",crf=14,save_output=False))
        self.objects[session.VHS]=dict(input=dict(required=dict(images=["IMAGE"],filename_prefix=["STRING"],
            format=[["video/h264-mp4"]],save_output=["BOOLEAN"])),output_node=True,output=["VHS_FILENAMES"])
        self.save()
        self.assertEqual(self.request("check",dict(prepare=self.p))["contract"]["video_stages"],["2"])
        self.p.update(id=api.uid(),output="5")
        a=self.prepare()
        self.video_ticket=a["ticket"]
        self.assertEqual(self.request("run",a)["first"]["state"],"queued")
        graph=self.posts[0]["prompt"]
        self.assertTrue(graph["2"]["inputs"]["filename_prefix"].endswith("-2"))
        self.assertTrue(graph["5"]["inputs"]["filename_prefix"].endswith("-5"))
        self.graph["2"]["inputs"]["base_folder"]="../other"
        self.save()
        self.p.update(id=api.uid())
        self.assertEqual(self.request("check",dict(prepare=self.p))["reason"],"unsafe_project")
        self.assertEqual(len(self.posts),1)

    def test_console_counter(self):
        from nd_launcher import Console, C
        for line in ("[INFO] enrich_failed=0 hash_failed=0 permission_denied=0","[INFO] failed=0, errors=0"):
            self.assertEqual(Console.color_for(line),C["CONSOLE_TEXT"])
        for line in ("[INFO] hash_failed=0 enrich_failed=1","[INFO] hash_failed=0 permission_denied=4",
                     "[INFO] errors=0 Traceback","[ERROR] failed=0"):
            self.assertEqual(Console.color_for(line),C["RED"])

    def test_transient_schema_read_rechecks_same_ticket(self):
        a=self.prepare()
        original=self.handle
        reads=[]
        def fail_once(path,**kw):
            if path=="/object_info":
                reads.append(path)
                if len(reads)==1:
                    raise session.ReadTimeoutError(None,path,"timeout")
            return original(path,**kw)
        with patch.object(LiveServer,"request",side_effect=fail_once):
            self.assertEqual(self.request("run",a)["first"]["state"],"queued")
            self.assertEqual(self.request("run",a)["first"]["state"],"queued")
        self.assertEqual(len(reads),2)
        self.assertEqual(len(self.posts),1)

    def test_persistent_timeout_precedes_reservation(self):
        a=self.prepare()
        with patch.object(LiveServer,"request",side_effect=session.requests.ReadTimeout("private")) as read:
            result=self.request("run",a)
        self.assertEqual(read.call_count,2)
        self.assertEqual(result["reason"],"preflight_unavailable")
        self.assertFalse(result["diagnostic"]["submitted"])
        self.assertEqual(result["diagnostic"]["stage"],"system_stats")
        self.assertNotIn("private",str(result))
        self.assertEqual(self.request("status",dict(ticket=a["ticket"]))["state"],"prepared")
        self.assertFalse(self.posts)

    def test_future_server(self):
        self.version="0.100.0"
        a=self.prepare()
        self.assertEqual(self.request("run",a)["first"]["state"],"queued")
        self.assertEqual(len(self.posts),1)

    def test_unversioned_repeat_and_live_queue(self):
        self.version="master"
        a=self.prepare()
        self.assertFalse(self.posts)
        for _ in range(2):
            self.assertEqual(self.request("run",a)["first"]["state"],"queued")
        self.assertEqual(len(self.posts),1)

    def test_unversioned_rechecks_before_post(self):
        self.version="local"
        a=self.prepare()
        self.queue_info={"exec_info":{"queue_remaining":False}}
        self.assertEqual(self.request("run",a)["reason"],"queue_unknown")
        self.assertFalse(self.posts)

    def test_dev_build_changed_between_check_and_run(self):
        self.version="0.49.3.dev1"
        a=self.prepare()
        self.version="0.49.3.dev2"
        self.assertEqual(self.request("run",a)["reason"],"plan_changed")
        self.assertFalse(self.posts)

    def test_old_server(self):
        self.version="0.47.99"
        self.assertEqual(self.request("check",dict(prepare=self.p))["reason"],"unsupported_server")
        self.assertFalse(self.posts)

    def test_duplicate_disconnect_read_only(self):
        self.disconnect=True
        a=self.prepare()
        self.assertFalse(self.posts)
        self.assertEqual(a,self.prepare())
        self.assertEqual(self.request("check",{})["tickets"],[])
        self.assertEqual(self.request("run",a)["first"]["state"],"unconfirmed")
        self.assertEqual(self.request("run",a)["first"]["state"],"queued")
        self.assertEqual(len(self.posts),1)
        g=self.posts[0]["prompt"]
        self.assertEqual(set(g),{"1","2"})
        self.assertEqual(g["1"]["inputs"]["color"],42)
        self.assertTrue(g["2"]["inputs"]["filename_prefix"].startswith("nd-"))
        self.assertEqual(self.graph,json.loads(self.path.read_text()))
        self.queue[0][3]["client_id"]="other"
        self.assertEqual(self.request("status",dict(ticket=a["ticket"]))["reason"],"ambiguous_owner")

    def test_two_clients_same_id_and_parallel_retry(self):
        with ThreadPoolExecutor(4) as pool:
            a,b,c,d=pool.map(self.prepare,[self.key,self.other,self.key,self.other])
            self.assertEqual(a,c)
            self.assertEqual(b,d)
            self.assertNotEqual(a["ticket"],b["ticket"])
            self.assertEqual(self.request("run",a,self.other)["reason"],"not_granted")
            jobs=list(pool.map(lambda pair:self.request("run",*pair),[(a,self.key),(b,self.other)]*2))
        self.assertEqual(len({r["first"]["prompt_id"] for r in jobs}),2)
        self.assertEqual(len(self.posts),2)

    def test_version_revocation_and_budget(self):
        a=self.prepare()
        for invalid in [dict(iteration=2,previous_sha256="0"*64),dict(graph_sha256="0"*64)]:
            self.assertEqual(self.request("run",dict(a,**invalid))["reason"],"plan_mismatch")
        self.h.change(self.client,"permissions",dict(self.modes,**{"graph.execute":"deny"}))
        with self.assertRaisesRegex(api.ApiError,"forbidden"):
            self.request("run",a)
        self.h.change(self.client,"permissions",self.modes)
        self.path.write_text("{}")
        self.assertEqual(self.request("run",a)["reason"],"version_changed")
        self.h.change(self.client,"revoke")
        with self.assertRaises(api.ApiError):
            self.request("run",a)
        self.assertFalse(self.posts)

    def test_schema_and_intent_conflicts(self):
        self.version="1.0.0"
        a=self.prepare()
        self.p["changes"][0]["value"]=5
        self.assertEqual(self.request("check",dict(prepare=self.p))["reason"],"request_conflict")
        self.objects["EmptyImage"]["input"]["required"]["color"][1]["max"]=255
        self.assertEqual(self.request("run",a)["reason"],"plan_changed")
        self.assertFalse(self.posts)

    def test_custom_needs_permission(self):
        self.objects["EmptyImage"]["python_module"]="custom_nodes.other"
        self.h.change(self.client,"permissions",dict(self.modes,**{"graph.custom":"deny"}))
        a=self.prepare()
        with self.assertRaisesRegex(api.ApiError,"forbidden"):
            self.request("run",a)
        self.assertFalse(self.posts)

    def test_invalid_and_inactive(self):
        change=self.p["changes"][0]
        for bad in [dict(value=-1),dict(value=True),dict(node="other"),dict(parameter="bad")]:
            self.p["changes"]=[dict(change,**bad)]
            self.assertEqual(self.request("check",dict(prepare=self.p))["status"],"error")
        self.p["changes"]=[change]
        self.objects["EmptyImage"]["output_node"]=True
        self.assertIn("side_effect",self.request("check",dict(prepare=self.p))["reason"])
        self.assertFalse(self.posts)

    def test_missing_model_and_cycle(self):
        g={"1":dict(class_type="CheckpointLoaderSimple",inputs=dict(ckpt_name="gone.safetensors"))}
        info={"CheckpointLoaderSimple":dict(input=dict(required=dict(ckpt_name=[["gone.safetensors"]])))}
        with self.assertRaisesRegex(Refused,"missing_model"):
            session.validate_graph(g,"2",info,self.snap.root)
        self.graph["1"]["inputs"]["color"]=["2",0]
        with self.assertRaisesRegex(Refused,"cyclic"):
            session.active_graph(self.graph,"2")

    def test_ambiguity_and_transfer_policy(self):
        for bad in [dict(active=True),dict(changes=[{}]),dict(id=""),dict(path="../bad.json",extra=1)]:
            with self.assertRaises(api.ApiError):
                self.request("check",dict(prepare=dict(self.p,**bad)))
        a=self.prepare()
        invalid=dict(ticket=a["ticket"],transfer="begin",role="1",bytes=42,sha256="0"*64)
        self.assertEqual(self.request("input",invalid)["reason"],"unexpected_input")
        self.assertFalse(self.posts)

    def test_dynamic_codec_and_optional_sibling(self):
        def choice(name,inputs):
            return ["COMFY_DYNAMICCOMBO_V3",{"options":[{"key":name,"inputs":inputs}]}]
        nested=choice("h264",{"optional":{"encoding":choice("manual",{"required":{"crf":["FLOAT"]}})}})
        schema={"input":{"required":{"format":choice("mp4",{"required":{"codec":nested}})},
                         "optional":{"codec":nested}}}
        args={"format":"mp4","format.codec":"h264"}
        self.assertEqual(set(session.input_fields("SaveVideo",schema,args)),set(args))
        args["format.codec.encoding"]="manual"
        with self.assertRaisesRegex(Refused,"schema_changed"):
            session.input_fields("SaveVideo",schema,args)
        args["format.codec.encoding.crf"]=19
        self.assertEqual(set(session.input_fields("SaveVideo",schema,args)),set(args))

    def test_cancel_before_run(self):
        a=self.prepare()
        self.assertTrue(self.request("cancel",dict(ticket=a["ticket"],stage="first"))["halted"])
        self.assertEqual(self.request("run",a)["reason"],"stopped")
        self.assertFalse(self.posts)

    def test_ask_custom_and_deny_result(self):
        self.objects["EmptyImage"]["python_module"]="custom_nodes.local"
        self.h.change(self.client,"permissions",dict(self.modes,**{"graph.custom":"ask","graph.text":"deny"}))
        a=self.prepare()
        with self.assertRaisesRegex(api.ApiError,"approval_required"):
            self.request("run",a)
        self.assertIn("EmptyImage",str(next(iter(self.h.approval_context.values()))))
        with self.assertRaisesRegex(api.ApiError,"forbidden"):
            self.request("result",dict(ticket=a["ticket"],stage="first",index=1))
        self.assertFalse(self.posts)

    def test_copy_on_active_and_closed_editor(self):
        p=dict(self.p,active=True)
        del p["path"]
        live=dict(output=deepcopy(self.graph))
        with patch("nd_editor.current",return_value=(self.graph,live)):
            _,summary=session.compile_plan(self.snap,p,lambda:None)
        self.assertEqual(summary["source"],"editor")
        self.assertEqual(live["output"]["1"]["inputs"]["color"],0)
        with patch("nd_editor.current",return_value=(self.graph,{})),self.assertRaisesRegex(Refused,"editor_conversion_required"):
            session.compile_plan(self.snap,p,lambda:None)

    def test_session_upload_quota_and_wrong_role(self):
        self.graph["1"]=dict(class_type="LoadImage",inputs=dict(image="ref.png"))
        self.p["changes"]=[]
        self.save()
        self.objects["LoadImage"]=dict(input=dict(required=dict(image=[["ref.png"]])),output=["IMAGE"])
        a=self.prepare()
        b=dict(ticket=a["ticket"],role="1",transfer="begin",bytes=3*1024**3,sha256="a"*64)
        self.assertEqual(self.request("input",b)["reason"],"file_quota")
        self.assertEqual(self.request("input",dict(b,role="2"))["reason"],"input_not_granted")
        self.assertEqual(self.request("run",a)["reason"],"input_required")
        self.assertFalse(self.posts)

    def test_custom_approval_bound_to_operation(self):
        self.objects["EmptyImage"]["python_module"]="custom_nodes.local"
        self.h.change(self.client,"permissions",dict(self.modes,**{"graph.custom":"ask"}))
        a=self.prepare()
        rid=api.uid()
        def submit():
            return self.h.request(self.key,rid,self.snap.target,"comfyui_run",a)[1]
        with self.assertRaisesRegex(api.ApiError,"approval_required"):
            submit()
        self.assertFalse(self.posts)
        self.h.decide(self.client,rid,True)
        self.assertEqual(submit()["first"]["state"],"queued")
        self.assertEqual(len(self.posts),1)

    def test_session_expiry_and_stale_id(self):
        a=self.prepare()
        with self.h.db:
            self.h.db.execute("UPDATE generation_tickets SET expires=0 WHERE ticket=?",(a["ticket"],))
        self.assertEqual(self.request("check",dict(prepare=self.p))["reason"],"plan_expired")
        self.assertEqual(self.request("run",a)["reason"],"not_granted")
        self.assertFalse(self.posts)

    def test_static_switch_and_inactive_override(self):
        graph=deepcopy(self.graph)
        graph["4"]=dict(class_type="ComfySwitchNode",inputs=dict(switch=True,on_true=["1",0],on_false=["3",0]))
        graph["2"]["inputs"]["images"]=["4",0]
        selected=session.active_graph(graph,"2")
        self.assertNotIn("3",selected)
        self.assertEqual(selected["4"]["inputs"]["on_false"],["1",0])
        self.graph["3"]=deepcopy(self.graph["1"])
        self.p["changes"][0]["node"]="3"
        self.save()
        self.assertEqual(self.request("check",dict(prepare=self.p))["reason"],"inactive_override")

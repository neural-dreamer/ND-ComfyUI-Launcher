# SPDX-License-Identifier: GPL-3.0-or-later
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from PIL import Image

import nd_api as api
import nd_lora_manager as lm
import nd_service_contract as sc
import nd_catalog_contract as cc
from nd_service import Task,Blocked


class Manager(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root=Path(tmp.name)
        self.snap=api.Snapshot(api.Target(api.build_id(root),api.uid()),"test",root=root)
        self.folder=root/"ComfyUI/models/loras"
        self.folder.mkdir(parents=True)
        self.path=self.folder/"fixture.safetensors"
        self.args=dict(source="lora_manager",kind="loras",version_id=77)
        self.task=Task(api.uid(),api.uid(),"download_model",self.args,self.snap)
        self.raw=b"test"
        self.file=dict(id=22,name=self.path.name,sizeKB=len(self.raw)/1024,type="Model",
                       hashes=dict(SHA256=hashlib.sha256(self.raw).hexdigest()))
        self.version=dict(id=77,modelId=33,model=dict(type="LORA"),files=[self.file])

    def write(self):
        self.path.write_bytes(self.raw)
        self.path.with_suffix(".metadata.json").write_text(json.dumps(dict(
            model_name="test",base_model="Krea 2 Turbo",tags=["demo"],
            civitai=dict(id=77,trainedWords=["selected"],images=[
                dict(url="https://image.civitai.com/original=true/test.jpg"),dict(url="file:///no")]))))
        Image.new("RGB",(20,20)).save(self.path.with_suffix(".webp"))

    def test_contract(self):
        self.assertTrue(cc.valid("find_models",dict(manager=True,base_model="Krea 2 Turbo",tag="demo")))
        self.assertTrue(sc.valid("download_model",dict(self.args,file_id=22)))
        self.assertTrue(sc.valid("download_model",dict(self.args,source="civitai",file_id=22)))
        args=dict(source="lora_manager",kind="loras",civitai_url="https://civitai.red/models/33/demo?modelVersionId=77")
        self.assertTrue(sc.valid("download_model",args))
        with patch.object(lm,"request",return_value=self.version) as get:
            self.assertEqual(lm.resolve(self.snap,args)["origin"],"22")
            self.assertEqual(get.call_args.args[1],"loras/civitai/model/version/77")
        for bad in ["http://localhost","https://civitai.com/models/33","#","https://civitai.red.evil/models/33/?modelVersionId=77"]:
            self.assertFalse(sc.valid("download_model",dict(args,civitai_url=bad)))

    def test_ambiguous(self):
        self.version["files"].append(dict(self.file,id=23))
        with patch.object(lm,"request",return_value=self.version):
            with self.assertRaisesRegex(Blocked,"manager_select_file"):
                lm.resolve(self.snap,self.args)
            self.assertEqual(lm.resolve(self.snap,dict(self.args,file_id=23))["origin"],"23")

    def test_card(self):
        self.assertFalse(lm.card(self.path)["metadata"])
        self.write()
        c=lm.card(self.path,True)
        self.assertEqual(c["triggers"],["selected"])
        self.assertTrue(c["preview_jpeg_base64"])
        self.assertEqual(len(c["examples"]),1)
        self.assertFalse(lm.clean("C:/private"))
        self.assertNotIn("preview_jpeg_base64",lm.card(self.path))

    def test_gallery(self):
        for value,expected in ((True,"local"),(False,"not_local"),(None,"unknown")):
            with patch.object(lm,"request",return_value={"has_images":value}):
                self.assertEqual(lm.gallery(self.snap,"a"*64),expected)

    def test_controls(self):
        import threading
        finished=threading.Event()
        calls=[]
        self.task.pause.set()
        def request(snap,route,**kw):
            calls.append(route)
            if route=="download-model":
                finished.wait(5)
                return {"success":True}
            if route=="pause-download":
                self.task.pause.clear()
            if route=="resume-download":
                finished.set()
            return {"progress":39}
        with patch.object(lm,"request",request):
            lm.transfer(self.task,dict(origin=22,version=77))
        self.assertEqual(calls.count("download-model"),1)
        self.assertIn("pause-download",calls)
        self.assertIn("resume-download",calls)
        self.assertEqual(self.task.progress,39)

    def test_absent(self):
        with self.assertRaisesRegex(Blocked,"manager_unavailable"):
            lm.download(self.task,dict(queue=[]))

    def test_cancel(self):
        self.task.cancel.set()
        with patch.object(lm,"request") as call,self.assertRaisesRegex(Blocked,"cancelled"):
            lm.transfer(self.task,dict(origin=22,version=77))
        call.assert_not_called()

    def test_plan_verify_duplicate_and_lost_response(self):
        posts=[]
        def request(snap,route,**kw):
            if route=="download-model":
                posts.append(kw["payload"])
                self.write()
                raise Blocked("manager_connection_lost")
            if route.startswith("download-progress/"):
                raise Blocked("manager_api_unavailable")
            return self.version
        def run():
            return lm.download(self.task,dict(queue=[]))
        with patch.object(lm,"status",return_value=dict(api=True,version="1.3.4")),patch.object(lm,"request",request):
            with patch.object(lm.shutil,"disk_usage") as space:
                space.return_value.free=1
                with self.assertRaisesRegex(Blocked,"insufficient_space"):
                    run()
            plan,self.task.expected=run()
            self.assertFalse(posts)
            self.assertEqual(plan["executor"],"lora_manager")
            report=run()["diagnostics"]
            self.assertTrue(report["metadata"] and report["cover"] and report["version_confirmed"])
            with self.assertRaisesRegex(Blocked,"model_already_exists"):
                run()
            self.assertEqual(len(posts),1)
            self.assertEqual(posts[0]["file_params"],{"id":22})

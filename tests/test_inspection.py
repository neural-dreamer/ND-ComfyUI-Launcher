# SPDX-License-Identifier: GPL-3.0-or-later
"""L5 uses disposable portable layouts, no launches or writes through the API."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from http.client import HTTPConnection
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from nd_api import Hub, Snapshot, Target, uid, build_id, PREFIX
from nd_api_http import Listener
from nd_inspection import READS, LocalState, inspect_section, record
from nd_inventory import label


class InspectionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.root = self.base/"portable"
        self.comfy = self.root/"ComfyUI"
        self.wf = self.comfy/"user/default/workflows"
        self.wf.mkdir(parents=True)
        (self.comfy/"main.py").write_text("raise RuntimeError('no execution')")
        (self.comfy/"comfyui_version.py").write_text('__version__ = "0.48.0"')
        self.python = self.root/"python_embeded"
        (self.python/"Lib/site-packages/torch-2.14.1+cu130.dist-info").mkdir(parents=True)
        (self.python/"python.exe").touch()
        (self.python/"python313.zip").touch()
        (self.comfy/"models/vae").mkdir(parents=True)
        (self.comfy/"custom_nodes/demo").mkdir(parents=True)
        (self.comfy/"custom_nodes/demo/pyproject.toml").write_text('[project]\nname="demo"\nversion="1.2.3"')
        (self.root/"utils").mkdir()
        self.snap = Snapshot(Target(build_id(self.root),uid()),"1.3.3",root=self.root)
        self.hub = Hub(self.base/"db",self.snap)
        self.addCleanup(self.hub.close)
        self.server = Listener(self.hub,0)
        self.addCleanup(self.server.close)
        self.client,self.key = self.hub.create("Reader",{name+".read":"allow" for name in READS})

    def get(self, topic, key=None, rid=None, method="GET"):
        conn = HTTPConnection("127.0.0.1",self.server.port,timeout=5)
        conn.request(method,PREFIX+"/"+topic,headers={"Authorization":"Bearer "+(key or self.key),
                     "X-Request-ID":rid or uid(),"X-Instance-ID":self.snap.target.instance_id,
                     "X-Build-ID":self.snap.target.build_id})
        response = conn.getresponse()
        data = json.load(response)
        conn.close()
        return response.status,data

    def test_all_topics_offline_and_no_writes(self):
        def inventory():
            return {p:p.stat().st_mtime_ns for p in self.root.rglob("*")}
        before = inventory()
        for name in READS:
            code,report = self.get(name)
            self.assertEqual(code,200,name)
            self.assertEqual(report["section"],name)
            self.assertEqual(report["build_id"],self.snap.target.build_id)
            self.assertTrue(report["source"] and report["observed_at"])
            if report["status"]!="ok":
                self.assertTrue(report["reasons"])
            if name=="queue":
                self.assertIsNone(report["data"])
                self.assertEqual(report["reasons"],["not_running"])
            else:
                self.assertIsNotNone(report["data"],report)
            self.assertEqual(self.get(name,method="POST")[0],404)
        self.assertEqual(inventory(),before)
        self.assertEqual(self.get("models?path=other")[0],404)
        self.assertEqual(self.get("packages")[1]["data"]["custom_nodes"][0]["version"],"1.2.3")
        self.assertEqual(self.get("environment")[1]["data"]["versions"]["torch"],"2.14.1+cu130")

    def test_legacy_default_deny_and_scopes(self):
        legacy={"build.read":"allow","runtime.read":"allow","monitor.read":"allow","monitor.cancel":"allow"}
        with self.hub.db:
            self.hub.db.execute("UPDATE clients SET modes=? WHERE id=?",(json.dumps(legacy),self.client))
        self.assertEqual(self.get("info")[1]["permissions"],legacy)
        with patch("nd_api.inspect_section",side_effect=AssertionError):
            for name in READS:
                self.assertEqual(self.get(name)[0],403)
        self.hub.change(self.client,"permissions",{"diagnostics.read":"allow"})
        self.assertEqual(self.get("diagnostics")[0],200)
        self.assertEqual(self.get("environment")[0],403)
        self.assertEqual(self.get("runtime")[0],403)

    def test_approval_and_binding(self):
        rid=uid()
        self.hub.change(self.client,"permissions",{"workflows.read":"ask","models.read":"allow"})
        self.assertEqual(self.get("workflows",rid=rid)[1]["error"]["code"],"approval_required")
        self.assertEqual(self.get("models",rid=rid)[0],409)
        self.assertTrue(self.hub.decide(self.client,rid,True))
        self.assertEqual(self.get("workflows",rid=rid)[0],200)
        self.assertEqual(self.get("workflows")[0],403)

    def test_revoke_during_read(self):
        start,finish=threading.Event(),threading.Event()
        def slow(snap,name):
            start.set()
            finish.wait(3)
            return inspect_section(snap,name)
        with patch("nd_api.inspect_section",slow), ThreadPoolExecutor(max_workers=1) as pool:
            request=pool.submit(self.get,"packages")
            self.assertTrue(start.wait(2))
            self.hub.change(self.client,"revoke")
            finish.set()
            self.assertEqual(request.result()[0],401)

    def test_switch_build_while_reading(self):
        other = self.base/"other"
        other.mkdir()
        def change(snap,name):
            self.hub.publish(replace(snap,root=other,target=Target(build_id(other),uid())))
            return inspect_section(snap,name)
        with patch("nd_api.inspect_section",change):
            self.assertEqual(self.get("workflows")[0],403)

    def test_reject_data_when_runtime_changes_during_read(self):
        def change(snap,name):
            self.hub.publish(replace(snap,process_id=uid()))
            return inspect_section(snap,name)
        with patch("nd_api.inspect_section",change):
            for name in ("process","packages","queue"):
                code,data=self.get(name)
                self.assertEqual((code,data["error"]["code"]),(409,"runtime_changed"))

    def test_ndesc_formats_ambiguity_and_private_fields(self):
        for name in ("one","two","three","four"):
            (self.wf/(name+".json")).write_text("private prompt must not be read")
        docs = {"A.ndesc":{"one.json":{"title":"Demo","description":"private words","preview":"private.png"},
                            "a/two.json":{}, "old/three.json":{}},
                "B.ndesc.json":[dict(file="b/two.json",title="repeated"),dict(file="four.json",title="user@example.com")]}
        for name,rows in docs.items():
            (self.root/"utils"/name).write_text(json.dumps(dict(format="ndesc",version=1,workflows=rows)))
        (self.root/"utils/C.ndesc").write_text('{"format":"ndesc","version":2}')
        (self.root/"utils/bad.ndesc").write_text("[")
        result=self.get("workflows")[1]
        self.assertIn("unsupported_ndesc",result["reasons"])
        self.assertIn("invalid_ndesc",result["reasons"])
        items={x["path"]:x for x in result["data"]["items"]}
        self.assertEqual(items["one.json"]["ndesc"]["title"],"Demo")
        self.assertEqual(items["one.json"]["match"],"exact")
        self.assertEqual(items["two.json"]["match"],"ambiguous")
        self.assertIsNone(items["two.json"]["ndesc"])
        self.assertEqual(items["three.json"]["match"],"name")
        self.assertEqual(items["four.json"]["ndesc"]["title"],"[hidden]")
        self.assertNotIn("private",str(result))

    def test_redaction_and_model_sources(self):
        private="nd4_"+"a"*43
        for name in (private,"token-123","hf_12345","user@example.org","C:\\Users\\test","https://user"):
            self.assertEqual(label(name),"[hidden]")
        (self.wf/(private+".json")).touch()
        (self.comfy/"extra_model_paths.yaml").write_text("library:\n  base_path: ../private\n  vae: models\n")
        paths=self.get("models")[1]
        self.assertIn("directory_missing",paths["reasons"])
        external=next(item for item in paths["data"]["items"] if item["source"]=="yaml")
        self.assertEqual(external["reason"],"directory_missing")
        self.assertNotIn("private",str(paths))
        self.assertNotIn(str(self.root),str(paths))
        self.assertNotIn(private,str(self.get("workflows")))
        self.assertNotIn(private,str(self.hub.history()))

    def test_backups_only_matching_root(self):
        store=self.root/"Backups/points"
        store.mkdir(parents=True)
        for suffix,root in (("aaaaaa",self.root),("bbbbbb",self.base)):
            pid="20261220-170000-"+suffix
            (store/(pid+".json.gz")).touch()
            (store/(pid+".info.json")).write_text(json.dumps(dict(format="nd-backup",id=pid,root=str(root.resolve()),
                       label="private",stats=dict(files=12,bytes=123,errors=0),areas=["comfy","user"])))
        report=self.get("backups")[1]
        self.assertEqual(len(report["data"]["items"]),1)
        self.assertNotIn("private",str(report))
        self.assertNotIn("bbbbbb",str(report))

    def test_optional_node_is_not_a_failed_package(self):
        findings={}
        for s in ("ModuleNotFoundError: No module named 'triton'",
                  '    raise ImportError("PatchTritonVAE requires triton")',
                  "ImportError: PatchTritonVAE requires triton private-secret"):
            record(findings,s)
        self.hub.publish(replace(self.snap,local=LocalState(started=True,findings=tuple(findings.items()))))
        data=self.get("diagnostics")[1]["data"]
        self.assertEqual({i["category"]:i["count"] for i in data["findings"]},{"import":1,"missing":1})
        self.assertIn("patch_triton_vae",[i["code"] for i in data["explanations"]])
        self.assertNotIn("private",str(data))
        self.assertNotIn("package_import_failed",str(data))

    def test_six_categories_and_no_raw_text(self):
        findings={}
        for s in ("Failed to start","ImportError: cannot import","CUDA error","CUDA out of memory",
                  "ModuleNotFoundError","version mismatch"):
            record(findings,s+" private user token")
        self.hub.publish(replace(self.snap,local=LocalState(started=True,findings=tuple(findings.items()))))
        data=self.get("diagnostics")[1]
        self.assertEqual({x["category"] for x in data["data"]["findings"]},
                         {"startup","import","cuda","memory","missing","incompatible"})
        self.assertNotIn("private",str(data)+str(self.hub.history()))

    def test_no_connection_to_unowned_server(self):
        with patch("nd_inspection.psutil.Process") as p, patch("nd_inspection.HTTPConnection") as conn:
            p.return_value.net_connections.return_value=[]
            self.hub.publish(replace(self.snap,state="ready",local=LocalState(pid=42,port=8123)))
            self.assertEqual(self.get("queue")[1]["reasons"],["unverified_process"])
            self.assertEqual(self.get("process")[1]["reasons"],["unverified_process"])
            conn.return_value.request.assert_not_called()

    def test_primary_device_from_managed_server_and_safe_args(self):
        from types import SimpleNamespace
        with patch("nd_inspection.psutil.Process") as p, patch("nd_inspection.HTTPConnection") as cls:
            sock=SimpleNamespace(status="LISTEN",laddr=SimpleNamespace(ip="127.0.0.1",port=8123))
            p.return_value.net_connections.return_value=[sock]
            resp=cls.return_value.getresponse.return_value
            resp.status=200
            local=LocalState(pid=42,port=8123,flags=("--lowvram","--listen","--password","private"))
            self.hub.publish(replace(self.snap,state="ready",local=local))
            for raw,expected in (("cpu","CPU"),("cuda","CUDA"),("mps","MPS"),("private","OTHER"),(None,None)):
                resp.read.return_value=json.dumps(dict(devices=[dict(type=raw,name="private"),dict(type="cpu")],
                                                      system=dict(argv=["private"]))).encode()
                value=self.get("process")[1]
                self.assertEqual(value["data"]["device"],expected)
                self.assertEqual(value["data"]["flags"],["--listen","--lowvram"])
                self.assertNotIn("private",str(value))
            cls.return_value.request.assert_called_with("GET","/system_stats")
            p.return_value.net_connections.side_effect=[[sock],[]]
            self.assertEqual(self.get("process")[1]["reasons"],["unverified_process"])

    def test_package_aliases_known_versions_and_conflicts(self):
        from nd_inventory import distribution
        for pkg in ("tokenizers","tiktoken","comfyui_workflow_templates_media_image"):
            self.assertNotEqual(distribution(pkg,"1.0")["name"],"[hidden]")
        for pkg in ("private_token","tokenizers_secret","comfyui_workflow_templates_media_secret","x"*42):
            self.assertEqual(distribution(pkg,"1.0")["name"],"[hidden]")
        self.assertIsNone(distribution("private","20250625")["version"])
        self.assertEqual(distribution("openai_whisper","20250625")["version"],"20250625")
        sage="2.2.0+cu130torch2.9.0andhigher.post4"
        self.assertEqual(distribution("sageattention",sage)["version"],sage)
        self.assertIsNone(distribution("sageattention",sage+"secret")["version"])
        for name in ("opencv_python","opencv_contrib_python","onnxruntime","onnxruntime_gpu"):
            (self.python/"Lib/site-packages"/(name+"-1.0.dist-info")).mkdir()
        self.assertEqual([c["module"] for c in self.get("packages")[1]["data"]["potential_conflicts"]],
                         ["cv2","onnxruntime"])
        self.assertFalse(self.get("diagnostics")[1]["data"]["findings"])

    def test_node_import_evidence_and_no_raw_events(self):
        from nd_inspection import observe_line
        counts,events,imports={},[],{}
        for i in range(40):
            observe_line(counts,events,imports,"ImportError private")
        for failed,expected in (("", "loaded"),(" (IMPORT FAILED)","failed")):
            observe_line(counts,events,imports,"   0.0 seconds"+failed+": C:/private/custom_nodes/demo")
            observe_line(counts,events,imports,"   0.0 seconds: C:/private/custom_nodes/absent")
            state=LocalState(pid=12,started=True,imports=tuple(imports.items()),events=tuple(events))
            self.hub.publish(replace(self.snap,local=state))
            nodes=self.get("packages")[1]["data"]["custom_nodes"]
            self.assertEqual(len(nodes),1)
            self.assertEqual(nodes[0]["import_status"],expected)
            summary=self.get("diagnostics")[1]["data"]
            self.assertEqual(len(summary["events"]),32)
            self.assertNotIn("private",str(summary)+str(nodes))
            self.assertNotIn("demo",str(summary))
        self.hub.publish(replace(self.snap,local=LocalState(pid=12,flags=("--disable-all-custom-nodes",))))
        self.assertEqual(self.get("packages")[1]["data"]["custom_nodes"][0]["import_status"],"disabled_by_flag")

    def test_disk_thresholds_no_full_paths(self):
        from nd_inspection import disk_measurement
        with patch("nd_inspection.psutil.disk_usage") as usage:
            usage.return_value.total=100*2**30
            for free,level in ((9,"critical"),(10,"low"),(49,"low"),(50,"ok")):
                usage.return_value.free=free*2**30
                item=disk_measurement("build",Path("E:/private/data"))
                self.assertEqual(item["space"],level)
                self.assertNotIn("private",str(item))
            self.assertIsNone(disk_measurement("backups",Path("//server/share/private"))["volume"])

    def test_optional_backend_notices_are_not_import_failures(self):
        counts={}
        record(counts,"[INFO] Found comfy_kitchen backend ascend: {'unavailable_reason': 'No module named torch_npu'}")
        record(counts,"[INFO] No OpenGL_accelerate module loaded: No module named 'OpenGL_accelerate'")
        self.assertFalse(counts)
        record(counts,"ModuleNotFoundError: No module named 'torch_npu'")
        self.assertEqual(counts,{"missing":1})

    def test_only_counter_from_owned_server(self):
        with patch("nd_inspection.psutil.Process") as p, patch("nd_inspection.HTTPConnection") as cls:
            from types import SimpleNamespace
            p.return_value.net_connections.return_value=[SimpleNamespace(status="LISTEN",laddr=SimpleNamespace(ip="127.0.0.1",port=8123))]
            resp=cls.return_value.getresponse.return_value
            resp.status=200
            resp.read.return_value=b'{"exec_info":{"queue_remaining":3},"private":"foo"}'
            self.hub.publish(replace(self.snap,state="ready",local=LocalState(pid=42,port=8123)))
            self.assertEqual(self.get("queue")[1]["data"],dict(remaining=3,includes_running=True))
            cls.return_value.request.assert_called_once_with("GET","/prompt")
            resp.read.return_value=b'{"exec_info":{"queue_remaining":false}}'
            self.assertIsNone(self.get("queue")[1]["data"])

    def test_missing_hardware_stale_sensor_and_downloads(self):
        local=LocalState(gpu=((1,"old",1,2,3,4),),downloads=(("work",123,35),))
        self.hub.publish(replace(self.snap,local=local))
        data=self.get("hardware")[1]
        self.assertEqual(data["data"]["gpu"],[])
        self.assertIn("gpu_unavailable",data["reasons"])
        self.assertEqual(self.get("downloads")[1]["data"]["items"][0]["progress_pct"],35)

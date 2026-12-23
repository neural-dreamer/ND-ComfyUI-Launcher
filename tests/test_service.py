# SPDX-License-Identifier: GPL-3.0-or-later
import hashlib
import io
import os
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

import nd_api as api
import nd_backup
import nd_maintenance as engine
import nd_mcp
import nd_model_transfer as transfer
import nd_service_contract as sc


class ServiceTests(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve()
        self.pkg=self.root/"ComfyUI/custom_nodes/Demo"
        self.pkg.mkdir(parents=True)
        (self.pkg/"__init__.py").write_text("X=1")
        (self.root/"ComfyUI/user/default/workflows").mkdir(parents=True)
        (self.root/"ComfyUI/models/loras").mkdir(parents=True)
        self.target=api.Target(api.build_id(self.root),api.uid())
        self.snap=api.Snapshot(self.target,"test",root=self.root)
        self.hub=api.Hub(self.root/"Launcher",self.snap)
        self.addCleanup(self.hub.close)
        self.hub.set_online(True)
        self.modes=dict.fromkeys(api.SCOPES,"allow")
        self.client,self.key=self.hub.create("A",self.modes)
        self.cfg=dict(git=shutil.which("git"),keep=1,queue=[],rules={},pin={},hf="",civitai="")
        self.folder={"package":"Demo"}

    def call(self, op, args, rid=None, key=None):
        return self.hub.request(key or self.key,rid or api.uid(),self.target,op,args)[1]

    def finish(self,op,args,state,rid=None):
        rid=rid or api.uid()
        self.assertEqual(self.call(op,args,rid)["state"],"queued")
        task=self.hub.service.active[self.client,rid]
        engine.run(task,self.cfg)
        with self.hub.lock,self.hub.db:
            self.hub.service.finish(task)
        answer=self.call(op,args,rid)
        self.assertEqual(answer["state"],state,answer)
        self.assertEqual(answer,self.call(op,args,rid))
        return answer

    def plan(self,op,args):
        return dict(plan_id=self.finish(op,args,"planned")["plan_id"])

    def apply(self,op,args,state="completed"):
        return self.finish(op,self.plan(op,args),state)

    def test_protected_node_change(self):
        self.cfg["protect"]=True
        (self.root/"ComfyUI/main.py").write_text("pass")
        (self.root/"python_embeded").mkdir()
        (self.root/"python_embeded/python.exe").write_bytes(b"portable-test")
        result=self.apply("node_remove",self.folder)
        point=nd_backup.load_point(nd_backup.default_store(self.root),result["point"])
        self.assertTrue(nd_backup.complete(point))
        self.assertTrue(any("Demo" in name for name in point["files"]["nodes"]))
        self.assertFalse(self.pkg.exists())

    def test_protected_node_change_without_permission(self):
        self.cfg["protect"]=True
        self.modes["backup.create"]="deny"
        self.hub.change(self.client,"permissions",self.modes)
        response=self.apply("node_remove",self.folder,"failed")
        self.assertEqual(response["reason"],"backup_permission_required")
        self.assertTrue(self.pkg.exists())

    def test_protected_node_change_failed_backup(self):
        self.cfg["protect"]=True
        with patch("nd_core_update.checkpoint",side_effect=engine.Blocked("partial")):
            result=self.apply("node_remove",self.folder,"failed")
        self.assertEqual(result["reason"],"partial")
        self.assertTrue(self.pkg.exists())

    def test_store_before_after_preview_and_damage(self):
        store=nd_backup.default_store(self.root)
        self.assertFalse(store.exists())
        self.assertEqual(self.call("backups",{})["status"],"ok")
        self.assertFalse(store.exists())
        store.mkdir()
        self.assertEqual(self.call("backups",{})["status"],"ok")
        self.plan("backup_create",{})
        self.assertTrue((store/".nd-backup.lock").exists())
        result=self.call("backups",{})
        self.assertEqual((result["status"],result["data"]),("ok",dict(items=[])))
        (store/"objects").mkdir()
        self.assertIn("directory_missing",self.call("backups",{})["reasons"])
        (store/"points").mkdir()
        (store/"points/20260505-123456-abcdef.json.gz").write_bytes(b"damaged")
        self.assertIn("invalid_backup",self.call("backups",{})["reasons"])

    def test_store_access_and_link_preserved(self):
        store=nd_backup.default_store(self.root)
        store.mkdir()
        (store/".nd-backup.lock").touch()
        with patch("nd_inventory.linked",side_effect=lambda p:p.name==".nd-backup.lock"):
            self.assertIn("access_restricted",self.call("backups",{})["reasons"])
        with patch.object(Path,"iterdir",side_effect=PermissionError):
            self.assertIn("access_restricted",self.call("backups",{})["reasons"])

    def test_python_check_legacy_client_and_approval(self):
        op="environment_check"
        with self.hub.db:
            self.hub.db.execute("UPDATE service_grants SET modes=? WHERE client=?",
                (json.dumps({k:"allow" for k in sc.RIGHTS.values() if k!="environment.check"}),self.client))
        with self.assertRaisesRegex(api.ApiError,"forbidden"):
            self.call(op,{})
        self.modes["environment.check"]="ask"
        self.hub.change(self.client,"permissions",self.modes)
        with patch("nd_envcheck.run",return_value={"status":"ok"}) as run:
            self.call("environment",{})
            self.call("packages",{})
            self.call("diagnostics",{})
            for allow in (False,True):
                rid=api.uid()
                with self.assertRaisesRegex(api.ApiError,"approval_required"):
                    self.call(op,{},rid)
                self.assertTrue(self.hub.decide(self.client,rid,allow))
                run.assert_not_called()
                if not allow:
                    with self.assertRaisesRegex(api.ApiError,"approval_denied"):
                        self.call(op,{},rid)
            result=self.finish(op,{},"completed",rid)
            self.assertEqual(result["diagnostics"]["status"],"ok")
            run.assert_called_once()

    def test_python_check_closed_parameters_and_revocation(self):
        op="environment_check"
        for args in (dict(command="python"),dict(module="test"),dict(path="foo"),dict(plan_id=api.uid())):
            self.assertFalse(sc.valid(op,args))
            self.assertFalse(nd_mcp.validate(op,dict(request_id=api.uid(),**args)))
        rid=api.uid()
        self.call(op,{},rid)
        task=self.hub.service.active[self.client,rid]
        self.hub.change(self.client,"revoke")
        with patch("nd_envcheck.run") as run:
            engine.run(task,{})
            run.assert_not_called()
        self.assertEqual(task.outcome[1]["reason"],"interrupted")

    def test_cycle(self):
        self.apply("node_disable",self.folder)
        self.apply("node_enable",dict(package="Demo.disabled"))
        slot=self.apply("node_remove",self.folder)["diagnostics"]["previous_slot"]
        self.assertFalse(self.pkg.exists())
        self.assertEqual(self.finish("node_trash",{},"completed")["items"][0]["slot"],slot)
        self.apply("node_restore",dict(slot=slot))
        self.assertEqual((self.pkg/"__init__.py").read_text(),"X=1")
        slot=self.apply("node_remove",self.folder)["diagnostics"]["previous_slot"]
        self.apply("node_purge",dict(slot=slot))
        self.assertEqual(self.finish("node_trash",{},"completed")["total"],0)

    def test_denied_ask_retry_revoke(self):
        self.modes["node.remove"]="ask"
        self.hub.change(self.client,"permissions",self.modes)
        op="node_remove"
        req=self.plan(op,self.folder)
        rid=api.uid()
        for _ in range(2):
            with self.assertRaisesRegex(api.ApiError,"approval_required"):
                self.call(op,req,rid)
        self.assertEqual(len(self.hub.pending()),1)
        self.assertTrue(self.hub.decide(self.client,rid,False))
        with self.assertRaisesRegex(api.ApiError,"approval_denied"):
            self.call(op,req,rid)
        rid=api.uid()
        with self.assertRaisesRegex(api.ApiError,"approval_required"):
            self.call(op,req,rid)
        self.hub.decide(self.client,rid,True)
        self.hub.change(self.client,"permissions",dict(self.modes,**{"node.remove":"allow"}))
        with self.assertRaisesRegex(api.ApiError,"plan_expired"):
            self.call(op,req,rid)
        req=self.plan(op,self.folder)
        rid=api.uid()
        self.call(op,req,rid)
        self.hub.change(self.client,"revoke")
        task=self.hub.service.active[self.client,rid]
        engine.run(task,self.cfg)
        with self.assertRaisesRegex(api.ApiError,"invalid_key"):
            self.call(op,req,rid)
        self.assertTrue(self.pkg.is_dir())

    def test_binding(self):
        req=self.plan("node_remove",self.folder)
        _,other=self.hub.create("B",self.modes)
        with self.assertRaisesRegex(api.ApiError,"plan_expired"):
            self.call("node_remove",req,key=other)
        with self.assertRaisesRegex(api.ApiError,"plan_expired"):
            self.call("node_disable",req)
        (self.pkg/"change").write_text("local")
        self.assertEqual(self.finish("node_remove",req,"failed")["reason"],"plan_changed")
        with self.assertRaisesRegex(api.ApiError,"plan_expired"):
            self.call("node_remove",req)
        self.assertTrue(self.pkg.exists())
        _,reader=self.hub.create("Reader",{"packages.read":"allow"})
        with self.assertRaisesRegex(api.ApiError,"forbidden"):
            self.call("node_disable",self.folder,key=reader)
        self.assertFalse(any("Demo" in entry["params"] for entry in self.hub.history()))

    def test_contract(self):
        for name in ["../X","x/y","test.disabled/other",r"C:\bad","N:x","a\nb","nd4_token"]:
            self.assertFalse(sc.valid("node_remove",dict(package=name)))
        for args in [dict(package="ok",allow=True),{"command":"echo"},dict(plan_id=api.uid(),package="Demo")]:
            self.assertFalse(sc.valid("node_remove",args))
        for op in sc.RIGHTS:
            self.assertEqual(nd_mcp.scope(op),sc.RIGHTS[op])
            self.assertFalse(nd_mcp.validate(op,{}))
        self.assertFalse(sc.valid("download_model",dict(source="civitai",kind="loras",version_id=True,file_id=1)))
        with self.assertRaisesRegex(api.ApiError,"bad_parameters"):
            self.call("node_install",dict(repository="https://example.org/repo"))

    def test_backup_and_recovery(self):
        pid=self.apply("backup_create",{})["diagnostics"]["point"]
        (self.pkg/"after").write_text("new")
        req=self.plan("backup_restore",dict(point=pid))
        (self.pkg/"after").write_text("changed")
        self.assertEqual(self.finish("backup_restore",req,"failed")["reason"],"plan_changed")
        result=self.apply("backup_restore",dict(point=pid))
        self.assertTrue(result["cleanup_deferred"])
        self.assertFalse((self.pkg/"after").exists())
        self.assertEqual(self.call("info",{})["client_id"],self.client)
        another=result["rollback"]
        diff=self.finish("backup_compare",dict(point=pid,other=another),"completed")
        self.assertEqual(diff["areas"]["nodes"]["added"],1)
        self.apply("backup_delete",dict(point=pid))
        self.assertEqual([p["id"] for p in nd_backup.list_points(self.root/"Backups")],[another])

    def test_retention_no_implicit_delete(self):
        self.hub.change(self.client,"permissions",{"backup.create":"allow","backup.delete":"ask"})
        self.apply("backup_create",{})
        result=self.apply("backup_create",{})
        self.assertTrue(result["cleanup_deferred"])
        self.assertEqual(len(nd_backup.list_points(self.root/"Backups")),2)
        self.hub.change(self.client,"permissions",self.modes)
        self.apply("backup_create",{})
        self.assertEqual(len(nd_backup.list_points(self.root/"Backups")),1)

    def test_lock_and_space(self):
        with nd_backup.store_lock(self.root/"Backups"):
            self.assertEqual(self.finish("backup_create",{},"failed")["reason"],"lock")
        with patch("shutil.disk_usage",return_value=shutil.disk_usage(self.root)._replace(free=0)):
            self.assertEqual(self.finish("backup_create",{},"failed")["reason"],"insufficient_space")

    def test_install_failure(self):
        with patch.object(engine,"revision",return_value="a"*40),patch.object(engine,"command",side_effect=engine.Blocked("command_failed")):
            result=self.apply("node_install",dict(repository="example/Test"),"failed")
            self.assertEqual(result["reason"],"command_failed")
            self.assertFalse((self.pkg.parent/"Test").exists())

    def test_scripts_separate(self):
        py=self.root/"python_embeded/python.exe"
        py.parent.mkdir()
        py.write_bytes(b"test")
        (self.pkg/"install.py").touch()
        (self.pkg/"requirements.txt").touch()
        with patch.object(engine,"command") as run:
            self.apply("node_dependencies",self.folder)
            self.apply("node_script",self.folder)
            calls = [call.args[1] for call in run.call_args_list]
            self.assertEqual(len(calls),5)
            for args in calls[1],calls[2],calls[-1]:
                self.assertEqual(args[args.index("-X")+1],"utf8")
            self.assertEqual(calls[1][-2:],["pip","--version"])
            self.assertEqual(calls[2][-1],"requirements.txt")
            self.assertEqual(calls[-1][-1],"install.py")

    def test_missing_and_empty_interpreter_before_approval(self):
        exe=self.root/"python_embeded/python.exe"
        exe.parent.mkdir()
        for op,name in (("node_dependencies","requirements.txt"),("node_script","install.py")):
            (self.pkg/name).touch()
            with patch.object(engine,"command") as run:
                self.assertEqual(self.finish(op,self.folder,"failed")["reason"],"missing_python")
                exe.touch()
                self.assertEqual(self.finish(op,self.folder,"failed")["reason"],"empty_python")
                exe.unlink()
                run.assert_not_called()

    def test_python_changed_after_plan(self):
        exe=self.root/"python_embeded/python.exe"
        exe.parent.mkdir()
        exe.write_bytes(b"test")
        (self.pkg/"install.py").touch()
        with patch.object(engine,"command") as run:
            p=self.plan("node_script",self.folder)
            exe.write_bytes(b"changed")
            self.assertEqual(self.finish("node_script",p,"failed")["reason"],"plan_changed")
            run.assert_not_called()

    def test_probe_failures_prevent_install(self):
        exe=self.root/"python_embeded/python.exe"
        exe.parent.mkdir()
        exe.write_bytes(b"test")
        (self.pkg/"requirements.txt").touch()
        op="node_dependencies"
        ok=subprocess.CompletedProcess([],0)
        bad=subprocess.CompletedProcess([],1)
        for effects,phase,reason in [
            ([OSError()],"python_check","command_start_failed"),
            ([subprocess.TimeoutExpired("probe",15)],"python_check","command_timeout"),
            ([bad],"python_check","python_unusable"),
            ([ok,bad],"pip_check","pip_unavailable"),
            ([ok,ok,bad],"applying","command_failed")]:
            p=self.plan(op,self.folder)
            with patch.object(subprocess,"run",side_effect=effects) as run:
                result=self.finish(op,p,"failed")
            self.assertEqual((result["phase"],result["reason"]),(phase,reason))
            self.assertEqual(run.call_count,len(effects))

    def test_model_refusals(self):
        for reason,state in [
            ("model_already_exists",dict(status="different",matches=[{}])),
            ("model_already_exists",dict(status="review",matches=[{}])),
            ("model_location_unavailable",dict(status="unavailable")),
            ("model_scan_incomplete",dict(status="unavailable",incomplete=True)),
            ("model_scan_incomplete",dict(status="missing",pending=True)),
            ("model_status_unknown",dict(status="review"))]:
            with self.assertRaisesRegex(engine.Blocked,reason):
                transfer.check_destination({"pending":False,**state})
        transfer.check_destination(dict(status="missing",pending=False))


    def test_download_sources(self):
        data=b"test"
        sha=hashlib.sha256(data).hexdigest()
        name="Demo.safetensors"
        hf=dict(source="hf",kind="loras",repository="org/model",revision="main",file=name)
        civ=dict(source="civitai",kind="loras",version_id=1,file_id=2)
        def metadata(url,token):
            if "huggingface" in url:
                return dict(sha="b"*40,siblings=[dict(rfilename=name,lfs=dict(size=4,sha256=sha))])
            return dict(id=1,files=[dict(id=2,name=name,sizeKB=4/1024,hashes=dict(SHA256=sha),
                         downloadUrl="https://civitai.com/api/download/models/1")])
        def response(*args):
            src=io.BytesIO(data)
            src.status=200
            return src
        dest=self.root/"ComfyUI/models/loras"/name
        side=dest.with_suffix(".metadata.json")
        side.write_text('{"trainedWords":["keep"]}')
        manager=self.pkg.parent/"ComfyUI-Lora-Manager"
        manager.mkdir()
        (manager/"settings.json").write_text(json.dumps(dict(default_lora_root=str(dest.parent))))
        with patch.object(transfer,"metadata",metadata),patch.object(transfer,"fetch",response):
            for args in [hf,civ]:
                result=self.apply("download_model",args)
                self.assertEqual(result["diagnostics"]["sha256"],sha)
                self.assertEqual(result["diagnostics"]["triggers"],"present")
                self.assertEqual(dest.read_bytes(),data)
                self.assertEqual(side.read_text(),'{"trainedWords":["keep"]}')
                self.assertEqual(self.finish("download_model",args,"failed")["reason"],"model_already_exists")
                dest.unlink()
            bad=self.plan("download_model",hf)
            data=b"evil"
            self.assertEqual(self.finish("download_model",bad,"failed")["reason"],"hash_mismatch")
            self.assertFalse(dest.exists())
            self.assertFalse(list(dest.parent.glob("*.ndpart")))

    def test_controls_own_job(self):
        args=dict(source="civitai",version_id=1,file_id=2,kind="loras")
        with patch.object(transfer,"download",return_value=({}, "test")):
            req=self.plan("download_model",args)
        rid=api.uid()
        self.call("download_model",req,rid)
        task=self.hub.service.active[self.client,rid]
        _,second=self.hub.create("B",self.modes)
        args=dict(download_id=rid)
        with self.assertRaisesRegex(api.ApiError,"job_not_found"):
            self.call("download_cancel",args,key=second)
        self.call("download_pause",args)
        self.assertTrue(task.pause.is_set())
        self.call("download_resume",args)
        self.assertFalse(task.pause.is_set())
        self.call("download_cancel",args)
        self.assertTrue(task.cancel.is_set())


    @unittest.skipUnless(shutil.which("git"),"git")
    def test_install_update_and_reinstall(self):
        origin=self.root/"test-origin"
        origin.mkdir()
        def git(*args,cwd=origin):
            result=subprocess.run([self.cfg["git"],*args],cwd=cwd,env=dict(os.environ),capture_output=True)
            self.assertEqual(result.returncode,0,result.stderr)
            return result.stdout.decode().strip()
        git("init","-b","main")
        def commit(value):
            (origin/"marker").write_text(value)
            (origin/"install.py").write_text("raise AssertionError()")
            git("add",".")
            git("-c","user.name=test","-c","user.email=test@example.invalid","commit","-m",value)
        commit("first")
        def clone(exe,args,folder):
            self.assertEqual(args[-2],"https://github.com/example/New")
            git("clone",str(origin),args[-1])
            git("remote","set-url","origin",args[-2],cwd=Path(args[-1]))
        name=dict(package="New")
        with patch.object(engine,"command",side_effect=clone),patch.object(engine,"revision",side_effect=lambda *a:git("rev-parse","HEAD")):
            self.apply("node_install",dict(repository="example/New"))
            installed=self.pkg.parent/"New"
            self.assertEqual((installed/"marker").read_text(),"first")
            cache=installed/"__pycache__"
            cache.mkdir()
            (cache/"module.cpython-313.pyc").write_bytes(b"cache")
            current=self.finish("node_update",name,"completed")
            self.assertEqual(current["reason"],"already_current")
            self.assertNotIn("plan_id",current)
            self.assertFalse(current["local_changes"])
            modules=installed/".gitmodules"
            modules.write_text("")
            status=self.finish("node_update",name,"completed")
            self.assertIn("submodules_present",status["blockers"])
            self.assertNotIn("plan_id",status)
            commit("second")
            blocked=self.finish("node_update",name,"failed")
            self.assertEqual(blocked["reason"],"submodules_present")
            self.assertTrue(blocked["update_available"])
            self.assertNotIn("plan_id",blocked)
            modules.unlink()
            user=cache/"notes.txt"
            user.write_text("owner")
            blocked=self.finish("node_update",name,"failed")
            self.assertEqual(blocked["reason"],"local_changes")
            self.assertEqual(blocked["next_action"],"review_local_edits")
            user.unlink()
            req=self.plan("node_update",name)
            commit("third")
            self.assertEqual(self.finish("node_update",req,"failed")["reason"],"plan_changed")
            before=self.apply("node_update",name)["diagnostics"]["previous_slot"]
            self.assertEqual((installed/"marker").read_text(),"third")
            self.assertEqual((self.root/engine.nodes.BIN/before/"package/marker").read_text(),"first")
            self.apply("node_reinstall",name)
            (installed/"marker").write_text("modified")
            self.finish("node_reinstall",name,"failed")
            self.assertEqual((installed/"marker").read_text(),"modified")


    def test_old_client_defaults_and_revoked_key_after_restore(self):
        old,key=self.hub.create("Legacy",{"build.read":"allow"})
        self.assertFalse(set(self.call("info",{},key=key)["permissions"]) & set(sc.RIGHTS.values()))
        point=self.apply("backup_create",{})["diagnostics"]["point"]
        self.hub.change(old,"revoke")
        self.apply("backup_restore",dict(point=point))
        with self.assertRaisesRegex(api.ApiError,"invalid_key"):
            self.call("info",{},key=key)
        self.assertTrue((self.root/"Launcher/access.sqlite3").is_file())

    def test_receipt_survives_instance_change(self):
        op="node_disable"
        req=self.plan(op,self.folder)
        rid=api.uid()
        self.finish(op,req,"completed",rid)
        self.target=api.Target(self.target.build_id,api.uid())
        self.hub.publish(api.Snapshot(self.target,"test",root=self.root))
        after=self.call(op,req,rid)
        self.assertEqual(after["origin_instance_id"],self.snap.target.instance_id)
        self.assertEqual(after["state"],"completed")
        self.assertFalse(self.hub.service.active)
        with self.assertRaisesRegex(api.ApiError,"request_conflict"):
            self.call(op,self.folder,rid)

    def test_incomplete_point_cannot_restore(self):
        store=self.root/"Backups"
        with patch.object(nd_backup,"_store_file",side_effect=PermissionError()):
            point=nd_backup.create(self.root,store)
        result=self.finish("backup_restore",dict(point=point["id"]),"failed")
        self.assertEqual(result["reason"],"partial")
        self.assertTrue((self.pkg/"__init__.py").exists())

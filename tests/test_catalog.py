# SPDX-License-Identifier: GPL-3.0-or-later
from dataclasses import replace
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import psutil

import nd_api as api
from nd_api_http import Listener
import nd_catalog as index
import nd_catalog_contract as contract
import nd_mcp as mcp


class CatalogTests(unittest.TestCase):
    def test_versioned_model_name(self):
        folder=self.a/"Family"
        folder.mkdir()
        name="exampleUtopicWorldKrea2_v40Quants_3296659.safetensors"
        for filename in (name, "hf_"+name, "token_"+name, "a"*40+"_v40.safetensors"):
            (folder/filename).touch()
        result=self.call(kind="vae",query="v40")
        self.assertEqual([f["loader_name"] for f in result["data"]["items"]],[str(Path("Family")/name)])
        self.assertIn("redacted",result["reasons"])

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.c = self.root/"ComfyUI"
        self.a = self.c/"models/vae"
        self.b = self.root/"Private123"
        self.w = self.c/"user/default/workflows"
        for p in [self.a, self.b, self.w, self.c/"custom_nodes", self.root/"utils"]:
            p.mkdir(parents=True)
        self.yaml = self.c/"extra_model_paths.yaml"
        self.yaml.write_text("ext:\n  vae: ../Private123\n  is_default: true\n")
        self.snap = api.Snapshot(api.Target(api.build_id(self.root), api.uid()), "test", root=self.root)
        self.hub = api.Hub(self.root/"db", self.snap)
        self.addCleanup(self.hub.close)
        listener = Listener(self.hub, 0)
        self.addCleanup(listener.close)
        self.client, self.key = self.hub.create("Test", {k:"allow" for k in api.SCOPES})
        self.profile = dict(key=self.key, build=self.snap.target.build_id, port=listener.port,
                            executable=psutil.Process().exe())
        stub = patch("nd_mcp.load", return_value=self.profile)
        stub.start()
        self.addCleanup(stub.stop)
        self.bridge = mcp.Bridge(api.uid()[:24]+"-"+self.client)

    def call(self, name="find_models", **args):
        return self.bridge.call("launcher_"+name, args)

    def test_mcp_catalog_change_and_refresh(self):
        import io
        self.assertEqual(len(self.bridge.tools()),69)
        self.hub.change(self.client,"permissions",{k:"allow" for k in api.SCOPES if not k.startswith("update.")})
        session=mcp.Session(self.bridge)
        session.phase="ready"
        req=dict(jsonrpc="2.0",method="tools/call",id=1,params=dict(name="launcher_build",arguments={}))
        output=io.BytesIO()
        mcp.serve_session(session,io.BytesIO((json.dumps(req)+"\n").encode()*2),output)
        first, notice, second=map(json.loads,output.getvalue().splitlines())
        self.assertEqual(notice["method"],"notifications/tools/list_changed")
        for response in (first,second):
            cat=json.loads(response["result"]["content"][0]["text"])["mcp_catalog"]
            self.assertEqual((cat["last_listed"],cat["available"]),(69,66))
            self.assertTrue(cat["refresh_required"])
            self.assertEqual(set(cat["updates"].values()),{"not_granted"})
        self.assertEqual(len(self.bridge.tools()),66)
        self.assertFalse(self.call("build")["mcp_catalog"]["refresh_required"])
        self.hub.change(self.client,"permissions",{k:"allow" for k in api.SCOPES})
        self.assertEqual(self.call("build")["mcp_catalog"]["available"],69)
        self.assertEqual(len(self.bridge.tools()),69)

    def test_directory_codes(self):
        self.assertEqual(index.disk.directory_issue(PermissionError()),"directory_access_denied")
        self.assertEqual(index.disk.directory_issue(NotADirectoryError()),"not_directory")
        err=OSError()
        err.winerror=53
        self.assertEqual(index.disk.directory_issue(err),"network_unavailable")
        self.assertEqual(index.disk.directory_issue(OSError()),"directory_unreadable")

    def test_identity_and_tools(self):
        tools = self.bridge.tools()
        self.assertEqual(len(tools),69)
        for t in tools:
            if t["name"].removeprefix("launcher_") in contract.OPERATIONS:
                self.assertEqual(t["annotations"]["readOnlyHint"], t["name"]!="launcher_workflow_edit")
        info = self.call("build")
        for k, v in dict(mcp_version=mcp.VERSION, api_version=api.VERSION, development_stage="L14",
                         build_channel="stable").items():
            self.assertEqual(info[k], v)

    def test_python_mcp_contract_and_version(self):
        tool=next(t for t in self.bridge.tools() if t["name"]=="launcher_environment_check")
        self.assertFalse(tool["annotations"]["readOnlyHint"])
        self.assertFalse(tool["inputSchema"]["additionalProperties"])
        self.assertEqual(tool["inputSchema"]["required"],["request_id"])
        profile = dict(build_id=self.snap.target.build_id,instance_id=self.snap.target.instance_id,
                       client_id=self.client,api_version="1.5.1",permissions={k:"allow" for k in api.SCOPES})
        with patch.object(mcp,"get",return_value=profile):
            self.assertEqual(len(self.bridge.tools()),44)
            with self.assertRaisesRegex(mcp.Failure,"incompatible_api"):
                self.call("environment_check",request_id=api.uid())

    def test_older_api(self):
        profile = dict(build_id=self.snap.target.build_id, instance_id=self.snap.target.instance_id,
                       client_id=self.client, api_version="1.3.0", permissions={k:"allow" for k in api.SCOPES})
        with patch.object(mcp, "get", return_value=profile):
            self.assertEqual(len(self.bridge.tools()),21)
            with self.assertRaisesRegex(mcp.Failure,"incompatible_api"):
                self.call()

    def test_root_order_search_pages_bytes_and_cache(self):
        for p in self.a, self.b:
            (p/"Alpha.safetensors").write_bytes(b"abcd")
        (self.a/"Beta.pt").write_bytes(b"123")
        first = self.call(kind="VAE", query="ALP", limit=1)["data"]
        self.assertEqual((first["total"],first["total_bytes"],first["next_offset"]), (2,8,1))
        self.assertEqual(first["items"][0]["root"],"external/1/1")
        self.assertNotIn("Private123",str(first))
        other = self.call(offset=1, query="alp",limit=1)["data"]
        self.assertTrue(other["cached"])
        self.assertIsNone(other["next_offset"])
        self.assertEqual(other["items"][0]["expected_order"],2)
        (self.a/"new.onnx").touch()
        self.assertEqual(self.call()["data"]["total"],3)
        self.assertEqual(self.call(refresh=True)["data"]["total"],4)
        self.yaml.write_text("")
        self.assertEqual(self.call()["data"]["total"],3)

    def test_live_order_and_pending(self):
        (self.a/"test.pt").touch()
        snap = replace(self.snap, state="ready", local=replace(self.snap.local,pid=123,port=42,yaml_signature="-"))
        with patch("nd_inspection._managed",return_value=[dict(name="vae", folders=[str(self.a),str(self.b)])]):
            issues = set()
            data=index.Index().query(snap,"find_models",{},issues)
        self.assertTrue(data["pending"])
        self.assertEqual(data["items"][0]["live_order"],1)
        self.assertIn("restart_required",issues)

    def test_runtime_extra_root_verified_missing(self):
        snap = replace(self.snap, state="ready", local=replace(self.snap.local,pid=123,port=42))
        for files, expected in (([], "missing"), (["other.pt"], "review"), (None, "review")):
            raw = {"/experiment/models":[dict(name="vae", folders=[str(self.a),str(self.b),"output/vae"])],
                   "/models/vae":files}
            with patch("nd_inspection._managed",side_effect=lambda s,i,r,n:raw.get(r)):
                catalog,_ = index.nd_inspection.context(snap, classes=False)
                self.assertEqual(catalog.lookup(dict(name="other.pt",folder="vae"))["status"],expected)
        self.b.rmdir()
        with patch("nd_inspection._managed",side_effect=lambda s,i,r,n:raw.get(r)):
            catalog,_ = index.nd_inspection.context(snap, classes=False)
            self.assertEqual(catalog.lookup(dict(name="other.pt",folder="vae"))["status"],"unavailable")

    def test_detail_hash_and_invalidation(self):
        p = self.a/"alpha.bin"
        p.write_bytes(b"123")
        token = self.call()["data"]["items"][0]["model_id"]
        self.assertIsNone(self.call("model_info",model_id=token)["data"]["sha256"])
        self.assertEqual(self.call("model_info",model_id=token,sha256=True)["data"]["sha256"],
                         hashlib.sha256(b"123").hexdigest())
        p.write_bytes(b"4567")
        self.assertIn("file_changed",self.call("model_info",model_id=token)["reasons"])
        self.assertIn("unknown_model_id",self.call("model_info",model_id=token,refresh=True)["reasons"])

    def test_no_hash_without_consent_and_timeout(self):
        for folder in self.a,self.b:
            (folder/"a.pt").write_bytes(b"test")
        with patch("nd_catalog.digest",return_value=None) as digest:
            self.assertEqual(self.call("model_duplicates")["data"]["items"][0]["comparison"],"unverified")
            digest.assert_not_called()
            report=self.call("model_duplicates",sha256=True)
            self.assertEqual(report["status"],"partial")
            self.assertEqual(report["data"]["items"][0]["comparison"],"unverified")

    def test_different_and_renamed(self):
        (self.a/"a.pt").write_bytes(b"abc")
        (self.b/"a.pt").write_bytes(b"xyz")
        (self.a/"copy.pt").write_bytes(b"abc")
        d = self.call("model_duplicates",sha256=True)["data"]["items"][0]
        self.assertEqual(d["comparison"],"different")
        d = self.call("model_duplicates",by="size",sha256=True)["data"]["items"][0]
        self.assertEqual(len({x["sha256"] for x in d["copies"]}),2)
        (self.b/"a.pt").unlink()
        d = self.call("model_duplicates",by="size",sha256=True,refresh=True)["data"]["items"][0]
        self.assertEqual(d["comparison"],"identical")

    def test_file_alias_redaction_and_skip(self):
        (self.a/"A.pt").write_bytes(b"1")
        (self.b/"A.pt").hardlink_to(self.a/"A.pt")
        for name in ["secret.bin","hf_abcdef.pt","password.ckpt","download.part","config.json"]:
            (self.a/name).touch()
        response = self.call()
        self.assertEqual(response["data"]["total"],1)
        self.assertEqual(response["data"]["total_bytes"],1)
        self.assertNotIn("secret",str(response))
        self.assertIn("redacted",response["reasons"])
        self.assertEqual(self.call("model_duplicates")["data"]["total"],0)

    def test_legacy_kinds_and_disabled_sources(self):
        p = self.c/"models/clip"
        p.mkdir()
        (p/"test.gguf").touch()
        self.yaml.write_text("#nd-off# ext:\n#nd-off#   vae: ../Private123\nother:\n  custom_nodes: ../Private123\n")
        (self.b/"skip.ckpt").touch()
        self.assertEqual(self.call(kind="clip")["data"]["total"],1)
        self.assertEqual(self.call(kind="text_encoders")["data"]["total"],1)
        self.assertEqual(self.call()["data"]["total"],1)

    def test_root_diagnostics_follow_query_even_from_cache(self):
        (self.a/"ok.pt").touch()
        self.yaml.write_text("ext:\n  clip: ../Private123/offline\n")
        all_rows=self.call()
        self.assertEqual(all_rows["status"],"partial")
        self.assertNotIn("Private123",str(all_rows))
        data=all_rows["data"]
        self.assertEqual(data["root_issues_total"],1)
        issue=data["root_issues"][0]
        self.assertEqual(issue,dict(kind="text_encoders",root="external/1/1",
                                    reasons=["directory_missing"],affects_query=True))
        for name,args in [("find_models",dict(kind="vae")),("model_duplicates",dict(kind="vae")),
                          ("model_info",dict(model_id=data["items"][0]["model_id"]))]:
            result=self.call(name,**args)
            self.assertEqual(result["status"],"ok",result)
            self.assertTrue(result["data"]["cached"])
            self.assertFalse(result["data"]["root_issues"][0]["affects_query"])
        self.assertEqual(self.call(kind="clip")["status"],"partial")
        self.assertTrue(self.call()["data"]["root_issues"][0]["affects_query"])

    def test_root_diagnostics_bounded_and_prioritized(self):
        warnings=[("vae","external/1/"+str(i),("directory_timeout",)) for i in range(40)]
        warnings.append(("loras","external/2/1",("directory_unreadable",)))
        meta,issues={},set()
        index.report_roots(meta,issues,warnings,"loras")
        self.assertEqual(len(meta["root_issues"]),32)
        self.assertEqual(meta["root_issues_total"],41)
        self.assertEqual(meta["root_issues"][0]["root"],"external/2/1")
        self.assertEqual(issues,{"directory_unreadable"})

    def test_inaccessible_is_not_missing(self):
        self.b.rmdir()
        self.assertIn("directory_missing", self.call()["reasons"])
        self.assertFalse(self.b.exists())
        with patch("nd_catalog.scan_root",return_value=None):
            self.assertIn("directory_timeout",self.call(refresh=True)["reasons"])

    def test_file_right_and_legacy_database(self):
        record=self.hub.db.execute("SELECT modes FROM clients WHERE id=?",(self.client,)).fetchone()
        self.assertNotIn("model_files.read",record[0])
        self.hub.change(self.client,"permissions",{"models.read":"allow"})
        self.assertEqual([t["name"] for t in self.bridge.tools()],["launcher_models"])
        with self.assertRaisesRegex(mcp.Failure,"forbidden"):
            self.call()
        self.hub.delete_clients([self.client])
        self.assertFalse(self.hub.db.execute("SELECT * FROM file_grants").fetchall())

    def test_approval_sensitive_query(self):
        self.hub.change(self.client,"permissions",{"model_files.read":"ask"})
        with self.assertRaisesRegex(mcp.Failure,"approval_required"):
            self.call(query="privatephrase")
        row=self.hub.pending()[0]
        self.assertNotIn("privatephrase",str(row)+str(self.hub.history()))
        self.hub.decide(self.client,row["rid"],True)
        self.assertEqual(self.call(query="privatephrase")["status"],"ok")
        with self.assertRaisesRegex(mcp.Failure,"approval_required"):
            self.call(query="other")

    def test_revocation_during_scan(self):
        with patch.object(self.hub.model_index,"query",side_effect=lambda *a:self.hub.change(self.client,"revoke")):
            with self.assertRaisesRegex(mcp.Failure,"invalid_key"):
                self.call()

    def test_limit(self):
        (self.a/"a.pt").touch()
        (self.a/"b.pt").touch()
        with patch("nd_catalog.MAX_FILES",1):
            response = self.call()
        self.assertEqual(response["data"]["total"],1)
        self.assertIn("limit",response["reasons"])

    def test_invalid_arguments_at_both_boundaries(self):
        for op, args in [("find_models",{"limit":True}),("find_models",{"offset":-1}),
                         ("find_models",{"refresh":"false"}),("model_info",{"model_id":"../other"}),
                         ("model_duplicates",{"by":"path"}),("workflow_dependencies",{"path":"../a.json"}),
                         ("workflow_dependencies",{"path":"D:/other.json"}),("workflow_dependencies",{}),
                         ("model_info",{"model_id":"a"*32,"extra":"value"})]:
            self.assertFalse(mcp.validate(op,args))
            with self.assertRaises(api.ApiError):
                api.validate(op,args)

    def test_exact_workflow_only_and_subgraph(self):
        (self.w/"a.json").write_text("bad")
        (self.w/"другой.json").write_text(json.dumps(dict(nodes=[dict(type="VAELoader",widgets_values=["file.pt"])],
            definitions=dict(subgraphs=[dict(nodes=[dict(type="MissingClass")])]), prompt="private text")))
        (self.b/"file.pt").write_bytes(b"test")
        result=self.call("workflow_dependencies",path="другой.json")
        self.assertNotIn("private text",str(result))
        self.assertNotIn("invalid_workflow",result["reasons"])
        self.assertEqual(len(result["data"]["classes"]),2)
        self.assertEqual(result["data"]["summary"]["models"],{"found":1})
        self.assertEqual(result["data"]["models"][0]["candidates"],[dict(priority=1,size_bytes=4)])
        self.assertIn("workflow_not_found",self.call("workflow_dependencies",path="other.json")["reasons"])
        self.hub.change(self.client,"permissions",{"workflows.read":"allow","models.read":"ask"})
        result=self.call("workflow_dependencies",path="другой.json")["data"]
        self.assertEqual(result["coverage"],dict(models=False, classes=False))
        self.assertNotIn("models",result)
        self.assertNotIn("classes",result)

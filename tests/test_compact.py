# SPDX-License-Identifier: GPL-3.0-or-later
import json
import unittest
from unittest.mock import Mock, patch
import nd_api as api
import nd_mcp as mcp
import nd_compact as compact
import nd_permission_presets as presets
import nd_inspection


class Compact(unittest.TestCase):
    def setUp(self):
        self.profile="a"*24+"-"+"b"*32
        self.bridge=mcp.Bridge(self.profile)
        self.session=mcp.Session(self.bridge)
        self.session.phase="ready"
        self.modes=presets.templates()["full"]
        self.cfg=dict(build="c"*32,compact=True)
        self.calls=[]
        self.results=[]
        for name,func in [("load",lambda profile:self.cfg),("get",self.request)]:
            p=patch.object(mcp,name,side_effect=func)
            p.start()
            self.addCleanup(p.stop)

    def request(self,cfg,route,rid,target=None,**kw):
        ids=dict(build_id=cfg["build"],instance_id="d"*32)
        if route=="info":
            return dict(**ids,client_id="b"*32,api_version=api.VERSION,workflow_library=True,permissions=self.modes)
        self.calls.append((route,rid,kw.get("payload")))
        answer=self.results.pop(0)
        if isinstance(answer,Exception):
            raise answer
        op=("comfyui_" if route.startswith("generation/") else "")+route.split("/")[-1]
        return dict(**ids,operation=op,request_id=rid,**answer)

    def call(self,name,**args):
        response=self.session.dispatch(dict(jsonrpc="2.0",id=3,method="tools/call",params=dict(name=name,arguments=args)))
        return json.loads(response["result"]["content"][0]["text"])

    def test_start_preview_is_runtime_mode(self):
        self.results=[dict(state="ready",process_id="a"*32)]
        self.assertEqual(self.call("nd_server",action="start",preview="auto")["state"],"ready")
        self.assertEqual(self.calls[-1][2],dict(preview="auto"))
        self.assertEqual(self.call("nd_server",action="start",preview=True)["error"],"bad_parameters")
        self.assertEqual(self.call("nd_server",action="connect",preview="auto")["error"],"bad_parameters")
        self.assertEqual(len(self.calls),1)

    def test_uncertain_is_not_approval(self):
        self.results=[dict(status="error",reason="unconfirmed")]
        data=self.call("comfyui_status",ticket="a"*32)
        self.assertIn("comfyui_status",data["next_action"])
        self.assertNotIn("retry",data)

    def test_roles_and_coverage(self):
        ops=[op for _,names in compact.GROUPS.values() for op in names.split()]
        self.assertCountEqual(ops,[op for op,_ in mcp.TOOLS.values()])
        for name,modes in presets.templates().items():
            self.modes=modes
            tools=self.bridge.tools()
            allowed={op for op in ops if modes[mcp.scope(op)]!="deny"}
            self.assertEqual({x["name"] for x in tools},compact.catalog_names(allowed))
            self.assertLessEqual(len(tools),20)
            for tool in tools:
                for op in tool["inputSchema"]["properties"].get("action",{}).get("enum",[]):
                    self.assertTrue(op in allowed or op=="restore" and "stop" in allowed)
        self.modes=presets.templates()["full"]
        compact_size=len(json.dumps(self.bridge.tools()))
        self.cfg.pop("compact")
        expanded=self.bridge.tools()
        self.assertEqual(len(expanded),69)
        self.assertLess(compact_size,len(json.dumps(expanded)))
        self.assertTrue(next(t for t in expanded if t["name"]=="launcher_node_check")["annotations"]["readOnlyHint"])

    def test_legacy_permission_denied(self):
        modes=presets.templates()["full"]
        del modes["node.check"]
        self.assertEqual(api.policy(modes)["node.check"],"deny")
        self.modes=api.policy(modes)
        self.assertEqual(self.call("nd_versions",action="node_check",package="Demo")["error"],"forbidden")
        self.assertFalse(self.calls)

    def test_plan_then_apply_and_retry(self):
        self.results=[dict(state="planned",plan_id="e"*32),mcp.Failure("approval_required"),
                      dict(state="completed",point="demo")]
        self.assertEqual(self.call("nd_backup",action="backup_create")["error"],"approval_required")
        self.assertEqual(self.call("nd_backup",action="backup_create")["point"],"demo")
        self.assertEqual(self.call("nd_backup",action="backup_create")["state"],"duplicate")
        self.assertNotEqual(self.calls[0][1],self.calls[1][1])
        self.assertEqual(self.calls[1],self.calls[2])

    def test_planning_is_read_only(self):
        tools={item["name"]:item for item in self.bridge.tools()}
        read=tools["nd_versions"]
        self.assertTrue(read["annotations"]["readOnlyHint"])
        self.assertFalse(read["annotations"]["destructiveHint"])
        self.assertNotIn("preview",read["inputSchema"]["properties"])
        self.assertEqual(tools["nd_update"]["inputSchema"]["properties"]["action"]["enum"],["update_apply"])
        self.assertTrue(tools["nd_update"]["annotations"]["destructiveHint"])
        self.assertEqual(self.call("nd_versions",action="update_apply",mode="core")["error"],"forbidden")
        self.assertEqual(self.call("nd_update",action="update_plan",mode="core")["error"],"forbidden")
        self.assertEqual(self.call("nd_versions",action="update_plan")["error"],"bad_parameters")
        self.modes["update.apply"]="deny"
        self.assertNotIn("nd_update",{x["name"] for x in self.bridge.tools()})
        self.results=[dict(state="planned",plan_id="f"*32)]
        self.assertEqual(self.call("nd_versions",action="update_plan",mode="core")["state"],"planned")
        self.assertEqual([x[0] for x in self.calls],["service/update_plan"])

    def test_idle_change_without_api_or_credential_read(self):
        import io, threading, tempfile
        from pathlib import Path
        import nd_mcp_profile as profiles

        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/"test.bin"
            path.write_bytes(b"unchanged")
            import os
            os.utime(path,(1500000000,1500000000))
            with patch.object(profiles,"profile_file",return_value=path):
                self.bridge.tools()
                output=io.BytesIO()
                stop=Mock()
                stop.wait.side_effect=[False,False,True]
                with patch.object(mcp,"load",side_effect=AssertionError):
                    profiles.signal_permissions(self.profile)
                    self.assertGreater(path.stat().st_mtime,1500000000)
                    self.assertEqual(path.read_bytes(),b"unchanged")
                    mcp.watch_profile(self.bridge,output,threading.Lock(),stop)
                self.assertEqual(json.loads(output.getvalue())["method"],"notifications/tools/list_changed")
                self.bridge.tools()
                self.assertFalse(self.bridge.signalled)
                path.unlink()
                profiles.signal_permissions(self.profile)
                self.assertFalse(path.exists())
                self.assertFalse(self.calls)

    def test_cached_actions(self):
        self.modes["node.check"]="deny"
        self.assertEqual(len(self.bridge.tools()),20)
        self.modes["node.check"]="allow"
        self.results=[{},dict(state="completed"),{}]
        cat=self.call("nd_info",action="build")["mcp_catalog"]
        self.assertEqual(cat["changed_tools"],["nd_versions"])
        self.assertEqual((cat["available"],cat["last_listed"]),(20,20))
        self.assertIn("node_check",cat["version_actions"])
        self.assertTrue(cat["refresh_required"])
        self.assertEqual(self.call("nd_versions",action="node_check",package="Demo")["state"],"completed")
        self.bridge.tools()
        self.assertFalse(self.call("nd_info",action="build")["mcp_catalog"]["refresh_required"])
        self.modes["node.check"]="deny"
        self.assertEqual(self.call("nd_versions",action="node_check",package="Demo")["error"],"forbidden")
        self.assertEqual(len(self.calls),3)

    def test_auto_restore(self):
        self.results=[dict(state="stopped"),dict(state="ready",process_id="f"*32),
                      dict(data=dict(summary={},models=[1])),dict(state="stopped")]
        data=self.call("nd_workflows",action="workflow_dependencies",path="a.json",restore=True)
        self.assertNotIn("models",data["data"])
        self.assertEqual(data["restoration"]["state"],"stopped")
        self.assertEqual(self.calls[-1][2],dict(process_id="f"*32))

    def test_leave_running(self):
        self.results=[dict(state="stopped"),dict(state="ready",process_id="f"*32),
                      dict(data={}),dict(state="stopped")]
        self.call("nd_workflows",action="workflow_dependencies",path="a.json")
        self.assertEqual(len(self.calls),3)
        self.assertEqual(self.call("nd_server",action="restore")["state"],"stopped")
        self.assertEqual(self.call("nd_server",action="restore")["error"],"no_owned_start")

    def test_restore_after_error(self):
        self.results=[dict(state="stopped"),dict(state="ready",process_id="f"*32),
                      mcp.Failure("forbidden"),dict(state="stopped")]
        data=self.call("nd_workflows",action="workflow_dependencies",path="a.json",restore=True)
        self.assertEqual(data["error"],"forbidden")
        self.assertEqual(self.calls[-1][0],"runtime/stop")
        self.assertIsNone(self.bridge.assistant.started)

    def test_do_not_stop_existing(self):
        self.results=[dict(state="ready"),dict(data=dict(summary={},models=[1]))]
        data=self.call("nd_workflows",action="workflow_dependencies",path="a.json",restore=True,details=True)
        self.assertEqual(data["data"]["models"],[1])
        self.assertEqual(len(self.calls),2)

    def test_explicit_sources_only(self):
        self.assertEqual(self.call("nd_download",action="download_model",source="hf")["error"],"ambiguous_source")
        self.assertEqual(self.call("nd_nodes",action="node_install",repository="unknown")["error"],"ambiguous_source")
        self.assertFalse(self.calls)
        self.results=[dict(state="planned",plan_id="e"*32),dict(state="completed")]
        self.call("nd_nodes",action="node_install",repository="example/project")
        self.assertEqual(self.calls[-1][-1],dict(plan_id="e"*32))

    def test_revocation(self):
        self.bridge.tools()
        self.modes=presets.templates()["observe"]
        self.call("nd_nodes",action="node_update",package="Demo")
        self.assertTrue(self.bridge.catalog_changed)
        self.assertFalse(self.calls)

    def test_preview_only(self):
        self.results=[dict(state="planned",plan_id="e"*32)]
        self.call("nd_update",action="update_apply",mode="core",preview=True)
        self.assertEqual([x[0] for x in self.calls],["service/update_plan"])

    def test_new_hints(self):
        counts={}
        nd_inspection.record(counts,"[rgthree-comfy] ComfyUI's new Node 2.0 rendering may be incompatible with some rgthree-comfy nodes")
        nd_inspection.record(counts,"To use the --enable-manager feature, the comfyui-manager package must be installed first")
        self.assertEqual(counts,dict(rgthree_rendering=1,manager_missing=1))
        nd_inspection.record(counts,"incompatible libraries")
        self.assertEqual(counts["incompatible"],1)

    def test_hash_lookup_and_grant(self):
        self.results=[dict(state="ready"),dict(status="ok",contract={"graph_sha256":"b"*64}),dict(status="ok")]
        data=self.call("comfyui_run",ticket="a"*32,iteration=1,parameters={"seed":1})
        self.assertEqual(data["status"],"ok")
        self.assertEqual(self.calls[-1][2]["graph_sha256"],"b"*64)
        self.assertEqual(self.calls[-2][0],"generation/check")
    def test_model_revision(self):
        self.results=[dict(state="planned",plan_id="c"*32),dict(state="completed")]
        self.call("nd_download",action="download_model",source="hf",repository="owner/demo",kind="loras",revision="v2",file="example.safetensors")
        self.assertEqual(self.calls[0][-1]["revision"],"v2")
        self.assertEqual(self.calls[-1][-1],{"plan_id":"c"*32})
    def test_same_id_after_timeout(self):
        self.results=[dict(state="planned",plan_id="e"*32),TimeoutError(),dict(state="completed")]
        self.call("nd_nodes",action="node_update",package="Demo")
        self.assertEqual(self.call("nd_nodes",action="node_update",package="Demo")["state"],"completed")
        self.assertEqual(self.calls[1],self.calls[2])
    def test_server_race(self):
        self.results=[dict(state="stopped"),dict(state="ready",reason="already_running",process_id="c"*32),dict(data={})]
        self.call("nd_workflows",action="workflow_dependencies",path="one.json",restore=True)
        self.assertEqual(len(self.calls),3)
        self.assertIsNone(self.bridge.assistant.started)
    def test_no_preview_grant(self):
        self.modes["update.plan"]="deny"
        self.assertNotIn("nd_update",{x["name"] for x in self.bridge.tools()})
    def test_node_check_request(self):
        self.assertTrue(mcp.sc.valid("node_check",{"package":"Demo"}))
        self.assertFalse(mcp.sc.valid("node_check",{"plan_id":"0"*32}))
        self.assertNotIn("node_check",mcp.sc.WRITE)
        self.assertFalse(mcp.sc.valid("node_check",{"package":"Demo","plan_id":"0"*32}))

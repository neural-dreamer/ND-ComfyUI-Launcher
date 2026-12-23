# SPDX-License-Identifier: GPL-3.0-or-later
"""MCP contract + real loopback Launcher authorization. No login, Qt or persistent credentials."""
from io import BytesIO
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import psutil
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from nd_api import Hub,Snapshot,Target,uid,build_id,SCOPES
from nd_api_http import Listener
import nd_mcp as m
import nd_mcp_profile as profiles


def request(method,**params):
    return dict(id=5,jsonrpc="2.0",method=method,params=params)


class ProtocolTests(unittest.TestCase):
    def test_handshake_notifications_and_frames(self):
        rows=[request("initialize",protocolVersion="2025-06-18"),
              dict(jsonrpc="2.0",method="notifications/initialized"),request("ping"),request("resources/list")]
        src=BytesIO(b"x\n"+b"".join(json.dumps(r).encode()+b"\n" for r in rows))
        out=BytesIO()
        m.serve("unused",src,out)
        responses=[json.loads(row) for row in out.getvalue().splitlines()]
        self.assertEqual(len(responses),4)
        self.assertEqual(responses[0]["error"]["code"],-32700)
        self.assertEqual(responses[1]["result"]["protocolVersion"],"2025-06-18")
        self.assertEqual(responses[2]["result"],{})
        self.assertEqual(responses[3]["result"]["resources"],[])

    def test_unknown_version_and_no_calls_before_ready(self):
        server=m.Session(None)
        self.assertIn("error",server.dispatch(request("tools/list")))
        result=server.dispatch(request("initialize",protocolVersion="unsupported"))
        self.assertEqual(result["result"]["protocolVersion"],m.PROTOCOLS[0])
        self.assertIn("error",server.dispatch(request("tools/list")))
        self.assertIsNone(server.dispatch(dict(jsonrpc="2.0",method="notifications/initialized")))
        self.assertEqual(server.dispatch(request("execute"))["error"]["code"],-32601)

    def test_invalid_parameters(self):
        server=m.Session(None)
        server.phase="ready"
        for name,args in (("launcher_start",{}),("launcher_build",dict(port=1)),("launcher_packages",dict(limit=True)),
                          ("launcher_find_workflows",dict(query="x"*129)),("launcher_diagnostics",dict(path="file")),
                          ("launcher_models",dict(offset=-1)),("launcher_profiles",None),("comfyui_queue",dict(url="x"))):
            self.assertEqual(server.dispatch(request("tools/call",name=name,arguments=args))["error"]["code"],-32602)

    def test_no_plaintext_fallback_or_profile_traversal(self):
        for invalid in ("..","a/b","C:\\x","",uid()):
            with self.assertRaises(ValueError): profiles.profile_file(invalid)
        with tempfile.TemporaryDirectory() as d,patch.dict(os.environ,LOCALAPPDATA=d):
            profile=uid()[:24]+"-"+uid()
            with patch("nd_mcp_profile._protect",side_effect=OSError):
                with self.assertRaises(OSError): profiles.save(profile,"not-a-real-secret",uid(),1234)
            self.assertFalse(profiles.profile_file(profile).exists())

    def test_search_and_paging(self):
        items=[dict(path=f"{i}.json",ndesc={"title":"ПрИмер","category":"Видео"}) for i in range(10)]
        page=m.page("workflows",dict(data={"items":items}),dict(query="видео",limit=2,offset=3))["data"]
        self.assertEqual((page["total"],page["next_offset"],page["items"][0]["path"]),(10,5,"3.json"))
        self.assertEqual(m.page("workflows",dict(data={"items":items}),dict(query="none"))["data"]["total"],0)
        data=dict(data=dict(python=[dict(name="NumPy")],custom_nodes=[dict(name="Test")]))
        self.assertEqual(m.page("packages",data,dict(query="numpy"))["data"]["items"][0]["kind"],"python")

    def test_internal_failures_sanitized(self):
        server=m.Session(m.Bridge("sample"))
        server.phase="ready"
        with patch("nd_mcp.load",side_effect=RuntimeError("private detail")):
            result=server.dispatch(request("tools/call",name="launcher_build"))
        self.assertTrue(result["result"]["isError"])
        self.assertNotIn("private detail",str(result))


class BridgeTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root=Path(temp.name)
        self.snap=Snapshot(Target(build_id(root),uid()),"test",root=root)
        self.db=Hub(root/"db",self.snap)
        self.addCleanup(self.db.close)
        self.server=Listener(self.db,0)
        self.addCleanup(self.server.close)
        self.client,self.key=self.db.create("MCP",{"build.read":"allow","diagnostics.read":"ask"})
        self.profile=uid()[:24]+"-"+self.client
        self.config=dict(key=self.key,build=self.snap.target.build_id,port=self.server.port,
                         executable=psutil.Process().exe())
        stub=patch("nd_mcp.load",return_value=self.config)
        stub.start()
        self.addCleanup(stub.stop)
        self.bridge=m.Bridge(self.profile)

    def test_permissions_and_no_secret_in_configuration(self):
        tools=self.bridge.tools()
        self.assertEqual({x["name"] for x in tools},{"launcher_build","launcher_diagnostics"})
        self.assertTrue(all(x["annotations"]["readOnlyHint"] for x in tools))
        self.assertNotIn(self.key,str(tools)+profiles.config(self.profile)+profiles.config(self.profile,False))
        with self.assertRaisesRegex(m.Failure,"forbidden"):
            self.bridge.call("launcher_packages",{})

    def test_interleaved_generation_approvals(self):
        self.db.change(self.client,"permissions",{"generation.run":"ask"})
        requests=[dict(ticket=uid(),iteration=1,parameters=dict(seed=i),graph_sha256="a"*64) for i in (1,2)]
        for args in requests:
            with self.assertRaisesRegex(m.Failure,"approval_required"):
                self.bridge.call("comfyui_run",args)
        rows=self.db.pending()
        self.assertEqual(len(rows),2)
        self.assertTrue(self.db.decide(self.client,rows[0]["rid"],True))
        self.assertTrue(self.db.decide(self.client,rows[1]["rid"],False))
        for args,reason in zip(requests,["not_granted","approval_denied"]):
            with self.assertRaisesRegex(m.Failure,reason):
                self.bridge.call("comfyui_run",dict(reversed(list(args.items()))))
        self.assertFalse(self.db.pending())

    def test_approval_retry_and_deny(self):
        for decision in (True,False):
            with self.assertRaisesRegex(m.Failure,"approval_required"):
                self.bridge.call("launcher_diagnostics",{})
            rid=self.db.pending()[0]["rid"]
            self.assertTrue(self.db.decide(self.client,rid,decision))
            if decision:
                self.assertEqual(self.bridge.call("launcher_diagnostics",{})["section"],"diagnostics")
            else:
                with self.assertRaisesRegex(m.Failure,"approval_denied"):
                    self.bridge.call("launcher_diagnostics",{})
            self.assertFalse(self.db.pending())

    def test_changed_filter_requires_fresh_approval(self):
        self.db.change(self.client,"permissions",{"workflows.read":"ask"})
        with self.assertRaises(m.Failure):
            self.bridge.call("launcher_find_workflows",{"query":"one"})
        self.db.decide(self.client,self.db.pending()[0]["rid"],True)
        with self.assertRaisesRegex(m.Failure,"approval_required"):
            self.bridge.call("launcher_find_workflows",{"query":"two"})

    def test_changes_and_revocation_rechecked(self):
        self.assertEqual(self.bridge.call("launcher_build",{})["launcher_version"],"test")
        self.db.change(self.client,"permissions",{"queue.read":"allow"})
        self.assertEqual([t["name"] for t in self.bridge.tools()],["comfyui_queue"])
        with self.assertRaisesRegex(m.Failure,"forbidden"): self.bridge.call("launcher_build",{})
        self.db.change(self.client,"revoke")
        with self.assertRaisesRegex(m.Failure,"invalid_key"): self.bridge.call("comfyui_queue",{})

    def test_all_read_tools_no_jobs(self):
        self.db.change(self.client,"permissions",{k:"allow" for k in SCOPES if k.endswith(".read") and k!="monitor.read"})
        names={x["name"] for x in self.bridge.tools()}
        self.assertEqual(len(names),26)
        self.assertTrue({"launcher_workflow_graph","launcher_editor_graph"} <= names)
        self.assertNotIn("launcher_workflow_text",names)
        self.assertTrue(all(n.startswith(("launcher_","comfyui_")) for n in names))
        self.assertFalse(any(s in name for name in names for s in ("start","install","cancel","delete","generate")))

    def test_monitor_is_opt_in_and_cancel_separate(self):
        self.db.change(self.client,"permissions",{"monitor.read":"allow"})
        tools={x["name"]:x for x in self.bridge.tools()}
        self.assertEqual(set(tools),{"launcher_observe","launcher_observation_status","launcher_observation_events"})
        self.assertFalse(tools["launcher_observe"]["annotations"]["readOnlyHint"])
        self.assertTrue(tools["launcher_observation_events"]["annotations"]["readOnlyHint"])
        job=self.bridge.call("launcher_observe",{})
        with self.assertRaisesRegex(m.Failure,"forbidden"):
            self.bridge.call("launcher_cancel_observation",{"job_id":job["job_id"]})
        self.db.change(self.client,"permissions",{"monitor.cancel":"allow"})
        self.assertFalse(self.bridge.tools())

    def test_monitor_schema_blocks_route_and_parameter_injection(self):
        for args in ({"job_id":"a"*31+"/"},{"job_id":1},{},{"job_id":"a"*32,"after_revision":True}):
            self.assertFalse(m.validate("events",args))
        for args in ({"samples":True},{"interval_ms":249},{"interval_ms":5001},{"samples":62},
                     {"request_id":"x"*32},{"path":"/prompt"}):
            self.assertFalse(m.validate("observe",args))
        self.assertTrue(m.validate("observe",dict(samples=61,interval_ms=5000,request_id=uid())))

    def test_approval_both_mutations_replay_and_history(self):
        self.db.change(self.client,"permissions",{"monitor.read":"ask","monitor.cancel":"ask"})
        def confirmed(name,args):
            with self.assertRaisesRegex(m.Failure,"approval_required"):
                self.bridge.call(name,args)
            self.assertTrue(self.db.decide(self.client,self.db.pending()[0]["rid"],True))
            return self.bridge.call(name,args)
        args=dict(samples=61,interval_ms=5000,request_id=uid())
        item=confirmed("launcher_observe",args)
        ref=dict(job_id=item["job_id"])
        self.assertEqual(self.bridge.call("launcher_observe",args)["job_id"],ref["job_id"])
        with self.assertRaisesRegex(m.Failure,"request_conflict"):
            self.bridge.call("launcher_observe",dict(args,samples=59))
        cancelled=confirmed("launcher_cancel_observation",ref)
        self.assertEqual(cancelled["state"],"cancelled")
        history=confirmed("launcher_observation_events",ref)
        self.assertEqual(history["events"][-1]["state"],"cancelled")
        self.assertEqual(history["events"][0]["revision"],1)
        resumed=confirmed("launcher_observation_events",dict(ref,after_revision=history["next_revision"]))
        self.assertEqual(resumed["events"],[])
        self.assertNotIn("events",confirmed("launcher_observation_status",ref))

    def test_foreign_observation_invisible_and_revocation_interrupts(self):
        modes={"monitor.read":"allow","monitor.cancel":"allow"}
        self.db.change(self.client,"permissions",modes)
        job=self.bridge.call("launcher_observe",dict(samples=61,interval_ms=5000))
        other,key=self.db.create("other",modes)
        for op in ("job","cancel","events"):
            with self.assertRaisesRegex(m.Failure,"job_not_found"):
                m.get(dict(self.config,key=key),"jobs/"+job["job_id"]+("/cancel" if op=="cancel" else ""),
                      uid(),self.bridge.target,post=op=="cancel")
        self.db.change(self.client,"revoke")
        with self.assertRaisesRegex(m.Failure,"invalid_key"):
            self.bridge.call("launcher_observation_status",dict(job_id=job["job_id"]))
        self.assertEqual(self.db.db.execute("SELECT state FROM jobs").fetchone()[0],"interrupted")
        self.db.delete_clients([self.client])
        self.assertIsNone(self.db.db.execute("SELECT * FROM job_events").fetchone())

    def test_history_bounded_and_bad_cursor(self):
        self.db.change(self.client,"permissions",{"monitor.read":"allow","monitor.cancel":"allow"})
        def request(op,args):
            return self.db.request(self.key,uid(),self.snap.target,op,args)[1]
        for i in range(65):
            ref=dict(job_id=request("observe",dict(samples=61,interval_ms=5000))["job_id"])
            if i==0: first=ref
            request("cancel",ref)
        self.assertFalse(self.bridge.call("launcher_observation_events",first)["history_complete"])
        self.assertTrue(self.bridge.call("launcher_observation_events",ref)["history_complete"])
        with self.assertRaisesRegex(m.Failure,"invalid_cursor"):
            self.bridge.call("launcher_observation_events",dict(ref,after_revision=63))
        self.assertEqual(self.db.db.execute("SELECT count(DISTINCT job) FROM job_events").fetchone()[0],64)

    def test_wrong_process_never_receives_token(self):
        self.config["executable"]=str(self.snap.root/"other.exe")
        with patch("nd_mcp.HTTPConnection.request") as req:
            with self.assertRaisesRegex(m.Failure,"unverified_launcher"):
                self.bridge.tools()
            req.assert_not_called()

    def test_compact_reconnect_same_build(self):
        self.config["compact"]=True
        self.db.change(self.client,"permissions",{"build.read":"allow","runtime.connect":"allow",
                                                 "runtime.start":"allow","diagnostics.read":"ask"})
        self.bridge.tools()
        session=m.Session(self.bridge)
        session.phase="ready"
        def call(name, **args):
            return session.dispatch(request("tools/call",name=name,arguments=args))["result"]
        self.assertIn("approval_required",str(call("nd_info",action="diagnostics")))
        self.db.publish(Snapshot(Target(self.snap.target.build_id,uid()),"test",root=self.snap.root))
        self.assertIn("instance_changed_reconnect",str(call("nd_server",action="start")))
        self.assertIn("instance_changed_reconnect",str(call("nd_server",action="connect",profile="custom")))
        current=call("nd_info",action="build",details=True)
        self.assertIn(self.snap.target.build_id,str(current))
        self.assertIn("instance_changed_reconnect",str(call("nd_info",action="diagnostics")))
        self.db.publish(Snapshot(Target(self.snap.target.build_id,uid()),"test",root=self.snap.root))
        mget=m.get
        with patch("nd_mcp.get") as get:
            get.side_effect=lambda cfg,route,*a,**kw: (dict(state="stopped",build_id=self.bridge.target[0],
                instance_id=self.bridge.target[1],request_id=a[0],operation="connect")
                if route=="runtime/connect" else mget(cfg,route,*a,**kw))
            self.assertIn("stopped",str(call("nd_server",action="connect")))
        self.config["build"]=uid()
        self.assertIn("wrong_build",str(call("nd_info",action="build")))

    def test_wrong_build_or_replaced_instance(self):
        self.config["build"]=uid()
        with self.assertRaisesRegex(m.Failure,"wrong_build"): self.bridge.tools()
        self.config["build"]=self.snap.target.build_id
        self.bridge.tools()
        self.db.publish(Snapshot(Target(self.snap.target.build_id,uid()),"test",root=self.snap.root))
        with self.assertRaisesRegex(m.Failure,"instance_changed_reconnect"): self.bridge.call("launcher_build",{})

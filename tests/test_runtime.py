"""Runtime API and command dispatch. These tests never signal an actual process."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))

from nd_api import ApiError, Hub, Snapshot, Target, build_id, uid
from nd_runtime import RIGHTS, Launch
from nd_runtime_qt import RuntimeController
import nd_runtime_io as io
import nd_mcp as mcp


class Controls(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = root = Path(tmp.name)
        self.snap = Snapshot(Target(build_id(root),uid()),"test",root=root,fingerprint="p1")
        self.h = Hub(root,self.snap)
        self.addCleanup(lambda:self.h.close())
        self.h.set_online(True)
        self.grants = {s:"allow" for s in RIGHTS.values()}
        self.id,self.key = self.h.create("controller",self.grants)
        self.rid = uid()
        self.run = uid()
        self.plan = Launch("Стандарт",8188,(),{})
        self.job = NS(process_id=self.run,state="ready")
        self.w = NS(root=root,operations=Mock(target=self.snap.target),spin_port=Mock(),
                    _runtime_job=self.job,_stop_requested=False,_restart_pending=False,
                    _cooperative=True,_active_launch=self.plan,_run_identity=(42,10),
                    _verified_owner=(43,11),running=True, proc=Mock(), _quiet_run=True,
                    safe_control_args=lambda *a:True,requested_launch=lambda params:self.plan,
                    python_exe=Path(__file__),_shutdown_ack=None,_shutdown_channel="listening")
        self.w.spin_port.value.return_value=8188
        self.w.proc.processId.return_value=42
        self.w.proc.write.side_effect=len
        self.w.server_url="http://127.0.0.1:8188"
        self.controller = RuntimeController(NS(window=self.w,hub=self.h,port=17864,snapshot=lambda:self.snap))
        self.controller._check=Mock(return_value=("managed",(43,11)))

    def call(self,op="stop",args=None,rid=None):
        if args is None:
            args = dict(process_id=self.run) if op in ("stop","restart") else {}
        return self.h.request(self.key,rid or self.rid,self.snap.target,op,args)

    def test_defaults_reject_controls_and_hide_tools(self):
        self.h.change(self.id,"permissions",{"runtime.read":"allow"})
        for op in RIGHTS:
            with self.assertRaisesRegex(ApiError,"forbidden"): self.call(op)

    def test_strict_schema_rest_and_mcp(self):
        for op,args in [("connect",{"host":"remote"}),("stop",{}),("stop",{"process_id":123}),
                        ("restart",dict(process_id=self.run,force=True)),("start",{"extra_args":"--help"}),
                        ("start",{"port":9000}),("start",{"preview":"--listen"}),
                        ("start",{"profile":"../x"}),("start",{"reserve_vram_mib":False})]:
            with self.assertRaisesRegex(ApiError,"bad_parameters"):
                self.call(op,args)
            self.assertFalse(mcp.validate(op,dict(args,request_id=uid())))
        for op in RIGHTS:
            self.assertFalse(mcp.validate(op,{}))
        self.assertTrue(mcp.validate("start",dict(request_id=uid(),profile="Только CPU",reserve_vram_mib=512)))
        self.assertTrue(mcp.validate("stop",dict(request_id=uid(),process_id=self.run)))

    def test_ask_exact_args_and_changed_settings(self):
        self.h.change(self.id,"permissions",{"runtime.start":"ask"})
        with self.assertRaisesRegex(ApiError,"approval_required"): self.call("start")
        self.assertTrue(self.h.decide(self.id,self.rid,True))
        with self.assertRaisesRegex(ApiError,"request_conflict"): self.call("start",{"profile":"Стандарт"})
        self.h.publish(replace(self.snap,fingerprint="p2"))
        with self.assertRaisesRegex(ApiError,"settings_changed"): self.call("start")

    def test_ask_replay_after_grant_and_rejection(self):
        self.h.change(self.id,"permissions",{"runtime.stop":"ask"})
        for allowed in (False,True):
            self.rid=uid()
            with self.assertRaisesRegex(ApiError,"approval_required"): self.call()
            self.h.decide(self.id,self.rid,allowed)
            if allowed:
                self.assertEqual(self.call()[0],202)
                self.assertEqual(self.call()[0],200)
            else:
                with self.assertRaisesRegex(ApiError,"approval_denied"): self.call()

    def test_start_collision_and_grant_revocation(self):
        self.call("start")
        self.assertEqual(self.call("stop",rid=uid())[1]["reason"],"busy")
        self.h.change(self.id,"permissions",{})
        self.controller.tick()
        self.w.operations.start.assert_not_called()
        self.h.change(self.id,"permissions",self.grants)
        self.assertEqual(self.call("start")[1]["state"],"interrupted")

    def test_replay_after_launcher_restart(self):
        self.call("start")
        self.h.close()
        self.snap=replace(self.snap,target=Target(self.snap.target.build_id,uid()))
        self.h=Hub(self.root,self.snap)
        self.h.set_online(True)
        result=self.call("start")[1]
        self.assertEqual(result["state"],"interrupted")
        self.assertNotEqual(result["instance_id"],result["origin_instance_id"])

    def test_explicit_rediscovery_after_relaunch(self):
        client=mcp.Bridge("0"*24+"-"+self.id)
        info={"build_id":self.snap.target.build_id,"instance_id":self.snap.target.instance_id,
              "api_version":"1.3.0","client_id":self.id,"permissions":self.grants}
        with patch.object(mcp,"load",return_value={"build":info["build_id"]}),patch.object(mcp,"get",return_value=info):
            self.assertEqual(len(client.tools()),4)
            client.pending["stop"]=({},self.rid)
            info["instance_id"]=uid()
            with self.assertRaisesRegex(mcp.Failure,"instance_changed_reconnect"):
                client.call("launcher_start",{"request_id":uid()})
            client.tools()
            self.assertEqual(client.target[1],info["instance_id"])
            self.assertFalse(client.pending)

    def test_control_tool_annotations(self):
        client=mcp.Bridge("0"*24+"-"+self.id)
        with patch.object(client,"discover",return_value=({},self.grants)):
            tools={v["name"]:v for v in client.tools()}
        for name in RIGHTS:
            t=tools["launcher_"+name]
            self.assertIn("request_id",t["inputSchema"]["required"])
            self.assertEqual(t["annotations"]["readOnlyHint"],name=="connect")
            self.assertEqual(t["annotations"]["destructiveHint"],name in ("stop","restart"))

    def test_process_id_and_owner_rechecks(self):
        for result,reason in [(("managed",(75,10)),"unverified_process"),
                              (("queue_busy",None),"queue_busy"),(("queue_unknown",None),"queue_unknown"),
                              (("unverified_process",None),"unverified_process")]:
            self.rid=uid()
            self.controller._check.return_value=result
            self.call()
            self.controller.tick()
            self.assertEqual(self.call()[1]["reason"],reason)
        self.w.proc.write.assert_not_called()
        self.w.proc.kill.assert_not_called()

    def test_client_retry_after_lost_response_emits_once(self):
        self.call()
        self.controller.tick()
        self.assertEqual(self.call()[1]["state"],"stopping")
        self.controller.tick()
        self.w.proc.write.assert_called_once()
        self.w.proc.kill.assert_not_called()
        self.w._shutdown_ack=(self.controller.command.ticket,"queue_busy")
        self.controller.tick()
        self.assertEqual(self.call()[1]["reason"],"queue_busy")
        self.assertFalse(self.w._stop_requested)

    def test_closed_control_pipe_fails_fast(self):
        self.controller.message("ND_CONTROL closed")
        self.call()
        self.controller.tick()
        self.assertEqual(self.call()[1]["reason"],"shutdown_unavailable")
        self.w.proc.write.assert_not_called()
        self.w.proc.kill.assert_not_called()

    def test_stop_timeout_in_owner_and_api_diagnostics(self):
        from nd_inspection import diagnostics, LocalState
        from nd_report_qt import EVENT_CODES, ERRORS
        self.call()
        self.controller.tick()
        ticket = self.controller.command.ticket
        self.controller.message("ND_CONTROL "+uid()+" accepted")
        self.assertIsNone(self.w._shutdown_ack)
        self.controller.message("ND_CONTROL "+ticket+" received")
        self.controller.command.deadline=0
        self.controller.tick()
        self.assertEqual(self.call()[1]["reason"],"stop_timeout")
        self.assertFalse(self.w._stop_requested)
        local=LocalState(started=True,findings=tuple(self.w._run_findings.items()),events=self.w._run_events)
        report=diagnostics(replace(self.snap,local=local),set())
        self.assertIn({"category":"control","count":1},report["findings"])
        codes=[e["code"] for e in report["events"]]
        self.assertEqual(codes,["stop_requested","shutdown_sent","shutdown_received","stop_failed","stop_timeout"])
        self.assertTrue(all(c in EVENT_CODES for c in codes))
        self.assertIn("control",ERRORS)
        self.assertNotIn(ticket,str(report))
        self.w.proc.kill.assert_not_called()

    def test_expired_ack_does_not_claim_success(self):
        self.call()
        self.controller.tick()
        self.controller.message("ND_CONTROL "+self.controller.command.ticket+" expired")
        self.controller.tick()
        self.assertFalse(self.w._stop_requested)
        self.assertEqual(self.call()[1]["reason"],"stop_timeout")
        self.w.proc.kill.assert_not_called()

    def test_restart_interrupted_after_shutdown_before_relaunch(self):
        (self.root/"ComfyUI").mkdir()
        (self.root/"ComfyUI/main.py").touch()
        self.call("restart")
        self.controller.tick()
        self.assertEqual(self.call("restart")[1]["state"],"stopping")
        self.w._shutdown_ack=(self.controller.command.ticket,"accepted")
        self.w._last_exit_code=0
        self.w._runtime_job=None
        self.h.change(self.id,"permissions",{})
        self.controller.tick()
        self.w.operations.start.assert_not_called()

    def test_disappeared_process_or_new_run(self):
        self.controller._check.return_value=None
        self.call()
        self.controller.tick()
        self.w._runtime_job=None
        self.controller.tick()
        self.assertEqual(self.call()[1]["reason"],"process_exited")
        self.w.proc.write.assert_not_called()

    def test_port_already_occupied(self):
        self.w._runtime_job=None
        self.controller._check.return_value=("port_busy",None)
        self.call("start")
        self.controller.tick()
        self.assertEqual(self.call("start")[1]["reason"],"port_busy")
        self.w.operations.start.assert_not_called()

    def test_external_read_only(self):
        self.w._runtime_job=None
        self.controller._check.return_value=("external",(10,15))
        self.call("connect")
        self.controller.tick()
        r=self.call("connect")[1]
        self.assertEqual((r["state"],r["process_id"]),("external",None))
        self.rid=uid()
        self.call()
        self.controller.tick()
        self.assertEqual(self.call()[1]["reason"],"runtime_changed")
        self.w.proc.write.assert_not_called()

    def test_partial_probe_after_pid_reuse(self):
        with patch.object(io,"identity",return_value=(42,999)):
            self.assertFalse(io.belongs((42,1),(42,1)))

    def test_child_owner_and_queue_schema(self):
        with patch.object(io,"identity",side_effect=lambda pid:(pid,20)),patch.object(io.psutil,"Process") as process:
            parent=Mock(pid=42)
            parent.create_time.return_value=20
            process.return_value.parents.return_value=[parent]
            self.assertTrue(io.belongs((42,20),(43,20)))
            self.assertFalse(io.belongs((41,20),(43,20)))
        with patch.object(io,"listener",return_value=(42,20)),patch.object(io,"belongs",return_value=True),patch.object(io,"fetch") as fetch:
            for value,expected in ((1,"queue_busy"),(2,"queue_busy"),(False,"queue_unknown"),(None,"queue_unknown"),(0,"managed")):
                fetch.side_effect=[{"system":{"comfyui_version":"test"},"devices":[]},{"exec_info":{"queue_remaining":value}}]
                self.assertEqual(io.probe(8888,(42,20),check_queue=True)[0],expected)

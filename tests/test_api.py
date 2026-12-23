"""L4 contract tests over real local sockets. All credentials and databases are temporary."""
from concurrent.futures import ThreadPoolExecutor
import http.client
import json
from pathlib import Path
import socket
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from nd_api import ApiError, Hub, PREFIX, Snapshot, Target, uid
from nd_api_http import Listener, HOST
from nd_api_spec import specification


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name)
        self.target = Target(uid(),uid())
        self.snap = Snapshot(self.target,"test","ready",uid())
        self.open()
        self.addCleanup(self.close)
        self.rights = {"runtime.read":"allow", "monitor.read":"allow", "monitor.cancel":"allow"}
        self.id1,self.key1 = self.hub.create("Observer", self.rights)
        self.id2,self.key2 = self.hub.create("Build", {"build.read":"allow"})
        self.body = {"samples":5,"interval_ms":250}

    def open(self):
        self.hub = Hub(self.path,self.snap)
        self.server = Listener(self.hub,0)

    def close(self):
        self.server.close()
        self.hub.close()

    def request(self,path="/info",key=None,data=None,rid=None,headers=None,method=None,stream=False):
        c = http.client.HTTPConnection(HOST,self.server.port,timeout=4)
        h = {"Authorization":"Bearer "+(self.key1 if key is None else key),
             "X-Build-ID":self.target.build_id,"X-Instance-ID":self.target.instance_id,
             "X-Request-ID":rid or uid()}
        if data is not None:
            h["Content-Type"]="application/json"
        h.update(headers or {})
        c.request(method or ("POST" if data is not None else "GET"),PREFIX+path,
                  None if data is None else json.dumps(data),headers=h)
        resp=c.getresponse()
        if stream:
            self.addCleanup(c.close)
            self.addCleanup(resp.close)
            return resp
        try:
            return resp.status,json.load(resp)
        finally:
            c.close()

    def observe(self,**kw):
        code,data=self.request("/jobs",data=self.body,**kw)
        self.assertEqual(code,202,data)
        return "/jobs/"+data["job_id"]

    def test_loopback_and_conflict(self):
        self.assertEqual(self.server.httpd.server_address[0],HOST)
        with self.assertRaises(OSError):
            Listener(self.hub,self.server.port)
        self.assertEqual(self.request()[0],200)

    def test_delete_client_interrupts_jobs_pending_and_auth_only_for_selected(self):
        self.hub.change(self.id1, "permissions", dict(self.rights, **{"build.read":"ask"}))
        path=self.observe()
        rid=uid()
        self.assertEqual(self.request("/build",rid=rid)[0],403)
        self.assertEqual(len(self.hub.pending()),1)
        self.assertEqual(self.hub.delete_clients([self.id1]),[self.id1])
        self.assertEqual(self.request()[0],401)
        self.assertFalse(self.hub.decide(self.id1,rid,True))
        self.assertEqual(self.hub.pending(),[])
        self.assertEqual(self.request("/build",key=self.key2)[0],200)
        self.assertEqual(self.request(path,key=self.key2)[0],403)
        for table in ("jobs","requests"):
            self.assertIsNone(self.hub.db.execute(f"SELECT 1 FROM {table} WHERE client=?",(self.id1,)).fetchone())
        self.assertIn("client.delete", [r["operation"] for r in self.hub.history()])
        self.assertIn("monitor.finish", [r["operation"] for r in self.hub.history()])
        self.close()
        self.open()
        self.assertEqual([c["id"] for c in self.hub.clients()],[self.id2])
        self.assertEqual(self.request()[0],401)

    def test_purge_skips_active_and_unconfirmed_clients(self):
        self.hub.change(self.id1,"revoke")
        later,_=self.hub.create("Later",{})
        self.hub.change(later,"revoke")
        self.assertEqual(self.hub.delete_clients([self.id1,self.id2],revoked_only=True),[self.id1])
        self.assertEqual(self.hub.delete_clients([self.id1]),[])
        self.assertEqual([c["id"] for c in self.hub.clients()],[self.id2,later])
        self.assertEqual(self.request(key=self.key2)[0],200)

    def test_clear_entire_log_preserves_clients_pending_and_replay(self):
        self.hub.change(self.id2,"permissions",{"build.read":"ask"})
        pending=uid()
        self.assertEqual(self.request("/build",key=self.key2,rid=pending)[0],403)
        rid=uid()
        path=self.observe(rid=rid)
        with self.hub.lock, self.hub.db:
            for _ in range(110):
                self.hub._audit(self.id1,uid(),"info","{}","received")
        self.assertEqual(len(self.hub.history()),100)
        self.hub.clear_history()
        self.assertEqual(self.hub.db.execute("SELECT count(*) FROM audit").fetchone()[0],0)
        self.assertEqual(len(self.hub.clients()),2)
        self.assertEqual(self.hub.pending()[0]["rid"],pending)
        status,job=self.request("/jobs",data=self.body,rid=rid)
        self.assertEqual(status,200)
        self.assertEqual("/jobs/"+job["job_id"],path)
        self.assertTrue(self.hub.decide(self.id2,pending,True))
        self.assertEqual(self.request("/build",key=self.key2,rid=pending)[0],200)
        self.assertTrue(self.hub.history())

    def test_key_is_not_an_exportable_setting(self):
        self.assertNotIn(self.key1,str(self.hub.clients())+str(self.hub.history()))
        self.assertNotIn(self.key1.encode(),(self.path/"access.sqlite3").read_bytes())
        for key in ("","wrong","nd4_"+"x"*43):
            self.assertEqual(self.request(key=key)[0],401)

    def test_distinct_clients(self):
        self.assertEqual(self.request("/runtime")[1]["process_id"],self.snap.process_id)
        self.assertEqual(self.request("/build")[0],403)
        self.assertEqual(self.request("/runtime",key=self.key2)[0],403)
        self.assertEqual(self.request("/build",key=self.key2)[1]["launcher_version"],"test")
        self.assertEqual(self.request(key=self.key2)[1]["permissions"],{"build.read":"allow"})
        self.assertNotIn("process_id",self.request(key=self.key2)[1])

    def test_rotation_revocation_and_persistence(self):
        new=self.hub.change(self.id1,"rotate")
        self.assertEqual(self.request()[0],401)
        self.assertEqual(self.request(key=new)[0],200)
        self.hub.configure(True,17864)
        self.close()
        self.open()
        self.assertEqual(self.hub.preferences(),(True,17864))
        self.assertEqual(self.request(key=new)[0],200)
        self.hub.change(self.id1,"revoke")
        self.assertEqual(self.request(key=new)[0],401)

    def test_reject_origin_host_and_unsupported_routes(self):
        for h in ("Origin","Referer","Host","X-Forwarded-For","Sec-Fetch-Site"):
            self.assertEqual(self.request(headers={h:"example.invalid"})[0],403)
        for path in ("/info?token=not-logged","/runtime/start","/jobs/file","/commands","/clients"):
            self.assertEqual(self.request(path)[0],404)
        self.assertNotIn("not-logged",str(self.hub.history()))

    def test_target_required_and_identity_changed(self):
        for header in ("X-Instance-ID","X-Build-ID"):
            self.assertEqual(self.request("/runtime",headers={header:uid()})[0],409)
        self.hub.publish(Snapshot(Target(uid(),self.target.instance_id),"test"))
        self.assertEqual(self.request()[0],403)

    def test_target_dir_replacement(self):
        self.hub.publish(Snapshot(self.target,"test",root=self.path/"absent"))
        self.assertEqual(self.request()[0],409)

    def test_rejected_post_delivers_error_even_when_payload_arrives_later(self):
        # Hold the body until after the header checks. The response must be
        # readable even when the client sends headers and payload separately.
        from nd_api_http import Handler
        from threading import Event
        entered = Event()
        discard = Handler._discard_rejected_body
        def notify(handler):
            entered.set()
            discard(handler)
        with patch.object(Handler, "_discard_rejected_body", notify):
            conn = http.client.HTTPConnection(HOST, self.server.port, timeout=3)
            self.addCleanup(conn.close)
            conn.putrequest("POST", PREFIX+"/jobs")
            conn.putheader("X-Request-ID", uid())
            conn.putheader("Content-Length", "3000")
            conn.endheaders()
            self.assertTrue(entered.wait(2))
            conn.send(b"x"*3000)
            reply=conn.getresponse()
            self.assertEqual(reply.status,413)
            self.assertEqual(json.loads(reply.read())["error"]["code"],"body_too_large")

    def test_bad_bodies_are_not_in_log(self):
        for data in ({},[],{"samples": True,"interval_ms":300},dict(self.body,samples=62),
                     dict(self.body,interval_ms=-1),dict(self.body,other="private-value")):
            self.assertEqual(self.request("/jobs",data=data)[0],400)
        self.assertEqual(self.request("/jobs",data={"x":"a"*3000})[0],413)
        self.assertEqual(self.request("/jobs",data=self.body,headers={"X-Request-ID":"not-id"})[0],400)
        self.assertNotIn("private-value",str(self.hub.history()))

    def test_same_id_different_parameters_or_action(self):
        rid=uid()
        path=self.observe(rid=rid)
        status,response=self.request("/jobs",data=dict(reversed(list(self.body.items()))),rid=rid)
        self.assertEqual(status,200)
        self.assertEqual(response["job_id"],path.split("/")[-1])
        for url,data in (("/jobs",dict(self.body,samples=6)),(path+"/cancel",None)):
            self.assertEqual(self.request(url,data=data,method="POST",rid=rid)[0],409)

    def test_concurrent_retries_create_one_job(self):
        rid=uid()
        with ThreadPoolExecutor(max_workers=6) as pool:
            rows=list(pool.map(lambda _: self.request("/jobs",rid=rid,data=self.body),range(6)))
        self.assertEqual([x[0] for x in rows].count(202),1)
        self.assertEqual(len({x[1]["job_id"] for x in rows}),1)

    def test_lost_response_retry(self):
        rid=uid()
        c=http.client.HTTPConnection(HOST,self.server.port,timeout=2)
        c.request("POST",PREFIX+"/jobs",json.dumps(self.body),{
            "Authorization":"Bearer "+self.key1,"X-Request-ID":rid,"Content-Type":"application/json",
            "X-Build-ID":self.target.build_id,"X-Instance-ID":self.target.instance_id})
        c.close()
        for _ in range(100):
            if any(a["outcome"]=="accepted" for a in self.hub.history()): break
            time.sleep(.02)
        code,data=self.request("/jobs",data=self.body,rid=rid)
        self.assertEqual(code,200)
        self.assertEqual(data["request_id"],rid)
        records=[r["outcome"] for r in reversed(self.hub.history()) if r["rid"]==rid]
        self.assertEqual(records.count("accepted"),1)
        self.assertEqual(records[0],"received")

    def test_ownership_and_cancel(self):
        path=self.observe()
        _,key=self.hub.create("Other",self.rights)
        self.assertEqual(self.request(path,key=key)[0],404)
        self.assertEqual(self.request(path+"/cancel",key=key,method="POST")[0],404)
        rid=uid()
        for _ in range(2):
            self.assertEqual(self.request(path+"/cancel",method="POST",rid=rid)[1]["state"],"cancelled")
        self.assertEqual(self.request(path)[1]["state"],"cancelled")

    def test_job_limit(self):
        self.body["samples"]=60
        for _ in range(4):
            self.observe()
        self.assertEqual(self.request("/jobs",data=self.body)[0],429)

    def test_approval_scoped_to_request_and_parameters(self):
        self.hub.change(self.id1,"permissions",dict(self.rights,**{"monitor.read":"ask"}))
        rid=uid()
        self.assertEqual(self.request("/jobs",data=self.body,rid=rid)[1]["error"]["code"],"approval_required")
        self.assertEqual(self.hub.pending()[0]["rid"],rid)
        self.assertFalse(self.hub.decide(self.id2,rid,True))
        self.assertTrue(self.hub.decide(self.id1,rid,True))
        self.assertEqual(self.request("/jobs",data=dict(self.body,samples=3),rid=rid)[0],409)
        self.observe(rid=rid)
        self.assertEqual(self.request("/jobs",data=self.body,rid=rid)[0],200)
        self.assertEqual(self.request("/jobs",data=self.body)[0],403)

    def test_deny_expire_and_recheck_before_action(self):
        self.hub.change(self.id1,"permissions",{"runtime.read":"ask"})
        for allow in (False,True):
            rid=uid()
            self.assertEqual(self.request("/runtime",rid=rid)[0],403)
            self.hub.decide(self.id1,rid,allow)
            self.assertEqual(self.request("/runtime",rid=rid)[0],200 if allow else 403)
        with patch("nd_api.APPROVAL_SECONDS",0):
            rid=uid()
            self.request("/runtime",rid=rid)
            self.assertFalse(self.hub.decide(self.id1,rid,True))
            self.assertEqual(self.request("/runtime",rid=rid)[1]["error"]["code"],"approval_expired")
        self.hub.change(self.id1,"permissions",{})
        self.assertEqual(self.request("/runtime")[0],403)

    def test_no_cancel_grant(self):
        self.hub.change(self.id1,"permissions",{"monitor.read":"allow"})
        path=self.observe()
        self.assertEqual(self.request(path+"/cancel",method="POST")[0],403)
        self.assertEqual(self.request(path)[0],200)

    def test_restart_marks_interrupted_and_does_not_duplicate(self):
        rid=uid()
        path=self.observe(rid=rid)
        self.close()
        self.target=Target(self.target.build_id,uid())
        self.snap=Snapshot(self.target,"test")
        self.open()
        self.assertEqual(self.request(path)[1]["state"],"interrupted")
        code,data=self.request("/jobs",data=self.body,rid=rid)
        self.assertEqual((code,data["state"]),(200,"interrupted"))

    def test_reconnect_with_cursor_and_complete(self):
        self.body["samples"]=3
        path=self.observe()
        stream=self.request(path+"/events",stream=True)
        self.assertEqual(stream.status,200)
        cursor=int(stream.readline().split()[1])
        stream.close()
        stream=self.request(path+"/events",headers={"Last-Event-ID":str(cursor)},stream=True)
        data=[json.loads(line[6:]) for line in stream if line.startswith(b"data: ")]
        self.assertGreater(data[0]["revision"],cursor)
        self.assertEqual(data[-1]["state"],"completed")
        self.assertEqual(self.request(path)[1]["completed"],3)

    def test_revoke_closes_existing_stream(self):
        path=self.observe()
        stream=self.request(path+"/events",stream=True)
        self.assertEqual(stream.status,200)
        self.assertTrue(any(line.startswith(b"data: ") for line in stream))
        self.hub.change(self.id1,"revoke")
        self.assertNotIn(b"completed",stream.read())
        self.assertEqual(self.request(path)[0],401)
        self.assertEqual(self.hub.history()[1]["outcome"],"interrupted")

    def test_permissions_downgrade_rechecks_replay_and_stream(self):
        rid=uid()
        path=self.observe(rid=rid)
        stream=self.request(path+"/events",stream=True)
        self.assertTrue(any(line.startswith(b"data: ") for line in stream))
        self.hub.change(self.id1,"permissions",{"monitor.read":"ask"})
        self.assertNotIn(b"data: ",stream.read())
        self.assertEqual(self.request("/jobs",rid=rid,data=self.body)[0],403)
        self.assertEqual(self.request(path)[1]["error"]["code"],"approval_required")

    def test_client_scoped_ids_and_progress_snapshot(self):
        rid=uid()
        path=self.observe(rid=rid)
        _,other=self.hub.create("Second",self.rights)
        self.assertNotEqual(path,self.observe(rid=rid,key=other))
        self.hub.publish(Snapshot(self.target,"test","stopped"))
        time.sleep(.45)
        view=self.request(path)[1]
        self.assertGreater(view["completed"],0)
        self.assertEqual(view["last_state"],"stopped")

    def test_read_operations_do_not_grant_launch_or_job_control(self):
        for name in ("connect","start","stop","restart"):
            args = {"process_id":uid()} if name in ("stop","restart") else {}
            self.assertEqual(self.request("/runtime/"+name,data=args)[0],403)
        for name in ("install","delete"):
            self.assertEqual(self.request("/runtime/"+name,method="POST")[0],404)
        self.assertEqual(self.request("/jobs",key=self.key2,data=self.body)[0],403)

    def test_stop_listener_and_restart(self):
        port=self.server.port
        self.server.close()
        with self.assertRaises(OSError):
            socket.create_connection((HOST,port),timeout=.5)
        self.server=Listener(self.hub,port)
        self.assertEqual(self.request()[0],200)

    def test_openapi_matches_delivery(self):
        code,live=self.request("/openapi.json")
        self.assertEqual(code,200)
        self.assertEqual(live,specification())
        self.assertEqual(live,json.loads((Path(__file__).parents[1]/"docs/openapi.json").read_text("utf8")))

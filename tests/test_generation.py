# SPDX-License-Identifier: GPL-3.0-or-later
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from nd_api import Hub, Snapshot, Target, uid, build_id, SCOPES, ApiError
import nd_generation_contract as gc
from nd_generation import LiveServer, TEMPLATES, template, Refused
from nd_graphs import bind
from nd_mcp import Session, TOOLS, scope


class Generation(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.root = Path(t.name)
        self.snap = Snapshot(Target(build_id(self.root),uid()),"test",root=self.root)
        h = self.h = Hub(self.root/"private",self.snap)
        self.addCleanup(lambda:self.h.close())
        h.set_online(True)
        self.r = h.generation
        self.full = dict.fromkeys(SCOPES,"allow")
        self.client,self.key = h.create("One",self.full)
        self.other,self.other_key = h.create("Two",self.full)
        self.ticket = self.r.register(self.client,"solid","generate")
        self.run = dict(ticket=self.ticket,parameters=dict(color=100),
                        graph_sha256=template(TEMPLATES,"solid")[0]["graph_sha256"])

    def api(self,op,args,key=None,rid=None):
        return self.h.request(key or self.key,rid or uid(),self.snap.target,"comfyui_"+op,args)[1]

    def test_owner_files_revocation(self):
        folder=self.root/"ComfyUI/user/default/workflows"
        folder.mkdir(parents=True,exist_ok=True)
        (folder/"Demo.json").write_bytes((TEMPLATES/"solid.json").read_bytes())
        ticket=self.r.register(self.client,"user","delegate",workflow="Demo.json",links=True)
        path=self.root/"part.bin"
        path.write_bytes(b"asset")
        self.r.attach(self.client,ticket,[path])
        listing=dict(ticket=ticket,transfer="list")
        self.assertEqual(self.api("result",listing,self.other_key)["reason"],"not_granted")
        asset=self.api("result",listing)["files"][0]
        key=asset["file_id"]
        link=self.api("result",dict(ticket=ticket,file_id=key,transfer="link"))
        self.assertIsNone(link["local_uri"])
        args=dict(ticket=ticket,file_id=key,link_id=link["link_id"],transfer="read",offset=0,length=2)
        self.assertEqual(self.api("result",args)["next_offset"],2)
        self.h.change(self.client,"permissions",dict(self.full,**{"generation.result":"deny"}))
        with self.assertRaisesRegex(ApiError,"forbidden"):
            self.api("result",dict(args,offset=2))
        self.h.change(self.client,"permissions",self.full)
        self.r.remove(self.client,ticket)
        self.assertEqual(self.api("result",args)["reason"],"not_granted")
        self.assertFalse((self.r.folder/ticket).exists())
        self.assertEqual(path.read_bytes(),b"asset")

    def test_old_modes_do_not_grant_generation(self):
        with self.h.db:
            self.h.db.execute("UPDATE clients SET modes=modes WHERE id=?",(self.client,))
        with self.assertRaisesRegex(ApiError,"forbidden"):
            self.api("check",{})
        self.assertEqual(len(TOOLS),69)
        self.assertTrue(all(scope(op)=="generation."+op[8:] for op in gc.RIGHTS))

    def test_owner_isolation(self):
        self.assertEqual(self.api("check",{},self.other_key)["tickets"],[])
        self.assertEqual(self.api("status",dict(ticket=self.ticket),self.other_key)["reason"],"not_granted")
        self.assertEqual(self.api("check",{})["tickets"][0]["ticket"],self.ticket)

    def test_unmanaged(self):
        self.assertEqual(self.api("run",self.run)["reason"],"not_managed")
        self.assertEqual(self.api("check",dict(ticket=self.ticket))["reason"],"not_managed")
        self.assertEqual(self.api("free",dict(ticket=self.ticket))["reason"],"not_finished")

    def test_no_extra_parameters_or_files(self):
        for bad in [dict(path="../img"),dict(budget=5),dict(ticket="."*32),dict(parameters=dict(color=True)),
                    dict(parameters=dict(color=-1)),dict(parameters=dict(seed=1,colors=7)),dict(parameters=[])]:
            with self.assertRaisesRegex(ApiError,"bad_parameters"):
                self.api("run",dict(self.run,**bad))
        self.assertFalse(gc.valid("comfyui_choose",dict(ticket=self.ticket,index=True,set_id="a"*64)))
        self.assertFalse(gc.valid("comfyui_input",dict(ticket=self.ticket,url="http://example.com")))

    def test_approval_bound_to_request(self):
        self.run["ticket"] = self.r.register(self.client,"solid","confirm")
        rid = uid()
        with self.assertRaisesRegex(ApiError,"approval_required"):
            self.api("run",self.run,rid=rid)
        self.assertTrue(self.h.decide(self.client,rid,True))
        with self.assertRaisesRegex(ApiError,"request_conflict"):
            self.api("run",dict(self.run,parameters=dict(color=2)),rid=rid)
        self.assertEqual(self.api("run",self.run,rid=rid)["reason"],"not_managed")

    def test_permission_overrides_delegation(self):
        ticket = self.r.register(self.client,"solid","delegate")
        self.h.change(self.client,"permissions",dict(self.full,**{"generation.run":"ask"}))
        with self.assertRaisesRegex(ApiError,"approval_required"):
            self.api("run",dict(self.run,ticket=ticket))
        self.h.change(self.client,"permissions",{})
        self.assertFalse(self.h.pending())
        with self.assertRaisesRegex(ApiError,"forbidden"):
            self.api("run",dict(self.run,ticket=ticket))

    def test_revoke_during_check(self):
        def revoked(_server,*args):
            self.h.change(self.client,"revoke")
        with patch.object(LiveServer,"check",revoked):
            with self.assertRaisesRegex(ApiError,"invalid_key"):
                self.api("check",dict(ticket=self.ticket))
        self.assertFalse(self.r.list(self.client))

    def test_reopen_and_rotate(self):
        self.h.close()
        self.h = Hub(self.root/"private",self.snap)
        self.h.set_online(True)
        self.assertEqual(self.api("check",{})["tickets"][0]["ticket"],self.ticket)
        key = self.h.change(self.client,"rotate")
        self.assertFalse(self.api("check",{},key)["tickets"])

    def test_lost_response_and_replay(self):
        with patch.object(LiveServer,"check",return_value="0.48.0"), \
             patch.object(LiveServer,"request",side_effect=TimeoutError()) as send, \
             patch.object(LiveServer,"locate",return_value=("unconfirmed",None)):
            self.assertEqual(self.api("run",self.run)["reason"],"unconfirmed")
            self.assertEqual(self.api("run",self.run)["first"]["state"],"unconfirmed")
            self.assertEqual(self.api("run",dict(self.run,parameters=dict(color=1)))["reason"],"already_reserved")
            self.assertEqual(send.call_count,1)

    def test_media_recipe_and_response(self):
        doc,graph = template(TEMPLATES,"media")
        out = bind(doc,graph,dict(seed=55),"nd-abc","nd-123.wav")
        self.assertEqual(out["3"]["inputs"]["audio"],"nd-123.wav")
        self.assertEqual(out["5"]["inputs"]["filename_prefix"],"nd-abc-5")
        for mime,kind in [("video/mp4","resource"),("audio/flac","audio"),("image/png","image")]:
            with patch("nd_mcp.Bridge") as bridge:
                bridge.call.return_value=dict(file=dict(mime=mime,sha256="a"*64),base64="YWJj")
                res = Session(bridge).call_tool("comfyui_result",{})
                self.assertEqual(res["content"][1]["type"],kind)
                self.assertNotIn("base64",json.loads(res["content"][0]["text"]))

    def test_no_unsupported_graph_or_bad_input(self):
        for name in ("reference","variants","arbitrary","enlarge"):
            with self.assertRaises(Refused):
                self.r.register(self.client,name,"generate",b"bad")
        self.assertEqual(len(self.r.list(self.client)),1)

    def test_removed_ticket_and_expiry(self):
        self.r.remove(self.client,self.ticket)
        self.assertFalse((self.r.folder/self.ticket).exists())
        self.assertEqual(self.api("run",self.run)["reason"],"not_granted")
        ticket = self.r.register(self.client,"media","delegate")
        with self.h.db:
            self.h.db.execute("UPDATE generation_tickets SET expires=0")
        self.assertFalse(self.r.list(self.client))
        self.assertEqual(self.api("input",dict(ticket=ticket))["reason"],"not_granted")

    def test_finished_between_history_and_queue(self):
        from nd_graphs import digest
        graph = template(TEMPLATES,"solid")[1]
        job = dict(prompt_id="abc",marker="marker",payload=digest(graph))
        item = [0,"abc",graph,dict(client_id="marker")]
        done = dict(prompt=item,status=dict(completed=True,status_str="success",messages=[]))
        server = LiveServer(self.snap,lambda:None)
        self.addCleanup(server.http.close)
        empty = dict(queue_pending=[],queue_running=[])
        with patch.object(server,"request",side_effect=[{},empty,dict(abc=done)]) as get:
            self.assertEqual(server.locate(job),("finished",done))
            self.assertEqual([c.args[0] for c in get.call_args_list],["/history/abc","/queue","/history/abc"])
        with patch.object(server,"request",side_effect=[{},empty,{}]):
            self.assertEqual(server.locate(job),("unconfirmed",None))
        item[3]["client_id"]="other"
        with patch.object(server,"request",side_effect=[{},empty,dict(abc=done)]):
            with self.assertRaisesRegex(Refused,"ambiguous_owner"):
                server.locate(job)

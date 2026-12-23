# SPDX-License-Identifier: GPL-3.0-or-later
"""MOSS: compare executable fields, preserve legacy assignments and their accounting."""
from copy import deepcopy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from nd_api import Hub, Snapshot, Target, uid, build_id, SCOPES
from nd_graph_run import Managed
from nd_graphs import Refused, digest, canonical
from nd_inspection import LocalState
import nd_ndui as nd


def fixture(kind="LoraLoaderModelOnly", field="lora_name"):
    graph = {"165:10024":dict(class_type=kind, inputs={field:"pick.pt"})}
    schema = dict(input=dict(required={field:[["other.pt","pick.pt"]]}),output=["MODEL"],output_node=False)
    return graph, {kind:schema}


class Preflight(unittest.TestCase):
    def setUp(self):
        self.graph, self.info = fixture()
        self.server=Managed(None,None)
        self.addCleanup(self.server.http.close)
        self.server.request=lambda url:self.info if url=="/object_info" else {"system":{"comfyui_version":"0.49.3"}}
        self.doc=dict(source="nd-moss",comfy="0.48.0")
        self.check()
        self.server.expected_schema = self.server.schema
        self.server.expected_fields = self.server.schema_fields
        self.schema=self.info["LoraLoaderModelOnly"]
        self.choices=self.schema["input"]["required"]["lora_name"][0]

    def check(self):
        return self.server.check(self.doc,self.graph)

    def test_filename_catalog_delta(self):
        self.choices.reverse()
        self.check()
        self.choices.append("new.pt")
        self.check()
        self.choices.remove("other.pt")
        self.check()
        self.assertNotIn("pick.pt", canonical(self.server.schema_fields))

    def test_removed_selection(self):
        self.choices.remove("pick.pt")
        with self.assertRaisesRegex(Refused,"invalid_choice_165:10024.lora_name"):
            self.check()

    def test_optional_unused_inputs_and_required_changes(self):
        self.schema["input"]["optional"] = {"unused":["BOOLEAN"]}
        self.check()
        self.schema["input"]["required"]["new_widget"] = ["BOOLEAN"]
        with self.assertRaisesRegex(Refused,"schema_changed_165:10024.new_widget"):
            self.check()

    def test_output_diagnostics(self):
        self.schema["output"]=["LATENT"]
        with self.assertRaisesRegex(Refused,"schema_changed_165:10024.output"):
            self.check()

    def test_indexed_and_unknown_combos_stay_strict(self):
        for kind,field in (("CustomWidget","option"),("CustomCombo","choice")):
            graph,info=fixture(kind, field)
            if kind=="CustomCombo":
                # CustomCombo supplies its own choice; check a separate order-sensitive widget.
                graph["165:10024"]["inputs"]["order"]="pick.pt"
                info[kind]["input"]["required"]["order"]=[["other.pt","pick.pt"]]
                field="order"
            before=nd.check_live(graph,info)
            info[kind]["input"]["required"][field][0].reverse()
            self.assertNotEqual(before,nd.check_live(graph,info))

    def test_combo_options_map(self):
        graph,info=fixture("CLIPLoader","clip_name")
        desc=["COMBO",dict(options=["pick.pt","a.pt"],default="pick.pt")]
        info["CLIPLoader"]["input"]["required"]["clip_name"]=desc
        before=nd.check_live(graph,info)
        desc[1].update(options=["x.pt","pick.pt"],default="x.pt")
        self.assertEqual(before, nd.check_live(graph,info))
        desc[1]["multiple"]=True
        self.assertNotEqual(before, nd.check_live(graph,info))

    def test_legacy_matching_and_changed(self):
        self.server.expected_fields=None
        details={}
        nd.check_live(self.graph,self.info,details=details)
        self.server.expected_schema=details["legacy"]
        self.check()
        self.choices.append("new.pt")
        with self.assertRaisesRegex(Refused,"schema_changed_legacy"):
            self.check()


class OwnerAction(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root=Path(folder.name)
        self.snap=Snapshot(Target(build_id(root),uid()),"test","ready",uid(),root,LocalState(yaml_signature="-"))
        self.h=Hub(root/"hub",self.snap)
        self.addCleanup(self.h.close)
        self.h.set_online(True)
        self.client,_=self.h.create("One",dict.fromkeys(SCOPES,"allow"))
        self.r=self.h.generation
        self.doc=dict(source="nd-moss",comfy="0.48.0",nd_ui=["positive","negative"],
                      controls={"positive":{},"negative":{}},reference=None)
        self.graph,self.info=fixture()
        self.grant=dict(graph="user",mode="confirm",workflow="One.json",budget=6,delegate=False,
                       contract=digest(nd.restrict(self.doc,["positive"])),allowed=["positive"],
                       alternatives={},schema="old")
        self.ticket=self.r._issue(self.client,"user","confirm",None,self.grant)
        for key,fn in [
            ("nd_generation.user.analyze",lambda *_: (self.doc,self.graph)),
            ("nd_generation.LiveServer.request",lambda server,path:
                self.info if path=="/object_info" else {"system":{"comfyui_version":"0.49.3"}})]:
            p=patch(key,fn)
            p.start()
            self.addCleanup(p.stop)

    def test_no_reset_or_permission_change(self):
        before=self.r.list(self.client)
        self.assertNotIn("recheck",before[0])
        self.assertTrue(self.r.list(self.client,owner=True)[0]["recheck"])
        self.assertTrue(self.r.list(self.client,owner=True)[0]["legacy_schema"])
        self.assertNotIn("legacy_schema",before[0])
        record=self.r.journal(self.client,self.ticket)
        self.r.revalidate(self.client,self.ticket)
        grant=self.r.grant(self.client,self.ticket)
        self.assertFalse(self.r.list(self.client,owner=True)[0]["legacy_schema"])
        self.assertEqual(set(grant)-self.grant.keys(),{"schema_fields"})
        self.assertNotEqual(grant["schema"],"old")
        self.assertEqual(dict(grant,schema="old",schema_fields=None),dict(self.grant,schema_fields=None))
        self.assertEqual(self.r.list(self.client),before)
        self.assertEqual(self.r.journal(self.client,self.ticket),record)
        self.r.revalidate(self.client,self.ticket)
        self.info["LoraLoaderModelOnly"]["output"]=["LATENT"]
        with self.assertRaisesRegex(Refused,"schema_changed"):
            self.r.revalidate(self.client,self.ticket)
        self.assertEqual(grant,self.r.grant(self.client,self.ticket))

    def test_contract_change_is_not_approvable(self):
        self.doc["controls"]["positive"]["new"]=True
        with self.assertRaisesRegex(Refused,"contract_changed"):
            self.r.revalidate(self.client,self.ticket)
        self.assertEqual(self.grant,self.r.grant(self.client,self.ticket))

    def test_expired_or_wrong_client(self):
        with self.assertRaisesRegex(Refused,"not_granted"):
            self.r.revalidate(uid(),self.ticket)
        with self.h.db:
            self.h.db.execute("UPDATE generation_tickets SET expires=1 WHERE ticket=?",(self.ticket,))
        with self.assertRaisesRegex(Refused,"not_granted"):
            self.r.revalidate(self.client,self.ticket)

    def test_process_changed_before_worker_began(self):
        with self.assertRaisesRegex(Refused,"runtime_changed"):
            self.r.revalidate(self.client,self.ticket,expected_runtime=(self.snap.target,uid()))
        self.assertEqual(self.grant,self.r.grant(self.client,self.ticket))

    def test_process_changed_during_check(self):
        from dataclasses import replace
        def switch(*_):
            self.h.publish(replace(self.snap, process_id=uid()))
            return self.doc,self.graph
        with patch("nd_generation.user.analyze",switch),self.assertRaisesRegex(Refused,"runtime_changed"):
            self.r.revalidate(self.client,self.ticket,expected_runtime=(self.snap.target,self.snap.process_id))
        self.assertEqual(self.grant,self.r.grant(self.client,self.ticket))

    def test_revoked_during_check(self):
        def revoke(*_):
            self.r.remove(self.client,self.ticket)
            return self.doc,self.graph
        with patch("nd_generation.user.analyze",revoke),self.assertRaises(Refused):
            self.r.revalidate(self.client,self.ticket)
        self.assertEqual(self.r.list(self.client),[])

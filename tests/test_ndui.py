# SPDX-License-Identifier: GPL-3.0-or-later
"""Small synthetic fixtures only. Owner workflows and prompts never ship."""
import copy
import io
import json
import unittest
from unittest.mock import Mock

from PIL import Image, PngImagePlugin

from nd_generation import LiveAssignment
from nd_graph_run import Managed
from nd_graphs import Refused, digest
import nd_ndui as nd


def ui():
    sub = dict(id="group", inputs=[dict(name="value")], outputs=[{}],
               nodes=[dict(id=1, type="INTConstant", widgets_values=[0],
                           inputs=[dict(name="value",link=1)], outputs=[{}])],
               links=[[1,-10,0,1,0],[2,1,0,-20,0]])
    return dict(version=0.4, definitions=dict(subgraphs=[sub]), nodes=[
        dict(id=1,type="group",widgets_values=[7],outputs=[{}]),
        dict(id=2,type="group",widgets_values=[9],outputs=[{}]),
        dict(id=3,type="PrimitiveInt",inputs=[dict(name="value",link=3)])],links=[[3,2,0,3,0]])


class Expansion(unittest.TestCase):
    def test_scoped_instances_and_proxy(self):
        a = nd.expand(ui())
        self.assertEqual(a["1:1"]["inputs"]["value"],7)
        self.assertEqual(a["2:1"]["inputs"]["value"],9)
        self.assertEqual(a["3"]["inputs"]["value"],["2:1",0])

    def test_duplicate_ids(self):
        for part in ("nodes","links"):
            w = ui()
            w[part].append(w[part][0])
            with self.assertRaises(Refused):
                nd.expand(w)

    def test_duplicate_group(self):
        w = ui()
        defs = w["definitions"]["subgraphs"]
        defs.append(defs[0])
        with self.assertRaisesRegex(Refused,"duplicate_group"):
            nd.expand(w)

    def test_recursive(self):
        w = ui()
        w["definitions"]["subgraphs"][0]["nodes"][0]["type"]="group"
        with self.assertRaisesRegex(Refused,"recursive_group"):
            nd.expand(w)

    def test_bound_counts_instances(self):
        w = ui()
        w["nodes"].extend(dict(id=i,type="group",widgets_values=[7]) for i in range(10,300))
        with self.assertRaisesRegex(Refused,"expansion_limit"):
            nd.expand(w)

    def test_unknown_class(self):
        w = ui()
        w["nodes"][2]["type"]="UntrustedCustomTool"
        with self.assertRaisesRegex(Refused,"unsupported_node_3"):
            nd.expand(w)

    def test_bad_port(self):
        w = ui()
        w["links"][0][2]=5
        with self.assertRaisesRegex(Refused,"invalid_link"):
            nd.expand(w)

    def test_cycle_after_expansion(self):
        g = nd.expand(ui())
        g["2:1"]["inputs"]["value"]=["3",0]
        with self.assertRaisesRegex(Refused,"cyclic"):
            nd.topology(g)

    def test_topology_only_authorizes_wiring(self):
        a = nd.expand(ui())
        b = copy.deepcopy(a)
        b["1:1"]["inputs"]["value"]=5
        self.assertEqual(nd.topology(a),nd.topology(b))
        self.assertNotEqual(digest(a),digest(b))
        b["3"]["inputs"]["value"]=["1:1",0]
        self.assertNotEqual(nd.topology(a),nd.topology(b))


class Preflight(unittest.TestCase):
    def setUp(self):
        self.graph = {"1":dict(class_type="INTConstant",inputs=dict(value=7))}
        self.info = dict(INTConstant=dict(input=dict(required=dict(value=["INT",dict(min=0,max=12)])),
                                         output=["INT"],output_node=False))

    def test_changed_schema(self):
        server = Managed(None,None)
        server.request = lambda path: self.info if path=="/object_info" else {"system":{"comfyui_version":"0.49.3"}}
        doc = dict(source="nd-moss",comfy="0.48.0")
        server.check(doc,self.graph)
        server.expected_schema=server.schema
        self.info["INTConstant"]["output"]=["FLOAT"]
        with self.assertRaisesRegex(Refused,"schema_changed"):
            server.check(doc,self.graph)

    def test_malformed_server_schema(self):
        for info in (None, [], {key: {"input": 42} for key in self.info}):
            with self.assertRaisesRegex(Refused, "schema_changed|output_changed"):
                nd.check_live(self.graph,info)

    def test_missing_class(self):
        with self.assertRaisesRegex(Refused,"missing_component"):
            nd.check_live(self.graph,{})

    def test_output_change(self):
        self.info["INTConstant"]["output_node"]=True
        with self.assertRaisesRegex(Refused,"output_changed"):
            nd.check_live(self.graph,self.info)

    def test_dynamic_limits(self):
        spec = ["COMFY_AUTOGROW_V3",dict(template=dict(prefix="v",min=1,max=2,input=dict(required={"v":["INT"]})))]
        obj = dict(input=dict(required=dict(values=spec)))
        nd.fields_for("ComfyAndNode",obj,{"values.v0":["1",0]})
        for args in ({},{"values.v3":["1",0]}):
            with self.assertRaises(Refused):
                nd.fields_for("ComfyAndNode",obj,args)

    def test_type_bounds(self):
        for value in (True,13,-1):
            self.graph["1"]["inputs"]["value"]=value
            with self.assertRaisesRegex(Refused,"invalid_number"):
                nd.check_live(self.graph,self.info)

    def test_output_identity_and_batch(self):
        client = Mock()
        client.persist.side_effect=lambda data,info:info
        job = dict(payload=digest(self.graph),prefix="nd-ab",output=dict(batch=4,width=32,height=32))
        preview = dict(type="temp",subfolder="",width=32,height=32)
        outputs = dict(nd_batch=[preview]*4,nd_mode=[False])
        stream = io.BytesIO()
        meta = PngImagePlugin.PngInfo()
        self.graph["1"]["is_changed"]=[True]
        meta.add_text("prompt",json.dumps(self.graph))
        Image.new("RGB",(32,32)).save(stream,"PNG",pnginfo=meta)
        import tempfile,nd_transfer
        from pathlib import Path
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        client.server.root=Path(tmp.name)
        client.vault=lambda:nd_transfer.Vault(client.server.root)
        job["prompt_id"]="test"
        output=client.server.root/"ComfyUI/output"
        output.mkdir(parents=True)
        for n in range(1,5):
            (output/f"nd-ab-7_{n:05}_.png").write_bytes(stream.getvalue())
        self.assertEqual(len(list(LiveAssignment.nd_files(client,job,"7",outputs))),4)
        with client.vault() as vault:
            self.assertEqual(vault.manifest({})["files"][-1]["name"],"nd-ab-7_00004_.png")
        job["payload"]=digest({})
        with self.assertRaisesRegex(Refused,"changed_metadata"):
            list(LiveAssignment.nd_files(client,job,"7",outputs))
        outputs["nd_batch"].pop()
        with self.assertRaisesRegex(Refused,"wrong_count"):
            list(LiveAssignment.nd_files(client,job,"7",outputs))


    def test_owner_can_lock_all_or_some_fields(self):
        import nd_user_graph
        doc = dict(source="nd-moss",reference=None,controls={"seed":dict(node="1",input="value",type="integer")},
                   nd_ui=["seed"],output=dict(nodes=[]))
        closed = nd.restrict(doc,[])
        self.assertEqual(closed["nd_ui"],[])
        self.assertEqual(nd_user_graph.bind(closed,self.graph,{},"nd-test",None),self.graph)
        with self.assertRaisesRegex(Refused,"invalid_parameters"):
            nd_user_graph.bind(closed,self.graph,{"seed":8},"nd-test",None)
        with self.assertRaisesRegex(Refused,"invalid_parameters"):
            nd.restrict(doc,["model"])
        self.assertEqual(nd.restrict(doc,["seed"]),doc)

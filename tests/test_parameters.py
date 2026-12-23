# SPDX-License-Identifier: GPL-3.0-or-later
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import nd_api as api
import nd_catalog_contract as catalog
from nd_graph_view import Graph, Invalid
from nd_parameters import parameters, Resolver, preview


def definition(**spec):
    return {"input":{"required":spec}}


class ParameterTests(unittest.TestCase):
    def setUp(self):
        self.obj={"New":definition(count=["INT",{"min":0,"max":12}],amount=["FLOAT"],
                                    enabled=["BOOLEAN"],title=["STRING"],style=[["Blue","Red"]])}
        self.node=dict(id=1,type="New",widgets_values=[9,0.25,True,"PRIVATE","Red"])
        self.raw=dict(nodes=[self.node],links=[])

    def inspect(self,node="1",private=False,live=None,**kwargs):
        before=deepcopy(self.raw)
        with patch("nd_parameters.schemas",return_value=self.obj):
            result=list(parameters(None,self.raw,Graph(self.raw),dict(node=node,**kwargs),private,live or {}))
        self.assertEqual(before,self.raw)
        return result

    def test_no_adapter(self):
        rows=self.inspect()
        self.assertEqual([r["type"] for r in rows],["integer","number","boolean","string","enum"])
        self.assertTrue(all(x["status"]=="resolved" for x in rows))
        for secret in ("PRIVATE","Red","Blue"):
            self.assertNotIn(secret,str(rows))
        self.assertEqual(self.inspect(private=True,parameter="style")[2]["value"],"Red")
        self.assertTrue(self.inspect(private=True,parameter="style",proposed='"Blue"')[0]["changed"])
        for key,value,issue in [("style",'"Green"',"invalid_choice"),("count","true","invalid_type"),("count","13","out_of_range")]:
            with self.assertRaisesRegex(Invalid,issue):
                self.inspect(private=True,parameter=key,proposed=value)

    def test_missing_class_disconnected_and_opaque(self):
        self.obj={}
        self.assertEqual(self.inspect()[0]["reason"],"missing_node")
        self.obj=None
        self.assertEqual(self.inspect()[0]["reason"],"server_unavailable")
        self.obj={"New":definition(data=["MY_BLOB"])}
        self.node["widgets_values_named"]={"data":{"x":12}}
        self.assertEqual(self.inspect()[0]["reason"],"opaque_widget")

    def test_json_extension_declared_by_author(self):
        self.obj={"New":definition(data=["STRING"])}
        self.node["widgets_values"]=['{"layers":[{"angle":40,"note":"PRIVATE"}]}']
        self.assertEqual(self.inspect()[0]["reason"],"opaque_widget")
        fields=[dict(path=["layers",0,"angle"],name="rotate",type="INT",min=0,max=359)]
        self.node["properties"]=dict(nd_parameters=dict(data=fields))
        self.assertEqual(self.inspect()[0]["value"],40)
        r=Resolver(Graph(self.raw),self.raw,self.obj,{})
        source=next(r.describe("1"))
        self.assertEqual(preview(source,90),{"layers":[{"angle":90,"note":"PRIVATE"}]})
        with self.assertRaisesRegex(Invalid,"out_of_range"):
            preview(source,512)
        self.obj["New"]=definition(data=["NONSTANDARD",dict(nd_parameters=fields)])
        self.assertEqual(self.inspect()[0]["type"],"integer")
        fields.append(deepcopy(fields[0]))
        self.assertEqual(self.inspect()[0]["reason"],"ambiguous_binding")

    def test_hidden_socket_and_conflict(self):
        self.obj={"New":{"input":{"hidden":{"private_name":["STRING"]}}}}
        self.assertEqual(self.inspect()[0]["reason"],"hidden_input")
        self.obj={"New":definition(value=["INT"])}
        self.node.update(widgets_values=[1],widgets_values_named={"value":2})
        self.assertEqual(self.inspect()[0]["reason"],"ambiguous_widget")

    def test_ui_or_native(self):
        self.node["widgets_values"].append("unknown")
        self.assertEqual(self.inspect()[0]["reason"],"ambiguous_widget")
        self.node["widgets_values_named"]={"count":2}
        live={"widgets":{"1":[dict(name="count",value=4)]}}
        self.assertEqual(self.inspect(live=live)[0]["value"],4)
        live["output"]={"1":{"class_type":"New","inputs":{"count":6}}}
        row=self.inspect(live=live)[0]
        self.assertEqual((row["via"],row["value"]),("editor",6))
        live["widgets"]["1"][0]["hidden"]=True
        self.assertEqual(self.inspect(live=live)[0]["reason"],"hidden_widget")

    def test_nd_ui_duplicate_source(self):
        self.node["properties"]={"nd_ui_src":{"uid":"u"}}
        widget={"id":"w","slots":{"select":{"src":"u","name":"count"}}}
        self.raw["extra"]={"nd_ui":{"widgets":[widget]}}
        self.assertEqual(self.inspect()[0]["nd_ui"],["w"])
        widget["hidden"]=True
        self.assertEqual(self.inspect()[0]["reason"],"hidden_widget")
        widget["hidden"]=False
        self.raw["nodes"].append(dict(self.node,id=2))
        self.assertEqual(self.inspect()[0]["reason"],"ambiguous_nd_ui")

    def test_api_links_and_ambiguity(self):
        self.obj={"A":definition(value=["INT"]),"B":definition(width=["INT"])}
        self.raw={"1":dict(class_type="A",inputs=dict(value=5)),"2":dict(class_type="B",inputs=dict(width=["1",0]))}
        result=self.inspect("2",private=True,parameter="width",proposed="7")[0]
        self.assertEqual(result["source"],dict(node="1",parameter="value"))
        self.assertEqual(result["value"],5)
        self.obj["B"]=definition(width=["INT",dict(max=6)])
        with self.assertRaisesRegex(Invalid,"out_of_range"):
            self.inspect("2",private=True,parameter="width",proposed="7")
        self.obj["A"]=definition(value=["INT"],other=["INT"])
        self.raw["1"]["inputs"]["other"]=1
        row=self.inspect("2")[0]
        self.assertEqual(row["reason"],"ambiguous_source")
        self.assertEqual(len(row["candidates"]),2)
        self.assertIn("Ask",row["next_action"])

    def test_switch_and_disabled(self):
        self.node["mode"]=4
        self.assertTrue(self.inspect()[0]["inactive"])
        self.raw={"1":dict(class_type="New",inputs=dict(count=8)),
                  "2":dict(class_type="New",inputs=dict(count=12)),
                  "3":dict(class_type="ComfySwitchNode",inputs=dict(switch=True,on_true=["2",0],on_false=["1",0]))}
        self.assertEqual(self.inspect()[0]["reason"],"inactive_branch")
        self.assertEqual(self.inspect()[0]["gate"],"3.switch")
        self.assertEqual(self.inspect("2")[0]["status"],"resolved")
        self.raw["4"]=dict(class_type="Other",inputs=dict(use=["1",0]))
        self.assertEqual(self.inspect()[0]["status"],"resolved")

    def test_subgraph_instance_source(self):
        self.obj={"Text":definition(value=["STRING"])}
        child=dict(id=5,type="Text",inputs=[dict(name="value",link=8)],widgets_values=[""])
        sub=dict(id="S",inputs=[dict(name="positive",type="STRING",label="Prompt")],
                 nodes=[child],links=[[8,-10,0,5,0]])
        self.raw=dict(nodes=[dict(id=i,type="S",widgets_values=[s]) for i,s in [(1,"A"),(2,"B")]],
                      definitions={"subgraphs":[sub]})
        row=self.inspect("2/5",private=True,parameter="value",proposed='"new"')[0]
        self.assertEqual(row["source"],dict(node="2",parameter="positive"))
        self.assertEqual(row["value"],"B")
        self.assertEqual(self.inspect("1/5",True)[0]["value"],"A")

    def test_resolution_bundle_lora_variants(self):
        self.obj={"NDResolution":definition(state=["STRING"]),"B":definition(size=["INT"]),
                  "NDLoraStack":definition(stack=["STRING"]),"NDVariantPreviewSelector":definition(multi_variant=["BOOLEAN"])}
        state=dict(ratio="2:3",custom="1:1",method="long side",long=1536,multiple=32)
        self.node.update(type="NDResolution",widgets_values=[json.dumps(state)])
        self.assertEqual(self.inspect()[0]["value"],1024)
        self.raw["nodes"].extend([dict(id=2,type="NDUnpack",widgets_values=['["width","height"]']),
                                  dict(id=3,type="B",inputs=[dict(name="size",link=2)])])
        self.raw["links"]=[[1,1,0,2,0],[2,2,1,3,0]]
        result=self.inspect("3",True,parameter="size",proposed="2048")[0]
        self.assertEqual(result["result_size"],[1024,2048])
        with self.assertRaisesRegex(Invalid,"invalid_multiple"):
            self.inspect("3",True,parameter="size",proposed="513")
        self.node.update(type="NDLoraStack",widgets_values=['[{"name":"PRIVATE","sm":1,"sc":1,"on":true,"link":true}]'])
        self.assertNotIn("PRIVATE",str(self.inspect()))
        r=Resolver(Graph(self.raw),self.raw,self.obj,{})
        row=next(x for x in r.describe("1") if x["parameter"]=="stack.0.sm")
        self.assertEqual(preview(row,0.5)[0]["sc"],0.5)
        self.node.update(type="NDVariantPreviewSelector",widgets_values=[True])
        self.assertEqual(self.inspect()[0]["counts"],[1,4])

    def test_preview_requires_text_and_version(self):
        params=dict(node="1",path="A.json",parameters=True,parameter="title",proposed='"PRIVATE"')
        self.assertFalse(catalog.valid("workflow_graph",params))
        self.assertFalse(catalog.valid("workflow_text",params))
        params["version"]="1"*64
        self.assertTrue(catalog.valid("workflow_text",params))
        for bad in ["[]","{}","NaN","null","1e999","bare"]:
            self.assertFalse(catalog.valid("workflow_text",dict(params,proposed=bad)))
        self.assertFalse(catalog.valid("workflow_graph",dict(path="A.json",parameters=True)))

    def test_real_hub_no_text_in_audit_or_approval(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            folder=root/"ComfyUI/user/default/workflows"
            folder.mkdir(parents=True)
            path=folder/"A.json"
            path.write_text(json.dumps(self.raw))
            s=api.Snapshot(api.Target(api.build_id(root),api.uid()),"test",root=root)
            hub=api.Hub(root/"db",s)
            try:
                hub.set_online(True)
                cid,key=hub.create("Test",{"graph.read":"allow","graph.text":"ask"})
                a=dict(node="1",path="A.json",parameters=True)
                version=hub.request(key,api.uid(),s.target,"workflow_graph",a)[1]["data"]["version"]
                a.update(version=version,parameter="title",proposed='"SECRET-NEW"')
                rid=api.uid()
                def read():
                    return hub.request(key,rid,s.target,"workflow_text",a)
                with self.assertRaisesRegex(api.ApiError,"approval_required"):
                    read()
                self.assertNotIn("SECRET-NEW",str(hub.pending()))
                self.assertTrue(hub.decide(cid,rid,True))
                with patch("nd_parameters.schemas",return_value=self.obj):
                    self.assertTrue(read()[1]["data"]["items"][0]["changed"])
                self.assertNotIn("SECRET-NEW",str(list(hub.db.iterdump())))
                self.assertEqual(json.loads(path.read_text()),self.raw)
            finally:
                hub.close()

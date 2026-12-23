# SPDX-License-Identifier: GPL-3.0-or-later
import os
import unittest
from unittest.mock import patch

from nd_graphs import Refused
from nd_loader_values import selector, typed_value
from nd_workflow_edit import transform
from nd_graph_view import Graph
from nd_parameters import parameters
from nd_free_graph import validate_graph


class LoaderValues(unittest.TestCase):
    portable="Family 2/sub/one.safetensors"
    windows=r"Family 2\sub\one.safetensors"

    def test_unique_relative(self):
        self.assertEqual(selector(self.portable,[self.windows]),self.windows)
        self.assertEqual(selector(self.windows,[self.portable]),self.portable)
        self.assertEqual(selector(self.portable),self.portable.replace("/",os.sep))
        self.assertEqual(selector(self.portable,["unrelated/one.safetensors"]),self.portable)
        with self.assertRaisesRegex(Refused,"model_ambiguous"):
            selector(self.portable,[r"Family 2/sub\one.safetensors",self.windows])
        for name in ("../x","C:/model","a//b","/absolute",r"..\x"):
            with self.assertRaisesRegex(Refused,"unsafe_model"):
                selector(name)

    def test_add_set_and_text(self):
        for node,field,i in (("CheckpointLoaderSimple","ckpt_name",0),("UNETLoader","unet_name",0),
                ("CLIPLoader","clip_name",0),("DualCLIPLoader","clip_name2",1),("VAELoader","vae_name",0),
                ("LoraLoader","lora_name",0),("LoraLoaderModelOnly","lora_name",0),
                ("UpscaleModelLoader","model_name",0)):
            with self.subTest(node=node):
                choices=[self.windows,"unrelated.safetensors"]
                info={node:dict(input=dict(required={field:["COMBO",dict(options=choices)]}))}
                add=dict(op="add",type=node,id=1,widgets=["a"]*i+[self.portable])
                doc=transform(None,[add,dict(op="add",type="CLIPTextEncode",id=2,widgets=[self.portable])],lambda:info)
                self.assertEqual(doc["nodes"][0]["widgets_values"][i],self.windows)
                self.assertEqual(doc["nodes"][1]["widgets_values"][0],self.portable)
                self.assertEqual(add["widgets"][i],self.portable)
                choices[0]=self.portable
                update=dict(op="set",id=1,index=i,value=self.windows)
                copy=transform(doc,[update],lambda:info)
                self.assertEqual(copy["nodes"][0]["widgets_values"][i],self.portable)
                with self.assertRaisesRegex(Refused,"model_choice_missing"):
                    transform(doc,[dict(update,value="wrong/one.safetensors")],lambda:info)

    def test_enum_preview(self):
        raw=dict(nodes=[dict(id=1,type="VAELoader",widgets_values=[self.portable])],links=[])
        objects={"VAELoader":dict(input=dict(required=dict(vae_name=[[self.windows]])))}
        a=dict(node="1",parameter="vae_name")
        with patch("nd_parameters.schemas",return_value=objects):
            def read(private,**kw):
                return next(parameters(None,raw,Graph(raw),dict(a,**kw),private,{}))
            self.assertNotIn("loader_name",read(False))
            self.assertEqual(read(True)["loader_name"],self.windows)
            self.assertEqual(read(True,proposed='"'+self.portable+'"')["proposed"],self.windows)

    def test_graph_exact_choice(self):
        graph={"1":dict(class_type="VAELoader",inputs=dict(vae_name=self.portable))}
        objects={"VAELoader":dict(output_node=True,input=dict(required=dict(vae_name=[[self.windows]])))}
        with patch("nd_user_graph.Catalog"),patch("nd_user_graph.model_stamp") as check:
            from pathlib import Path
            validate_graph(graph,"1",objects,Path("."))
            self.assertEqual(graph["1"]["inputs"]["vae_name"],self.windows)
            self.assertEqual(check.call_args.args[2],self.windows)

    def test_float_is_explicit(self):
        self.assertIs(type(typed_value(1,["FLOAT"])),float)
        self.assertIs(type(typed_value(1,["INT"])),int)
        self.assertIs(typed_value(True,["FLOAT"]),True)
        self.assertEqual(typed_value(["2",0],["FLOAT"]),["2",0])
        with self.assertRaisesRegex(Refused,"invalid_number"):
            typed_value(2**53+1,["FLOAT"])

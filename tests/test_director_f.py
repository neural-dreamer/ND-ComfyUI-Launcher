from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock,patch
import nd_free_graph as f
import nd_edit_contract as contract
from nd_workflow_edit import timeline_value


class DirectorF(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.project=self.root/"ComfyUI/output/Project/Test"
        self.project.mkdir(parents=True)
        self.item=dict(prefix="nd-"+"b"*32,manifest={"10932":"Project/Test"})
        self.clip=self.project/(self.item["prefix"]+"-10932_00001.mp4")

    def test_unique(self):
        (self.project/"unrelated.mp4").touch()
        with self.assertRaisesRegex(f.Refused,"missing_output"):
            f.h3_clip(self.root,self.item,"10932")
        self.clip.touch()
        self.assertEqual(f.h3_clip(self.root,self.item,"10932")[2],self.clip.name)
        self.clip.with_name(self.clip.name.replace("00001","00002")).touch()
        with self.assertRaisesRegex(f.Refused,"ambiguous_output"):
            f.h3_clip(self.root,self.item,"10932")

    def test_bad_folder(self):
        self.item["manifest"]["10932"]="../Test"
        with self.assertRaises(f.Refused):
            f.h3_clip(self.root,self.item,"10932")

    def test_pending_not_recovered(self):
        self.clip.touch()
        job=Mock()
        for state in ("queued","running","failed","interrupted","unconfirmed"):
            job.server.locate.return_value=(state,None)
            with self.assertRaisesRegex(f.Refused,"not_finished"):
                f.collect(job,dict(first=self.item),dict(summary=dict(kind=f.H3,output="10932")))

    def test_contract(self):
        op=dict(op="timeline_add",id=10912,ticket="a"*32,file_id="b"*32)
        edit=dict(id="f"*32,path="Director.json",version="e"*64,operations=[op])
        self.assertTrue(contract.valid(dict(edit=edit)))
        self.assertIn("generation.result",contract.scopes(edit))
        op["file_id"]="../movie.mp4"
        self.assertFalse(contract.valid(dict(edit=edit)))

    def test_sequence(self):
        node=dict(id=10912,type="H3Timeline",widgets_values=["Project/Test/first.mp4"])
        clip="Project/Test/"+self.clip.name
        doc=dict(nodes=[node])
        s,added=timeline_value(doc,10912,clip)
        self.assertTrue(added)
        node["widgets_values"]=[s]
        self.assertEqual(timeline_value(doc,10912,clip),(s,False))
        node["widgets_values"]=["unknown format"]
        with self.assertRaises(f.Refused):
            timeline_value(doc,10912,clip)

    def test_absent_link_does_not_shadow_model(self):
        roots=[(self.root/"alias","build",False),(self.project,"yaml",False)]
        name="weights.safetensors"
        (self.project/name).write_bytes(b"weights")
        catalog=Mock()
        catalog.roots.return_value=roots
        with patch.object(f.user.disk,"local",side_effect=[PermissionError("linked"),self.project/name]):
            self.assertTrue(f.user.model_stamp(catalog,"vae",name))

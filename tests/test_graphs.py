import copy
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
import nd_graphs as g


class Contracts(unittest.TestCase):
    folder = Path(__file__).resolve().parents[1]/"examples/automation"

    def test_all_registered(self):
        for name in g.SPECS:
            doc,graph = g.load(self.folder,name)
            self.assertEqual(doc["components"],sorted({n["class_type"] for n in graph.values()}))
            self.assertEqual(doc["output"]["frames"],1)

    def test_seed_sequence(self):
        doc,graph = g.load(self.folder,"variants")
        out = g.bind(doc,graph,dict(seed=2147483644),"prefix","file.png")
        self.assertEqual([out[k]["inputs"]["seed"] for k in ("3","6","9","12")],list(range(2147483644,2147483648)))
        self.assertEqual(out["1"]["inputs"]["image"],"file.png")
        self.assertEqual(g.digest(graph),doc["graph_sha256"])
        self.assertEqual(len(set(out[n]["inputs"]["filename_prefix"] for n in doc["output"]["nodes"])),4)

    def test_bad_seeds_and_fields(self):
        doc,graph = g.load(self.folder,"variants")
        for seed in (True,None,-1,"42",2147483645,9.3):
            with self.assertRaisesRegex(g.Refused,"out_of_range"):
                g.bind(doc,graph,dict(seed=seed),"prefix","in.png")
        for field in ("model_name","strength","filename_prefix","image","class_type"):
            with self.assertRaisesRegex(g.Refused,"invalid_parameters"):
                g.bind(doc,graph,{"seed":2,field:"other"},"prefix","in.png")

    def test_requires_reference(self):
        doc,graph = g.load(self.folder,"reference")
        with self.assertRaisesRegex(g.Refused,"input_required"):
            g.bind(doc,graph,dict(colors=32),"prefix")
        for colors in (3,129):
            with self.assertRaises(g.Refused):
                g.bind(doc,graph,dict(colors=colors),"prefix","file.png")

    def test_real_workflow_binding(self):
        workflow = json.loads((self.folder/"reference.workflow.json").read_text(encoding="utf8"))
        self.assertEqual(g.hints(workflow),[["3","colors"]])
        workflow["nodes"].extend(copy.deepcopy(workflow["nodes"]))
        self.assertEqual(g.hints(workflow),[])
        with self.assertRaises(g.Refused):
            g.executable(workflow)

    def test_frontend_required(self):
        _,graph = g.load(self.folder,"reference")
        capture = dict(status="success",submitted=graph,executed=graph)
        with self.assertRaisesRegex(g.Refused,"frontend_required"):
            g.register("reference",graph,capture,{})
        _,graph = g.load(self.folder,"solid")
        changed = copy.deepcopy(graph)
        changed["1"]["inputs"]["batch_size"] = 2
        for key in ("submitted","executed"):
            capture = dict(status="success",submitted=graph,executed=graph)
            capture[key] = changed
            with self.assertRaisesRegex(g.Refused,"frontend_required"):
                g.register("solid",graph,capture,{})

    def test_manual_mapping(self):
        _,graph = g.load(self.folder,"solid")
        graph["8"]=graph.pop("1")
        graph["2"]["inputs"]["image"][0]="8"
        capture = dict(status="success",submitted=graph,executed=graph)
        doc = g.register_manual(graph,capture,{},source="8",invert="2",output="3",minimum=0,maximum=16000000)
        self.assertEqual(doc["controls"]["color"]["nodes"],["8"])
        self.assertEqual(doc["registration"],"manual")
        graph["8"]["inputs"]["batch_size"]=12
        with self.assertRaises(g.Refused):
            g.register_manual(graph,capture,{},source="8",invert="2",output="3",minimum=0,maximum=16000000)

    def test_graph_mutation(self):
        doc,graph=g.load(self.folder,"solid")
        graph["3"]["inputs"]["filename_prefix"]="../unapproved"
        with self.assertRaisesRegex(g.Refused,"graph_changed"):
            g.bind(doc,graph,dict(color=123),"test")

    def test_preview_identity(self):
        data={g.sha(bytes([n])):bytes([n]) for n in range(4)}
        rows=[dict(sha256=k) for k in data]
        token=g.digest(rows)
        self.assertEqual(g.verify_set(rows,3,token,data.__getitem__),bytes([2]))
        for index in (True,0,5,"2"):
            with self.assertRaises(g.Refused):
                g.verify_set(rows,index,token,data.__getitem__)
        with self.assertRaises(g.Refused):
            g.verify_set(rows[::-1],3,token,data.__getitem__)
        data[rows[0]["sha256"]]=b"replaced"
        with self.assertRaises(g.Refused):
            g.verify_set(rows,3,token,data.__getitem__)

    def test_unique_owner_tickets(self):
        with tempfile.TemporaryDirectory() as d:
            grant=dict(graph="solid",contract="hash",budget=1)
            a,b=[g.issue(Path(d),client,"instance",grant) for client in ("alice","bob")]
            self.assertNotEqual(a,b)
            db=sqlite3.connect(Path(d)/"jobs.sqlite")
            try:
                owners={t:json.loads(r)["client"] for t,r in db.execute("SELECT ticket,record FROM jobs")}
                self.assertEqual(owners,{a:"alice",b:"bob"})
            finally:
                db.close()

# SPDX-License-Identifier: GPL-3.0-or-later
import os
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch, Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import nd_resolution as r
import nd_ndui as nd
from nd_graphs import Refused
import nd_workflow_downloads as dl

BASE = "https://huggingface.co/owner/weights/resolve/main/"
MISSING = dict(status="missing", pending=False, unavailable=0, matches=[])


def sample():
    return dict(nodes=[
        dict(id=7, type="VAELoader", widgets_values={"vae_name":"a.safetensors"},
             properties=dict(models=[dict(directory="vae",name="a.safetensors",url=BASE+"a.safetensors")])),
        dict(id=8, type="Note", widgets_values=["**vae**\n[b]("+BASE+"b.safetensors)"]),
        dict(id=9, type="VAELoader", mode=2, widgets_values=["c.safetensors"],
             properties=dict(models=[dict(directory="vae",name="c.safetensors",url=BASE+"c.safetensors")]))])


class Sources(unittest.TestCase):
    def test_available_and_default(self):
        rows = r.installation_rows([sample()])
        self.assertEqual([m["role"] for m in rows], ["required","disabled","documentation"])
        self.assertEqual([r.can_offer(m,MISSING) for m in rows], [True,False,False])
        for m in rows:
            m["resolution"]=MISSING
            self.assertIsNone(dl.reason(m,MISSING))
            self.assertEqual(dl.prepare(m)["url"],BASE+m["name"])

    def test_note_alone_is_never_preselected(self):
        w = sample()
        w["nodes"][0].pop("properties")
        w["nodes"][0]["widgets_values"] = ["b.safetensors"]
        row = r.installation_rows([w])[0]
        self.assertEqual(row["role"], "required")
        self.assertFalse(r.can_offer(row,MISSING))
        self.assertIsNone(dl.reason(row,MISSING))

    def test_competing_sources_and_subfolders(self):
        w = sample()
        w["nodes"][1]["widgets_values"][0] += "\n[other]("+BASE.replace("owner","other")+"b.safetensors)"
        w["nodes"][0]["widgets_values"] = ["sub/b.safetensors"]
        row = r.installation_rows([w])[0]
        self.assertEqual(dl.reason(row,MISSING), "choose")
        self.assertEqual(len(dl.options(row)), 2)
        row.update(_chosen=dl.options(row)[1],resolution=MISSING)
        self.assertIn("/other/",dl.prepare(row)["url"])
        self.assertEqual(dl.prepare(row)["name"], "sub/b.safetensors")

    def test_url_policy(self):
        for link in ("file:///C:/a.pt","https://127.0.0.1/a.pt","https://huggingface.co.invalid/a.pt",
                     BASE+"%2e%2e/a.pt", "https://u:p@huggingface.co/path", "http://huggingface.co/test"):
            self.assertIsNone(dl.inspect_link(link))
        self.assertEqual(dl.inspect_link(BASE.replace("resolve","blob")+"a.pt?download=true")[0],BASE+"a.pt")
        self.assertEqual(dl.inspect_link("https://civitai.com/models/234/thing")[1],"page")
        self.assertEqual(dl.inspect_link("https://civitai.com/api/download/models/123")[1],"file")
        civ="https://civitai.com/api/download/models/123"
        variant=dl.inspect_link(civ+"?type=Model&format=SafeTensor&size=pruned&fp=fp16")
        self.assertEqual(variant[1],"file")
        self.assertEqual(variant[0],civ+"?format=SafeTensor&fp=fp16&size=pruned&type=Model")
        self.assertIsNone(dl.inspect_link(civ+"?token=private"))
        self.assertIsNone(dl.inspect_link(civ+"?fp=fp16&fp=fp32"))
        self.assertEqual(dl.inspect_link(BASE+"a.exe")[1],"page")
        row=r.installation_rows([sample()])[0]
        self.assertFalse(dl.valid_target(dict(row,name="../file.pt")))
        self.assertFalse(dl.valid_target(dict(row,folder="custom_nodes")))
        self.assertFalse(dl.valid_target(dict(row,name="model.exe")))

    def test_pending_and_unavailable(self):
        row = r.installation_rows([sample()])[0]
        self.assertEqual(dl.reason(row,dict(MISSING,pending=True)),"pending")
        self.assertEqual(dl.reason(row,dict(MISSING,status="unavailable")),"destination")
        self.assertEqual(dl.reason(row,dict(MISSING,status="found")),"existing")
        row["_destination"]="explicit"
        self.assertIsNone(dl.reason(row,dict(MISSING,status="unavailable")))
        self.assertFalse(dl.prepare(dict(row,resolution=dict(MISSING,status="found")))["replace"])

    def test_broken_group_does_not_disable_independent_loader(self):
        w = sample()
        w["version"]=.4
        w["nodes"].extend([dict(id=44,type="group"),dict(id=49,type="VHS_VideoCombine",widgets_values={"rate": 12})])
        w["definitions"]=dict(subgraphs=[dict(id="group", inputs=[], outputs=[{}],
            nodes=[dict(id=81,type="UNETLoader",widgets_values=["sub.safetensors"],outputs=[{}])],
            links=[[1,81,0,-20,1]])])
        rows = {m["name"]:m for m in r.installation_rows([w])}
        self.assertEqual(rows["a.safetensors"]["role"],"required")
        self.assertEqual(rows["sub.safetensors"]["reasons"][0]["node"],"44:81")
        self.assertEqual(rows["sub.safetensors"]["role"],"uncertain")
        with self.assertRaises(Refused):
            nd.expand(w)

    def test_queue_in_offscreen_window(self):
        result = subprocess.run([sys.executable, "-B", __file__, "--qt"],
            env=dict(os.environ,QT_QPA_PLATFORM="offscreen", PYTHONUTF8="1"),
            capture_output=True, encoding="utf8", errors="replace", timeout=65)
        self.assertEqual(result.returncode,0,result.stderr+result.stdout)


def exercise(w,root,lang="ru",report=None):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication, QWidget, QComboBox, QLineEdit, QSpinBox, QMessageBox
    import nd_launcher as L
    from nd_api import Snapshot,Target,build_id,uid
    L.set_lang(lang)
    L.apply_theme(L.DEFAULT_THEME)
    class Host(QWidget):
        _plan_models = L.MainWindow._plan_models
        _queue_workflow_models = L.MainWindow._queue_workflow_models
        _dl_steps = L.MainWindow._dl_steps
        _dl_step = L.MainWindow._dl_step
        _render_dl_queue = L.MainWindow._render_dl_queue
        def _service_busy(self): return False
        def update_controls(self): pass
    win=Host()
    win.cfg={}
    win.root=root
    win.comfy=root/"ComfyUI"
    win.comfy.mkdir(exist_ok=True)
    win.python_exe=sys.executable
    win.workflows_dir=win.comfy/"user/default/workflows"
    target=Target(build_id(root),uid())
    win.api=SimpleNamespace(snapshot=lambda:Snapshot(target,"test",root=root))
    win.operations=SimpleNamespace(target=target)
    win.console=Mock()
    win.dl_queue=[]
    win.dl_paused=True
    win.dl_roots=[]
    win._browser_reservations={}
    win.cb_dl_root=QComboBox()
    win.cb_dl_root.addItem("Auto","@auto")
    win.cb_dl_folder=QComboBox()
    win.edit_hf_token=QLineEdit()
    win.edit_civ_token=QLineEdit()
    win.spin_conn=QSpinBox()
    bundle=L.wfi.Bundle()
    bundle.workflows.append(dict(rel="test.json",raw=b"{}",data=w,api=False))
    models=r.installation_rows([w])
    cat=r.Catalog(win.comfy)
    for m in models:
        m["resolution"]=cat.lookup(m)
    with patch.object(L.WorkflowInstallDialog,"_start_analysis"):
        dlg=L.WorkflowInstallDialog(win,bundle)
        dlg._on_analyzed((dict(packages=[],unknown_types=[],extra_notes=[]),models,[]),None)
        dlg.resize(1160,860)
        dlg.show()
        for i in range(3): QApplication.processEvents()
        choices=sum(bool(it.flags() & Qt.ItemIsUserCheckable) for it,m,_ in dlg.model_rows)
        assert choices>0
        if not report:
            assert choices==3 and len(dlg._checked_models())==1
        dlg._mark_models("missing")
        checked=dlg._checked_models()
        urls={dl.selected(m)["url"] for it,m,_ in dlg.model_rows if it.flags() & Qt.ItemIsUserCheckable}
        assert len(checked)==len(urls)<=choices
        assert len({dl.selected(m)["url"] for it,m in checked})==len(checked)
        dlg._mark_models("active")
        assert all(m["role"] in dl.ACTIVE for _,m in dlg._checked_models())
        dlg._mark_models("none")
        assert not dlg.send_button.isEnabled()
        item,row=next((it,m) for it,m,_ in dlg.model_rows if m["role"]=="documentation"
                      and it.flags() & Qt.ItemIsUserCheckable)
        item.setCheckState(0,Qt.Checked)
        dlg.tree_models.setCurrentItem(item)
        if not report:
            from PySide6.QtCore import QTimer
            from PySide6.QtWidgets import QDialogButtonBox
            alternate=BASE.replace("owner","mirror")+"b.safetensors"
            def enter_source():
                editor=QApplication.activeModalWidget()
                try:
                    source,folder,target=editor.findChildren(QComboBox)
                    source.setCurrentIndex(source.count()-1)
                    address,name=editor.findChildren(QLineEdit)
                    buttons=editor.findChild(QDialogButtonBox)
                    address.setText("http://invalid.example/b.safetensors")
                    buttons.button(QDialogButtonBox.Ok).click()
                    address.setText(alternate)
                    target.setCurrentIndex(1)
                    buttons.button(QDialogButtonBox.Ok).click()
                finally:
                    if editor.isVisible():editor.reject()
            with patch.object(QMessageBox,"warning") as warning:
                QTimer.singleShot(0,enter_source)
                dlg.source_button.click()
                assert warning.call_count==1
            assert dl.selected(row)["url"]==alternate
            assert Path(row["_destination"])==win.comfy/"models"/"vae"
            assert not dl.prepare(row)["replace"]
        assert dlg.send_button.isEnabled()
        dlg.chk_models.setChecked(False)
        def accept(box):
            yes=next(b for b in box.buttons() if box.buttonRole(b)==QMessageBox.YesRole)
            yes.click()
            return 0
        if report:
            dlg.scroll.ensureWidgetVisible(dlg.send_button)
            for _ in range(3):QApplication.processEvents()
            dlg.grab().save(str(report))
        with patch.object(QMessageBox,"exec",accept), patch.object(QMessageBox,"warning",return_value=None) as warnings:
            dlg._send_selected()
            assert not warnings.called, warnings.call_args
            assert len(win.dl_queue)==1 and win.dl_queue[0]["status"]=="queued"
            job=win.dl_queue[0]
            assert job["f"]["url"]==dl.selected(row)["url"]
            assert job["dest"].is_relative_to(win.comfy) and not job["dest"].exists()
            assert not dlg._checked_models() and not item.flags() & Qt.ItemIsUserCheckable
            dlg._mark_models("missing")
            assert all(m is not row for _,m in dlg._checked_models())
            assert not win.workflows_dir.exists()
            assert not (win.comfy/"custom_nodes").exists()
            print("PASS",lang,"rows",len(models),"can choose",choices,"queued",len(win.dl_queue))
        dlg.reject()
    win.close()


if __name__=="__main__" and "--qt" in sys.argv:
    from PySide6.QtWidgets import QApplication
    app=QApplication([])
    app.setQuitOnLastWindowClosed(False)
    for lang in ("ru","en","zh"):
        with tempfile.TemporaryDirectory() as tmp:
            exercise(sample(),Path(tmp),lang)

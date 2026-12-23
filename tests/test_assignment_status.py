# SPDX-License-Identifier: GPL-3.0-or-later
"""Assignment server state, owner actions, and localised warnings."""
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
import ast
import os
import socket
import subprocess
import sys
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from nd_api import Snapshot, Target, uid
from nd_graphs import Refused
from nd_inspection import LocalState


class AssignmentStatus(unittest.TestCase):
    def setUp(self):
        from nd_api_qt import ApiControl
        self.launch = ApiControl.start_for_assignment
        self.target = Target(uid(), uid())
        self.window = Mock(running=False, _runtime_job=None, _restart_pending=False)
        self.control = SimpleNamespace(window=self.window)
        self.window.operations.target = self.target
        self.plan = SimpleNamespace(port=18547, argv=("--disable-auto-launch",))
        self.window.requested_launch.return_value = self.plan

    def test_guard_busy_other_build_and_lan(self):
        with self.assertRaisesRegex(Refused,"build_changed"):
            self.launch(self.control, Target(uid(),uid()))
        self.window._restart_pending = True
        with self.assertRaisesRegex(Refused,"busy"):
            self.launch(self.control,self.target)
        self.window._restart_pending = False
        self.plan.argv = ("--listen=0.0.0.0",)
        with self.assertRaisesRegex(Refused,"local_only"):
            self.launch(self.control,self.target)
        self.window.operations.start.assert_not_called()

    def test_port_owned_by_another_server(self):
        with socket.socket() as listener:
            listener.bind(("127.0.0.1",0))
            listener.listen()
            self.plan.port = listener.getsockname()[1]
            with self.assertRaisesRegex(Refused,"port_busy"):
                self.launch(self.control,self.target)
            self.assertGreater(listener.fileno(),-1)
        self.window.operations.start.assert_not_called()

    def test_launch_failure_does_not_retry(self):
        self.window.operations.start.return_value = SimpleNamespace(job_id=None,state="busy")
        with patch("nd_runtime_io.available",return_value=True),self.assertRaisesRegex(Refused,"busy"):
            self.launch(self.control,self.target)
        self.window.operations.start.assert_called_once()

    def test_start_is_explicit_and_quiet(self):
        def start(owner, request, *, launch):
            self.assertIs(owner,self.window.operations.owner)
            self.assertEqual(request.target,self.target)
            self.assertIs(launch,self.plan)
            job = SimpleNamespace(job_id=uid(),state="starting")
            self.window._runtime_job = job
            return job
        self.window.operations.start.side_effect = start
        with patch("nd_runtime_io.available",return_value=True):
            self.launch(self.control,self.target)
            with self.assertRaisesRegex(Refused,"busy"):
                self.launch(self.control,self.target)
        self.window.operations.start.assert_called_once()

    def test_translations(self):
        from nd_i18n import TRANSLATIONS
        folder=Path(__file__).resolve().parents[1]
        for name in ("nd_generation_qt.py","nd_user_graph_qt.py"):
            for node in ast.walk(ast.parse((folder/name).read_text(encoding="utf8"))):
                if isinstance(node,ast.Constant) and isinstance(node.value,str) and any("А"<=x<="я" for x in node.value):
                    for language in ("en","zh"):
                        self.assertTrue(TRANSLATIONS[language].get(node.value),node.value)

    def test_offscreen_dialog(self):
        proc = subprocess.run([sys.executable,"-B",__file__,"--qt"],
            env=dict(os.environ,QT_QPA_PLATFORM="offscreen",PYTHONUTF8="1"),
            capture_output=True,encoding="utf8",errors="replace",timeout=50)
        self.assertEqual(proc.returncode,0,proc.stderr+proc.stdout)


def exercise():
    from PySide6.QtWidgets import QApplication,QDialog,QTreeWidget,QLabel,QPushButton,QMessageBox
    from PySide6.QtCore import Qt
    from nd_generation_qt import Tasks
    from nd_user_graph_qt import problem
    from nd_i18n import TRANSLATIONS
    from nd_generation import MODES
    from nd_api_qt import AccessDialog
    app=QApplication([])
    app.setQuitOnLastWindowClosed(False)
    exceptions=[]
    sys.excepthook=lambda t,v,tb: exceptions.append(v)

    for lang in ("ru","en","zh"):
        class Owner(QDialog):
            listener=True
            selected=staticmethod(AccessDialog.selected)
            def t(self,s):
                return TRANSLATIONS.get(lang,{}).get(s,s)
            def button(self,title,handler,*args):
                b=QPushButton(title)
                b.clicked.connect(handler)
                return b
            def tree(self,layout,key,widths,headers):
                tree=QTreeWidget()
                tree.setHeaderLabels(headers)
                layout.addWidget(tree)
                return tree
            def muted(self,text):
                return QLabel(text)

        owner=Owner()
        owner.control=owner
        owner.publish=Mock()
        owner.start_for_assignment=Mock()
        root=Path.cwd()
        target=Target(uid(),uid())
        snap=Snapshot(target,"test",root=root)
        store=Mock()
        store.profiles.return_value={}
        hub=owner.hub=SimpleNamespace(snapshot=snap,generation=store)
        row=dict(ticket=uid(),workflow="Example.json",mode=MODES[0],budget=8,
                 expires=time.time()+1200,recheck=True,legacy_schema=True)
        store.list.return_value=[dict(row),dict(row,ticket=uid(),recheck=False,legacy_schema=False)]
        store.history.return_value=([],False)
        d=Tasks(owner,dict(id=uid(),name="Local"))
        from nd_generation_qt import TestAssignments, LEVELS
        from nd_user_graph_qt import Review
        from nd_generation import TEMPLATES
        import tempfile
        assert not hasattr(d,"mode") and not hasattr(d,"recipe")
        assert d.custom.text()==owner.t("Добавить из каталога…")
        owner.tr=owner.t
        hub.clients=lambda:[dict(id=uid(),name="Old",build=target.build_id,revoked=True),
                            dict(id=uid(),name="Other",build=uid(),revoked=False),
                            dict(id=d.client,name="Local",build=target.build_id,revoked=False)]
        diag=TestAssignments(owner,owner)
        assert diag.client.count()==1 and not diag.register.isEnabled()
        diag.client.setCurrentIndex(0)
        assert diag.register.isEnabled() and diag.recipe.count()==4
        for i in range(4):
            diag.recipe.setCurrentIndex(i)
            assert diag.hint.text()
        diag.recipe.setCurrentIndex(0)
        diag.register.click()
        store.register.assert_called_once_with(d.client,"solid",MODES[0],None)
        store.register.reset_mock()
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp)/"ComfyUI/user/default/workflows"
            folder.mkdir(parents=True)
            (folder/"demo.json").write_bytes((TEMPLATES/"solid.json").read_bytes())
            store.hub.snapshot.root=Path(tmp)
            review=Review(d,LEVELS,"demo.json")
            review.show()
            app.processEvents()
            assert review.profiles.currentIndex()==-1 and review.profiles.count()==4
            assert review.profiles.placeholderText()==owner.t("Выберите пресет доступа…")
            assert not review.delete_preset.isEnabled()
            assert review.details.isHidden()
            review.details_toggle.click()
            assert review.details.isVisible() and "SHA-256" in review.details.toPlainText()
            review.details_toggle.click()
            assert review.details.isHidden()
            import nd_access_qt as aq
            review.profiles.setCurrentIndex(3)
            review.profiles.activated.emit(3)
            assert review.profiles.currentText()==owner.t("Полный доступ к параметрам")
            assert len(aq.policy(review)["keys"])==len(review.fields)
            aq.mark(review, False)
            assert review.profiles.currentIndex()==-1
            assert review.profiles.placeholderText()==owner.t("Свой выбор")
            assert not review.delete_preset.isEnabled()
            aq.mark(review, True)
            store.profile.assert_not_called()
            store.register.assert_not_called()
            assert review.hours.value()==24 and review.budget.value()==1
            assert review.mode.currentData()==MODES[0]
            for invalid in ("", "0", "3.5", "-3", "1e2", "10000000"):
                review.hours.number.setText(invalid)
                assert not review.submit.isEnabled()
            review.hours.number.setText("37")
            review.budget.number.setText("19")
            for hours,runs in ((True,False),(False,True),(True,True),(False,False)):
                review.hours.unlimited.setChecked(hours)
                review.budget.unlimited.setChecked(runs)
                assert review.submit.isEnabled()
                assert review.hours.value()==(None if hours else 37)
                assert review.budget.value()==(None if runs else 19)
                assert review.hours.number.isEnabled()!=hours
                assert review.budget.number.isEnabled()!=runs
            review.submit.click()
            assert store.register.call_args.kwargs["hours"]==37
            assert store.register.call_args.kwargs["budget"]==19
        d.show()
        app.processEvents()
        d.tree.setCurrentItem(d.tree.topLevelItem(0))
        assert d.start.isVisible() and not d.recheck.isEnabled()
        d.revalidate()
        store.revalidate.assert_not_called()
        def state(key,flags=(),pid=100):
            hub.snapshot=Snapshot(target,"test",key,uid(),root,LocalState(pid=pid,port=8188,flags=flags))
            d.update_server()
        owner.start_for_assignment.side_effect=lambda _:state("starting")
        d.start.click()
        d.start_server()
        owner.start_for_assignment.assert_called_once_with(target)
        assert not d.recheck.isEnabled() and not d.start.isVisible()
        assert d.server_label.property("phase")=="pending"
        state("stopped")
        assert d.start_failed and d.start.isEnabled()
        state("ready",pid=None)
        assert not d.recheck.isEnabled()
        state("ready",flags=("--listen",))
        assert not d.recheck.isEnabled() and not d.start.isVisible()
        state("ready")
        assert d.recheck.isEnabled() and d.server_label.property("phase")=="ready"
        assert d.server_hint.text()==owner.t("Старая схема. Нажмите «Проверить схему» и подтвердите сверку.")
        assert owner.selected(d.tree)["ticket"]==row["ticket"]
        d.tree.setCurrentItem(d.tree.topLevelItem(1))
        assert not d.recheck.isEnabled()
        d.tree.setCurrentItem(d.tree.topLevelItem(0))
        with patch.object(QMessageBox,"exec",return_value=QMessageBox.No):
            d.recheck.click()
        store.revalidate.assert_not_called()
        def approve_after_change(box):
            if box.icon()==QMessageBox.Question:
                state("ready")
                return QMessageBox.Yes
            assert box.detailedText()=="runtime_changed"
            return QMessageBox.Ok
        with patch.object(QMessageBox,"exec",approve_after_change):
            d.recheck.click()
        store.revalidate.assert_not_called()
        for code in ("managed_server_required","schema_changed_legacy","runtime_changed","missing_model",
                     "invalid_choice_165:110.clip_name","not_granted","model_paths_changed_restart_required",
                     "port_busy","preflight_failed"):
            def capture(box):
                assert box.detailedText()==code
                assert code not in box.text()
                assert box.text() and box.textFormat()==Qt.PlainText
                if lang!="ru":
                    assert not any("А"<=x<="я" for x in box.text()+box.windowTitle())
                return QMessageBox.Ok
            with patch.object(QMessageBox,"exec",capture):
                problem(d,Refused(code),action="start" if code=="port_busy" else "check")
        state("stopping")
        assert not d.recheck.isEnabled() and not d.start.isVisible()
        state("ready")
        store.history.return_value=([],True)
        d.usage()
        assert not d.recheck.isEnabled()
        store.history.return_value=([],False)
        store.list.return_value[0]["expires"]=time.time()-1
        d.refresh()
        assert not d.recheck.isEnabled()
        owner.listener=False
        owner.publish.reset_mock()
        d.update_server()
        owner.publish.assert_called_once()
        d.reject()
        assert not d.status_timer.isActive() and not d.timer.isActive()
        assert not exceptions,exceptions
        print("PASS",lang)


if __name__=="__main__" and "--qt" in sys.argv:
    exercise()

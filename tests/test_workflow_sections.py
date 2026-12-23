# SPDX-License-Identifier: GPL-3.0-or-later
"""Exercise the actual workflow installer and rich text card in an isolated Qt process."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


class WorkflowSections(unittest.TestCase):
    def test_widgets(self):
        result = subprocess.run([sys.executable, "-B", __file__, "--widgets"],
                                env=dict(os.environ, QT_QPA_PLATFORM="offscreen", PYTHONUTF8="1"),
                                capture_output=True, encoding="utf8", errors="replace", timeout=90)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)


if __name__ == "__main__" and "--widgets" in sys.argv:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from PySide6.QtCore import Qt, QPoint, QCoreApplication, QEvent
    from PySide6.QtWidgets import QApplication, QWidget, QLabel
    from PySide6.QtTest import QTest
    import nd_launcher as L
    from nd_layout_qt import HeightGrip

    app = QApplication([])
    app.setStyle(L.LauncherStyle())
    app.setQuitOnLastWindowClosed(False)

    def flush():
        for _ in range(4):
            app.processEvents()

    def selection_and_labels(root):
        from types import SimpleNamespace
        from PySide6.QtWidgets import QCheckBox, QStyle, QStyleOptionButton

        # Qt caches sizeHint. Start in both states before changing the indicator.
        for initial in (True, False):
            box = QCheckBox(L.tr("Диск сборки") + "  E:")
            box.setChecked(initial)
            box.ensurePolished()
            box.resize(box.sizeHint())
            geometry = []
            for checked in (initial, not initial):
                box.setChecked(checked)
                opt = QStyleOptionButton()
                box.initStyleOption(opt)
                indicator = box.style().subElementRect(QStyle.SE_CheckBoxIndicator, opt, box)
                contents = box.style().subElementRect(QStyle.SE_CheckBoxContents, opt, box)
                assert box.rect().contains(indicator)
                assert contents.width() >= box.fontMetrics().horizontalAdvance(box.text()) - 1
                assert box.width() - contents.right() - 1 >= 8
                geometry.append((indicator, contents))
            assert geometry[0] == geometry[1]
            box.deleteLater()

        path = root / "Graph.JSON"
        path.write_text("{}", encoding="utf8")
        view = L.WorkflowCard()
        class Owner:
            _workflow_path = staticmethod(L.MainWindow._workflow_path)
            _empty_view = L.MainWindow._empty_view
            api = SimpleNamespace(snapshot=lambda: SimpleNamespace(target="test"))
            ndesc = L.NDescIndex()
            _bridge = None
            wf_view = view
            btn_wf_reveal, btn_wf_copy, btn_wf_api = (L.QPushButton() for _ in range(3))

        owner = Owner()
        entry = L.QTreeWidgetItem(["Graph"])
        entry.setData(0, Qt.UserRole, str(path))
        entry.setData(0, Qt.UserRole + 1, path.name)
        with patch.object(L, "run_in_thread") as dispatch:
            L.MainWindow.show_workflow(owner, entry)
            assert owner.btn_wf_api.isEnabled() and owner.btn_wf_copy.isEnabled()
            assert dispatch.call_args.args[1] == ("wf_card", 1, "test")
            for item in (L.QTreeWidgetItem(["folder"]), None):
                L.MainWindow.show_workflow(owner, item)
                assert not owner.btn_wf_api.isEnabled() and not owner.btn_wf_reveal.isEnabled()
            assert dispatch.call_count == 1
        view.deleteLater()

    def exercise(root, lang, theme, count):
        L.set_lang(lang)
        L.apply_theme(theme)
        selection_and_labels(root)
        win = QWidget()
        win.cfg = {}
        win.comfy = root
        win.workflows_dir = root / "workflows"
        bundle = L.wfi.Bundle()
        bundle.workflows.append(dict(rel="Test.json", raw=b"{}", data={}, api=False))
        pkg = dict(repo="local/test", status="install", source="", alternatives=[],
                   ver_kind="semver", ver="1.2.0")
        analysis = dict(packages=[pkg], extra_notes=[], unknown_types=[])
        classes = [dict(name="Example<%d>" % i, status="found", package="Demo",
                        version="2", expected="1", missing=[]) for i in range(count)]
        with patch.object(L.WorkflowInstallDialog, "_start_analysis"), \
             patch.object(L.WorkflowInstallDialog, "_install") as install:
            dlg = L.WorkflowInstallDialog(win, bundle)
            dlg.resize(780, 570)
            dlg._on_analyzed((analysis, [], classes), None)
            dlg.show()
            flush()
            buttons = dlg.findChildren(L.WorkflowSectionButton)
            assert len(buttons) == 1 + bool(count)
            nodes = buttons[0]
            assert nodes.isChecked() and dlg.tree_nodes.isVisible()
            assert nodes.accessibleName() == L.tr("Кастом-ноды")
            item, _, widgets = dlg.pkg_rows[0]
            item.setCheckState(0, Qt.Unchecked)
            widgets["ver_cb"].setCurrentIndex(0)
            dlg.chk_deps.setChecked(False)
            grip = next(g for g in dlg.findChildren(HeightGrip) if g.target == dlg.tree_nodes)
            grip.resize_field(161)
            flush()
            before = dlg.body.minimumSizeHint().height()
            QTest.mouseClick(nodes, Qt.LeftButton)
            flush()
            assert not dlg.tree_nodes.isVisible() and not grip.isVisible()
            assert dlg.body.minimumSizeHint().height() < before - 140
            if count:
                detail = next(w for w in dlg.findChildren(QLabel) if "Example&lt;" in w.text())
                title = buttons[1]
                assert not title.isChecked() and not detail.isVisible()
                assert title.accessibleName() == L.tr("Классы графа")
                QTest.keyClick(title, Qt.Key_Return)
                flush()
                assert detail.isVisible() and not dlg.tree_nodes.isVisible()
                if count > 10:
                    assert dlg.scroll.verticalScrollBar().maximum() > 0
                QTest.keyClick(title, Qt.Key_Enter)
                flush()
                assert not detail.isVisible()
            QTest.keyClick(nodes, Qt.Key_Space)
            flush()
            assert grip.isVisible() and dlg.tree_nodes.height() == 161
            assert item.checkState(0) == Qt.Unchecked
            assert widgets["ver_cb"].currentData() == "pinned" and not dlg.chk_deps.isChecked()
            install.assert_not_called()
            assert dlg.isVisible() and dlg.btn_go.isEnabled()
            dlg.reject()

        view = L.WorkflowCard()
        view.resize(440, 340)
        win.wf_view = view
        card = L.MainWindow.render_entry(win, {"short": "Description"}, "Test.json", classes=classes)
        view.set_entry(*card)
        view.show()
        flush()
        assert "Description" in view.toPlainText() and "Example<" not in view.toPlainText()
        label = L.tr("Классы графа")
        assert (label in view.toPlainText()) == bool(count)
        if count:
            view.setFocus()
            for key in [Qt.Key_Tab, Qt.Key_Return]:
                QTest.keyClick(view, key)
                flush()
            assert f"Example<{count - 1}>" in view.toPlainText()
            QTest.keyClick(view, Qt.Key_Return)
            flush()
            assert "Example<" not in view.toPlainText()
            pt = next(QPoint(22, y) for y in range(view.height())
                      if view.anchorAt(QPoint(22, y)) == "#nd-workflow-classes")
            QTest.mouseClick(view.viewport(), Qt.LeftButton, Qt.NoModifier, pt)
            flush()
            assert "Example<0>" in view.toPlainText()
            assert view.verticalScrollBar().value() == 0
            view.set_entry(*card)
            assert "Example<" not in view.toPlainText()
            view.set_entry("Other")
            assert view.toPlainText() == "Other"
        view.close()
        win.close()
        view.deleteLater()
        win.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        flush()
        print("PASS", lang, theme, count, flush=True)

    with tempfile.TemporaryDirectory() as td:
        for lang, *_ in L.LANGS:
            for theme in L.THEMES:
                exercise(Path(td), lang, theme, 100)
            for n in (0, 1):
                exercise(Path(td), lang, L.DEFAULT_THEME, n)

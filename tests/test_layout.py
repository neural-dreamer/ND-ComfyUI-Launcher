# SPDX-License-Identifier: GPL-3.0-or-later
"""Real header and grip drags in a separate QApplication."""
import os
from pathlib import Path
import subprocess
import sys
import unittest


class LayoutTests(unittest.TestCase):
    def test_offscreen(self):
        result = subprocess.run([sys.executable, "-B", __file__, "--widgets"],
                                env=dict(os.environ, QT_QPA_PLATFORM="offscreen", PYTHONUTF8="1"),
                                capture_output=True, encoding="utf8", errors="replace", timeout=45)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)


if __name__ == "__main__" and "--widgets" in sys.argv:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from PySide6.QtCore import Qt, QPoint
    from PySide6.QtWidgets import (QApplication, QVBoxLayout, QWidget, QTreeWidget, QTreeWidgetItem,
                                   QTableWidget, QHeaderView, QLabel)
    from PySide6.QtTest import QTest
    from nd_layout_qt import columns, adjustable, panes

    app = QApplication([])

    class Owner:
        def __init__(self):
            self.cfg = {}
            self.writes = 0

        def _set_cfg(self, key, value):
            self.cfg[key] = value
            self.writes += 1

    def drag(widget, pos, offset):
        QTest.mouseMove(widget, pos)
        QTest.mousePress(widget, Qt.LeftButton, Qt.NoModifier, pos)
        QTest.mouseMove(widget, pos + offset)
        QTest.mouseRelease(widget, Qt.LeftButton, Qt.NoModifier, pos + offset)
        app.processEvents()

    owner = Owner()
    for view in (QTreeWidget(), QTableWidget(0, 3)):
        if isinstance(view, QTreeWidget):
            view.setHeaderLabels(["Name", "Status", "Details"])
            view.addTopLevelItem(QTreeWidgetItem(["A", "B", "C"]))
        else:
            view.setHorizontalHeaderLabels(["Name", "Status", "Details"])
        key = type(view).__name__
        owner.cfg["ui_layout"] = {"columns." + key: [-100, "a", None]}
        before = owner.writes
        columns(owner, view, key, [140, 100, 100])
        view.resize(640, 240)
        view.show()
        app.processEvents()
        h = view.layout_columns.header
        assert owner.writes == before and not h.stretchLastSection()
        for i in range(h.count()):
            assert h.sectionResizeMode(i) == QHeaderView.Interactive
            size = h.sectionSize(i)
            point = QPoint(h.sectionViewportPosition(i) + size - 1, h.height() // 2)
            drag(h.viewport(), point, QPoint(-23, 0))
            assert h.sectionSize(i) == size - 23
            assert h.length() == h.viewport().width()
        assert owner.writes == before + 3
        saved = owner.cfg["ui_layout"]["columns." + key]
        view.clearContents() if isinstance(view, QTableWidget) else view.clear()
        view.resize(225, 180)
        app.processEvents()
        assert view.horizontalScrollBar().maximum() > 0
        assert saved == [h.sectionSize(i) for i in range(3)]
        view.resize(1100, 220)
        app.processEvents()
        assert h.length() == h.viewport().width()
        assert saved[:-1] == [h.sectionSize(i) for i in range(2)]
        assert owner.writes == before + 3
        view.close()

    owner.cfg["ui_layout"]["columns.backups"] = [180, 260, 190, 95, 110]
    view = QTreeWidget()
    view.setHeaderLabels(["Date", "Name", "Version", "Nodes", "Size"])
    columns(owner, view, "backups", [160, 158, 190, 95, 110], (1,))
    view.resize(1000, 240)
    view.show()
    h = view.header()
    for n in [0, 60, 0]:
        view.clear()
        for j in range(n):
            view.addTopLevelItem(QTreeWidgetItem([str(j)]))
        for _ in range(4):
            app.processEvents()
        assert h.length() == h.viewport().width()
        assert h.sectionSize(4) == h.viewport().width() - 725
    assert owner.cfg["ui_layout"]["columns.backups"] == [180, 260, 190, 95, 110]
    point = QPoint(h.viewport().width() - 1, h.height() // 2)
    QTest.mousePress(h.viewport(), Qt.LeftButton, Qt.NoModifier, point)
    for step in (-60, -30, -70, -10):
        QTest.mouseMove(h.viewport(), point + QPoint(step, 0))
        app.processEvents()
        assert h.length() == h.viewport().width()
        assert h.sectionSize(3) == 95 - step
    QTest.mouseRelease(h.viewport(), Qt.LeftButton, Qt.NoModifier, point + QPoint(-10, 0))
    view.close()

    page = QWidget()
    layout = QVBoxLayout(page)
    box = QTreeWidget()
    box.setFixedHeight(130)
    grip = adjustable(owner, layout, "list", box)
    page.show()
    app.processEvents()
    drag(grip, grip.rect().center(), QPoint(0, 35))
    assert box.height() == 165 and owner.cfg["ui_layout"]["height.list"] == [165]
    QTest.mouseDClick(grip, Qt.LeftButton, Qt.NoModifier, grip.rect().center())
    assert box.height() == 130 and "height.list" not in owner.cfg["ui_layout"]

    # A shrunken list must not push the heading down in a tall window.
    for restored in (False, True):
        outer = QWidget()
        stack = QVBoxLayout(outer)
        panel = QWidget()
        form = QVBoxLayout(panel)
        title = QLabel("Restore points")
        form.addWidget(title)
        field = QTreeWidget()
        field.setMinimumHeight(130)
        note = QLabel("Footer")
        handle = adjustable(owner, form, "compact", field, 1, footer=note)
        stack.addWidget(panel, 1)
        stack.addStretch()
        outer.resize(640, 920)
        outer.show()
        app.processEvents()
        if not restored:
            assert field.height() > 600
            drag(handle, handle.rect().center(), QPoint(0, -1100))
        for _ in range(4):
            app.processEvents()
        assert title.height() == title.sizeHint().height()
        assert field.height() == 88 and panel.height() == panel.sizeHint().height()
        assert field.geometry().bottom() < note.y()
        assert note.geometry().bottom() + 1 == handle.y()
        if restored:
            QTest.mouseDClick(handle, Qt.LeftButton, Qt.NoModifier, handle.rect().center())
            for _ in range(4):
                app.processEvents()
            assert field.height() > 600 and "height.compact" not in owner.cfg["ui_layout"]
        outer.close()

    split = panes(owner, "pair", QWidget(), QWidget(), [2, 1])
    split.resize(320, 400)
    split.show()
    app.processEvents()
    handle = split.handle(1)
    drag(handle, handle.rect().center(), QPoint(0, 30))
    assert owner.cfg["ui_layout"]["panes.pair"] == split.sizes()
    QTest.mouseDClick(handle, Qt.LeftButton, Qt.NoModifier, handle.rect().center())
    assert "panes.pair" not in owner.cfg["ui_layout"]

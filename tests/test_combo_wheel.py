"""Wheel routing needs a QApplication, even when the main suite uses QCoreApplication."""
import os
from pathlib import Path
import subprocess
import sys
import unittest


class WheelRegression(unittest.TestCase):
    def test_offscreen_widgets(self):
        result = subprocess.run([sys.executable, "-B", __file__, "--widgets"],
                                env=dict(os.environ, QT_QPA_PLATFORM="offscreen", PYTHONUTF8="1"),
                                capture_output=True, encoding="utf8", errors="replace", timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)


if __name__ == "__main__" and "--widgets" in sys.argv:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from PySide6.QtCore import Qt, QPoint
    from PySide6.QtTest import QTest, QSignalSpy
    from PySide6.QtWidgets import (QApplication, QComboBox, QScrollArea, QWidget,
                                   QInputDialog, QSpinBox, QDoubleSpinBox, QSlider, QTableWidget)
    import nd_launcher as launcher

    app = QApplication([])
    app.setStyle(launcher.LauncherStyle())
    app.setStyleSheet(launcher.build_qss())

    def wheel(target, angle=-120, pixels=0):
        window = target.window()
        pos = target.mapTo(window, target.rect().center())
        QTest.wheelEvent(window.windowHandle(), pos, QPoint(0, angle), QPoint(0, pixels))
        app.processEvents()

    class Widgets(unittest.TestCase):
        def setUp(self):
            self.area = QScrollArea()
            self.area.resize(390, 200)
            self.addCleanup(self.area.close)
            self.page = QWidget()
            self.page.resize(350, 930)
            self.area.setWidget(self.page)
            self.box = QComboBox(self.page)
            self.box.addItems([str(n) for n in range(80)])
            self.box.setCurrentIndex(32)
            self.box.setGeometry(12, 350, 180, 40)
            self.plain = QWidget(self.page)
            self.plain.setGeometry(210, 350, 90, 40)
            self.area.show()
            app.processEvents()
            self.bar = self.area.verticalScrollBar()
            self.bar.setValue(300)

        def test_closed_matches_neighbor_with_and_without_focus(self):
            changes = QSignalSpy(self.box.currentIndexChanged)
            for focus in (False, True):
                for angle, pixels in ((120, 0), (-120, 0), (15, 3), (-15, -3), (0, 8), (0, -8)):
                    self.bar.setValue(300)
                    for _ in range(2):
                        wheel(self.plain, angle, pixels)
                    expected = self.bar.value()
                    if abs(angle) == 120:
                        self.assertNotEqual(expected, 300)
                    self.bar.setValue(300)
                    self.box.setFocus() if focus else self.box.clearFocus()
                    self.assertEqual(self.box.hasFocus(), focus)
                    for _ in range(2):
                        wheel(self.box, angle, pixels)
                    self.assertEqual(self.bar.value(), expected)
                    self.assertEqual(self.box.currentIndex(), 32)
            self.assertEqual(changes.count(), 0)

        def test_scroll_limits(self):
            for value, angle in ((0, 120), (self.bar.maximum(), -120)):
                self.box.move(12, value+30)
                self.bar.setValue(value)
                wheel(self.box, angle)
                self.assertEqual(self.box.currentIndex(), 32)
                self.assertEqual(self.bar.value(), value)

        def test_popup_scroll_click_and_closed_again(self):
            self.box.showPopup()
            app.processEvents()
            view = self.box.view()
            bar = view.verticalScrollBar()
            before = bar.value()
            wheel(view.viewport())
            self.assertGreater(bar.value(), before)
            self.assertEqual(self.bar.value(), 300)
            idx = self.box.model().index(35, 0)
            view.scrollTo(idx)
            point = view.visualRect(idx).center()
            QTest.mouseClick(view.viewport(), Qt.LeftButton, Qt.NoModifier, point)
            self.assertFalse(view.isVisible())
            self.assertEqual(self.box.currentIndex(), 35)
            wheel(self.box)
            self.assertEqual(self.box.currentIndex(), 35)
            self.assertGreater(self.bar.value(), 300)

        def test_editable_keyboard_and_tab(self):
            self.box.setEditable(True)
            self.box.setFocus()
            self.plain.setFocusPolicy(Qt.TabFocus)
            QTest.keyClick(self.box, Qt.Key_Down)
            self.assertEqual(self.box.currentIndex(), 33)
            self.box.lineEdit().selectAll()
            QTest.keyClicks(self.box.lineEdit(), "draft")
            wheel(self.box.lineEdit())
            self.assertEqual(self.box.currentText(), "draft")
            self.assertGreater(self.bar.value(), 300)
            QTest.keyClick(self.box, Qt.Key_Tab)
            self.assertTrue(self.plain.hasFocus())

        def test_qt_generated_dialog(self):
            dialog = QInputDialog(self.area)
            dialog.setComboBoxItems(["a", "b", "c"])
            dialog.show()
            app.processEvents()
            field = dialog.findChild(QComboBox)
            field.setCurrentIndex(1)
            for direction in (-120, 120):
                wheel(field, direction)
                self.assertEqual(field.currentIndex(), 1)
            dialog.reject()

        def test_dynamic_table_cell(self):
            table = QTableWidget(60, 1)
            self.addCleanup(table.close)
            field = QComboBox()
            field.addItems(["one", "two", "three"])
            field.setCurrentIndex(1)
            table.setCellWidget(0, 0, field)
            table.show()
            app.processEvents()
            wheel(field)
            self.assertEqual(field.currentIndex(), 1)
            self.assertGreater(table.verticalScrollBar().value(), 0)

        def test_folder_popup_still_starts_at_top(self):
            folder = launcher.NoWheelComboBox(self.page)
            folder.addItems([str(n) for n in range(80)])
            folder.setCurrentIndex(60)
            folder.setGeometry(self.box.geometry())
            folder.show()
            wheel(folder)
            self.assertEqual(folder.currentIndex(), 60)
            self.bar.setValue(300)
            folder.showPopup()
            app.processEvents()
            bar = folder.view().verticalScrollBar()
            self.assertEqual(bar.value(), 0)
            wheel(folder.view().viewport())
            self.assertGreater(bar.value(), 0)
            folder.hidePopup()

        def test_numbers_propagate_wheel_once_even_when_focused(self):
            for cls in (QSpinBox, QDoubleSpinBox):
                field = cls(self.page)
                field.setGeometry(self.box.geometry())
                field.setValue(30)
                field.show()
                changes = QSignalSpy(field.valueChanged)
                for focus in (False, True):
                    for angle, pixels in ((120, 0), (-120, 0), (15, 3), (-15, -3), (0, 8), (0, -8)):
                        self.bar.setValue(300)
                        for _ in range(2):
                            wheel(self.plain, angle, pixels)
                        expected = self.bar.value()
                        self.bar.setValue(300)
                        field.setFocus() if focus else field.clearFocus()
                        self.assertEqual(field.hasFocus(), focus)
                        for _ in range(2):
                            wheel(field.lineEdit(), angle, pixels)
                        self.assertEqual(field.value(), 30)
                        self.assertEqual(self.bar.value(), expected)
                self.assertEqual(changes.count(), 0)
                field.hide()

        def test_numbers_at_scroll_limits_and_in_dialog(self):
            field = QSpinBox(self.page)
            field.setValue(5)
            field.show()
            for value, angle in ((0, 120), (self.bar.maximum(), -120)):
                field.move(20, value+30)
                self.bar.setValue(value)
                wheel(field, angle)
                self.assertEqual(field.value(), 5)
                self.assertEqual(self.bar.value(), value)
            dialog = QInputDialog(self.area)
            dialog.setInputMode(QInputDialog.IntInput)
            dialog.setIntValue(15)
            dialog.show()
            app.processEvents()
            number = dialog.findChild(QSpinBox)
            self.assertTrue(number.isVisible())
            wheel(number)
            self.assertEqual(dialog.intValue(), 15)
            dialog.reject()

        def test_number_text_keyboard_and_slider(self):
            field = QSpinBox(self.page)
            field.setGeometry(self.box.geometry())
            field.setRange(1, 65535)
            field.show()
            field.setFocus()
            field.selectAll()
            QTest.keyClicks(field, "8188")
            QTest.keyClick(field, Qt.Key_Up)
            self.assertEqual(field.value(), 8189)
            QTest.keyClick(field, Qt.Key_Down)
            self.assertEqual(field.value(), 8188)
            wheel(field)
            self.assertEqual(field.value(), 8188)
            self.bar.setValue(300)
            field.hide()
            slider = QSlider(self.page)
            slider.setGeometry(self.box.geometry())
            slider.setValue(30)
            slider.show()
            slider.setFocus()
            wheel(slider)
            self.assertNotEqual(slider.value(), 30)

    result = unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(Widgets))
    sys.exit(not result.wasSuccessful())
elif __name__ == "__main__":
    unittest.main()

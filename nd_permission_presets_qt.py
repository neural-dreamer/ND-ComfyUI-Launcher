# SPDX-License-Identifier: GPL-3.0-or-later
"""Shared by connection setup, REST creation and the client editor."""
import sqlite3

from PySide6.QtCore import Qt, QSignalBlocker, QSize
from PySide6.QtWidgets import (QComboBox, QHBoxLayout, QInputDialog, QLabel, QMessageBox,
                               QPushButton, QVBoxLayout, QWidget)

from nd_api import MODES
import nd_permission_presets as presets


class PresetBar(QWidget):
    def __init__(self, control, choices):
        super().__init__()
        self.hub, self.t, self.choices = control.hub, control.tr, choices
        t = self.t
        self.builtins = presets.templates()
        self.custom = {}
        self.last_name = ""
        self.setObjectName("PermissionPresets")
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(6)
        top = QHBoxLayout()
        label = QLabel(t("Пресет прав"))
        self.combo = QComboBox()
        self.combo.setObjectName("PermissionPreset")
        self.combo.setAccessibleName(label.text())
        self.combo.setPlaceholderText(t("Свои настройки"))
        self.combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.combo.setMinimumContentsLength(12)
        self.combo.setMaxVisibleItems(12)
        self.arrow = QLabel("▾", self.combo)
        self.arrow.setObjectName("PresetArrow")
        self.arrow.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.arrow.setAlignment(Qt.AlignCenter)
        arrow_layout = QHBoxLayout(self.combo)
        arrow_layout.setContentsMargins(0, 0, 10, 0)
        arrow_layout.addWidget(self.arrow, 0, Qt.AlignRight)
        label.setBuddy(self.combo)
        top.addWidget(label)
        top.addWidget(self.combo, 1)
        self.save_button = QPushButton(t("Сохранить как…"))
        self.save_button.setObjectName("SavePermissionPreset")
        self.save_button.setToolTip(t("Сохранить набор для других клиентов этого лаунчера."))
        self.delete_button = QPushButton(t("Удалить пресет"))
        self.delete_button.setObjectName("DeletePermissionPreset")
        for button in (self.save_button, self.delete_button):
            button.setAutoDefault(False)
            top.addWidget(button)
        box.addLayout(top)
        bottom = QHBoxLayout()
        self.info = control.muted("")
        self.info.setTextFormat(Qt.PlainText)
        self.counts = QLabel()
        self.counts.setObjectName("PermissionCounts")
        bottom.addWidget(self.info, 1)
        bottom.addWidget(self.counts)
        box.addLayout(bottom)
        self.combo.currentIndexChanged.connect(self.apply)
        self.save_button.clicked.connect(self.save_as)
        self.delete_button.clicked.connect(self.remove)
        # The dependency handler runs before tallying a manual click.
        for row in choices.values():
            row.group.idClicked.connect(self.manual)
        self.reload()

    def modes(self):
        return {scope: row.mode() for scope, row in self.choices.items()}

    def reload(self, preferred=None):
        try:
            self.custom = presets.saved(self.hub)
            self.save_button.setEnabled(True)
        except sqlite3.Error:
            self.custom = {}
            self.save_button.setEnabled(False)
        with QSignalBlocker(self.combo):
            self.combo.clear()
            self.items = dict(self.builtins)
            lead = ["observe","create","maintain","full"]
            for key in lead + ["manual"] + [k for k in presets.BUILTINS if k not in lead]:
                if key=="manual":
                    self.combo.addItem(self.t("Ручная настройка"),key)
                    continue
                title, detail = presets.BUILTINS[key]
                self.combo.addItem(self.t(title), key)
                self.combo.setItemData(self.combo.count()-1, self.t(detail), Qt.ToolTipRole)
            if self.custom:
                self.combo.insertSeparator(self.combo.count())
            for key, (name, modes) in self.custom.items():
                token = "user:" + key
                self.items[token] = modes
                self.combo.addItem(self.t("Мои · {0}").format(name), token)
            # Preserve the separator while giving the selectable rows a comfortable hit area.
            font = self.combo.fontMetrics()
            for i in range(self.combo.count()):
                title = self.combo.itemText(i)
                if title:
                    self.combo.setItemData(i, QSize(font.horizontalAdvance(title)+24, font.height()+14), Qt.SizeHintRole)
            self.combo.setCurrentIndex(-1)
        self.sync(preferred)
        if not self.save_button.isEnabled():
            self.info.setText(self.t("Локальное хранилище API недоступно."))

    def apply(self, _index):
        key = self.combo.currentData()
        if key == "manual":
            self.info.setText(self.t("Проверьте выбранные права на всех вкладках перед сохранением."))
            self.delete_button.setEnabled(False)
            self.combo.setToolTip(self.combo.currentText())
            return
        if key not in self.items:
            return
        for scope, mode in self.items[key].items():
            self.choices[scope].group.button(MODES.index(mode)).setChecked(True)
        self.choices["monitor.cancel"].set_monitor(self.choices["monitor.read"].group.checkedId())
        self.last_name = self.custom[key[5:]][0] if key.startswith("user:") else ""
        self.sync(key)

    def manual(self, _index):
        self.sync(self.combo.currentData())

    def sync(self, preferred):
        modes = self.modes()
        key = preferred if self.items.get(preferred) == modes else next(
            (k for k, template in self.items.items() if template == modes), None)
        with QSignalBlocker(self.combo):
            self.combo.setCurrentIndex(self.combo.findData(key) if key else -1)
        self.combo.setToolTip(self.combo.currentText())
        self.delete_button.setEnabled(bool(key and key.startswith("user:")))
        if key and key.startswith("user:"):
            self.last_name = self.custom[key[5:]][0]
        if modes == self.builtins["full"]:
            detail = presets.BUILTINS["full"][1]
        elif key in presets.BUILTINS:
            detail = presets.BUILTINS[key][1]
        else:
            detail = "Проверьте выбранные права на всех вкладках перед сохранением."
        self.info.setText(self.t(detail))
        values = list(modes.values())
        self.counts.setText(self.t("Разрешено {0} · Спросить {1} · Запрещено {2}").format(
            values.count("allow"), values.count("ask"), values.count("deny")))

    def confirm(self, message):
        return QMessageBox.question(self, self.t("Пресет прав"), message,
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes

    def save_as(self):
        t = self.t
        name = self.last_name
        while True:
            name, ok = QInputDialog.getText(self, t("Сохранить пресет"),
                t("Название пресета (до 48 символов). Права клиентов не изменятся."), text=name)
            if not ok:
                return
            try:
                name = presets.clean_name(name)
                try:
                    key = presets.save(self.hub, name, self.modes())
                except FileExistsError:
                    if not self.confirm(t("Заменить настройки пресета «{0}»? Права клиентов сохранятся.").format(name)):
                        return
                    key = presets.save(self.hub, name, self.modes(), overwrite=True)
            except ValueError:
                QMessageBox.warning(self, t("Пресет прав"), t("Введите корректное название длиной от 1 до 48 символов."))
                continue
            except sqlite3.Error:
                QMessageBox.warning(self, t("Пресет прав"), t("Локальное хранилище API недоступно."))
                return
            self.reload("user:" + key)
            return

    def remove(self):
        key = self.combo.currentData()
        if not key or not key.startswith("user:"):
            return
        name = self.custom[key[5:]][0]
        if not self.confirm(self.t("Удалить пресет «{0}»? Права клиентов сохранятся.").format(name)):
            return
        try:
            presets.delete(self.hub, name)
        except sqlite3.Error:
            QMessageBox.warning(self, self.t("Пресет прав"), self.t("Локальное хранилище API недоступно."))
            return
        self.last_name = ""
        self.reload()

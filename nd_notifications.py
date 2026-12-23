# SPDX-License-Identifier: GPL-3.0-or-later
"""Optional background disk checks and the launcher's transient notification footer."""
from pathlib import PureWindowsPath
from threading import Thread

from PySide6.QtCore import QLocale, QObject, Qt, QTimer, Signal, QSize
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (QCheckBox, QFrame, QHBoxLayout, QLabel, QProgressBar, QPushButton,
                               QSizePolicy, QVBoxLayout)

from nd_inspection import disk_measurement


def volumes(root, backup):
    """Group configured destinations by Windows drive or share, without touching the filesystem."""
    found = {}
    for role, path in (("build", root), ("backups", backup)):
        if not path:
            continue
        drive = PureWindowsPath(path).drive.upper()
        key = drive or role
        if key in found:
            found[key] = ("both", found[key][1])
        else:
            found[key] = (role, path)
    return found


class DiskMonitor(QObject):
    changed = Signal()
    measured = Signal(int, object)

    def __init__(self, owner):
        super().__init__(owner)
        self.owner = owner
        self.timer = QTimer(self)
        self.timer.setInterval(30000)
        self.timer.timeout.connect(self.refresh)
        self.measured.connect(self.finish)
        self.busy = False
        self.generation = 0
        self.dismissed = {}
        self.warnings = {}
        self.configure()

    @property
    def enabled(self):
        return self.owner.cfg.get("disk_alerts_enabled", True)

    def configure(self):
        self.generation += 1
        self.drives = volumes(self.owner.root, self.owner.cfg.get("backup_dir"))
        ignored = self.owner.cfg.get("disk_alerts_ignored", [])
        self.ignored = {k for k in ignored if isinstance(k, str)} if isinstance(ignored, list) else set()
        self.active = {k: v for k, v in self.drives.items() if self.enabled and k not in self.ignored}
        self.dismissed = {k: v for k, v in self.dismissed.items() if k in self.active}
        self.warnings.clear()
        self.changed.emit()
        self.timer.stop()
        if self.active:
            self.timer.start()
            self.refresh()

    def refresh(self):
        if self.busy or not self.active:
            return
        self.busy = True
        generation, active = self.generation, self.active

        def work():
            readings = {}
            for key, (role, path) in active.items():
                if generation != self.generation:
                    break
                try:
                    readings[key] = disk_measurement("build" if role == "both" else role, path)
                except (OSError, ValueError, TypeError):
                    continue
            try:
                self.measured.emit(generation, readings)
            except RuntimeError:
                pass  # Application closed during a measurement.

        Thread(target=work, daemon=True).start()

    def finish(self, generation, readings):
        self.busy = False
        if generation != self.generation:
            self.refresh()
            return
        warnings = {}
        for key, data in readings.items():
            level = data["space"]
            if level == "ok":
                self.dismissed.pop(key, None)
            elif key not in self.dismissed or (level == "critical" and self.dismissed[key] == "low"):
                warnings[key] = data
        if self.warnings != warnings:
            self.warnings = warnings
            self.changed.emit()

    def dismiss(self, key):
        data = self.warnings.pop(key, None)
        if data:
            self.dismissed[key] = data["space"]
            self.changed.emit()


class DiskSettings(QFrame):
    """Drive selection applies only to the periodic checks, never to preflight checks."""
    def __init__(self, owner, t):
        super().__init__()
        self.owner, self.t = owner, t
        self.monitor = owner.disk_monitor
        self.setObjectName("Panel")
        box = QVBoxLayout(self)
        box.setContentsMargins(18, 14, 18, 14)
        box.setSpacing(10)
        row = QHBoxLayout()
        title = QLabel(t("Свободное место"))
        title.setObjectName("PanelTitle")
        row.addWidget(title)
        row.addStretch()
        self.enabled = QCheckBox(t("Проверять каждые 30 секунд"))
        self.enabled.setChecked(self.monitor.enabled)
        self.enabled.toggled.connect(self.toggle)
        row.addWidget(self.enabled)
        box.addLayout(row)
        self.choices = QHBoxLayout()
        self.choices.setSpacing(24)
        box.addLayout(self.choices)
        hint = QLabel(t("Папки из «Путей к моделям» не проверяются в фоне. Перед загрузкой место проверяется всегда."))
        hint.setObjectName("Muted")
        hint.setWordWrap(True)
        box.addWidget(hint)
        self.sync()

    def sync(self):
        while self.choices.count():
            item = self.choices.takeAt(0)
            if item.widget():
                item.widget().hide()
                item.widget().deleteLater()
        self.checks = {}
        names = {"build": "Диск сборки", "backups": "Диск бэкапов", "both": "Сборка и бэкапы"}
        for key, (role, _) in self.monitor.drives.items():
            volume = ("  " + key) if key.endswith(":") else ""
            box = QCheckBox(self.t(names[role]) + volume)
            box.setChecked(key not in self.monitor.ignored)
            box.setEnabled(self.enabled.isChecked())
            box.toggled.connect(lambda on, k=key: self.select(k, on))
            self.checks[key] = box
            self.choices.addWidget(box)
        self.choices.addStretch()

    def toggle(self, on):
        for box in self.checks.values():
            box.setEnabled(on)
        self.owner._set_cfg("disk_alerts_enabled", on)
        self.monitor.configure()

    def select(self, key, on):
        ignored = self.monitor.ignored
        self.owner._set_cfg("disk_alerts_ignored", sorted(ignored - {key} if on else ignored | {key}))
        self.monitor.configure()


class NotificationBar(QFrame):
    def __init__(self, owner, t, icon, colors, language):
        # render() can show the bar before the layout receives it.
        super().__init__(owner.centralWidget())
        self.owner, self.t, self.icon, self.colors = owner, t, icon, colors
        self.number_locale = QLocale(language)
        self.monitor = owner.disk_monitor
        self.setObjectName("NotificationBar")
        row = QHBoxLayout(self)
        row.setContentsMargins(20, 8, 20, 8)
        row.setSpacing(12)
        self.disks = QHBoxLayout()
        self.disks.setSpacing(16)
        row.addLayout(self.disks)
        self.bell = QLabel()
        self.bell.setPixmap(icon("bell", 20, colors["CYAN"]))
        row.addWidget(self.bell)
        self.prompt = QLabel(t("API · Требуется подтверждение"))
        self.prompt.setObjectName("ApprovalPrompt")
        row.addWidget(self.prompt)
        row.addStretch()
        self.settings = self.action("settings", t("Настроить проверку дисков"), self.open_settings)
        row.addWidget(self.settings)
        self.review = owner.api.approval_banner(self)
        row.addWidget(self.review)
        # One line at the current font size, regardless of drive count or pending approvals.
        self.review.ensurePolished()
        self.setFixedHeight(max(48, self.review.sizeHint().height() + 17))
        owner.api.pending_changed.connect(self.sync)
        self.monitor.changed.connect(self.render)
        self.render()

    def action(self, kind, title, callback):
        b = QPushButton()
        b.setObjectName("NoticeAction")
        b.setAccessibleName(title)
        b.setToolTip(title)
        b.setIcon(QIcon(self.icon(kind, 17, self.colors["TEXT"])))
        b.setIconSize(QSize(17, 17))
        b.setCursor(Qt.PointingHandCursor)
        b.clicked.connect(callback)
        return b

    def open_settings(self):
        self.owner.go("settings")
        page = self.owner.stack.currentWidget()
        page.ensureWidgetVisible(self.owner.disk_settings, 0, 12)
        self.owner.disk_settings.enabled.setFocus(Qt.OtherFocusReason)

    def sync(self):
        pending = bool(self.owner.api.pending_ids)
        warning = bool(self.monitor.warnings)
        self.bell.setVisible(pending and not warning)
        self.prompt.setVisible(pending and not warning)
        self.settings.setVisible(warning)
        self.setVisible(pending or warning)

    def render(self):
        while self.disks.count():
            widget = self.disks.takeAt(0).widget()
            widget.hide()
            widget.deleteLater()
        self.dismiss_buttons = {}
        for key, data in self.monitor.warnings.items():
            critical = data["space"] == "critical"
            color = self.colors["RED" if critical else "YELLOW"]
            volume = data["volume"] or self.t("Диск сборки" if data["role"] == "build" else "Диск бэкапов")
            frame = QFrame()
            frame.setObjectName("DiskNotice")
            layout = QHBoxLayout(frame)
            if self.disks.count():
                frame.setStyleSheet("QFrame#DiskNotice { border-left: 1px solid " + self.colors["BORDER_STRONG"] + "; }")
            layout.setContentsMargins(16 if self.disks.count() else 0, 0, 0, 0)
            layout.setSpacing(8)
            drive = QLabel()
            drive.setFixedSize(20, 20)
            drive.setPixmap(self.icon("drive", 20, color))
            layout.addWidget(drive)
            title = QLabel(volume)
            title.setAccessibleDescription(self.t("Критически мало места" if critical else "Мало места"))
            title.setStyleSheet(f"color:{color}; font-weight:700;")
            layout.addWidget(title)
            if data["total_bytes"]:
                meter = QProgressBar()
                meter.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
                meter.setMinimumWidth(36)
                meter.setMaximumWidth(80)
                meter.setTextVisible(False)
                meter.setRange(0, 1000)
                meter.setValue(round(1000 * (1 - data["free_bytes"] / data["total_bytes"])))
                meter.setAccessibleName(self.t("Занято на диске"))
                meter.setToolTip(self.t("Занято на диске") + f"  {meter.value()/10:g}%")
                meter.setStyleSheet("QProgressBar { min-height: 6px; max-height: 6px; border-radius: 3px;"
                                    " background: " + self.colors["BORDER_STRONG"] + "; }"
                                    "QProgressBar::chunk { border-radius: 3px; background: " + color + "; }")
                layout.addWidget(meter)
            free = self.number_locale.toString(data["free_bytes"]/2**30, "f", 1)
            total = self.number_locale.toString(data["total_bytes"]/2**30, "f", 1)
            details = QLabel(self.t("Свободно {0} из {1} ГБ", free, total))
            details.setStyleSheet(f"color:{color};")
            layout.addWidget(details)
            close = self.action("close", self.t("Скрыть предупреждение для {0}", volume),
                                lambda checked=False, k=key: self.monitor.dismiss(k))
            layout.addWidget(close)
            self.dismiss_buttons[key] = close
            self.disks.addWidget(frame)
        self.sync()

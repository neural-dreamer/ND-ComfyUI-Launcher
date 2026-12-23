# SPDX-License-Identifier: GPL-3.0-or-later
"""Owner-only controls. No Qt objects are passed to HTTP workers."""
from hashlib import sha256
import json
import nd_service_contract as sc
import nd_generation_contract as gc
import nd_generation_qt as generation
from nd_service_qt import Maintenance, describe_plan, REASONS, update_mode
from dataclasses import asdict
from http.client import HTTPConnection
import os
from pathlib import Path
from urllib.parse import urlsplit
import sqlite3
from threading import Thread
import time

from nd_layout_qt import columns
from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtWidgets import (QApplication, QAbstractItemView, QButtonGroup, QCheckBox, QDialog,
    QFileDialog, QPushButton, QScrollArea,
    QDialogButtonBox, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QMessageBox,
    QPlainTextEdit, QSpinBox, QTabWidget, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from nd_api import ApiError, Hub, Snapshot, PREFIX, PORT, VERSION, SCOPES, MODES
from nd_api_http import Listener, HOST
from nd_api_sound import ApprovalSound
from nd_inspection import LocalState, READS
from nd_catalog_contract import OPERATIONS
from nd_report_qt import ReportDialog, LABELS, CHECK_WARNING
import nd_runtime as runtime
from nd_runtime_qt import RuntimeController
import nd_mcp_profile as profiles
from nd_mcp_qt import SetupDialog
from nd_permission_presets import INITIAL
from nd_operations import build_id
import nd_editor
from nd_permission_presets_qt import PresetBar
import nd_connection_qt as connections


def timestamp(value):
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(value)) if value else "—"


def storage_path(config_path):
    key = sha256(os.path.normcase(str(config_path.resolve())).encode()).hexdigest()[:24]
    return Path(os.environ.get("LOCALAPPDATA") or Path.home()/".local"/"share") / "NeuralDreamer" / "Launcher" / key


class PermissionRow(QWidget):
    """All three choices stay in the same columns, including disabled rows."""
    def __init__(self, t, label, mode):
        super().__init__()
        self.group = QButtonGroup(self)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        for i, text in enumerate((t("Запрещено"), t("Спрашивать"), t("Разрешено"))):
            b = QPushButton(text)
            b.setAccessibleName(f"{label} · {text}")
            b.setObjectName("AccessMode")
            b.setAutoDefault(False)
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            self.group.addButton(b, i)
            row.addWidget(b, 1)
        self.group.button(MODES.index(mode)).setChecked(True)

    def mode(self):
        return MODES[self.group.checkedId()]

    def set_monitor(self, index):
        enabled = MODES[index] != "deny"
        if not enabled:
            self.group.button(MODES.index("deny")).setChecked(True)
        self.setEnabled(enabled)


class ApiControl(QObject):
    probed = Signal(int, bool)
    pending_changed = Signal(int)
    sound_failed = Signal()
    editor_requested = Signal(object)

    def __init__(self, window, config_path, version, tr, panel, button, muted):
        super().__init__(window)
        self.window, self.version, self.tr = window, version, tr
        self.panel, self.button, self.muted = panel, button, muted
        self.directory = storage_path(config_path)
        self.sound = ApprovalSound(self.directory)
        self.sound_failed.connect(self.audio_error)
        self.editor_requested.connect(self.open_managed_editor)
        self.pending_ids = set()
        self.alert_timer = QTimer(self)
        self.alert_timer.timeout.connect(self.check_pending)
        self.port, self.hub, self.listener = PORT, None, None
        self.error = ""
        self.editor_state = None
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.publish)
        self.maintenance = Maintenance(self)
        self.timer.timeout.connect(self.maintenance.tick)
        self.runtime = RuntimeController(self)
        self.timer.timeout.connect(self.runtime.tick)
        self.probed.connect(self._diagnosed)
        self.restore_enabled = False
        if (self.directory/"access.sqlite3").is_file():
            try:
                enabled, self.port = self.store().preferences()
                self.restore_enabled = enabled
            except (sqlite3.Error, OSError, ValueError):
                self.error = tr("Локальное хранилище API недоступно.")

    def restore_listener(self):
        # Do not expose a half-built profile to early MCP discovery on startup.
        if self.restore_enabled and self.window.root:
            self.enable(self.port)
            self.refresh()

    def snapshot(self):
        w = self.window
        job = w._runtime_job
        state = "stopped" if not job else ("stopping" if w._stop_requested else job.state)
        if state == "ready" and w._cooperative and not w._verified_owner:
            state = "starting"
        port = None
        try:
            port = urlsplit(w.server_url or "").port
        except ValueError:
            pass
        findings = getattr(w, "_run_findings", None)
        profiles = []
        fingerprint = ""
        if hasattr(w, "cb_preset"):
            for i in range(w.cb_preset.count()):
                name, kind = w.public_preset(i)
                profiles.append((name, i == w.cb_preset.currentIndex(), kind))
            fingerprint = sha256(repr((profiles,w.current_profile(),self.maintenance.generation)).encode()).hexdigest()
        downloads = []
        for q in w.dl_queue:
            if q.get("build_id") == w.operations.target.build_id:
                percent = w.dl_bar.value() if q["status"] == "work" else (100 if q["status"] == "done" else None)
                downloads.append((q["status"], q.get("size") or None, None if percent == -1 else percent))
                if len(downloads) > 2048:
                    break
        writer = self.maintenance.writer
        if writer and writer.op=="download_model":
            downloads.append(("paused" if writer.phase=="paused" else "work", writer.size, writer.progress))
        local = LocalState(editor_key=getattr(w,'_editor_key','') if w.running else '',
                           pid=int(w.proc.processId()) if w.running else None, port=port,
                           yaml_signature=getattr(w, "_launch_yaml", None) if w.running else None,
                           root_identity=getattr(w,"_run_identity",None) if w.running else None,
                           configured_port=w.spin_port.value() if hasattr(w, "spin_port") else None,
                           profiles=tuple(profiles), gpu=getattr(getattr(w, "gpu", None), "measurements", ()),
                           downloads=tuple(downloads), backup_store=Path(w.cfg["backup_dir"]) if w.cfg.get("backup_dir") else None,
                           findings=tuple((findings or {}).items()), started=findings is not None,
                           flags=getattr(w, "_run_flags", ()) if w.running else (),
                           imports=tuple(getattr(w, "_run_imports", {}).items()) if w.running else (),
                           events=tuple(getattr(w, "_run_events", ())) if findings is not None else ())
        return Snapshot(w.operations.target, self.version, state, job.process_id if job else None, w.root, local, fingerprint)

    def open_managed_editor(self, guard):
        from nd_graphs import Refused
        try:
            guard()
            if self.window.running and self.window.server_url and self.hub and self.snapshot().process_id==self.hub.snapshot.process_id:
                self.window.open_browser()
        except Refused:
            return

    def store(self):
        if not self.hub:
            self.hub = Hub(self.directory, self.snapshot())
            self.hub.request_editor = self.editor_requested.emit
        return self.hub

    def publish(self):
        if self.hub:
            self.hub.publish(self.snapshot())

    def start_for_assignment(self, target):
        """Explicit owner action. Reuse the quiet launch plan and local operation lock."""
        import nd_operations as ops
        from nd_graphs import Refused
        from nd_runtime_io import available

        w = self.window
        if w.operations.target != target:
            raise Refused("build_changed")
        if w._runtime_job or w.running or w._restart_pending:
            raise Refused("busy")
        try:
            plan = w.requested_launch({})
        except ValueError as exc:
            raise Refused(str(exc)) from None
        if any(arg.split("=", 1)[0] == "--listen" for arg in plan.argv):
            raise Refused("local_only")
        if not available(plan.port):
            raise Refused("port_busy")
        job = w.operations.start(w.operations.owner, ops.Request(target), launch=plan)
        if not job.job_id or w._runtime_job is not job:
            raise Refused(job.state if not job.job_id else "launch_failed")

    def enable(self, port):
        if self.listener:
            return
        if not self.window.root or not self.window.operations.target.build_id:
            self.error = self.tr("Сборка ComfyUI не найдена.")
            return
        if not 1024 <= port <= 65535 or port == 17863:
            self.error = self.tr("Выберите порт от 1024 до 65535, кроме 17863 (расширение).")
            return
        self.port = port
        try:
            hub = self.store()
            self.publish()
            self.listener = Listener(hub, port)
            hub.configure(True, port)
            self.timer.start(150)
            self.alert_timer.start(400)
            self.error = ""
        except (sqlite3.Error, OSError, ValueError):
            self.close_listener()
            self.error = self.tr("Порт {0} занят или недоступен. Проверьте порт и хранилище API.", port)

    def close_listener(self):
        self.timer.stop()
        self.alert_timer.stop()
        if self.listener:
            listener, self.listener = self.listener, None
            listener.close()
        self.check_pending()

    def close(self):
        self.close_listener()
        if self.hub:
            self.hub.close()
            self.hub = None

    def approval_banner(self, parent):
        self.banner = self.button("", self.open_pending, "ApprovalBanner")
        self.banner.setParent(parent)
        self.banner.setCursor(Qt.PointingHandCursor)
        self.render_pending()
        return self.banner

    def render_pending(self):
        count = len(self.pending_ids)
        self.banner.setText(self.tr("Открыть запросы API ({0})", count))
        self.banner.setVisible(bool(count))

    def check_pending(self):
        try:
            rows = self.hub.pending()+self.hub.generation.pending() if self.listener else []
        except sqlite3.Error:
            self.error = self.tr("Локальное хранилище API недоступно.")
            return
        current = {(r["client"], r["rid"]) for r in rows}
        if current == self.pending_ids:
            return
        arrived = current - self.pending_ids
        self.pending_ids = current
        self.render_pending()
        self.pending_changed.emit(len(current))
        if arrived:
            if self.window.isMinimized():
                QApplication.alert(self.window, 3500)
            if self.window.cfg.get("api_sound_enabled", True):
                self.sound.play(self.sound_failed.emit)

    def open_pending(self):
        self.manage_clients(pending=True)

    def audio_error(self):
        self.sound_label.setText(self.tr("Не удалось воспроизвести звук. Проверьте устройство вывода."))

    def sound_controls(self, box):
        t = self.tr
        row = QHBoxLayout()
        self.sound_enabled = QCheckBox(t("Звук при запросе подтверждения"))
        self.sound_enabled.setChecked(bool(self.window.cfg.get("api_sound_enabled", True)))
        self.sound_enabled.toggled.connect(lambda on: self.window._set_cfg("api_sound_enabled", on))
        row.addWidget(self.sound_enabled)
        row.addStretch()
        self.preview = self.button(t("Прослушать"), self.play_preview)
        self.choose = self.button(t("Выбрать WAV…"), self.choose_sound)
        self.reset = self.button(t("Вернуть стандартный"), self.reset_sound)
        for b in (self.preview, self.choose, self.reset):
            row.addWidget(b)
        box.addLayout(row)
        self.sound_label = self.muted("")
        box.addWidget(self.sound_label)
        self.sound_status()

    def sound_status(self):
        custom = self.sound.custom is not None
        self.reset.setEnabled(custom)
        self.sound_label.setText(self.tr("Свой звук · Копия сохранена в профиле лаунчера.") if custom else
                                 self.tr("Стандартный звук · Можно выбрать WAV PCM, 8 или 16 бит, до 10 с и 4 МБ."))

    def play_preview(self):
        self.sound_status()
        self.sound.play(self.sound_failed.emit, preview=True)

    def choose_sound(self):
        path, _ = QFileDialog.getOpenFileName(self.window, self.tr("Выбрать WAV…"), "", "WAV (*.wav)")
        if path:
            try:
                self.sound.select(Path(path))
                self.sound_status()
            except (OSError, ValueError):
                QMessageBox.warning(self.window, self.tr("API и интеграции"),
                                    self.tr("Не удалось загрузить звук. Выберите доступный WAV PCM, моно или стерео, 8 или 16 бит, 8–96 кГц, до 10 с и 4 МБ."))

    def reset_sound(self):
        try:
            self.sound.reset()
            self.sound_status()
        except OSError:
            QMessageBox.warning(self.window, self.tr("API и интеграции"), self.tr("Локальное хранилище API недоступно."))

    def settings(self):
        t = self.tr
        frame, box = self.panel(t("API и интеграции"))
        self.status = QLabel()
        self.status.setTextInteractionFlags(Qt.TextSelectableByMouse)
        box.addWidget(self.status)
        row = QHBoxLayout()
        row.addWidget(QLabel(t("Порт")))
        self.spin = QSpinBox()
        self.spin.setRange(1024, 65535)
        self.spin.setValue(self.port)
        row.addWidget(self.spin)
        self.toggle = self.button("", self.toggle_api, "Primary")
        self.manage = self.button(t("Клиенты и журнал"), self.manage_clients)
        self.probe = self.button(t("Проверить связь"), self.diagnose)
        self.report = self.button(t("Диагностика сборки"), self.show_report, "Accent")
        for b in (self.toggle, self.manage, self.probe, self.report):
            row.addWidget(b)
        row.addStretch()
        box.addLayout(row)
        self.details = self.muted("")
        box.addWidget(self.details)
        mcp_row = QHBoxLayout()
        self.mcp = self.button(t("Подключить приложение"), lambda: self.manage_clients(connect=True), "Accent")
        mcp_row.addWidget(self.mcp)
        mcp_row.addWidget(self.muted(t("MCP и REST · Включите API. Существующие подключения доступны в разделе «Клиенты и журнал».")),1)
        mcp_row.addWidget(self.button(t("Лимиты файлов…"),self.file_limits))
        box.addLayout(mcp_row)
        self.editor_status = self.muted("")
        box.addWidget(self.editor_status)
        self.sound_controls(box)
        self.spin.valueChanged.connect(self.refresh)
        self.refresh()
        timer = QTimer(frame)
        timer.timeout.connect(self.refresh)
        timer.start(1500)
        return frame

    def prepare_editor(self, *, launching=False):
        """Only provision this build for active clients with an editor permission."""
        w = self.window
        target = w.operations.target.build_id
        self.editor_state = None
        if not target or not self.hub or not self.listener or build_id(w.root) != target:
            return
        try:
            if not any(c["build"] == target and not c["revoked"] and
                       nd_editor.requested(c["modes"]) for c in self.hub.clients()):
                return
            if not launching and w.running:
                state = "active" if getattr(w, "_editor_key", "") else "pending"
            else:
                nd_editor.install(Path(w.root))
                state = "installed"
        except (OSError, ValueError, sqlite3.Error):
            state = "failed"
        self.editor_state = (target, state)

    def editor_message(self):
        w = self.window
        if not self.listener or not self.editor_state or self.editor_state[0] != w.operations.target.build_id:
            return ""
        if self.editor_state[1] == "failed":
            return self.tr("Модуль не установлен. Проверьте сборку и папку ND_Launcher_Editor. Существующие файлы не заменяются.")
        if w.running and getattr(w, "_editor_key", ""):
            return self.tr("Модуль редактора активен. Оставьте видимой одну вкладку ComfyUI.")
        if w.running or self.editor_state[1] == "pending":
            return self.tr("Связь с редактором включится при следующем запуске ComfyUI из лаунчера.")
        return self.tr("Модуль редактора установлен. Запустите ComfyUI из лаунчера.")

    def file_limits(self):
        import nd_transfer
        t=self.tr
        store=self.store().generation
        d=QDialog(self.window)
        d.setWindowTitle(t("Лимиты файлов…"))
        d.resize(530,300)
        box=QVBoxLayout(d)
        box.addWidget(self.muted(t("Размеры в МБ. Выбирайте запас на оригинал, временные фрагменты и кеш. Лимит HTTP на вкладке запуска настраивается отдельно.")))
        form=QFormLayout()
        boxes=[]
        for label,n in zip(("Один файл","Одно задание","Весь кеш"),store.limits):
            field=QSpinBox()
            field.setRange(1,1048576)
            field.setValue(n)
            form.addRow(t(label),field)
            boxes.append(field)
        box.addLayout(form)
        row=QHBoxLayout()
        def preset(values):
            for spin,n in zip(boxes,values):
                spin.setValue(n)
        row.addWidget(self.button(t("По умолчанию"),lambda:preset(nd_transfer.DEFAULT)))
        row.addWidget(self.button(t("Длинное видео · 4K"),lambda:preset(nd_transfer.LONG)))
        box.addLayout(row)
        msg=self.muted("")
        box.addWidget(msg)
        buttons=QDialogButtonBox(QDialogButtonBox.Ok|QDialogButtonBox.Cancel)
        box.addWidget(buttons)
        def refresh():
            a,b,c=[w.value() for w in boxes]
            buttons.button(QDialogButtonBox.Ok).setEnabled(a<=b<=c)
            msg.setText(t("Файл ≤ задание ≤ кеш. Для длинного видео оценка запаса на диске")+
                        f" · {(3*a+512)/1024:.1f} {t('ГБ')}")
        for w in boxes:
            w.valueChanged.connect(refresh)
        refresh()
        buttons.accepted.connect(d.accept)
        buttons.rejected.connect(d.reject)
        if d.exec():
            store.set_limits([w.value() for w in boxes])
        d.deleteLater()

    def show_report(self):
        dialog = ReportDialog(self)
        dialog.exec()
        dialog.deleteLater()

    def refresh(self, *_):
        t = self.tr
        active = bool(self.listener)
        self.spin.setEnabled(not active)
        self.probe.setEnabled(active)
        self.mcp.setEnabled(active)
        self.toggle.setText(t("Выключить API") if active else t("Включить API"))
        state = t("Включён") if active else t("Выключен")
        self.status.setText(f"{state}   ·   v{VERSION}   ·   http://{HOST}:{self.spin.value()}{PREFIX}")
        message = self.editor_message()
        self.editor_status.setText(message)
        self.editor_status.setVisible(bool(message))
        rows = self.hub.clients() if self.hub else []
        count = sum(not r["revoked"] and r["build"] == self.window.operations.target.build_id for r in rows)
        last = max((r["last"] or 0 for r in rows), default=0)
        pending = len(self.hub.pending()) if self.hub else 0
        self.details.setText(self.error or t("Только этот компьютер. Клиенты этой сборки: {0}. Ожидают решения: {1}. Последний запрос: {2}.",
                                             count, pending, timestamp(last)))

    def toggle_api(self):
        if self.listener:
            self.close_listener()
            self.error = ""
            try:
                self.hub.configure(False, self.port)
            except sqlite3.Error:
                self.error = self.tr("Не удалось сохранить выключение API. Проверьте хранилище перед перезапуском.")
        else:
            self.enable(self.spin.value())
        self.refresh()

    def manage_clients(self, *, pending=False, connect=False):
        try:
            self.store()
            dialog = AccessDialog(self)
            if connect:
                QTimer.singleShot(0, dialog.add_mcp.click)
            if pending:
                dialog.tabs.setCurrentIndex(1)
                if dialog.pending.topLevelItemCount():
                    dialog.pending.setCurrentItem(dialog.pending.topLevelItem(0))
                dialog.pending.setFocus()
            dialog.exec()
            self.check_pending()
        except (OSError, sqlite3.Error):
            self.error = self.tr("Локальное хранилище API недоступно.")
        self.refresh()

    def diagnose(self):
        if not self.listener:
            return
        port = self.port

        def work():
            ok = False
            conn = HTTPConnection(HOST, port, timeout=2)
            try:
                conn.request("GET", PREFIX + "/info")
                response = conn.getresponse()
                ok = response.status == 401 and response.getheader("X-ND-API") == VERSION
            except Exception:
                pass
            finally:
                conn.close()
            self.probed.emit(port, ok)

        Thread(target=work, daemon=True).start()

    def _diagnosed(self, port, ok):
        if self.listener and self.port == port:
            self.error = self.tr("Связь установлена. Запрос без ключа отклонён (401).") if ok else self.tr("Нет ответа от API.")
            self.refresh()
            QTimer.singleShot(6000, self.clear_notice)

    def clear_notice(self):
        if self.listener:
            self.error = ""
            self.refresh()


class AccessDialog(QDialog):
    def __init__(self, control):
        super().__init__(control.window)
        self.control, self.hub, self.t = control, control.hub, control.tr
        t = self.t
        self.setWindowTitle(t("API и интеграции"))
        self.resize(1010, 560)
        layout = QVBoxLayout(self)
        target = control.window.operations.target
        info = QLabel(f"Build   {target.build_id or '—'}\nLauncher   {target.instance_id}")
        info.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(info)
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs, 1)
        clients, actions = self.page(t("Клиенты"))
        self.clients = self.tree(clients, "clients", [170, 265, 225, 186], [t("Клиент"), t("Сборка"), t("Права"), t("Последняя активность")])
        self.add = control.button(t("Добавить клиента"), lambda: self.edit(True), "Primary")
        self.edit_btn = control.button(t("Изменить права"), lambda: self.edit(False))
        self.rotate = control.button(t("Сменить ключ"), lambda: self.change("rotate"))
        self.revoke = control.button(t("Отозвать"), lambda: self.change("revoke"))
        self.remove = control.button(t("Удалить клиента"), self.remove_selected)
        self.purge = control.button(t("Удалить отозванных"), self.remove_revoked)
        self.add_mcp = control.button(t("Подключить приложение"), lambda: self.edit(True, mcp=True), "Accent")
        self.configure = control.button(t("Настройки MCP"), self.open_mcp)
        top = QHBoxLayout()
        top.addWidget(self.add)
        top.addWidget(self.add_mcp)
        self.tasks = control.button(t(generation.TITLE),self.open_tasks)
        top.addWidget(self.tasks)
        top.addStretch()
        top.addWidget(self.purge)
        clients.insertLayout(0, top)
        for b in (self.configure, self.edit_btn, self.rotate, self.revoke):
            actions.addWidget(b)
        actions.addStretch()
        actions.addWidget(self.remove)
        pending, actions = self.page(t("Подтверждения"))
        self.pending = self.tree(pending, "pending", [140, 160, 180, 240, 100], [t("Клиент"), t("Действие"), t("Параметры"), "ID", t("До")])
        self.allow = control.button(t("Разрешить запрос"), lambda: self.decide(True), "Primary")
        self.deny = control.button(t("Отклонить"), lambda: self.decide(False))
        actions.addWidget(self.allow)
        actions.addWidget(self.deny)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        journal, actions = self.page(t("Журнал"))
        journal.insertWidget(0, self.log, 1)
        self.clear_log = control.button(t("Очистить журнал"), self.clear_history)
        actions.addWidget(control.muted(t("Показаны последние 100 записей. Очистка удалит весь журнал API.")))
        actions.addStretch()
        actions.addWidget(self.clear_log)
        layout.addWidget(control.muted(t("Ключи привязаны к сборке. Смена прав или ключа прерывает наблюдения клиента. Другие сборки показаны по ID.")))
        self.clients.itemSelectionChanged.connect(self.buttons)
        self.clients.itemDoubleClicked.connect(self.edit_client_row)
        self.pending.itemSelectionChanged.connect(self.buttons)
        self.cache = None
        self.reload()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.reload)
        self.timer.start(1000)
        self.finished.connect(self.timer.stop)
        self.finished.connect(self.deleteLater)

    def page(self, label):
        page = QWidget()
        box = QVBoxLayout(page)
        row = QHBoxLayout()
        box.addLayout(row)
        self.tabs.addTab(page, label)
        return box, row

    def tree(self, box, key, widths, headers):
        tree = QTreeWidget()
        tree.setRootIsDecorated(False)
        tree.setHeaderLabels(headers)
        tree.setSelectionMode(QAbstractItemView.SingleSelection)
        columns(self.control.window, tree, "api." + key, widths, (2,))
        box.insertWidget(0, tree, 1)
        return tree

    @staticmethod
    def selected(tree):
        rows = tree.selectedItems()
        return rows[0].data(0, Qt.UserRole) if rows else None

    def edit_client_row(self, item, _column):
        if item.isSelected() and self.edit_btn.isEnabled():
            self.edit_btn.click()

    def open_tasks(self):
        client = self.selected(self.clients)
        if client:
            self.control.publish()
            dialog = generation.Tasks(self,client)
            dialog.exec()
            dialog.deleteLater()
            self.control.check_pending()
            self.reload()

    def buttons(self):
        client = self.selected(self.clients)
        self.remove.setEnabled(bool(client))
        self.tasks.setEnabled(bool(client and not client["revoked"] and client["build"]==self.hub.snapshot.target.build_id))
        request = self.selected(self.pending)
        self.allow.setText(self.t("Выбор превью" if request and request["operation"]=="owner.preview" else "Разрешить запрос"))
        for b in (self.edit_btn, self.rotate, self.revoke):
            b.setEnabled(bool(client and not client["revoked"]))
        for b in (self.allow, self.deny):
            b.setEnabled(bool(self.selected(self.pending)))
        self.add.setEnabled(bool(self.control.window.root))
        active = bool(self.control.listener)
        self.add_mcp.setEnabled(active)
        self.configure.setText(self.t("Настройки MCP") if client and self.has_profile(client) else "REST · OpenAPI")
        self.configure.setEnabled(bool(active and client and not client["revoked"]
                                       and client["build"] == self.control.window.operations.target.build_id))

    def profile(self, client_id):
        return self.control.directory.name + "-" + client_id

    def has_profile(self, client):
        return (self.control.directory/"mcp"/(client["id"]+".bin")).is_file()

    def mcp_error(self):
        QMessageBox.warning(self, self.windowTitle(),
                            self.t("Профиль MCP недоступен. Проверьте учётную запись Windows и наличие ND_Launcher_MCP.exe.").replace(
                                "ND_Launcher_MCP.exe", Path(profiles.command("")[0]).name))

    def open_mcp(self):
        client = self.selected(self.clients)
        if not client or client["revoked"] or client["build"] != self.control.window.operations.target.build_id:
            return
        if not self.has_profile(client):
            connections.rest_dialog(self, client)
            return
        profile = self.profile(client["id"])
        try:
            data = profiles.load(profile)
            if data["build"] != client["build"]:
                raise ValueError()
            if data["port"] != self.control.port or Path(data["executable"]) != profiles.launcher_path():
                profiles.save(profile, data["key"], client["build"], self.control.port, compact=data.get("compact",False))
            self.control.prepare_editor()
            dialog = SetupDialog(self,client,profile)
            dialog.exec()
            dialog.deleteLater()
        except (OSError,ValueError,KeyError,TypeError):
            self.mcp_error()

    def action_name(self, op):
        if op=="owner.preview":
            return self.t("Выбор превью")
        if op in gc.LABELS:
            return self.t(gc.LABELS[op])
        if op in sc.LABELS:
            return self.t(sc.LABELS[op])
        if op in OPERATIONS:
            return self.t(OPERATIONS[op][1])
        if op in runtime.LABELS:
            return self.t(runtime.LABELS[op])
        if op in LABELS:
            return self.t(LABELS[op])
        return {"build": self.t("Версия лаунчера"), "runtime": self.t("Состояние ComfyUI"),
                "observe": self.t("Наблюдение"), "job": self.t("Состояние наблюдения"),
                "events": self.t("События наблюдения"), "cancel": self.t("Отмена своего наблюдения")}.get(op, op)

    def reload(self):
        clients, pending, history = self.hub.clients(), self.hub.pending()+self.hub.generation.pending(), self.hub.history()
        if self.cache == (clients, pending, history):
            return
        self.cache = clients, pending, history
        self.purge.setEnabled(any(c["revoked"] for c in clients))
        self.clear_log.setEnabled(bool(history))
        t = self.t
        for tree, rows in ((self.clients, clients), (self.pending, pending)):
            old = self.selected(tree)
            tree.clear()
            for r in rows:
                if tree is self.clients:
                    rights = ", ".join(k + (" ?" if v == "ask" else "") for k, v in r["modes"].items() if v != "deny")
                    if r["revoked"]:
                        rights = t("Отозван")
                    fields = [r["name"], r["build"][:10], rights or "—", timestamp(r["last"])]
                    if self.has_profile(r):
                        fields[0] = "MCP  ·  " + fields[0]
                    same = old and old["id"] == r["id"]
                else:
                    summary=r["params"] if r["params"] != "{}" else "—"
                    if r["operation"] in sc.RIGHTS:
                        with self.hub.lock:
                            plan=self.hub.service.preview(r["client"],json.loads(r["params"]),r["operation"])
                        if plan:
                            data=plan[4]
                            summary=data.get("package") or data.get("point") or data.get("destination") or self.action_name(r["operation"])
                            if r["operation"]=="update_apply":
                                summary=update_mode(t,data["mode"])+" · "+data["current_tag"]+" → "+data["target_tag"]
                        elif r["operation"]=="update_plan":
                            summary=update_mode(t,json.loads(r["params"])["mode"])
                        else:
                            summary=self.action_name(r["operation"])
                    fields = [r["name"], self.action_name(r["operation"]),
                              summary,
                              r["rid"][:8], timestamp(r["expires"])]
                    same = old and (old["client"], old["rid"]) == (r["client"], r["rid"])
                item = QTreeWidgetItem(tree, fields)
                item.setData(0, Qt.UserRole, r)
                item.setToolTip(0, r.get("id", r.get("client")))
                item.setToolTip(1, r["build"])
                item.setToolTip(2, fields[2])
                if tree is self.pending:
                    item.setToolTip(3, r["rid"])
                if same:
                    tree.setCurrentItem(item)
        self.tabs.setTabText(1, t("Подтверждения") + f" ({len(pending)})")
        def outcome(code):
            return code+" · "+t(REASONS[code]) if code in REASONS else code
        self.log.setPlainText("\n\n".join(
            f"{timestamp(a['ts'])}    {a['operation']}    {outcome(a['outcome'])}\n"
            f"client={a['client']}   request={a['rid']}\nbuild={a['build']}   instance={a['instance']}\n{a['params']}"
            for a in history))
        self.buttons()

    def confirm(self, text):
        return QMessageBox.question(self, self.windowTitle(), text,
                                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes

    def clear_history(self):
        if not self.confirm(self.t("Удалить весь журнал API для всех сборок этого лаунчера? Клиенты, права и ожидающие запросы сохранятся.")):
            return
        try:
            self.hub.clear_history()
        except sqlite3.Error:
            QMessageBox.warning(self, self.windowTitle(), self.t("Локальное хранилище API недоступно."))
        self.reload()

    def remove_selected(self):
        client = self.selected(self.clients)
        if not client:
            return
        text = self.t("Удалить клиента «{0}» из сборки {1}?").format(client["name"], client["build"][:10])
        if not client["revoked"]:
            text += " " + self.t("Ключ перестанет работать. Запросы и наблюдения клиента будут отменены.")
        if self.confirm(text + " " + self.t("Записи журнала сохранятся.")):
            self.remove_clients([client["id"]])

    def remove_revoked(self):
        ids = [c["id"] for c in self.hub.clients() if c["revoked"]]
        text = self.t("Удалить отозванных клиентов всех сборок этого лаунчера ({0})?").format(len(ids))
        if ids and self.confirm(text + " " + self.t("Записи журнала сохранятся.")):
            self.remove_clients(ids, revoked_only=True)

    def remove_clients(self, ids, revoked_only=False):
        try:
            if not connections.cleanup(self, ids):
                return
            deleted = self.hub.delete_clients(ids, revoked_only=revoked_only)
        except sqlite3.Error:
            QMessageBox.warning(self, self.windowTitle(), self.t("Локальное хранилище API недоступно."))
            return
        failed = False
        for client in deleted:
            try:
                profiles.profile_file(self.profile(client)).unlink(missing_ok=True)
            except (OSError, ValueError):
                failed = True
        self.control.check_pending()
        self.reload()
        if failed:
            QMessageBox.warning(self, self.windowTitle(), self.t("Доступ закрыт. Не удалось удалить локальный файл профиля MCP."))

    def edit(self, new, mcp=False):
        t = self.t
        client = None if new else self.selected(self.clients)
        if not new and not client:
            return
        mcp = mcp or bool(client and self.has_profile(client))
        if new and mcp and not self.control.listener:
            self.mcp_error()
            return
        dialog = QDialog(self)
        dialog.setWindowTitle(t("Добавить клиента") if new else t("Изменить права"))
        if mcp and new:
            dialog.setWindowTitle(t("Подключить приложение"))
        form = QFormLayout(dialog)
        form.setContentsMargins(20, 18, 20, 18)
        form.setVerticalSpacing(12)
        form.setHorizontalSpacing(22)
        form.setLabelAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        name = QLineEdit(("Codex" if mcp else "") if new else client["name"])
        name.setReadOnly(not new)
        name.setMaxLength(48)
        picker = connections.Picker(form,name,self) if new and mcp else None
        form.addRow(t("Клиент"), name)
        form.addRow(t("Сборка"), QLabel(self.hub.snapshot.target.build_id if new else client["build"]))
        choices = {}
        tabs = QTabWidget()
        tabs.setMinimumHeight(165)
        labels = [t("Версия лаунчера"), t("Состояние ComfyUI"), t("Наблюдение"), t("Отмена своего наблюдения")]
        labels += [t(LABELS[op]) for op in READS]
        labels.append(t("Файлы моделей"))
        labels += [t(runtime.LABELS[op]) for op in runtime.ACTIONS]
        base = len(labels)
        labels += [t(label) for label in sc.LABELS.values()]
        start = len(labels)
        labels += [t(label) for label in gc.LABELS.values()]
        graph_start = len(labels)
        labels += [t("Структура сохранённых графов"), t("Структура открытой вкладки"), t("Приватные тексты графов"),
                   t("Запуск без регистрации"),t("Код сторонних нод при свободном запуске"),
                   t("Создание и чтение копий JSON"),t("Перезапись и отмена изменений"),t("Открытие в новой вкладке"),t("Локальные ссылки на JSON")]
        split = base-len(runtime.ACTIONS)
        for title, group in ((t("Основные"), range(4)), (t("Система"), range(4, 9)),
                             (t("Каталоги и отчёт"), range(9, split)),
                             (t("Управление ComfyUI"), range(split, base)),
                             (t("Код нод"), range(base, base+5)),
                             (t("Пакеты нод"), range(base+5, base+11)),
                             (t("Бэкапы"), range(base+11, base+15)),
                             (t("Загрузки"), range(base+15, base+19)),
                             (t("Обновления"), range(SCOPES.index("update.check"), start)),
                             (t(generation.TITLE), range(start,len(labels)))):
            page = QWidget()
            grid = QFormLayout(page)
            grid.setVerticalSpacing(10)
            grid.setHorizontalSpacing(20)
            grid.setLabelAlignment(Qt.AlignLeft | Qt.AlignVCenter)
            grid.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
            indices = [*group, SCOPES.index("environment.check")] if group.start == 4 else group
            for i in indices:
                if i == graph_start:
                    grid.addRow(self.control.muted(t("Структура включает заголовки и имена. Для промптов и заметок отдельно разрешите приватные тексты и нужный источник.")))
                scope, label = SCOPES[i], labels[i]
                default = "allow" if mcp and scope in INITIAL else "deny"
                choice = PermissionRow(t, label, default if new else client["modes"][scope])
                choice.setObjectName(scope)
                choices[scope] = choice
                grid.addRow(label, choice)
            if group.start == 4:
                grid.addRow(self.control.muted(t(CHECK_WARNING)))
            if group.start == split:
                grid.addRow(self.control.muted(t("Запуск загружает ноды сборки. Остановка и перезапуск возможны только для своего сервера с пустой очередью.")))
            if group.start==start:
                grid.addRow(self.control.muted(t("Для свободного запуска регистрация не нужна. Выгрузка затрагивает общий кэш моделей.")))
            elif group.start==SCOPES.index("update.check"):
                grid.addRow(self.control.muted(t("Применение требует отдельного плана и остановленной ComfyUI. Пакеты нод обновляются отдельно.")))
            elif group.start>=base:
                grid.addRow(self.control.muted(t("Право на изменение включает просмотр плана. В режиме «Спрашивать» подтверждение нужно перед выполнением. Код нод может изменить сборку.")))
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setWidget(page)
            tabs.addTab(scroll, title)
        bar=tabs.tabBar()
        width=sum(bar.tabRect(i).width() for i in range(tabs.count()))+65
        dialog.resize(min(max(920,width),dialog.screen().availableGeometry().width()-40),
                      min(760 if picker else 680,dialog.screen().availableGeometry().height()-50))
        monitor = choices["monitor.read"].group
        cancel = choices["monitor.cancel"]
        monitor.idClicked.connect(cancel.set_monitor)
        cancel.set_monitor(monitor.checkedId())
        presets = PresetBar(self.control, choices)
        form.addRow(presets)
        form.addRow(tabs)
        editor_hint = self.control.muted(t("При доступе к вкладке лаунчер автоматически установит ND_Launcher_Editor в custom_nodes этой сборки."))
        form.addRow(editor_hint)
        def update_editor_hint(*_):
            editor_hint.setVisible(nd_editor.requested(presets.modes()))
        for key in ("editor.read", "editor.open"):
            choices[key].group.idToggled.connect(update_editor_hint)
        update_editor_hint()
        if picker:
            # Choosing a standard role is enough. Manual mode preserves the selected values.
            tabs.hide()
            presets.combo.activated.connect(lambda _: tabs.setVisible(
                presets.combo.currentData() == "manual"))
            dialog.resize(dialog.width(), min(dialog.height(), 530))
            def fit_editor(_):
                if tabs.isVisible():
                    dialog.resize(dialog.width(),min(760,dialog.screen().availableGeometry().height()-50))
                else:
                    dialog.adjustSize()
            presets.combo.activated.connect(fit_editor)
        form.addRow(self.control.muted(t("«Спрашивать» даёт 120 секунд на решение и повтор запроса клиентом с тем же ID.")))
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        if picker:
            def refresh_selection():
                app = picker.app.currentData()
                presets.setEnabled(app != "bot")
                tabs.setEnabled(app != "bot")
                name.setEnabled(app != "bot")
                cancel.set_monitor(monitor.checkedId())
                buttons.button(QDialogButtonBox.Ok).setText(
                    t("Инструкция") if app == "bot" else t("Создать клиента") if app == "rest" else t("Далее"))
                buttons.button(QDialogButtonBox.Ok).setEnabled(picker.valid())
            picker.app.currentIndexChanged.connect(refresh_selection)
            picker.section.textChanged.connect(refresh_selection)
            refresh_selection()
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        if dialog.exec() != QDialog.Accepted:
            dialog.deleteLater()
            return
        modes = presets.modes()
        if picker:
            link = picker.link()
            if link.app == "bot":
                QMessageBox.information(self,"Grok Bot",t("Встроенный MCP работает на облачном компьютере бота. Для обращений с этого ПК нужен отдельный локальный клиент REST и разрешение на выполнение на компьютере. Не публикуйте порт и не вставляйте ключ в чат."))
                dialog.deleteLater()
                return
            mcp = link.app != "rest"
            if mcp and not Path(profiles.command("")[0]).is_file():
                self.mcp_error()
                dialog.deleteLater()
                return
        created = None
        try:
            if new:
                client_id, key = self.hub.create(name.text(), modes)
                if mcp:
                    try:
                        self.hub.save_connection(client_id, asdict(link))
                        profiles.save(self.profile(client_id), key, self.hub.snapshot.target.build_id, self.control.port, compact=True)
                        created = client_id
                    except (OSError,ValueError,sqlite3.Error):
                        self.hub.change(client_id,"revoke")
                        self.mcp_error()
                else:
                    self.show_key(key)
                    if picker:
                        created = client_id
            elif modes != client["modes"]:
                # Saving a template alone must not interrupt this client's jobs.
                self.hub.change(client["id"], "permissions", modes)
                profiles.signal_permissions(self.profile(client["id"]))
            if not new or not mcp:
                self.control.prepare_editor()
        except (ValueError, ApiError, sqlite3.Error):
            QMessageBox.warning(self, self.windowTitle(), t("Проверьте имя клиента, сборку и доступность хранилища."))
        dialog.deleteLater()
        self.reload()
        if created:
            for i in range(self.clients.topLevelItemCount()):
                item = self.clients.topLevelItem(i)
                if item.data(0,Qt.UserRole)["id"] == created:
                    self.clients.setCurrentItem(item)
                    self.open_mcp()
                    break

    def show_key(self, key):
        dialog = QDialog(self)
        dialog.setWindowTitle(self.t("Ключ клиента"))
        box = QVBoxLayout(dialog)
        box.addWidget(self.control.muted(self.t("Сохраните ключ сейчас. Повторно показать его нельзя.")))
        field = QLineEdit(key)
        field.setReadOnly(True)
        field.setMinimumWidth(510)
        box.addWidget(field)
        box.addWidget(self.control.button(self.t("Копировать ключ"), lambda: QApplication.clipboard().setText(key)))
        box.addWidget(self.control.button(self.t("Закрыть"), dialog.accept))
        dialog.exec()
        field.clear()
        dialog.deleteLater()

    def change(self, action):
        client = self.selected(self.clients)
        if not client:
            return
        question = self.t("Прежний ключ клиента {0} перестанет работать. Продолжить?", client["name"])
        if self.confirm(question):
            mcp = self.has_profile(client)
            key = self.hub.change(client["id"], action)
            if mcp:
                try:
                    profile = self.profile(client["id"])
                    if key:
                        profiles.save(profile,key,client["build"],self.control.port,compact=profiles.load(profile).get("compact",False))
                    else:
                        profiles.profile_file(profile).unlink(missing_ok=True)
                except (OSError,ValueError):
                    if key:
                        self.hub.change(client["id"],"revoke")
                    self.mcp_error()
            elif key:
                self.show_key(key)
            self.reload()

    def decide(self, allow):
        r = self.selected(self.pending)
        if not r:
            return
        if r["operation"]=="owner.preview":
            generation.decide(self,r,allow)
            self.control.check_pending()
            self.reload()
            return
        if allow:
            body = f"{r['name']} · {self.action_name(r['operation'])}\n"
            service = r["operation"] in sc.RIGHTS
            if service:
                if r["operation"] == "update_plan":
                    body += self.t("Режим обновления")+" · "+update_mode(self.t,json.loads(r["params"])["mode"])+"\n"
                if r["operation"] == "environment_check":
                    body += self.t(CHECK_WARNING) + "\n"
                with self.hub.lock:
                    plan = self.hub.service.preview(r["client"],json.loads(r["params"]),r["operation"])
                if r["operation"] in sc.WRITE and not plan:
                    QMessageBox.information(self,self.windowTitle(),self.t("Запрос больше не ожидает решения."))
                    return
                if plan:
                    body += describe_plan(self.t,plan[4])+"\n\n"
            elif r["operation"]=="comfyui_run" or (r["operation"]=="comfyui_check" and "prepare" in r["params"]):
                context=self.hub.approval_context.get((r["client"],r["rid"]),())
                body += (json.dumps(context[2],ensure_ascii=False,indent=2) if len(context)>2 else r["params"])+"\n"
            elif r["params"] != "{}":
                body += r["params"] + "\n"
            body += f"Build {r['build']}\nID {r['rid']}\n"
            body += (self.t("Изменение воркфлоу. Разрешить это действие?") if r["operation"]=="workflow_edit" else
                     self.t("Разрешить указанное действие с заданием? Выгрузка моделей затрагивает общий кэш сервера.")
                     if r["operation"] in gc.RIGHTS else self.t("Разрешить эту операцию обслуживания?") if service
                     else self.t("Запуск выполняет код нод. Остановка и перезапуск завершают текущий сервер. Разрешить?")
                     if r["operation"] in ("start","stop","restart")
                     else self.t("Только чтение. Сборка не меняется. Разрешить?")
                     if r["operation"] in READS or r["operation"] in OPERATIONS or r["operation"] in ("build", "runtime","connect")
                     else self.t("Только наблюдение или его отмена. Сборка не меняется. Разрешить?"))
            if service or r["operation"] in ("comfyui_run","workflow_edit") or (r["operation"]=="comfyui_check" and "prepare" in r["params"]):
                confirm=connections.ConfirmationDialog(self)
                confirm.setWindowTitle(self.action_name(r["operation"]))
                box=QVBoxLayout(confirm)
                preview=QPlainTextEdit()
                preview.setReadOnly(True)
                preview.setPlainText(body)
                box.addWidget(preview)
                actions=QDialogButtonBox(QDialogButtonBox.Yes|QDialogButtonBox.Cancel)
                actions.button(QDialogButtonBox.Yes).setText(self.t("Разрешить"))
                actions.button(QDialogButtonBox.Cancel).setText(self.t("Отмена"))
                box.addWidget(actions)
                confirm.setup_actions(actions, QDialogButtonBox.Yes, preview)
                confirm.resize(640,540)
                if confirm.exec()!=QDialog.Accepted:
                    return
            elif not self.confirm(body):
                return
        if not self.hub.decide(r["client"], r["rid"], allow):
            QMessageBox.information(self, self.windowTitle(), self.t("Запрос больше не ожидает решения."))
        self.control.check_pending()
        self.reload()

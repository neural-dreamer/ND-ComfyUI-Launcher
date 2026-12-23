# SPDX-License-Identifier: GPL-3.0-or-later
"""Owner-controlled application registration and independent MCP readiness check."""
import json
import re
import os
from pathlib import Path
import subprocess
import time
from dataclasses import replace
from threading import Thread

from PySide6.QtCore import Qt, Signal, QTimer
from PySide6.QtWidgets import (QApplication, QDialog, QHBoxLayout, QLabel, QPlainTextEdit, QCheckBox,
                               QTabWidget, QVBoxLayout, QFileDialog, QMessageBox)
import nd_connections as links
import nd_generation_contract as gc
import nd_connection_qt as ui
import nd_mcp_profile as profiles
from nd_mcp import TOOLS, scope, VERSION
import nd_service_contract as sc
from nd_catalog_contract import OPERATIONS
from nd_report_qt import LABELS
from nd_runtime import LABELS as CONTROL_LABELS


def probe(profile, expected, *, details=False):
    requests = [
        {"jsonrpc":"2.0","id":1,"method":"initialize",
         "params":{"protocolVersion":"2025-06-18","capabilities":{},
                   "clientInfo":{"name":"ND Setup","version":"1"}}},
        {"jsonrpc":"2.0","method":"notifications/initialized"},
        {"jsonrpc":"2.0","id":2,"method":"tools/list","params":{}},
    ]
    try:
        proc = subprocess.run(profiles.command(profile), capture_output=True, timeout=25,
                              input=b"".join((json.dumps(r)+"\n").encode() for r in requests),
                              creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
        first, result = [json.loads(row) for row in proc.stdout.splitlines()]
        tools = {tool["name"] for tool in result["result"]["tools"]}
        server = first["result"]["serverInfo"]
        if proc.returncode or server["name"] != "ND Launcher":
            return False
        version = server.get("version")
        if not isinstance(version, str) or not re.fullmatch(r"[0-9]{1,4}(?:\.[0-9]{1,4}){2}",version):
            return False
        ok = tools == expected and version == VERSION
        return (ok,version,len(tools)) if details else ok
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError):
        return False


class SetupDialog(QDialog):
    tested = Signal(object)

    def __init__(self, access, client, profile):
        super().__init__(access)
        self.profile = profile
        self.access, self.cid = access, client["id"]
        self.link = ui.resolve(access,self.cid)
        self.ready = False
        self.t = t = access.t
        control = access.control
        self.setWindowTitle(t("Подключение MCP"))
        self.resize(900, 635)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18,16,18,16)
        layout.setSpacing(10)
        title = QLabel(f"{client['name']}   ·   127.0.0.1:{control.port}   ·   STDIO")
        title.setTextFormat(Qt.PlainText)
        layout.addWidget(title)
        layout.addWidget(control.muted(f"Build   {client['build']}     Launcher   {control.window.operations.target.instance_id}"))
        permissions = []
        self.expected = set()
        for name, (op, _) in TOOLS.items():
            mode = client["modes"][scope(op)]
            if mode == "deny":
                continue
            self.expected.add(name)
            if op in ("job", "events", "model_info", "model_duplicates", "workflow_dependencies"):
                continue
            label = sc.LABELS.get(op) or OPERATIONS.get(op, (None, None))[1] or {"observe": "Наблюдение", "cancel": "Отмена своего наблюдения"}.get(op) or LABELS.get(op) or ("Версия лаунчера" if op=="build" else "Состояние ComfyUI")
            permissions.append(t(gc.LABELS.get(op, CONTROL_LABELS.get(op,label))) + (" (?)" if mode=="ask" else ""))
        rights_text = t("Права") + "  ·  " + (", ".join(permissions) or "—")
        if len(permissions) > 8:
            self.rights = QPlainTextEdit()
            self.rights.setReadOnly(True)
            self.rights.setPlainText(rights_text)
            self.rights.setFixedHeight(self.rights.fontMetrics().lineSpacing() * 4 + 28)
        else:
            self.rights = QLabel(rights_text)
            self.rights.setWordWrap(True)
        layout.addWidget(self.rights)
        layout.addWidget(control.muted(t("Знак (?) означает подтверждение. Ключ защищён Windows.")))
        import nd_editor
        if nd_editor.requested(client["modes"]) and control.editor_message():
            layout.addWidget(control.muted(control.editor_message()))
        self.wake = QCheckBox(t("Разрешить этому клиенту запускать закрытый лаунчер в трее при подключении MCP"))
        data=profiles.load(profile)
        self.expanded = self.expected.copy()
        self.compact = QCheckBox(t("Компактный MCP · обновите список инструментов в клиенте после переключения"))
        self.compact.setChecked(bool(data.get("compact")))
        self.compact.clicked.connect(self.switch_catalog)
        layout.addWidget(self.compact)
        stale=profiles.stale_wake(data)
        self.wake.setChecked(bool(data.get("wake_sha256")) and not stale)
        self.wake.clicked.connect(self.set_wake)
        layout.addWidget(self.wake)
        self.wake_notice=control.muted(t("EXE изменился. Для автозапуска снова включите галочку выше."))
        self.wake_notice.setVisible(stale)
        layout.addWidget(self.wake_notice)
        self.tabs = QTabWidget()
        for label, codex in (("Codex · config.toml",True),("MCP · JSON",False)):
            field = QPlainTextEdit()
            field.setObjectName("Console")
            field.setReadOnly(True)
            field.setPlainText(profiles.config(profile,codex))
            self.tabs.addTab(field,label)
        if self.link.app != "codex":
            self.tabs.removeTab(0)
            self.tabs.setTabText(0,t(links.APPS[self.link.app].title)+" · "+self.kind().upper())
            try:
                self.tabs.widget(0).setPlainText(links.export(profile,self.link))
            except ValueError:
                self.tabs.widget(0).clear()
        layout.addWidget(self.tabs,1)
        self.config_path = Path(self.link.path) if self.link.path else None
        path_row = QHBoxLayout()
        self.path_label = QLabel()
        self.path_label.setWordWrap(True)
        self.path_label.setTextFormat(Qt.PlainText)
        self.path_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        path_row.addWidget(self.path_label, 1)
        self.browse = control.button(t("Выбрать файл"), self.choose_path)
        path_row.addWidget(self.browse)
        self.open_config = control.button(t("Открыть config.toml") if self.link.app=="codex" else t("Открыть файл"),self.edit_config)
        path_row.addWidget(self.open_config)
        layout.addLayout(path_row)
        self.help_text = control.muted("")
        self.help_text.setTextFormat(Qt.PlainText)
        self.help_text.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(self.help_text)
        self.status = control.muted("")
        layout.addWidget(self.status)
        self.registration = QLabel()
        self.registration.setWordWrap(True)
        self.registration.setTextFormat(Qt.PlainText)
        layout.addWidget(self.registration)
        self.activity = control.muted("")
        layout.addWidget(self.activity)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh_activity)
        self.timer.start(1000)
        self.refresh_activity()
        row = QHBoxLayout()
        self.check = control.button(t("Проверить MCP"),self.run_test,"Accent")
        self.copy = control.button(t("Копировать настройки"),self.copy_config)
        self.save = control.button(t("Экспорт"),self.export_file)
        self.connect_app = control.button(t("Подключить"),self.register,"Primary")
        self.disconnect_app = control.button(t("Отключить"),lambda: self.register(True))
        self.tabs.currentChanged.connect(self.show_instructions)
        self.show_instructions(0)
        row.addWidget(self.check)
        row.addStretch()
        row.addWidget(self.copy)
        row.addWidget(self.save)
        row.addWidget(self.disconnect_app)
        row.addWidget(self.connect_app)
        row.addWidget(control.button(t("Закрыть"),self.accept))
        layout.addLayout(row)
        self.tested.connect(self.finish)
        self.run_test()

    def switch_catalog(self, enabled):
        try:
            data=profiles.load(self.profile)
            profiles.save(self.profile,data["key"],data["build"],data["port"],
                          allow_wake=self.wake.isChecked(),compact=enabled)
        except (OSError,ValueError,KeyError):
            self.compact.setChecked(not enabled)
            self.access.mcp_error()
            return
        self.run_test()

    def set_wake(self, enabled):
        try:
            data = profiles.load(self.profile)
            profiles.save(self.profile,data["key"],data["build"],data["port"],allow_wake=enabled,compact=self.compact.isChecked())
            self.wake_notice.hide()
        except (OSError,ValueError,KeyError):
            self.wake.setChecked(not enabled)
            self.access.mcp_error()

    def kind(self):
        return "json" if self.link.kind == "export" else self.link.kind

    def refresh_activity(self):
        last = self.access.hub.last_call(self.cid)
        self.activity.setText(self.t("Последний вызов клиента в этом сеансе") + " · " +
                              time.strftime("%H:%M:%S",time.localtime(last)) if last else
                              self.t("В этом сеансе вызовов инструментов пока нет."))

    def show_instructions(self, index):
        self.copy.setText(self.t("Копировать настройки"))
        manual = bool(index or self.link.app=="generic")
        self.open_config.setVisible(not manual and self.config_path is not None)
        self.browse.setVisible(not manual and not self.link.receipt)
        self.path_label.setVisible(not manual)
        self.connect_app.setVisible(not manual)
        self.path_label.setText(self.link.path or self.t("Выберите файл для записи настроек."))
        if self.link.app == "codex" and not manual:
            text = self.t("Нажмите «Подключить» или вставьте блок один раз в конец config.toml с новой строки. Сохраните файл и перезапустите Codex. Проверка в чате — /mcp.")
        elif not manual:
            text = self.t("Проверьте путь перед записью. Перезапустите приложение после изменения настроек. Оставьте лаунчер и API включёнными.")
            if self.link.app == "build":
                text += " " + self.t("Этот файл также читают совместимые клиенты Cursor.")
        else:
            text = self.t("Добавьте запись сервера в mcpServers клиента или укажите command и args отдельно. Переподключите клиент. Оставьте лаунчер и API включёнными.")
        self.help_text.setText(text)
        self.refresh_registration()

    def refresh_registration(self):
        t, link = self.t, self.link
        manual = self.tabs.currentIndex() != 0 or link.app=="generic"
        self.copy.setEnabled(self.ready and bool(self.tabs.currentWidget().toPlainText()))
        self.save.setEnabled(self.copy.isEnabled())
        self.connect_app.setEnabled(False)
        self.disconnect_app.setVisible(bool(link.receipt and not manual))
        self.disconnect_app.setEnabled(False)
        if manual:
            self.registration.setText(t("Ручное подключение. Файлы приложения не меняются."))
            return
        self.open_config.setEnabled(bool(self.config_path and self.config_path.is_file()))
        if not link.path:
            self.connect_app.setText(t("Указать путь"))
            self.connect_app.setEnabled(True)
            self.registration.setText(t("Настройки ещё не записаны."))
            return
        try:
            plan = links.prepare(self.profile, link)
            state = plan.state
            label, hint = {
                "add": ("Подключить","Настройки ещё не записаны."),
                "repair": ("Восстановить","Запись отсутствует. Можно восстановить подключение."),
                "edited": ("Обновить","Запись изменена вручную. Перед заменой проверьте отличия."),
                "update": ("Обновить","Настройки требуют обновления."),
                "current": ("Настроено","Профиль сохранён. Повторная запись не нужна."),
                "manual": ("Настроено","Найдена ручная запись. Лаунчер не будет её удалять."),
            }[state]
            self.connect_app.setText(t(label))
            self.connect_app.setEnabled(self.ready and state not in ("current","manual"))
            self.disconnect_app.setEnabled(bool(link.receipt))
            self.registration.setText(t(hint))
            if link.app == "codex" and state in ("current","manual","update","edited"):
                msg=t("После замены MCP перезапустите сервер или Codex. Сверьте имя в /mcp.")+" "+links.server_name(self.profile)
                others=links.related_entries(self.profile,link,plan.original)
                if others:
                    msg+="\n"+t("Другие записи ND в конфигурации")+" · "+", ".join(others[:4])
                self.help_text.setText(msg)
        except ui.ERRORS as error:
            self.connect_app.setText(t("Проверить файл"))
            self.connect_app.setEnabled(True)
            self.registration.setText(ui.problem(t,error))
            self.help_text.setText(t("Сначала проверьте содержимое файла. Не добавляйте повторяющиеся секции."))

    def choose_path(self):
        extension = self.kind()
        path, _ = QFileDialog.getSaveFileName(self,self.t("Выбрать файл"),self.link.path,
                        f"{extension.upper()} (*.{extension})",options=QFileDialog.DontConfirmOverwrite)
        if path:
            self.link = replace(self.link,path=path)
            self.config_path = Path(path)
            self.show_instructions(self.tabs.currentIndex())

    def register(self, remove=False):
        if not self.link.path:
            self.choose_path()
            return
        if not self.ready and not remove:
            self.refresh_registration()
            return
        result = ui.commit(self,self.access,self.cid,self.link,remove)
        if result:
            self.link, backup = result
            self.refresh_activity()
            self.show_instructions(self.tabs.currentIndex())
            if backup:
                self.registration.setText(self.registration.text()+"\n"+self.t("Резервная копия")+" · "+str(backup))
        else:
            self.refresh_registration()

    def export_file(self):
        ext = "json" if self.tabs.currentIndex() else self.kind()
        ui.save_text(self,self.t,self.tabs.currentWidget().toPlainText(),"nd_launcher."+ext)

    def edit_config(self):
        try:
            if not self.config_path.is_file():
                raise FileNotFoundError
            editor = Path(os.environ["SystemRoot"])/"System32"/"notepad.exe"
            subprocess.Popen([str(editor), str(self.config_path)])
        except (KeyError, OSError):
            QMessageBox.warning(self, self.windowTitle(), self.t("Откройте файл вручную.") + "\n" + str(self.config_path))

    def copy_config(self):
        QApplication.clipboard().setText(self.tabs.currentWidget().toPlainText())
        self.copy.setText(self.t("Скопировано"))

    def run_test(self):
        from nd_compact import catalog_names
        self.compact.setEnabled(False)
        self.expected = catalog_names({TOOLS[n][0] for n in self.expanded}) if self.compact.isChecked() else self.expanded
        self.ready = False
        self.refresh_registration()
        self.check.setEnabled(False)
        self.copy.setEnabled(False)
        self.status.setText(self.t("Проверяю STDIO и доступные инструменты…"))
        profile, expected = self.profile, self.expected.copy()
        def work():
            ok = probe(profile,expected,details=True)
            try:
                self.tested.emit(ok)
            except RuntimeError:
                pass
        Thread(target=work,daemon=True).start()

    def finish(self, result):
        self.compact.setEnabled(True)
        ok,version,count = result if isinstance(result,tuple) else (result,VERSION,len(self.expected))
        self.check.setEnabled(True)
        self.ready = ok
        self.refresh_registration()
        if ok:
            self.status.setText(self.t("MCP {0} · STDIO {1}. Если в чате меньше, сверьте профиль и обновите список в клиенте.",version,count))
        elif isinstance(result,tuple):
            self.status.setText(self.t("MCP {0} · STDIO {1}. Ожидается MCP {2} · {3}. Сверьте оба EXE и профиль.",version,count,VERSION,len(self.expected)))
        else:
            self.status.setText(self.t("Нет связи MCP. Проверьте API, профиль и наличие ND_Launcher_MCP.exe рядом с лаунчером.").replace(
                "ND_Launcher_MCP.exe", Path(profiles.command("")[0]).name))

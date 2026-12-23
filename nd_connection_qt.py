# SPDX-License-Identifier: GPL-3.0-or-later
"""Owner UI for local application registration and exports."""
from dataclasses import asdict
import json
import re
from pathlib import Path
import sqlite3

from PySide6.QtCore import Qt, QSaveFile, QIODevice
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
    QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPlainTextEdit, QVBoxLayout)

import nd_connections as links
from nd_api_spec import specification

ERRORS = (OSError, ValueError, TypeError, OverflowError, RecursionError, sqlite3.Error)


def resolve(access, client):
    saved = access.hub.connection(client)
    return links.Link(**saved) if saved else links.default_link("codex")


def problem(t, error):
    if str(error) == "unowned":
        return t("Имя сервера занято чужой записью. Создайте отдельного клиента.")
    if str(error) == "conflict":
        return t("Файл изменился. Повторите проверку перед записью.")
    return t("Проверьте путь, формат и права на файл. Автоматическая настройка недоступна.")


class ConfirmationDialog(QDialog):
    """A read-only preview must never accept the operation implicitly."""

    def setup_actions(self, buttons, affirmative, preview):
        self.affirmative = buttons.button(affirmative)
        self.cancel = buttons.button(QDialogButtonBox.Cancel)
        for button in (self.affirmative, self.cancel):
            button.setAutoDefault(False)
        self.affirmative.setDefault(False)
        self.cancel.setDefault(True)
        preview.setTabChangesFocus(True)
        preview.setFocus()
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            event.accept()
            if not event.isAutoRepeat():
                if self.affirmative.hasFocus():
                    self.affirmative.click()
                else:
                    self.cancel.click()
            return
        super().keyPressEvent(event)


def preview(parent, t, plan, profile, remove):
    dialog = ConfirmationDialog(parent)
    dialog.setWindowTitle(t("Подтвердите изменение настроек"))
    dialog.resize(730, 410)
    layout = QVBoxLayout(dialog)
    heading = t("Удалить запись приложения") if remove else t("Записать настройки приложения")
    layout.addWidget(QLabel(heading))
    text = QPlainTextEdit()
    text.setReadOnly(True)
    name = plan.link.section + "." + links.server_name(profile)
    details = [plan.link.path, "", ("− " if remove else "+ ") + name]
    if plan.changed:
        # Never include other clients, environment values or secrets in the preview.
        known = {"command","args","type","startup_timeout_sec","enabled","env","env_vars","envFile",
                 "cwd","url","headers","tool_timeout_sec","enabled_tools","disabled_tools","required",
                 "default_tools_approval_mode","tools","bearer_token_env_var","http_headers"}
        fields = [k for k in plan.changed if k in known]
        if len(fields) < len(plan.changed):
            fields.append(t("другие поля ({0})").format(len(plan.changed)-len(fields)))
        details += [t("Отличающиеся поля") + " · " + ", ".join(fields)]
    if not remove:
        details += ["", links.export(profile, plan.link)]
    text.setPlainText("\n".join(details))
    layout.addWidget(text)
    if remove:
        note = QLabel(t("Перезапустите приложение для отключения. Для немедленной блокировки ключа выберите «Отозвать»."))
        note.setWordWrap(True)
        layout.addWidget(note)
    notice = QLabel(t("Перед записью рядом с файлом будет сохранена копия .bak. Она содержит прежние настройки. Не публикуйте её.")
                    if plan.original is not None else t("Будет создан новый файл настроек."))
    notice.setWordWrap(True)
    layout.addWidget(notice)
    buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
    ok = buttons.button(QDialogButtonBox.Ok)
    ok.setText(t("Удалить запись") if remove else t("Применить"))
    if plan.state == "edited":
        ack = QCheckBox(t("Запись изменена вручную. Разрешаю заменить или удалить её целиком."))
        ok.setEnabled(False)
        ack.toggled.connect(ok.setEnabled)
        layout.addWidget(ack)
    layout.addWidget(buttons)
    dialog.setup_actions(buttons, QDialogButtonBox.Ok, text)
    accepted = dialog.exec() == QDialog.Accepted
    dialog.deleteLater()
    return accepted


def commit(parent, access, client, link, remove=False):
    profile = access.profile(client)
    t = access.t
    try:
        plan = links.prepare(profile, link, remove)
        if plan.state in ("current", "manual"):
            return plan.result, None
        if plan.state != "absent" and not preview(parent,t,plan,profile,remove):
            return None
        backup = links.apply(plan, lambda saved: access.hub.save_connection(client, asdict(saved)))
        return plan.result, backup
    except ERRORS as error:
        QMessageBox.warning(parent, parent.windowTitle(), problem(t, error))
        return None


def cleanup(access, ids):
    managed = [(cid, resolve(access,cid)) for cid in ids if access.hub.connection(cid)]
    managed = [(cid, link) for cid, link in managed if link.receipt]
    if not managed:
        return True
    t = access.t
    box = QMessageBox(access)
    box.setWindowTitle(t("Настройки приложений"))
    box.setText(t("Связанные конфигурации ({0}). Без удаления записей приложения продолжат пытаться подключиться.").format(len(managed)))
    option = QCheckBox(t("Также удалить созданные лаунчером записи из настроек приложений"))
    box.setCheckBox(option)
    box.setStandardButtons(QMessageBox.Ok | QMessageBox.Cancel)
    box.setDefaultButton(QMessageBox.Cancel)
    if box.exec() != QMessageBox.Ok:
        return False
    if option.isChecked():
        for cid, link in managed:
            if not commit(access,access,cid,link,True):
                return False
    return True


def save_text(parent, t, content, filename):
    ext = Path(filename).suffix
    selected, _ = QFileDialog.getSaveFileName(parent,t("Экспорт"),filename, f"{ext[1:].upper()} (*{ext})")
    if not selected:
        return
    # Exports never replace existing application settings.
    if Path(selected).exists():
        QMessageBox.warning(parent,t("Экспорт"),t("Выберите новое имя файла."))
        return
    file = QSaveFile(selected)
    data = content.encode("utf8")
    if (not file.open(QIODevice.WriteOnly) or file.write(data) != len(data) or not file.commit()):
        QMessageBox.warning(parent,t("Экспорт"),t("Не удалось сохранить файл."))


def rest_dialog(access, client):
    t = access.t
    dialog = QDialog(access)
    dialog.setWindowTitle("REST API · OpenAPI")
    dialog.resize(700, 360)
    layout = QVBoxLayout(dialog)
    base = f"http://127.0.0.1:{access.control.port}/api/v1"
    info = json.dumps(dict(base_url=base, discovery=base+"/info", openapi=base+"/openapi.json",
                           build_id=client["build"], client_id=client["id"], authorization="Bearer"),
                      indent=2)
    field = QPlainTextEdit()
    field.setReadOnly(True)
    field.setPlainText(info)
    layout.addWidget(field)
    layout.addWidget(access.control.muted(t("Ключ передаётся отдельно в Authorization. В экспорте ключа нет. Сначала вызовите GET /info и сверьте сборку.")))
    row = QHBoxLayout()
    spec = specification()
    spec["servers"] = [{"url":base}]
    row.addWidget(access.control.button(t("Копировать настройки"),lambda: QApplication.clipboard().setText(info)))
    row.addWidget(access.control.button(t("Экспорт JSON"),lambda: save_text(dialog,t,info,"nd_rest.json")))
    row.addWidget(access.control.button(t("Экспорт OpenAPI"),lambda: save_text(dialog,t,json.dumps(spec,indent=2),"nd_openapi.json")))
    row.addWidget(access.control.button(t("Закрыть"),dialog.accept))
    layout.addLayout(row)
    dialog.exec()
    dialog.deleteLater()


class Picker:
    """First step, in the same dialog as the existing permission editor."""
    def __init__(self, form, name, access):
        self.t = t = access.t
        self.app = QComboBox()
        self.app.setObjectName("ConnectionApp")
        for key, app in links.APPS.items():
            self.app.addItem(t(app.title),key)
        form.addRow(t("Приложение"),self.app)
        self.detect = access.control.muted("")
        form.addRow(self.detect)
        self.name = name
        self.format = QComboBox()
        self.format.addItems(["JSON","TOML"])
        self.section = QLineEdit("mcpServers")
        self.section.setToolTip(t("Имя раздела. Латинские буквы, цифры, дефис и подчёркивание."))
        self.section.setMaxLength(64)
        self.custom = QHBoxLayout()
        self.custom.addWidget(self.format)
        self.custom.addWidget(self.section,1)
        form.addRow(t("Формат и раздел"),self.custom)
        self.form = form
        self.format.currentTextChanged.connect(lambda value: self.section.setText(
            "mcp_servers" if value == "TOML" else "mcpServers"))
        self.app.currentIndexChanged.connect(self.update)
        self.update()

    def update(self):
        key = self.app.currentData()
        t = self.t
        app = links.APPS[key]
        link = links.default_link(key)
        if not self.name.isModified():
            self.name.setText(t(app.title))
        self.form.setRowVisible(self.custom, key == "custom")
        if link.path:
            state = t("Приложение найдено") if links.installed(key) else t("Установка не подтверждена")
            config = t("Файл найден") if Path(link.path).is_file() else t("Файл не найден")
            hint = f"MCP · STDIO · {link.kind.upper()}   /   {state}   /   {config}"
        elif key == "bot":
            hint = t("Grok Bot запускает MCP в облаке. Локальный EXE там недоступен. Откройте инструкцию без создания клиента.")
        elif key == "rest":
            hint = t("REST · Только этот ПК. Ключ будет показан один раз. Затем можно экспортировать OpenAPI.")
        else:
            hint = t("MCP · STDIO · Выберите файл или экспортируйте настройки для ручного подключения.")
        self.detect.setText(hint)

    def valid(self):
        return self.app.currentData() != "custom" or bool(re.fullmatch(
            r"[a-zA-Z_][\w-]{0,63}", self.section.text().strip(), re.ASCII))

    def link(self):
        key = self.app.currentData()
        if key == "custom":
            return links.Link(key, "", self.format.currentText().lower(),self.section.text().strip())
        return links.default_link(key)

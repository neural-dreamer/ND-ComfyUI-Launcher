# SPDX-License-Identifier: GPL-3.0-or-later
"""Owner review of a selected workflow and its model allowlists."""
import sqlite3
import nd_access_qt as aq
from html import escape
from pathlib import Path

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import QCheckBox, QLineEdit, QPlainTextEdit, QWidget
from nd_layout_qt import WorkflowSectionButton
from PySide6.QtWidgets import (QComboBox,QDialog,QDialogButtonBox,QFileDialog,QFormLayout,
    QHBoxLayout,QLabel,QMessageBox,QTreeWidgetItem,QVBoxLayout)
from nd_api import ApiError
from nd_generation import MODES
from nd_graphs import Refused,digest
from nd_generation_contract import MAX_FILE, MAX_HOURS, MAX_ITERATION
from nd_user_graph import analyze, Catalog, MODELS, disk


def relative(path,base):
    try:
        return Path(path).resolve(strict=True).relative_to(base.resolve(strict=True)).as_posix()
    except (OSError,ValueError):
        return None


def open_workflow(tasks,levels):
    t = tasks.t
    try:
        root = tasks.store.hub.snapshot.root
        folder = disk.local(root,"ComfyUI","user","default","workflows")
        path,_ = QFileDialog.getOpenFileName(tasks,t("Выберите JSON из каталога воркфлоу"),str(folder),"JSON (*.json)")
        if not path:
            return
        name = relative(path,folder)
        if not name:
            raise Refused("outside_catalog")
        dialog = Review(tasks,levels,name)
        if dialog.exec()==QDialog.Accepted:
            tasks.refresh()
        dialog.deleteLater()
    except (Refused,OSError,ValueError,TypeError) as exc:
        problem(tasks,exc)


def problem(tasks, exc, *, action="register"):
    """Explain the next step. Keep technical identifiers in expandable details."""
    t = tasks.t
    code = str(exc) if isinstance(exc, Refused) else {
        "start":"launch_failed", "check":"preflight_failed"
    }.get(action, "invalid_workflow")
    if code in ("missing_model","model_ambiguous","invalid_model_paths","unsafe_model"):
        hint=t("Проверьте имена моделей и пути. Каждый файл должен находиться ровно в одном каталоге.")
    elif code in ("invalid_image","invalid_audio","oversized","input_required","invalid_dimensions"):
        hint=t("Проверьте формат, разрешение и лимиты файлов в настройках API.")
    elif code in ("file_quota","ticket_quota","cache_quota","disk_space_required"):
        hint=t("Проверьте свободное место и лимиты файлов в настройках API.")
    elif code=="metadata_required":
        hint=t("Для сверки результата MOSS перезапустите ComfyUI без --disable-metadata.")
    elif code=="missing_local_depth":
        hint=t("Для MOSS требуется локальная модель в ComfyUI/models/depthanything. Проверьте папку и её подключение.")
    elif code in ("managed_server_required","not_managed","server_not_ready"):
        hint=t("Запустите ComfyUI из этого лаунчера и дождитесь готовности сервера.")
    elif code=="model_paths_changed_restart_required":
        hint=t("Пути к моделям изменились. Перезапустите ComfyUI и повторите проверку.")
    elif code in ("runtime_changed","instance_changed"):
        hint=t("Сервер сменился или остановился. Дождитесь готовности и повторите проверку.")
    elif code in ("build_changed","build_unavailable","no_build","wrong_target"):
        hint=t("Проверьте выбранную сборку и заново откройте окно заданий.")
    elif code in ("permissions_changed","not_granted","stopped"):
        hint=t("Обновите список и проверьте права клиента, срок и состояние задания.")
    elif code=="local_only":
        hint=t("Для проверки схемы отключите доступ из локальной сети и перезапустите ComfyUI.")
    elif code=="port_busy":
        hint=t("Порт занят. Проверьте запущенные серверы или выберите другой порт на вкладке «Запуск».")
    elif code=="busy":
        hint=t("Дождитесь окончания текущей операции.")
    elif code in ("invalid_profile","conflicting_arguments","unknown_profile","invalid_port"):
        hint=t("Проверьте профиль, порт и дополнительные аргументы на вкладке «Запуск».")
    elif action=="start":
        hint=t("Откройте консоль лаунчера и проверьте параметры запуска.")
    elif code=="queue_unknown":
        hint=t("Не удалось проверить очередь ComfyUI. Проверьте доступность API /prompt и повторите попытку.")
    elif code=="unsupported_server":
        hint=t("Для генерации нужна ComfyUI 0.48.0 или новее. Проверьте версию сервера.")
    elif code in ("preflight_failed","not_confirmed"):
        hint=t("Не удалось получить данные от ComfyUI. Проверьте консоль и повторите проверку.")
    elif code=="schema_changed_legacy":
        hint=t("Старая схема. Нажмите «Проверить схему» и подтвердите сверку.")
    elif code.startswith(("missing_component","schema_changed","incompatible_port","output_changed",
                          "invalid_choice","invalid_number")):
        hint=t("Проверьте ноду, её входы и выбранные значения в ComfyUI. Место ошибки указано в подробностях.")
    elif code.startswith(("unsupported_node_","unreviewed_topology","unsupported_proxy","invalid_subgraphs")):
        hint=t("Неизвестный узел или структура подграфов. Поддерживается проверенная схема MOSS Ultimate TI2I v1.")
    elif code.startswith(("disable_","unsupported_outputs","unsupported_resolution","unsupported_attention")):
        hint=t("MOSS требует текстовый режим без LLM, конструкторов и референсов. Сохранение PNG включено, суффикс пустой, индекс 0, размер кратен 32.")
    elif code=="contract_changed":
        hint=t("Граф или модель изменились. Откройте файл заново.")
    elif action=="check":
        hint=t("Проверьте граф в ComfyUI и повторите сверку.")
    else:
        hint=t("Выберите поддерживаемый граф из каталога сборки. Для сложных связей попробуйте экспорт в формате API.")
    title = {"start":"Не удалось запустить ComfyUI", "check":"Задание не изменено"}.get(action, "Регистрация воркфлоу")
    box = QMessageBox(QMessageBox.Warning, t(title), "", QMessageBox.Ok, tasks)
    box.setTextFormat(Qt.PlainText)
    box.setText(hint)
    box.setDetailedText(code)
    box.exec()


class Registration(QThread):
    """Live schema discovery can take seconds. Only the GUI thread touches widgets."""
    def __init__(self,parent,callback):
        super().__init__(parent)
        self.callback=callback
        self.error=None

    def run(self):
        try:
            self.callback()
        except Exception as exc:
            self.error=exc


class OptionalLimit(QWidget):
    """An empty or malformed entry never grants unlimited access."""
    changed = Signal()

    def __init__(self, t, initial, maximum, minimum=1):
        super().__init__()
        self.minimum,self.maximum = minimum,maximum
        row = QHBoxLayout(self)
        row.setContentsMargins(0,0,0,0)
        self.number = QLineEdit(str(initial))
        self.number.setAccessibleName(t("Положительное целое число"))
        self.number.setPlaceholderText(t("Положительное целое число"))
        self.unlimited = QCheckBox(t("Без ограничений"))
        row.addWidget(self.number,1)
        row.addWidget(self.unlimited)
        self.number.textChanged.connect(self.update_state)
        self.unlimited.toggled.connect(self.update_state)
        self.update_state()

    def valid(self):
        text = self.number.text().strip()
        return self.unlimited.isChecked() or (0<len(text)<=len(str(self.maximum))
            and text.isascii() and text.isdecimal() and self.minimum<=int(text)<=self.maximum)

    def update_state(self):
        self.number.setDisabled(self.unlimited.isChecked())
        self.number.setStyleSheet("" if self.valid() else "border: 1px solid #e46370")
        self.number.setToolTip(f"{self.minimum} – {self.maximum}")
        self.changed.emit()

    def value(self):
        if not self.valid():
            raise ValueError("invalid_limit")
        return None if self.unlimited.isChecked() else int(self.number.text())


class Review(QDialog):
    worker=None

    def reject(self):
        if self.worker is None:
            super().reject()

    def registered(self):
        worker,self.worker=self.worker,None
        worker.deleteLater()
        self.setEnabled(True)
        self.submit.setText(self.t("Сохранить") if getattr(self,"edit_ticket",None) else self.t("Зарегистрировать"))
        if worker.error is None:
            self.accept()
        elif getattr(self,"edit_ticket",None) and getattr(worker.error,"proposed",None):
            if QMessageBox.question(self,self.t("Изменения"),str(worker.error)+"\n"+
                    self.t("Принять проверенную схему для выбранных параметров?"),QMessageBox.Yes|QMessageBox.No,
                    QMessageBox.No)==QMessageBox.Yes:
                self.approved_schema=worker.error.proposed
                self.register()
        else:
            problem(self.tasks,worker.error)

    def __init__(self,tasks,levels,name):
        super().__init__(tasks)
        self.tasks,self.name,self.alternatives = tasks,name,{}
        self.root = tasks.store.hub.snapshot.root
        self.files = {}
        self.t = t = tasks.t
        self.doc,self.graph = analyze(self.root,name)
        self.setWindowTitle(t("Регистрация воркфлоу")+" · "+tasks.windowTitle())
        screen=self.screen().availableGeometry()
        self.resize(min(910,screen.width()-48),min(865,screen.height()-50))
        layout=QVBoxLayout(self)
        layout.setSpacing(10)
        owner=tasks.owner
        form=QFormLayout()
        self.mode=QComboBox()
        for title,mode in zip((levels[0],"Продолжение подтверждаю я","Продолжение выбирает клиент"),MODES):
            self.mode.addItem(t(title),mode)
        self.hours=OptionalLimit(t,24,MAX_HOURS)
        self.budget=OptionalLimit(t,1,MAX_ITERATION)
        form.addRow(t("Режим"),self.mode)
        form.addRow(t("Срок действия, ч"),self.hours)
        form.addRow(t("Лимит запусков"),self.budget)
        layout.addLayout(form)
        layout.addWidget(owner.control.muted(t("Каждый следующий запуск требует проверенный результат. Без делегирования его подтверждает владелец.")))
        summary=QLabel()
        summary.setTextFormat(Qt.PlainText)
        summary.setWordWrap(True)
        summary.setTextInteractionFlags(Qt.TextSelectableByMouse)
        description=name+"   ·   "+self.doc["source"].upper()+"   →   "+" + ".join(self.doc["output"]["types"]).upper()
        detail_title=t("Ноды и SHA-256")
        details=", ".join(self.doc["components"])
        if self.doc.get("source")=="nd-moss":
            fixed=self.doc["fixed"]
            summary.setToolTip(details)
            description=(name+"  ·  ND MOSS Ultimate   →   PNG × "+str(self.doc["output"]["batch"])
                         +f'   ·   {fixed["width"]}×{fixed["height"]}   ·   CFG {fixed["cfg"]}   ·   {t("Шаги")} {fixed["steps"]}'
                         +"\n"+t("LLM и SageAttention выключены. PNG может содержать граф и текст."))
            detail_title=t("Модели, LoRA и SHA-256")
            details=" · ".join(fixed["models"])
        summary.setText(description)
        layout.addWidget(summary)
        self.details=QPlainTextEdit()
        self.details.setReadOnly(True)
        self.details.setTabChangesFocus(True)
        self.details.setPlainText(details+"\nSHA-256   "+self.doc["graph_sha256"])
        self.details.setFixedHeight(self.details.fontMetrics().lineSpacing()*4+16)
        self.details_toggle=WorkflowSectionButton(detail_title,self.details,False)
        layout.addWidget(self.details_toggle)
        layout.addWidget(self.details)
        aq.setup(self,layout,form)
        self.tree=owner.tree(layout,"workflowFields",[150,194,300,76],
                              [t("Параметр"),t("Нода и вход"),t("Значение или варианты"),"ND UI"])
        layout.removeWidget(self.tree)
        layout.addWidget(self.tree,1)
        actions=QHBoxLayout()
        actions.addWidget(owner.control.button(t("Настроить параметр…"),lambda:aq.configure(self)))
        actions.addWidget(owner.control.button(t("Предпросмотр"),lambda:aq.preview(self)))
        actions.addWidget(owner.control.button(t("Недоступные параметры…"),lambda:aq.show_locked(self)))
        self.tree.itemDoubleClicked.connect(lambda *_:aq.configure(self))
        actions.addStretch()
        layout.addLayout(actions)
        self.refs=self.doc.get("references",[self.doc["reference"]] if self.doc["reference"] else [])
        self.remote_inputs=QCheckBox(t("Разрешить клиенту передавать референсы"))
        if self.refs:
            self.ref_row=QHBoxLayout()
            self.roles=QComboBox()
            for ref in self.refs:
                self.roles.addItem(ref["type"]+" · "+ref["node"],ref["node"])
            self.ref_row.addWidget(self.roles,1)
            self.pick=owner.control.button(t("Выбрать референс…"),self.choose_file)
            self.ref_row.addWidget(self.pick)
            self.ref_row.addWidget(self.remote_inputs)
            layout.addLayout(self.ref_row)
            self.remote_inputs.toggled.connect(self.update_submit)
        links=QHBoxLayout()
        self.links=QCheckBox(t("Ссылки API на 10 минут"))
        self.local_links=QCheckBox(t("Открыть клиенту локальные пути"))
        self.local_links.setToolTip(t("Локальный клиент увидит путь к копии в кеше. Путь действует до удаления файла."))
        self.local_links.setEnabled(False)
        self.links.toggled.connect(self.local_links.setEnabled)
        links.addWidget(self.links)
        links.addWidget(self.local_links)
        links.addStretch()
        layout.addLayout(links)
        layout.addWidget(owner.control.muted(t("Клиент может менять только отмеченные параметры. Остальные значения берутся из файла.")))
        buttons=QDialogButtonBox(QDialogButtonBox.Ok|QDialogButtonBox.Cancel)
        self.submit=buttons.button(QDialogButtonBox.Ok)
        self.submit.setText(t("Зарегистрировать"))
        self.hours.changed.connect(self.update_submit)
        self.budget.changed.connect(self.update_submit)
        self.update_submit()
        buttons.accepted.connect(self.register)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.populate()
        self.tree.itemChanged.connect(lambda *_:aq.custom_selection(self))

    def populate(self):
        self.tree.clear()
        for key,c in self.fields.items():
            item=QTreeWidgetItem(self.tree,[key,c["id"],"","✓" if key in self.doc["nd_ui"] else ""])
            item.setData(0,Qt.UserRole,key)
            item.setCheckState(0,Qt.Checked if key in self.doc["controls"] else Qt.Unchecked)
            aq.display(self,item,key)

    def choose_file(self):
        i=self.roles.currentIndex()
        ref=self.refs[i]
        ext=ref["type"]
        path,_=QFileDialog.getOpenFileName(self,self.t("Выбрать референс…"),"",ext+" (*."+ext.lower()+")")
        if path:
            self.files[ref["node"]]=Path(path)
            self.roles.setItemText(i,ext+" · "+ref["node"]+" · "+Path(path).name)
            self.update_submit()

    def update_submit(self):
        remote=self.remote_inputs.isChecked()
        if self.refs:
            self.pick.setDisabled(remote)
        self.submit.setEnabled(self.hours.valid() and self.budget.valid() and self.daily.valid()
                               and (remote or len(self.refs)==len(self.files)))

    def register(self):
        if not self.submit.isEnabled() or self.worker is not None:
            return
        try:
            store,client,mode=self.tasks.store,self.tasks.client,self.mode.currentData()
            options=dict(workflow=self.name,budget=self.budget.value(),hours=self.hours.value(),expected=digest(self.doc),
                         links=self.links.isChecked(),local_links=self.local_links.isChecked(),
                         alternatives=self.alternatives,client_files=self.remote_inputs.isChecked(),
                         fixed_files=None if self.remote_inputs.isChecked() else self.files.copy())
            options.update(policy=aq.policy(self),daily=self.daily.value())
            def save():
                if getattr(self,"edit_ticket",None):
                    return store.revise(client,self.edit_ticket,options["policy"],options["expected"],getattr(self,"approved_schema",None))
                created=[]
                try:
                    for cid in self.clients:
                        created.append((cid,store.register(cid,"user",mode,**options)))
                except Exception:
                    for cid,ticket in created:
                        store.remove(cid,ticket)
                    raise
            if self.doc["source"]=="nd-moss" or options["fixed_files"] or len(self.clients)>1 or any(
                    self.fields[k].get("folder") for k in options["policy"]["keys"]):
                self.worker=Registration(self,save)
                self.worker.finished.connect(self.registered)
                self.submit.setText(self.t("Проверка графа…"))
                self.setEnabled(False)
                self.worker.start()
                return
            save()
            self.accept()
        except (Refused,ApiError,OSError,ValueError,sqlite3.Error) as exc:
            problem(self.tasks,exc)

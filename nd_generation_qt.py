# SPDX-License-Identifier: GPL-3.0-or-later
"""Owner-only assignment and preview controls."""
from pathlib import Path
import sqlite3
import time

from PySide6.QtCore import Qt, QSize, QTimer
from nd_generation_contract import MAX_ITERATION
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import (QComboBox,QDialog,QDialogButtonBox,QFileDialog,QFormLayout,
    QGridLayout,QHBoxLayout,QLabel,QMessageBox,QToolButton,QVBoxLayout,QTreeWidgetItem)

from nd_api import ApiError
from nd_user_graph_qt import open_workflow, Registration, problem, OptionalLimit
from nd_generation import NAMES, MODES
from nd_graphs import Refused

TITLE = "Воркфлоу и генерация"
WORKFLOWS = ("Инверсия цвета", "Палитра по PNG", "4 превью и RealESRGAN ×2", "Видео и звук · 1 с")
LEVELS = ("Всегда спрашивать", "Генерация без запроса, превью выбираю я", "Генерация и выбор превью клиентом")
ERROR = "Проверьте задание, доступ к сборке и исходный PNG 512 × 512 до 4 МБ."


SERVER_LABELS = {
    "stopped": ("Остановлен", "Запустите ComfyUI из этого лаунчера для проверки схем и моделей."),
    "starting": ("Запускается…", "Дождитесь готовности сервера. Окно можно оставить открытым."),
    "ready": ("Готов", ""),
    "stopping": ("Останавливается…", "Дождитесь завершения работы сервера."),
    "shared": ("Доступ по сети", "Для проверки схемы отключите доступ из локальной сети и перезапустите ComfyUI."),
    "unavailable": ("Недоступен", "Проверьте выбранную сборку и заново откройте окно заданий."),
}


def expiry_text(timestamp):
    from datetime import datetime, timezone, timedelta
    try:
        local = time.localtime(timestamp)
        return time.strftime("%d.%m %H:%M" if local.tm_year==time.localtime().tm_year else "%d.%m.%Y %H:%M",local)
    except (OverflowError,ValueError,OSError):
        return (datetime(1970,1,1,tzinfo=timezone.utc)+timedelta(seconds=timestamp)).strftime("%d.%m.%Y %H:%M UTC")


class TestAssignments(QDialog):
    """A diagnostic registration never starts a job or changes permissions."""
    def __init__(self, parent, control):
        super().__init__(parent)
        self.t = t = control.tr
        self.hub = hub = control.hub
        self.target = hub.snapshot.target if hub else None
        self.setWindowTitle(t("Тестовые задания"))
        self.resize(min(620, self.screen().availableGeometry().width()-40), 310)
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.client = QComboBox()
        self.client.setPlaceholderText(t("Выберите клиента"))
        for item in hub.clients() if hub else ():
            if not item["revoked"] and item["build"] == self.target.build_id:
                self.client.addItem(item["name"]+" · "+item["id"][:10], item["id"])
        self.client.setCurrentIndex(-1)
        form.addRow(t("Клиент"),self.client)
        self.recipe,self.mode = QComboBox(),QComboBox()
        for label,name in zip(WORKFLOWS,NAMES):
            self.recipe.addItem(t(label),name)
        for label,mode in zip(LEVELS,MODES):
            self.mode.addItem(t(label),mode)
        form.addRow(t("Тест"),self.recipe)
        form.addRow(t("Режим"),self.mode)
        layout.addLayout(form)
        if not self.client.count():
            layout.addWidget(control.muted(t("Добавьте клиента этой сборки в разделе «API и интеграции».")))
        layout.addWidget(control.muted(t("Задание появится в списке клиента. Генерация автоматически не запускается.")))
        layout.addWidget(control.muted(t("На 24 часа. Один запуск и, для четырёх превью, один финал. Права клиента действуют всегда. Для нового запуска создайте новое задание.")))
        self.hint = QLabel()
        self.hint.setWordWrap(True)
        self.hint.setMinimumHeight(self.hint.fontMetrics().lineSpacing()*3)
        layout.addWidget(self.hint)
        self.recipe.currentIndexChanged.connect(self.update_hint)
        self.update_hint()
        row = QHBoxLayout()
        row.addStretch()
        self.register = control.button(t("Зарегистрировать"),self.add,"Primary")
        self.register.setEnabled(False)
        self.register.setAutoDefault(False)
        self.client.currentIndexChanged.connect(lambda i:self.register.setEnabled(i>=0))
        row.addWidget(self.register)
        close = QDialogButtonBox(QDialogButtonBox.Close)
        close.rejected.connect(self.reject)
        row.addWidget(close)
        layout.addLayout(row)

    def update_hint(self):
        self.hint.setText(self.t(("Без входного файла. PNG 128 × 128.",
            "Выберите PNG 512 × 512 до 4 МБ. Результат — PNG 256 × 256.",
            "Нужны PNG 512 × 512 до 4 МБ и models/upscale_models/RealESRGAN_x2.pth. Выбор откроется в подтверждениях после получения превью.",
            "Синтетический тон и 12 кадров. Результаты MP4 и FLAC.")[self.recipe.currentIndex()]))

    def add(self):
        client = self.client.currentData()
        if not client:
            return
        name = self.recipe.currentData()
        raw = None
        try:
            if name in ("reference","variants"):
                path,_ = QFileDialog.getOpenFileName(self,self.t("Входное изображение"),"","PNG (*.png)")
                if not path:
                    return
                with Path(path).open("rb") as handle:
                    raw = handle.read(4194305)
            if self.hub.snapshot.target != self.target:
                raise Refused("build_changed")
            self.hub.generation.register(client,name,self.mode.currentData(),raw)
            self.accept()
        except (OSError,Refused,sqlite3.Error,ValueError,ApiError):
            QMessageBox.warning(self,self.windowTitle(),self.t(ERROR))

class Tasks(QDialog):
    def __init__(self,access,client):
        super().__init__(access)
        self.owner,self.t,self.store = access,access.t,access.hub.generation
        self.client = client["id"]
        self.target = access.hub.snapshot.target
        self.launching = self.start_failed = False
        self.previous_state = None
        self.worker = None
        t = self.t
        self.setWindowTitle(t(TITLE)+" · "+client["name"])
        self.resize(min(990,self.screen().availableGeometry().width()-40),min(605,self.screen().availableGeometry().height()-45))
        layout = QVBoxLayout(self)
        row = QHBoxLayout()
        self.custom=access.control.button(t("Добавить из каталога…"),lambda:open_workflow(self,LEVELS),"Primary")
        row.addWidget(self.custom)
        self.manage=access.control.button(t("Срок и доступ…"),self.manage_access)
        row.addWidget(self.manage)
        self.pause=access.control.button(t("Приостановить"),self.pause_access)
        row.addWidget(self.pause)
        row.addStretch()
        self.drop = access.control.button(t("Отозвать задание"),self.remove)
        row.addWidget(self.drop)
        layout.addLayout(row)
        self.tree = access.tree(layout,"generationUsage",[185,300,175,115,95],
                                [t("Воркфлоу"),t("Режим"),t("Расход / лимит · остаток"),t("До"),"ID"])
        layout.removeWidget(self.tree)
        layout.addWidget(self.tree,1)
        status = QHBoxLayout()
        labels = QVBoxLayout()
        labels.setSpacing(2)
        self.server_label = QLabel()
        self.server_label.setObjectName("TaskServer")
        self.server_hint = access.control.muted("")
        self.server_hint.setTextFormat(Qt.PlainText)
        self.server_hint.setWordWrap(True)
        labels.addWidget(self.server_label)
        labels.addWidget(self.server_hint)
        status.addLayout(labels, 1)
        self.start = access.control.button(t("Запустить ComfyUI"), self.start_server, "Accent")
        self.start.setAutoDefault(False)
        self.recheck = access.control.button(t("Проверить схему"), self.revalidate)
        self.recheck.setAutoDefault(False)
        status.addWidget(self.start)
        status.addWidget(self.recheck)
        layout.addLayout(status)
        actions=QHBoxLayout()
        self.inspect=access.control.button(t("История запусков"),self.history)
        self.extend=access.control.button(t("Увеличить лимит…"),self.increase)
        actions.addWidget(self.inspect)
        actions.addWidget(self.extend)
        self.attach=access.control.button(t("Добавить файлы…"),self.add_files)
        self.attach.setToolTip(t("Передать выбранные результаты и сопутствующие файлы клиенту этого задания."))
        actions.addWidget(self.attach)
        actions.addStretch()
        actions.addWidget(access.control.button(t("Обновить"),self.refresh))
        layout.addLayout(actions)
        self.tree.itemSelectionChanged.connect(self.selected)
        self.tree.itemDoubleClicked.connect(lambda *_:self.history())
        self.timer=QTimer(self)
        self.timer.timeout.connect(self.usage)
        self.timer.start(2500)
        self.finished.connect(self.timer.stop)
        self.status_timer = QTimer(self)
        self.status_timer.timeout.connect(self.update_server)
        self.status_timer.start(400)
        self.finished.connect(self.status_timer.stop)
        close = QDialogButtonBox(QDialogButtonBox.Close)
        close.rejected.connect(self.reject)
        layout.addWidget(close)
        self.refresh()

    def server_state(self):
        snap = self.owner.hub.snapshot
        if snap.target != self.target or not snap.root or not snap.target.build_id:
            return "unavailable"
        if snap.state == "ready":
            if "--listen" in snap.local.flags:
                return "shared"
            if not (snap.process_id and snap.local.pid and snap.local.port):
                return "starting"
        return snap.state if snap.state in SERVER_LABELS else "unavailable"

    def update_server(self):
        control = self.owner.control
        # When the API is disabled its regular publication timer is stopped.
        if not control.listener:
            control.publish()
        state = self.server_state()
        if state == "stopped" and self.previous_state == "starting":
            self.start_failed = True
        elif state != "stopped":
            self.start_failed = False
        self.previous_state = state
        self.selected()

    def start_server(self):
        if self.worker or self.launching:
            return
        control = self.owner.control
        control.publish()
        if self.server_state() != "stopped":
            self.update_server()
            return
        self.launching = True
        self.start_failed = False
        self.selected()
        try:
            control.start_for_assignment(self.target)
        except (Refused, OSError, RuntimeError, ValueError, sqlite3.Error) as exc:
            problem(self, exc, action="start")
        finally:
            self.launching = False
            control.publish()
            self.update_server()

    def selected(self):
        r = self.owner.selected(self.tree)
        state = self.server_state()
        ready = state == "ready" and not self.launching
        usable = bool(r and r.get("recheck") and not r.get("locked", True) and (r["expires"] is None or r["expires"] > time.time()))
        self.drop.setEnabled(bool(r))
        self.manage.setEnabled(bool(r and r.get("workflow") and not self.worker))
        self.pause.setEnabled(self.manage.isEnabled())
        self.pause.setText(self.t("Возобновить") if r and r.get("paused") else self.t("Приостановить"))
        self.inspect.setEnabled(bool(r))
        self.attach.setEnabled(bool(r and r.get("workflow") and not self.worker))
        self.extend.setEnabled(bool(r and r.get("workflow") and r["budget"] is not None and not r.get("locked",True)))
        self.start.setVisible(state == "stopped")
        self.start.setEnabled(state == "stopped" and not self.launching and not self.worker)
        self.recheck.setEnabled(bool(ready and usable and not self.worker))
        title, hint = SERVER_LABELS[state]
        if self.launching:
            title, hint = SERVER_LABELS["starting"]
        elif state == "stopped" and self.start_failed:
            hint = "Сервер завершил работу до готовности. Проверьте консоль лаунчера."
        elif ready:
            if self.worker:
                hint = "Проверка графа…"
            elif not r:
                hint = "Выберите задание для проверки схемы."
            elif not r.get("recheck"):
                hint = "Для этого задания проверка схемы не требуется."
            elif not usable:
                hint = "Проверьте срок и состояние задания."
            elif r.get("legacy_schema"):
                hint = "Старая схема. Нажмите «Проверить схему» и подтвердите сверку."
            else:
                hint = "Проверка схемы не расходует запуски."
        phase = ("pending" if self.launching or state in ("starting", "stopping") else
                 "warning" if self.start_failed or state in ("shared", "unavailable") else state)
        label = self.server_label
        if label.property("phase") != phase:
            label.setProperty("phase", phase)
            label.style().unpolish(label)
            label.style().polish(label)
        label.setText("●  ComfyUI  ·  " + self.t(title))
        self.server_hint.setText(self.t(hint))
        self.recheck.setToolTip(self.t(hint))

    def usage(self):
        for index in range(self.tree.topLevelItemCount()):
            item=self.tree.topLevelItem(index)
            r=item.data(0,Qt.UserRole)
            try:
                stages,locked=self.store.history(self.client,r["ticket"])
                count=len(stages)
                value=(str(count)+" / ∞" if r["budget"] is None else
                       f'{count} / {r["budget"]}   ·   {r["budget"]-count}')
                if r.get("daily"):
                    from nd_access import usage
                    value+=" · "+str(usage(self.store.journal(self.client,r["ticket"])))+"/"+str(r["daily"])+" UTC"
                if r.get("paused"):
                    value=self.t("Пауза")+" · "+value
                if locked:
                    value=self.t("Остановлено")+" · "+str(count)
                if any(x["warnings"] for x in stages):
                    value="⚠ "+value
            except (Refused,sqlite3.Error,OSError,ValueError,KeyError,TypeError):
                value,locked="—",True
            r["locked"]=locked
            item.setData(0,Qt.UserRole,r)
            item.setText(2,value)
        self.selected()

    def reject(self):
        if self.worker is None:
            super().reject()

    def pause_access(self):
        row=self.owner.selected(self.tree)
        if row:
            try:
                self.store.manage(self.client,row["ticket"],paused=not row.get("paused"))
            except (Refused,sqlite3.Error) as exc:
                problem(self,exc)
            self.refresh()

    def manage_access(self):
        from nd_access_qt import manage
        try:
            manage(self,LEVELS)
        except (Refused,OSError,ValueError,sqlite3.Error) as exc:
            problem(self,exc)
        self.refresh()

    def revalidate(self):
        self.owner.control.publish()
        self.update_server()
        row = self.owner.selected(self.tree)
        if not row or self.worker is not None or not self.recheck.isEnabled():
            return
        t = self.t
        expected = (self.target, self.owner.hub.snapshot.process_id)
        if row.get("legacy_schema"):
            question = (t("Проверить граф и принять текущую схему для старого задания?") + "\n" +
                        t("У старых заданий нет описания прежних параметров. Права, срок, лимит и история сохранятся."))
        else:
            question = t("Сверить схему задания с работающей ComfyUI без генерации?")
        text = row["workflow"] + "\n\n" + question
        box = QMessageBox(QMessageBox.Question, t("Проверить схему"), "", QMessageBox.Yes|QMessageBox.No, self)
        box.setTextFormat(Qt.PlainText)
        box.setText(text)
        box.setDefaultButton(QMessageBox.No)
        if box.exec() != QMessageBox.Yes:
            return
        ticket = row["ticket"]
        self.owner.control.publish()
        self.update_server()
        if self.server_state() != "ready" or self.owner.hub.snapshot.process_id != expected[1]:
            problem(self, Refused("runtime_changed"), action="check")
            return
        self.worker = Registration(self, lambda: self.store.revalidate(self.client, ticket, expected_runtime=expected))
        self.worker.finished.connect(self._rechecked)
        self.recheck.setText(t("Проверка графа…"))
        self.setEnabled(False)
        self.worker.start()

    def _rechecked(self):
        worker, self.worker = self.worker, None
        worker.deleteLater()
        self.setEnabled(True)
        self.recheck.setText(self.t("Проверить схему"))
        self.refresh()
        if worker.error:
            problem(self, worker.error, action="check")
        else:
            QMessageBox.information(self,self.windowTitle(),self.t("Схема проверена. Задание сохранено."))

    def add_files(self):
        row=self.owner.selected(self.tree)
        if not row or self.worker:
            return
        paths,_=QFileDialog.getOpenFileNames(self,self.t("Передать выбранные результаты и сопутствующие файлы клиенту этого задания."))
        if not paths:
            return
        self.worker=Registration(self,lambda:self.store.attach(self.client,row["ticket"],[Path(x) for x in paths]))
        def done():
            w,self.worker=self.worker,None
            self.setEnabled(True)
            w.deleteLater()
            if w.error:
                problem(self,w.error)
            else:
                QMessageBox.information(self,self.windowTitle(),self.t("Файлы доступны клиенту в списке результатов."))
        self.worker.finished.connect(done)
        self.setEnabled(False)
        self.worker.start()

    def increase(self):
        r=self.owner.selected(self.tree)
        if not r or not self.extend.isEnabled():
            return
        dialog=QDialog(self)
        dialog.setWindowTitle(self.t("Увеличить лимит…"))
        layout=QVBoxLayout(dialog)
        layout.addWidget(QLabel(self.t("Новый общий лимит без продления срока")))
        minimum=r["budget"]+1
        field=OptionalLimit(self.t,minimum,MAX_ITERATION,minimum)
        if minimum>MAX_ITERATION:
            field.unlimited.setChecked(True)
            field.unlimited.setEnabled(False)
        layout.addWidget(field)
        buttons=QDialogButtonBox(QDialogButtonBox.Ok|QDialogButtonBox.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        field.changed.connect(lambda: buttons.button(QDialogButtonBox.Ok).setEnabled(field.valid()))
        layout.addWidget(buttons)
        dialog.resize(440,dialog.sizeHint().height())
        ok=dialog.exec()
        dialog.deleteLater()
        if ok:
            try:
                self.store.increase(self.client,r["ticket"],field.value())
            except (ApiError,Refused,sqlite3.Error,OSError,ValueError,KeyError):
                QMessageBox.warning(self,self.windowTitle(),self.t("Проверьте срок и состояние задания."))
            self.refresh()

    def history(self):
        r=self.owner.selected(self.tree)
        if r:
            from nd_history_qt import History
            dialog=History(self,r)
            dialog.exec()
            dialog.deleteLater()

    def refresh(self):
        selected=self.owner.selected(self.tree)
        self.tree.clear()
        self.drop.setEnabled(False)
        for r in self.store.list(self.client, owner=True):
            levels = (LEVELS[0],"Продолжение подтверждаю я","Продолжение выбирает клиент") if r.get("workflow") else LEVELS
            fields = [r.get("workflow") or self.t(WORKFLOWS[NAMES.index(r["graph"])]),self.t(levels[MODES.index(r["mode"])]),
                      "—",self.t("Бессрочно") if r["expires"] is None else expiry_text(r["expires"]),r["ticket"][:10]]
            item = QTreeWidgetItem(self.tree,fields)
            item.setData(0,Qt.UserRole,r)
            for i,value in enumerate(fields):
                item.setToolTip(i,r["ticket"] if i==4 else value)
            if r.get("workflow"):
                item.setToolTip(1,fields[1]+"\n"+self.t("Лимит запусков")+" · "+(self.t("Без ограничений") if r["budget"] is None else str(r["budget"])))

            if selected and r["ticket"]==selected["ticket"]:
                self.tree.setCurrentItem(item)
        self.usage()

    def remove(self):
        row = self.owner.selected(self.tree)
        if row and self.owner.confirm(self.t("Закрыть доступ к заданию и удалить локальный кэш? Запущенная генерация продолжится.")):
            try:
                self.store.remove(self.client,row["ticket"])
            except (Refused,sqlite3.Error):
                QMessageBox.warning(self,self.windowTitle(),self.t(ERROR))
            self.refresh()


def decide(access,row,allow):
    t,store = access.t,access.hub.generation
    client,ticket = row["client"],row["rid"]
    try:
        if not allow:
            if access.confirm(t("Отклонить все превью и отозвать задание?")):
                store.remove(client,ticket)
            return
        set_id,files = store.previews(client,ticket)
        dialog = QDialog(access)
        dialog.setWindowTitle(t("Выбор превью")+" · "+row["name"]+" · "+ticket[:8])
        layout = QVBoxLayout(dialog)
        layout.addWidget(QLabel(t("Выберите кадр. Клиент сможет увеличить только его.")))
        grid = QGridLayout()
        layout.addLayout(grid)
        side = max(96,min(224,(dialog.screen().availableGeometry().height()-230)//2))
        for i,data in enumerate(files):
            pix = QPixmap()
            if not pix.loadFromData(data,"PNG"):
                raise Refused("invalid_image")
            btn = QToolButton()
            btn.setIcon(QIcon(pix))
            btn.setIconSize(QSize(side,side))
            btn.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
            btn.setText("№ "+str(i+1))
            btn.clicked.connect(lambda _,index=i+1:dialog.done(10+index))
            grid.addWidget(btn,i//2,i%2)
        choice = dialog.exec()-10
        if 1<=choice<=4:
            store.choose(client,ticket,set_id,choice)
    except (OSError,Refused,sqlite3.Error):
        QMessageBox.warning(access,access.windowTitle(),t(ERROR))

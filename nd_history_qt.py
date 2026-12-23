# SPDX-License-Identifier: GPL-3.0-or-later
"""Local owner review of durable reservations and verified outputs."""
import sqlite3
import time

from PySide6.QtCore import Qt, QSize
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QLabel, QPlainTextEdit,
                              QTreeWidgetItem, QVBoxLayout)
from nd_graphs import Refused
from nd_layout_qt import panes

ERRORS=(Refused,sqlite3.Error,OSError,ValueError,KeyError,TypeError)


class History(QDialog):
    def __init__(self,tasks,row):
        super().__init__(tasks)
        self.tasks,self.ticket=tasks,row["ticket"]
        self.t=t=tasks.t
        self.setWindowTitle(t("История запусков")+" · "+row.get("workflow",self.ticket[:10]))
        self.resize(min(900,self.screen().availableGeometry().width()-40),min(640,self.screen().availableGeometry().height()-60))
        box=QVBoxLayout(self)
        self.summary=QLabel()
        self.summary.setWordWrap(True)
        self.summary.setTextFormat(Qt.PlainText)
        box.addWidget(self.summary)
        self.tree=tasks.owner.tree(box,"generationHistory",[140,132,180,145,140],
                                  [t("Этап"),t("Время"),t("Результат"),t("Проверка"),"SHA-256"])
        self.tree.setIconSize(QSize(84,68))
        self.tree.setMinimumHeight(125)
        box.removeWidget(self.tree)
        self.details=QPlainTextEdit()
        self.details.setReadOnly(True)
        self.details.setMinimumHeight(90)
        box.addWidget(panes(tasks.owner.control.window,"generationHistory",
                            self.tree,self.details,[385,185]),1)
        self.tree.currentItemChanged.connect(self.show_stage)
        buttons=QDialogButtonBox(QDialogButtonBox.Close)
        buttons.addButton(t("Обновить"),QDialogButtonBox.ActionRole).clicked.connect(self.refresh)
        buttons.rejected.connect(self.reject)
        box.addWidget(buttons)
        self.refresh()

    def refresh(self):
        self.tree.clear()
        self.details.clear()
        t=self.t
        try:
            stages,halted=self.tasks.store.history(self.tasks.client,self.ticket)
            self.summary.setText((t("Остановлено") if halted else t("История запусков"))+
                                 " · "+str(len(stages))+"   "+t("Текст промптов не сохраняется в истории лаунчера."))
            if not stages:
                self.summary.setText(t("Запусков пока нет"))
            for stage in stages:
                for index,file in enumerate(stage["files"] or [{}],1):
                    self.add_file(stage,index,file)
            if stages:
                self.tree.setCurrentItem(self.tree.topLevelItem(self.tree.topLevelItemCount()-1))
        except ERRORS:
            self.tree.clear()
            self.summary.setText(t("Проверьте срок и состояние задания."))

    def add_file(self,stage,index,file):
        t=self.t
        key=file.get("sha256","")
        state=t("Проверено") if key else t("Отправлено" if stage["accepted"] else "Зарезервировано")
        stamp=time.strftime("%d.%m %H:%M:%S",time.localtime(stage["ts"])) if stage["ts"] else "—"
        media=file.get("mime","image/png") if key else "—"
        label=media
        if file.get("width"):
            label+=f'  {file["width"]} × {file.get("height",file["width"])}'
        title=stage["stage"]+" · "+str(index)
        item=QTreeWidgetItem(self.tree,[title,stamp,label,state,key[:14]])
        lines=[]
        if "media_duration_mismatch" in stage["warnings"]:
            item.setText(3,"⚠ "+state)
            lines.append(t("Длительность видео и звука различается. Проверьте обрезку дорожки."))
        for kind,values in stage["durations"].items():
            lines.append(kind+" · "+", ".join(f"{v:.3f} s" for v in values))
        if media=="image/png":
            try:
                data=self.tasks.store.thumbnail(self.tasks.client,self.ticket,key)
                pix=QPixmap()
                if not pix.loadFromData(data,"PNG"):
                    raise Refused("invalid_image")
                item.setIcon(0,QIcon(pix.scaled(84,68,Qt.KeepAspectRatio,Qt.SmoothTransformation)))
            except ERRORS:
                item.setText(3,t("Кэш недоступен"))
        lines.extend(f"{k} = {v}" for k,v in stage["params"].items())
        if key:
            lines.append("SHA-256 · "+key)
        if stage["previous"]:
            lines.append("previous_sha256 · "+stage["previous"])
        item.setData(0,Qt.UserRole,"\n".join(lines))

    def show_stage(self,item,_previous):
        self.details.setPlainText(item.data(0,Qt.UserRole) if item else "")

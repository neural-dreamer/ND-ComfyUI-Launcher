# SPDX-License-Identifier: GPL-3.0-or-later
"""Custom nodes UI. All writers use the launcher's build reservation."""
import time
from pathlib import Path
from uuid import uuid4

from PySide6.QtCore import Qt, QUrl, QTimer
from PySide6.QtGui import QColor, QDesktopServices
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QHBoxLayout, QLabel,
    QLineEdit, QMessageBox, QPlainTextEdit, QTabWidget, QTreeWidget, QTreeWidgetItem,
    QVBoxLayout, QWidget)

from nd_layout_qt import columns, panes
import nd_nodes as nodes
import nd_operations as ops


def tree(headers):
    view = QTreeWidget()
    view.setRootIsDecorated(False)
    view.setAlternatingRowColors(True)
    view.setSelectionMode(QAbstractItemView.SingleSelection)
    view.setHeaderLabels(headers)
    return view


def selected(view):
    items = view.selectedItems()
    return items[0].data(0, Qt.UserRole) if len(items) == 1 and not items[0].isHidden() else None


class Packages(QTabWidget):
    def __init__(self, w, install, history, tr, button, colors, fmt, git, bridge, worker):
        super().__init__()
        self.setObjectName("PackageTabs")
        self.w, self.tr, self.fmt, self.colors, self.git = w, tr, fmt, colors, git
        self.worker, self.bridge = worker, bridge()
        self.bridge.done.connect(self.done)
        self.seq, self.rows, self.pending = 0, [], None
        self.checked = {}
        home, binpage = QWidget(), QWidget()
        for widget, title in zip((home, install, history, binpage), ("Установленные", "Установка", "История", "Корзина")):
            self.addTab(widget, tr(title))
        lay = QVBoxLayout(home)
        bar = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText(tr("Пакет, класс или воркфлоу"))
        self.search.setClearButtonEnabled(True)
        self.filters = QComboBox()
        self.filters.addItems(list(map(tr, ["Все пакеты", "Включены", "Отключены", "Только Git", "Без Git",
                                            "Есть изменения в Git", "Локальные правки", "Ошибки импорта",
                                            "Есть воркфлоу", "Есть требования", "Проблемы зависимостей", "Заблокированы"])))
        self.search.textChanged.connect(self.render)
        self.filters.currentIndexChanged.connect(self.render)
        bar.addWidget(self.search, 1)
        bar.addWidget(self.filters)
        bar.addWidget(button(tr("Обновить список"), lambda: self.refresh()))
        self.check = button(tr("Проверить обновления"), lambda: self.refresh(True))
        bar.addWidget(self.check)
        lay.addLayout(bar)
        self.note = QLabel()
        self.note.setTextFormat(Qt.PlainText)
        self.note.setWordWrap(True)
        lay.addWidget(self.note)
        self.list = tree(list(map(tr, ["Пакет", "Состояние", "Источник", "Версия", "Обновление"])))
        columns(w, self.list, "nodes.installed", [165, 125, 96, 110, 150])
        self.list.setMinimumHeight(130)
        self.list.itemSelectionChanged.connect(self.details)
        self.list.itemDoubleClicked.connect(lambda *_: self.open(False))
        self.preview = QPlainTextEdit()
        self.preview.setReadOnly(True)
        self.preview.setMinimumHeight(108)
        split = panes(w, "nodes", self.list, self.preview, [260, 230])
        lay.addWidget(split, 1)
        self.buttons = {}
        for group in [[("folder", "Папка"), ("repo", "Репозиторий"), ("deps", "Зависимости"), ("reinstall", "Переустановить")],
                      [("update", "Обновить"), ("toggle", "Отключить"), ("remove", "Удалить…")]]:
            line = QHBoxLayout()
            for key, title in group:
                btn = button(tr(title), lambda _, k=key: self.choose(k), "Danger" if key == "remove" else None)
                self.buttons[key] = btn
                line.addWidget(btn)
            line.addStretch()
            lay.addLayout(line)
        trash = QVBoxLayout(binpage)
        self.bin_note = QLabel()
        self.bin_note.setWordWrap(True)
        trash.addWidget(self.bin_note)
        self.bin = tree(list(map(tr, ["Исходная папка", "Размер", "Дата", "Инициатор", "Причина"])))
        columns(w, self.bin, "nodes.trash", [170, 105, 176, 110, 144])
        trash.addWidget(self.bin)
        self.location = QLabel()
        self.location.setTextFormat(Qt.PlainText)
        self.location.setWordWrap(True)
        self.location.setTextInteractionFlags(Qt.TextSelectableByMouse)
        trash.addWidget(self.location)
        self.bin.itemSelectionChanged.connect(self.location_changed)
        line = QHBoxLayout()
        line.addWidget(button(tr("Обновить список"), lambda: self.refresh()))
        line.addWidget(button(tr("Восстановить"), lambda: self.choose("restore"), "Accent"))
        line.addStretch()
        line.addWidget(button(tr("Удалить навсегда"), lambda: self.choose("purge"), "Danger"))
        trash.addLayout(line)
        self.details()

    def location_changed(self):
        info = selected(self.bin)
        self.location.setText(str(self.w.root / nodes.BIN / info["slot"] / "package") if info else "")

    def refresh(self, remote=False):
        self.seq += 1
        self.rows = []
        self.keep = getattr(selected(self.list), "path", None)
        self.list.clear()
        self.bin.clear()
        self.details()
        self.check.setEnabled(False)
        msg = self.tr("Чтение пакетов…") if self.w.root else self.tr("Сборка не выбрана")
        self.note.setText(msg)
        self.bin_note.setText(msg)
        if self.w.root:
            snap = self.w.api.snapshot()
            git = self.git(snap.root)
            seq = self.seq
            self.worker(self.bridge, (seq, snap.root, remote),
                        lambda: nodes.scan(snap, git, remote, lambda: self.seq != seq))

    def done(self, tag, data, error):
        if tag[0] != self.seq or self.w.root != tag[1]:
            return
        self.check.setEnabled(True)
        if error:
            self.note.setText(self.tr(str(error)))
            self.bin_note.setText(self.tr(str(error)))
            return
        self.rows, (items, invalid) = data
        for row in self.rows:
            key = row.path, row.commit, row.url, row.branch
            if tag[2]:
                self.checked[key] = row.update or "unknown"
            row.update = self.checked.get(key, "")
        self.render()
        self.bin_note.setText(self.tr("Папки хранятся до ручной очистки. Библиотеки Python остаются в сборке.")
                              + (self.tr(" Пропущено небезопасных записей — {0}", invalid) if invalid else ""))
        for info in items:
            it = QTreeWidgetItem([info["original"], self.fmt(info["size"]), info["date"][:19].replace("T", " "),
                                  info["actor"], self.tr("Переустановка" if info["reason"] == "reinstall" else "Удаление")])
            it.setData(0, Qt.UserRole, info)
            self.bin.addTopLevelItem(it)

    def render(self, *_):
        tr = self.tr
        text = self.search.text().strip().casefold()
        idx = self.filters.currentIndex()
        keep = getattr(selected(self.list), "path", getattr(self, "keep", None))
        self.list.clear()
        first = None
        for row in self.rows:
            if not (True, not row.disabled, row.disabled, row.git, not row.git, row.update == "different",
                    row.dirty, row.state == "failed", row.graphs, row.requirements, row.problems, row.error)[idx]:
                continue
            if text not in " ".join([row.name, row.url, *row.graphs, *row.classes]).casefold():
                continue
            status = ("Заблокирован" if row.error else "Отключён" if row.disabled or row.state == "off"
                      else "Ошибка импорта" if row.state == "failed" else "Включён")
            update = {"current": "Актуален", "different": "Другая ревизия", "ahead": "Локально новее",
                      "unknown": "Нет данных", "": "Не проверялось"}[row.update]
            it = QTreeWidgetItem([row.name, tr(status), "—" if row.error else "Git" if row.git else tr("Без Git"),
                                  row.version or row.commit[:9] or "—", tr(update) if row.git else "—"])
            it.setData(0, Qt.UserRole, row)
            it.setToolTip(0, str(row.path))
            color = "RED" if row.error or row.state == "failed" else "MUTED" if row.disabled else "GREEN"
            it.setForeground(1, QColor(self.colors[color]))
            if row.update == "different":
                it.setForeground(4, QColor(self.colors["YELLOW"]))
            self.list.addTopLevelItem(it)
            if first is None or row.path == keep:
                first = it
        if first:
            self.list.setCurrentItem(first)
        self.note.setText(tr("Показано {0} из {1}  ·  Локальные правки — {2}  ·  Проблемы зависимостей — {3}",
                             self.list.topLevelItemCount(), len(self.rows), sum(bool(r.dirty) for r in self.rows),
                             sum(r.problems for r in self.rows)))
        self.details()

    def describe(self, row):
        tr = self.tr
        na = tr("Нет данных")
        git = tr("Да" if row.dirty else "Нет") if row.dirty is not None else na
        state = tr({"loaded": "Загружен", "failed": "Ошибка импорта", "off": "Отключён"}.get(row.state, "Нет данных"))
        lines = [str(row.path), tr("Размер") + " · " + (self.fmt(row.size) if row.ids and row.stamp else na),
                 tr("Источник") + " · " + (row.url or ("Git · " + na if row.git else tr("Архив или локальная папка"))),
                 tr("Ветка") + " · " + (row.branch or na) + "    Git · " + (row.commit or na),
                 tr("Локальные правки") + " · " + git + "    " + tr("Импорт") + " · " + state,
                 tr("Воркфлоу") + " · " + (", ".join(sorted(row.graphs)) or tr("Совпадений нет")),
                 tr("Классы") + " · " + (", ".join(sorted(row.classes)) or na)]
        if row.error:
            lines.insert(0, tr(row.error))
        if row.flags:
            lines.append(" · ".join(map(tr, row.flags)))
        if row.partial:
            lines.append(tr("Анализ неполный. Проверь графы и требования вручную."))
        lines.append("requirements.txt · " + (tr("Требования и владельцы") if row.requirements else na))
        for req, version, status, conflict, owners in row.requirements:
            label = tr(dict(missing="Не установлена", ok="Версия подходит", mismatch="Другая версия", unknown="Нет данных")[status])
            if conflict:
                label += " · " + tr("Конфликт требований")
            lines.append(f"  {req}   →   {version or '—'}   ·   {label}   ·   {', '.join(owners)}")
        return "\n".join(lines)

    def details(self):
        row = selected(self.list)
        self.preview.setPlainText(self.describe(row) if row else self.tr("Выбери пакет"))
        for key, btn in getattr(self, "buttons", {}).items():
            ok = bool(row and not row.error)
            if ok and key in ("update", "reinstall"):
                ok = bool(row.url and row.commit and row.branch and row.dirty is False and not (row.path / ".gitmodules").exists())
                btn.setToolTip("" if ok else self.tr("Нужны чистый Git, ветка и проверяемый origin."))
            if ok and key == "deps":
                ok = (row.path / "requirements.txt").is_file()
            if ok and key == "repo":
                ok = bool(row.url)
            if key == "toggle":
                btn.setText(self.tr("Включить" if row and row.disabled else "Отключить"))
            btn.setEnabled(ok)

    def open(self, repo):
        row = selected(self.list)
        if row and not row.error:
            if repo and row.url:
                QDesktopServices.openUrl(QUrl(row.url))
            elif not repo and row.path.is_dir() and not nodes.linked(row.path):
                self.w._open_dir(row.path)


    def defer(self, callback):
        if not self.w.running:
            return False
        tr = self.tr
        if QMessageBox.question(self, tr("ComfyUI"),
                                tr("Вернуться к подтверждению после остановки ComfyUI? Сохраняется только последняя заявка до закрытия окна."),
                                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes:
            self.pending = self.w.operations.target, callback
        return True

    def stopped(self):
        pending, self.pending = self.pending, None
        if pending:
            def resume():
                if pending[0] == self.w.operations.target:
                    pending[1]()
            QTimer.singleShot(0, resume)

    def confirm(self, key, rows):
        tr = self.tr
        titles = dict(remove="Удаление", toggle="Вкл / Выкл", restore="Восстановить", purge="Удалить навсегда",
                      update="Обновить", deps="Зависимости", reinstall="Переустановить")
        row = rows[0]
        box = QMessageBox(self.w)
        box.setWindowTitle(tr(titles[key]))
        box.setTextFormat(Qt.PlainText)
        box.setIcon(QMessageBox.Warning)
        if isinstance(row, dict):
            box.setText(row["original"] + "  ·  " + self.fmt(row["size"]) + "\n" +
                        str(self.w.root / nodes.BIN / row["slot"] / "package"))
            note = tr("Восстановить в исходную папку?") if key == "restore" else tr("Вся папка будет удалена без возможности восстановления.")
        else:
            summary = "\n".join(r.path.name + "  ·  " + self.fmt(r.size) + ("  ·  " + tr("Локальные правки") if r.dirty else "")
                                for r in rows[:6])
            box.setText(summary + ("\n…" if len(rows) > 6 else "") + ("\n" + str(row.path) if len(rows) == 1 else ""))
            box.setDetailedText("\n\n".join(self.describe(r) for r in rows))
            note = tr("Проверь источник и требования пакетов в подробностях.")
            if key == "remove":
                graphs = ", ".join(sorted(row.graphs)) or tr("Совпадений нет")
                edits = tr("Да" if row.dirty else "Нет") if row.dirty is not None else tr("Нет данных")
                note = (tr("Воркфлоу") + " · " + graphs[:300] + ("…" if len(graphs)>300 else "") + "\n" +
                        tr("Локальные правки") + " · " + edits + "\n" +
                        tr("Список графов может быть неполным. Настройки, модели и изменения переместятся вместе с папкой. Ссылки и Junction блокируют перенос. Библиотеки Python останутся.") )
            if key == "reinstall":
                note = row.url + "\n" + tr("Новая копия заменит папку. Старая копия со всеми настройками останется в корзине.")
            if key == "deps" or (key == "update" and self.w.chk_deps.isChecked()):
                note += "\n" + tr("Установка зависимостей может изменить общие библиотеки Python.")
            if key in ("update", "reinstall") and any(r.git and (r.dirty is not False or not r.url) for r in rows):
                note += "\n" + tr("Пакеты с правками или неполными данными Git будут пропущены.")
        box.setInformativeText(note)
        alt = box.addButton(tr("Отключить"), QMessageBox.ActionRole) if key == "remove" and not row.disabled else None
        accept = box.addButton(tr("В корзину" if key == "remove" else titles[key]), QMessageBox.AcceptRole)
        cancel = box.addButton(QMessageBox.Cancel)
        box.setDefaultButton(cancel)
        box.setEscapeButton(cancel)
        box.exec()
        if box.clickedButton() is accept:
            return key
        if alt and box.clickedButton() is alt:
            return "toggle"

    def choose(self, key, rows=None):
        if key in ("folder", "repo"):
            return self.open(key == "repo")
        w, tr = self.w, self.tr
        if rows is None:
            row = selected(self.bin if key in ("restore", "purge") else self.list)
            rows = [row] if row else []
        if not rows or (key in ("remove", "purge", "restore", "reinstall") and len(rows) != 1):
            QMessageBox.information(w, tr("Кастомные ноды"), tr("Выбери пакет"))
            return
        if self.defer(lambda: self.choose(key, rows)) or not w._ensure_idle():
            return
        action = self.confirm(key, rows)
        if not action:
            return
        try:
            self.execute(action, rows)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(w, tr("Кастомные ноды"), tr(str(exc)))

    def batch(self, action, paths):
        if self.w.root:
            git = self.git(self.w.root)
            if self.defer(lambda: self.batch(action, paths)):
                return
            if not paths or not self.w._ensure_idle():
                if not paths:
                    QMessageBox.information(self, self.tr("Кастомные ноды"), self.tr("Выбери пакет"))
                return
            snap = self.w.api.snapshot()
            if getattr(self, "_batch_busy", False):
                return
            self._batch_busy = True
            bridge = self.batch_bridge = type(self.bridge)()
            bridge.setParent(self)
            def ready(target, data, error):
                self._batch_busy = False
                bridge.deleteLater()
                if target != self.w.operations.target:
                    return
                if error:
                    QMessageBox.warning(self, self.tr("Кастомные ноды"), self.tr(str(error)))
                    return
                rows = [row for row in data[0] if row.path in paths]
                self.choose(action, rows)
            bridge.done.connect(ready, Qt.QueuedConnection)
            self.worker(bridge, self.w.operations.target, lambda: nodes.scan(snap, git))

    def log(self, key, row, ok):
        w = self.w
        entry = dict(name=row["original"] if isinstance(row, dict) else row.path.name,
                     path="" if isinstance(row, dict) else str(row.path),
                     url="" if isinstance(row, dict) else row.url, ok=ok,
                     action=key, when=time.strftime("%d.%m.%Y %H:%M"))
        w._set_cfg("install_history", [entry, *(w.cfg.get("install_history") or [])[:99]])
        w._fill_install_history()

    def execute(self, key, rows):
        w, tr, root = self.w, self.tr, self.w.root
        git = self.git(root)
        nodes.ensure_stopped(root)
        if key in ("update", "deps", "reinstall"):
            steps = []
            def prepare(row):
                before = w.tasks.errors
                def finish():
                    self.log(key, row, w.tasks.errors == before)
                try:
                    path = nodes.verify(root, row, git, key != "deps")
                    if key == "deps":
                        if not (path / "requirements.txt").is_file():
                            raise ValueError(tr("У выбранных нод нет requirements.txt."))
                        commands = w._deps_steps([path])
                    elif key == "update":
                        commands = [("git pull · " + row.name, git,
                                     [*nodes.GIT_OPTIONS, "pull", "--ff-only", "--no-recurse-submodules", row.url,
                                      "refs/heads/" + row.branch], path, {"GIT_TERMINAL_PROMPT": "0"})]
                        def after():
                            if before == w.tasks.errors and w.chk_deps.isChecked():
                                if nodes.directory(path) != row.ids[1]:
                                    raise ValueError(tr("Папка или сборка изменилась. Обнови список."))
                                nodes.inspect_tree(path)
                                return w._deps_steps([path])
                        commands.append(after)
                    else:
                        store = nodes.local(root, nodes.BIN)
                        store.mkdir(exist_ok=True)
                        nodes.directory(store)
                        dest = store / ("new-" + uuid4().hex)
                        def replace():
                            if before == w.tasks.errors:
                                nodes.swap(root, row, dest, git)
                        commands = [("git clone · " + row.name, git,
                                     [*nodes.GIT_OPTIONS, "clone", "--progress", "-b", row.branch, "--",
                                      row.url, str(dest)], store, {"GIT_TERMINAL_PROMPT": "0"}), replace]
                    return commands + [finish]
                except Exception:
                    self.log(key, row, False)
                    raise
            steps.extend(lambda r=r: prepare(r) for r in rows)
            if key == "update":
                steps += w._post_update_steps("nodes")
            title = tr(dict(update="Обновить", reinstall="Переустановка", deps="Зависимости")[key])
            w.tasks.run(title, steps, operation=ops.UPDATE if key == "update" else ops.INSTALL)
            return
        service = w.operations
        job = service.begin_maintenance(service.owner, ops.INSTALL, ops.Request(service.target))
        if not job.job_id:
            raise ValueError(tr("Дождись окончания текущей операции."))
        failed = True
        try:
            for row in rows:
                ok = False
                try:
                    if key == "toggle":
                        nodes.toggle(root, row)
                    elif key == "remove":
                        nodes.move_to_bin(root, row)
                    elif key in ("restore", "purge"):
                        nodes.take(root, row, key == "purge")
                    else:
                        raise ValueError(key)
                    ok = True
                finally:
                    self.log(key, row, ok)
            failed = False
        finally:
            service.finish(job, failed=failed)
            w.refresh_nodes()
            w._refresh_src_status()
            w.refresh_workflows()

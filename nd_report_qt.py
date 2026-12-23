# SPDX-License-Identifier: GPL-3.0-or-later
"""Local diagnostics without enabling the listener. Use the same sanitized readers as HTTP."""
import json
from threading import Thread
import time

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QDialog, QHBoxLayout,
                               QMessageBox, QPlainTextEdit, QTreeWidget, QTreeWidgetItem, QVBoxLayout)

import nd_envcheck
from nd_layout_qt import columns, panes
from nd_inspection import READS, inspect_section, CONTROL_EVENTS, CONTROL_ERRORS

LABELS = dict(environment="Окружение и версии", profiles="Профили запуска", process="Процесс ComfyUI",
              queue="Очередь ComfyUI", hardware="GPU, память и диски", workflows="Воркфлоу и NDESC",
              packages="Пакеты Python и ноды", models="Каталоги моделей", downloads="Состояние загрузок",
              backups="Точки восстановления", diagnostics="Ошибки и диагностика", environment_check="Проверка Python")
SOURCE = {"python": "Python", "disk": "Диск", "launcher": "Лаунчер", "comfyui": "ComfyUI", "disk+system": "Диск и система",
          "system+gpu": "Система и GPU", "disk+launcher": "Диск и лаунчер", "launcher+comfyui": "Лаунчер и ComfyUI"}
STATES = dict(ok="Доступно", unavailable="Нет данных", partial="Частично", stopped="ComfyUI не запущен",
              ready="Сервер готов", starting="Запуск выполняется", stopping="Остановка выполняется")
EXPLANATIONS = {'import_or_missing': 'Одна проблема может дать несколько сигналов. Сверьте статус пакетов в разделе «Пакеты Python и ноды».',
                'rgthree_rendering': 'rgthree · Проверьте отображение нод при включённом Node 2.0.',
                'manager_missing': 'Флаг --enable-manager включён. Установите comfyui-manager или отключите флаг.',
                'patch_triton_vae': 'KJNodes · PatchTritonVAE недоступна без Triton. Проверьте, использует ли граф эту ноду.',
                'package_import_failed': 'Не удалось импортировать пакет нод. Проверьте его зависимости.',
                'startup': 'Проверьте путь к сборке и доступность порта.',
                'incompatible': 'Проверьте версии Python и зависимостей.',
                'memory': 'Проверьте доступную RAM и VRAM.',
                'cuda': 'Проверьте GPU, драйвер и сборку Torch.'}
ERRORS = dict(rgthree_rendering="rgthree · Node 2.0", manager_missing="ComfyUI Manager не установлен",
              control=CONTROL_EVENTS["control"], startup="Ошибка запуска", memory="Нехватка памяти", missing="Отсутствует компонент",
              incompatible="Несовместимость версий", cuda="Ошибка CUDA", **{"import": "Ошибка импорта"})
REASONS = dict(device_unknown="Устройство не определено",
               no_run_history="Нет сведений о запуске в этой сессии", not_running="ComfyUI не запущен",
               server_not_ready="Сервер ещё не готов", process_pending="Процесс запускается",
               unverified_process="Не удалось подтвердить владельца порта", server_unavailable="Сервер не ответил корректно",
               version_unknown="Версии указаны только там, где есть метаданные", gpu_unavailable="Нет данных датчиков GPU",
               gpu_sensor_unavailable="Часть датчиков GPU недоступна", external_not_probed="Внешние пути скрыты и не проверялись",
               directory_access_denied="Доступ ограничен", not_directory="Вместо папки указан файл",
               directory_timeout="Каталог не ответил вовремя", network_unavailable="Сетевой ресурс недоступен",
               directory_missing="Не найден каталог", directory_unreadable="Нет доступа к каталогу",
               linked_entry_skipped="Ссылка пропущена", ndesc_missing="Не найдены карточки NDESC",
               invalid_ndesc="Карточка NDESC повреждена", unsupported_ndesc="Версия NDESC не поддерживается",
               limit="Достигнут лимит чтения", metadata_unreadable="Не удалось прочитать метаданные",
               access_restricted="Доступ ограничен", invalid_backup="Не удалось прочитать точку восстановления",
               python_patch_unknown="Версия Python указана без номера исправления", invalid_model_paths="Не удалось прочитать пути моделей",
               ram_unavailable="Нет данных о RAM", build_disk_unavailable="Нет данных о диске сборки",
               backups_disk_unavailable="Нет данных о диске бэкапов", build_unavailable="Сборка ComfyUI не найдена.")


IMPORT_STATUS = dict(loaded="Загружено", failed="Ошибка импорта", disabled="Отключено",
                     disabled_by_flag="Отключено параметром запуска", unconfirmed="Импорт не подтверждён")
EVENT_CODES = dict(ERRORS | CONTROL_EVENTS | CONTROL_ERRORS, launch="Запуск ComfyUI", custom_imports="Импорт нод",
                   ready="Сервер готов", stopped="ComfyUI не запущен")


CHECK_WARNING = "Проверка запускает Python сборки, pip check и импорт ONNX Runtime и OpenCV. Разрешайте только для доверенной сборки."
CHECK_LABELS = dict(ok="Проверено", issues="Проблемы зависимостей", missing="Не установлен пакет",
                    check_failed="Сбой проверки", incomplete="Проверка неполная", timeout="Истекло время проверки",
                    import_failed="Ошибка импорта", pip_missing="Не найден pip", verified="Поставщик подтверждён",
                    ambiguous="Несколько совпадений", unverified="Поставщик не подтверждён",
                    match="Совпадает", different="Не совпадает", unknown="Нет данных")
REASONS.update(busy="Уже идёт проверка Python", wrong_build="Сборка изменилась",
               python_missing="Не найден python.exe", empty_python="Пустой файл python.exe",
               launch_failed="Не удалось запустить Python")


def python_summary(t, data):
    if data["reason"]:
        return t(REASONS[data["reason"]])
    pip = data["pip"]
    count = len(pip["issues"])
    cuda = data["onnxruntime"]["cuda"]
    return ("pip check · " + t(CHECK_LABELS[pip["status"]]) + (f" ({count})" if count else "")
            + "     ONNX CUDA · " + ("—" if cuda is None else t("Да" if cuda else "Нет")))


def python_lines(t, data):
    if data["reason"]:
        return []
    lines = []
    warnings = {
        "onnxruntime_overlap":"Несколько пакетов предоставляют ONNX Runtime. Обновление одного может заменить общие файлы.",
        "cv2_overlap":"Несколько пакетов предоставляют OpenCV. Проверьте активный пакет перед обновлением.",
        "onnxruntime_cuda_unavailable":"Провайдер CUDA недоступен в ONNX Runtime. Это не влияет на доступность CUDA в PyTorch."
    }
    for code in data.get("warnings",[]):
        if code in warnings:
            lines.append("[!] "+t(warnings[code]))
    for issue in data["pip"]["issues"]:
        actual = t("Установлено: ") + issue["installed"] if issue["installed"] else t("Не установлена")
        lines.append(f"  [!] {issue['package']} {issue['version']}  →  {issue['dependency']}{issue['required'] or ''}  ·  {actual}")
    for key, title in (("onnxruntime", "ONNX Runtime"), ("cv2", "OpenCV")):
        mod = data[key]
        lines.append("")
        lines.append(f"{title} {mod['version'] or '—'}  ·  " + t(CHECK_LABELS[mod["status"]]))
        if key == "onnxruntime" and mod["status"] == "ok":
            lines.append("  " + t("Заявленные провайдеры") + " · " + (", ".join(mod["providers"] or []) or "—"))
        lines.append("  " + t(CHECK_LABELS[mod["attribution"]]) + (" · " + mod["supplier"] if mod["supplier"] else ""))
        for row in mod["candidates"]:
            line = f"    {row['name']} {row['version'] or '—'}   ·   RECORD SHA-256    PYD · " + t(CHECK_LABELS[row["record"]])
            if "dll_record" in row:
                line += "    DLL · " + t(CHECK_LABELS[row["dll_record"]])
                if row["record"] == "match" and row["dll_record"] == "different":
                    line = "[!] " + line
            lines.append(line)
    return lines


def disk_text(t, disk):
    title = {"ok": "Свободно на диске", "low": "Мало места на диске", "critical": "Критически мало места на диске"}
    volume = disk["volume"] or t("Диск сборки" if disk["role"] == "build" else "Диск бэкапов")
    return f"{t(title[disk['space']])} {volume}  {disk['free_bytes']/2**30:.1f} / {disk['total_bytes']/2**30:.1f} {t('ГБ')}"


def summary(t, section, data, reasons):
    if not data:
        return reasons or "—"
    if section == "environment_check":
        return python_summary(t, data)
    if section == "environment":
        v = data["versions"]
        return " · ".join(f"{k} {v.get(k.lower()) or '—'}" for k in ("ComfyUI", "Python", "Torch"))
    if section == "process":
        fields = [t(STATES.get(data["state"], data["state"]))]
        if data["pid"]:
            fields.extend((f"PID {data['pid']}", data["device"] or t("Устройство не определено")))
        return " · ".join(fields)
    if section == "profiles":
        name = next((r["name"] for r in data["items"] if r["selected"]), "—")
        return t("Выбрано") + f" · {name}"
    if section == "queue":
        return t("В работе и в очереди") + f" · {data['remaining']}"
    if section == "hardware":
        fields = [f"VRAM {g['vram_used_mib']/1024:.1f}/{g['vram_total_mib']/1024:.1f} {t('ГБ')}" for g in data["gpu"]]
        if data["ram"]:
            ram = data["ram"]
            fields.append(f"RAM {(ram['total_bytes']-ram['available_bytes'])/2**30:.1f}/{ram['total_bytes']/2**30:.1f} {t('ГБ')}")
        for d in data["disks"]:
            if d["space"] != "ok":
                fields.insert(0, "[!] " + disk_text(t, d))
            elif d["role"] == "build":
                fields.append(disk_text(t, d))
        return " · ".join(fields) or reasons
    if section == "diagnostics":
        return " · ".join(t(ERRORS[f["category"]]) + f" ×{f['count']}" for f in data["findings"]) or (
            reasons or t("Признаков ошибок не обнаружено"))
    if section == "packages":
        count = len(data["potential_conflicts"])
        return (f"Python · {len(data['python'])}     custom_nodes · {len(data['custom_nodes'])}"
                + ("     [!] " + t("Возможные конфликты") + f" · {count}" if count else ""))
    if section == "workflows":
        return f"JSON · {len(data['items'])}     NDESC · {sum(bool(x['ndesc']) for x in data['items'])}"
    return t("Всего записей") + f" · {len(data['items'])}"


class ReportDialog(QDialog):
    collected = Signal(object)

    def __init__(self, control):
        super().__init__(control.window)
        self.control, self.t = control, control.tr
        t = self.t
        self.setWindowTitle(t("Диагностика сборки"))
        self.resize(1050, 705)
        box = QVBoxLayout(self)
        box.setContentsMargins(18, 16, 18, 16)
        row = QHBoxLayout()
        self.hint = control.muted("")
        row.addWidget(self.hint, 1)
        self.examples = control.button(t("Тестовые задания"), self.test_assignments)
        row.addWidget(self.examples)
        self.python = control.button(t("Проверить Python"), self.check_python)
        self.python.setToolTip(t(CHECK_WARNING))
        row.addWidget(self.python)
        self.copy = control.button(t("Копировать весь отчёт"), self.copy_all)
        self.reload = control.button(t("Обновить отчёт"), self.refresh, "Accent")
        row.addWidget(self.copy)
        row.addWidget(self.reload)
        box.addLayout(row)
        self.table = QTreeWidget()
        self.table.setRootIsDecorated(False)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setHeaderLabels([t("Диагностика сборки"), t("Доступность"), t("Сводка по разделам"),
                                    t("Источник данных"), t("Получено")])
        columns(control.window, self.table, "diagnostics", [170, 125, 238, 155, 103], (2,))
        self.details = QPlainTextEdit()
        self.details.setObjectName("Console")
        self.details.setReadOnly(True)
        self.table.setMinimumHeight(110)
        self.details.setMinimumHeight(86)
        self.splitter = panes(control.window, "diagnostics", self.table, self.details, [600, 300])
        box.addWidget(self.splitter, 1)
        self.table.currentItemChanged.connect(self.show_details)
        self.collected.connect(self.finish)
        self.refresh()

    def test_assignments(self):
        from nd_generation_qt import TestAssignments
        dialog = TestAssignments(self, self.control)
        if dialog.exec():
            QMessageBox.information(self, self.t("Тестовые задания"),
                                    self.t("Задание добавлено в «Воркфлоу и генерация» выбранного клиента."))
        dialog.deleteLater()

    def check_python(self):
        t = self.t
        if QMessageBox.question(self, t("Проверка Python"), t(CHECK_WARNING),
                                QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Cancel) == QMessageBox.Yes:
            self.refresh(probe=True)

    def refresh(self, *, probe=False):
        self.python.setEnabled(False)
        self.copy.setEnabled(False)
        self.copy.setText(self.t("Копировать весь отчёт"))
        self.reload.setEnabled(False)
        self.hint.setText(self.t("Проверяю Python…" if probe else "Собираю сведения…"))
        snap = self.control.snapshot()
        def work():
            try:
                result = {k: inspect_section(snap, k) for k in READS}
                if probe:
                    data = nd_envcheck.run(snap)
                    result["environment_check"] = dict(**snap.identity(), section="environment_check",
                        source="python", observed_at=time.time(), data=data, status=data["status"],
                        reasons=[data["reason"]] if data["reason"] else [])
            except Exception:
                result = None
            try:
                self.collected.emit(result)
            except RuntimeError:
                pass  # Owner already closed this view.
        Thread(target=work, daemon=True).start()

    def finish(self, result):
        previous = self.table.currentItem()
        key = previous.data(0, Qt.UserRole) if previous else "diagnostics"
        self.table.clear()
        self.details.clear()
        self.reload.setEnabled(True)
        self.python.setEnabled(True)
        if not result or result["environment"]["build_id"] != self.control.window.operations.target.build_id:
            self.hint.setText(self.t("Не удалось прочитать метаданные"))
            return
        if "environment_check" in result:
            key = "environment_check"
        self.result = result
        self.copy.setEnabled(True)
        self.hint.setText(self.t("Только чтение · Выберите строку для просмотра подробностей."))
        for k, r in result.items():
            reason = " · ".join(self.t(REASONS.get(x, x)) for x in r["reasons"])
            line = summary(self.t, k, r["data"], reason)
            stamp = time.strftime("%H:%M:%S", time.localtime(r["observed_at"]))
            item = QTreeWidgetItem(self.table, [self.t(LABELS[k]), self.t(STATES[r["status"]]),
                                                line, self.t(SOURCE[r["source"]]), stamp])
            item.setToolTip(2, line)
            item.setToolTip(1, reason)
            item.setData(0, Qt.UserRole, k)
            if k == key:
                self.table.setCurrentItem(item)

    def show_details(self, item, _old):
        if item:
            r = self.result[item.data(0, Qt.UserRole)]
            lines = [item.text(0) + "  ·  " + item.text(2)]
            lines.extend(self.t(REASONS.get(k, k)) for k in r["reasons"] if self.t(REASONS.get(k, k)) != item.text(2))
            data = r["data"]
            if data:
                if r["section"] == "environment_check":
                    lines.extend(python_lines(self.t, data))
                elif "items" in data:
                    for it in data["items"]:
                        if r["section"] == "workflows":
                            card = it["ndesc"] or {}
                            lines.append("  ·  ".join(filter(None, (it["path"], "NDESC "+it["match"],
                                                                   card.get("title"), card.get("category")))))
                            for key in ("models", "classes"):
                                for row in it.get(key, []):
                                    lines.append("    " + row["name"] + "  ·  " + row["status"])
                        else:
                            if r["section"] == "models" and it.get("reason") in REASONS:
                                it = dict(it, reason=self.t(REASONS[it["reason"]]))
                            lines.append("  ·  ".join(f"{k} = {v}" for k, v in it.items() if v is not None))
                elif r["section"] == "packages":
                    for clash in data["potential_conflicts"]:
                        lines.append("[!]  " + self.t("Возможные конфликты") + " · " + clash["module"] +
                                     "  —  " + ", ".join(clash["providers"]))
                    for name in ("custom_nodes", "python"):
                        lines.append(name)
                        for pkg in data[name]:
                            version = pkg["version"] or (self.t("Файл без версии пакета")
                                                         if pkg.get("version_source") == "single_file" else "—")
                            status = " · " + self.t(IMPORT_STATUS[pkg["import_status"]]) if name == "custom_nodes" else ""
                            lines.append(f"  {pkg['name']}   {version}{status}")
                elif r["section"] == "environment":
                    lines.append("  ·  ".join(data[k] for k in ("os", "os_release", "architecture")))
                    lines.extend(f"{k}   {v or '—'}" for k, v in data["versions"].items())
                elif r["section"] == "diagnostics":
                    lines.extend(self.t(EXPLANATIONS[h["code"]]) for h in data.get("explanations",())
                                 if h["code"] in EXPLANATIONS)
                    lines.extend(data["missing"])
                    for event in data["events"]:
                        stamp = time.strftime("%H:%M:%S", time.localtime(event["ts"]))
                        lines.append(stamp + "  ·  " + self.t(EVENT_CODES[event["code"]]))
                elif r["section"] == "hardware":
                    lines.extend(disk_text(self.t, d) for d in data["disks"])
                    lines.append(json.dumps(data, ensure_ascii=False, indent=2))
                elif r["section"] == "process":
                    lines.append(" ".join(data["flags"]))
                    lines.append(json.dumps({k:v for k,v in data.items() if k != "flags"}, ensure_ascii=False, indent=2))
                else:
                    lines.append(json.dumps(data, ensure_ascii=False, indent=2))
            self.details.setPlainText("\n".join(lines))

    def copy_all(self):
        QApplication.clipboard().setText(json.dumps(self.result, ensure_ascii=False, indent=2))
        self.copy.setText(self.t("Скопировано"))

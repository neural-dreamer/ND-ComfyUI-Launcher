# SPDX-License-Identifier: GPL-3.0-or-later
"""Admit on the launcher thread. Workers receive no Qt objects."""
import json
import threading
import time

from PySide6.QtCore import QTimer
import nd_operations as ops
import nd_maintenance
import nd_service_contract as sc
from nd_catalog import Index


REASONS = {
    "backup_permission_required": "Для защиты перед изменением разрешите создание точек этому клиенту.",
    'missing_python': 'В сборке не найден Python.',
    'empty_python': 'Файл Python пуст. Восстановите интерпретатор сборки.',
    'python_unusable': 'Не удалось запустить проверку Python 3.',
    'pip_unavailable': 'В Python этой сборки не работает pip.',
    'command_start_failed': 'Не удалось запустить процесс. Проверьте исполняемый файл и права доступа.',
    'command_timeout': 'Превышено время ожидания команды.',
    'command_failed': 'Команда завершилась с ошибкой.',
    'model_already_exists': 'Файл с таким именем уже есть. Проверьте размер и SHA-256.',
    'model_location_unavailable': 'Каталог модели недоступен. Проверьте подключённые пути.',
    'model_scan_incomplete': 'Проверка модели не завершена. Обновите каталог и проверьте изменения путей.',
    'model_status_unknown': 'Не удалось определить наличие модели. Проверьте настройки каталогов.',
}


def update_mode(t, mode):
    return t({"core":"Только ядро","core_dependencies":"Ядро и зависимости",
              "dependencies":"Зависимости текущей версии"}.get(mode,mode))


def describe_plan(t, data):
    lines=[]
    def line(key, label):
        value=data.get(key)
        if value is not None and value!=[]:
            if key=="mode":
                value=update_mode(t,value)
            if key in ("free_bytes","backup_free_bytes","required_bytes","backup_bytes"):
                value=f"{value:,}".replace(","," ")
            if value=="local_or_unknown":
                value=t("Локальная папка или источник неизвестен")
            if isinstance(value,list):
                value=", ".join(map(str,value))
            lines.append(t(label)+"  ·  "+str(value))
    for key,label in {
        "package":"Пакет","point":"Точка восстановления","slot":"ID корзины",
        "mode":"Режим обновления","current_tag":"Текущий тег","current_commit":"Текущий коммит",
        "target_tag":"Целевой тег","requirements_added":"Добавленные требования","requirements_removed":"Убранные требования",
        "free_bytes":"Свободно в сборке, байт","backup_free_bytes":"Свободно для копии, байт",
        "required_bytes":"Резерв в сборке, байт","backup_bytes":"Оценка копии, байт","local_changes":"Локальные правки",
        "source":"Источник","origin":"Файл источника","version":"Версия",
        "target_commit":"Целевой коммит" if "target_tag" in data else "Git HEAD","destination":"Назначение","root_index":"Номер корня",
        "bytes":"Байт","size":"Байт","flags":"Внутри пакета","workflow_count":"Зависимые воркфлоу",
        "workflows":"Воркфлоу","files":"Файлов","areas":"Разделы","prune":"Будут удалены",
        "new":"Новых файлов","possibly_replaced":"Возможных замен","move_to_trash":"В корзину",
        "conflicts":"Конфликты"}.items():
        line(key,label)
    if data.get("risks"):
        lines.append("")
        for risk in data["risks"]:
            lines.append("• "+t(WARNINGS.get(risk,risk)))
    undo=data.get("rollback","none")
    lines.append("\n"+t("Откат")+"  ·  "+t(sc.LABELS.get(undo,UNDO.get(undo,undo))))
    return "\n".join(lines)


WARNINGS={
    "workflow_detection_incomplete":"Поиск может не выявить все зависимые графы.",
    "whole_package_including_settings":"В корзину переместится весь пакет с локальными файлами.",
    "requirements_not_installed":"Изменились требования Python. В этом режиме пакеты не устанавливаются.",
    "gpu_guard":"Проверим PyTorch и CUDA до и после. Смена сборки PyTorch запрещена.",
    "official_core":"Обновление официального ядра без команд пользователя и пакетов нод.",
    "verified_backup":"Перед изменениями будет создана полная точка восстановления.",
    "local_changes":"Есть локальные правки.",
    "dependent_workflows":"Изменение может повлиять на найденные графы.",
    "external_git_content":"Загрузится сторонний код из GitHub.",
    "third_party_code":"Установщик выполнит сторонний код с правами пользователя.",
    "third_party_code_on_next_launch":"При следующем запуске ComfyUI возможен запуск стороннего кода.",
    "changes_shared_environment":"Могут измениться общие зависимости Python.",
    "no_automatic_rollback":"Автоматического отката нет.",
    "permanent_deletion":"Удаление необратимо.",
    "replace_code_and_settings":"Будут заменены код и настройки сборки.",
    "cleanup_deferred":"Очистка старых копий будет отложена.",
    "retention_deletes_points":"Лимит хранения приведёт к удалению старых точек.",
    "external_model":"Модель поступит из внешнего источника. Проверка SHA-256 обязательна."}
UNDO={"none":"Недоступен","safety_point":"Страховочная точка","restore_previous_slot":"Предыдущая версия в корзине",
      "backup_if_available":"Из имеющейся резервной копии","manual_file_removal":"Удаление файла вручную"}


class Maintenance:
    def __init__(self, control):
        self.control=control
        self.w=control.window
        self.job=None
        self.writer=None
        self.generation=0
        self.timer=QTimer(control)
        self.timer.timeout.connect(self.tick)

    def config(self):
        w=self.w
        return dict(git=w.packages.git(w.root),protect=bool(w.cfg.get("backup_before_update")),keep=int(w.cfg.get("backup_keep",10)),
                    hf=w.edit_hf_token.text().strip(),civitai=w.edit_civ_token.text().strip(),
                    rules=w.cfg.get("model_manager_rules") or {},pin=w.cfg.get("dl_pin") or {},
                    queue=[dict(q) for q in w.dl_queue])

    def reserve(self, task):
        w=self.w
        if (self.writer or w.tasks.busy or w.transferring or w.dl_tasks.busy or w._backup_job
                or w._restart_pending or any(deadline>time.monotonic() for deadline,_ in w._browser_reservations.values())):
            return False
        if task.op=="download_model" and w.running:
            if not w._runtime_job or w._runtime_job.state!="ready" or w._stop_requested:
                return False
        else:
            kind=ops.RESTORE if task.op.startswith("backup_") else ops.INSTALL
            job=w.operations.begin_maintenance(w.operations.owner,kind,ops.Request(w.operations.target))
            if not job.job_id:
                return False
            self.job=job
        self.writer=task
        return True

    def refresh(self, task, public):
        w=self.w
        if task.op.startswith("node_"):
            key=task.op[5:]
            action={"disable":"toggle","enable":"toggle","dependencies":"deps","script":"script"}.get(key,key)
            w.packages.log(action,dict(original=public.get("package","—")),task.outcome[0]=="completed")
        if task.op.startswith("node_") or task.op in ("backup_restore","update_apply"):
            w.refresh_nodes()
            w.packages.refresh()
            w.refresh_workflows()
            w._refresh_src_status()
        if task.op.startswith("backup_") or task.op=="update_apply" or task.outcome[1].get("point"):
            w._refresh_backups()
        reason=task.outcome[1].get("reason")
        explanation=" · "+self.control.tr(REASONS[reason]) if reason in REASONS else ""
        w.console.system("API · "+self.control.tr(sc.LABELS[task.op])+" · "+task.outcome[0]+explanation,
                         error=task.outcome[0]=="failed")

    def tick(self):
        h=self.control.hub
        if not h:
            self.timer.stop()
            return
        refresh=[]
        with h.lock,h.db:
            for task in list(h.service.active.values()):
                if task.outcome:
                    if self.writer is task:
                        self.writer=None
                        if self.job:
                            self.w.operations.finish(self.job,failed=task.outcome[0]!="completed")
                            self.job=None
                        h.model_index=Index()
                        if task.op.startswith("node_") or task.op in ("backup_restore","update_apply"):
                            # Invalidate any outstanding launch approval for the old code.
                            self.generation+=1
                            h.snapshot=self.control.snapshot()
                        row=h.db.execute("SELECT result FROM service_jobs WHERE client=? AND rid=?",
                                         (task.client,task.rid)).fetchone()
                        refresh.append((task,json.loads(row[0]).get("plan",{}) if row else {}))
                    h.service.finish(task)
                elif task.phase=="queued":
                    if not h.online or task.invalid.is_set() or task.snapshot.target!=self.w.operations.target:
                        task.outcome=("interrupted",dict(reason="wrong_target"),None)
                        continue
                    try:
                        if task.expected and not self.reserve(task):
                            task.outcome=("failed",dict(reason="busy"),None)
                            continue
                        task.snapshot=self.control.snapshot()
                        task.phase="checking"
                        config={} if task.op=="environment_check" else self.config()
                        threading.Thread(target=nd_maintenance.run,args=(task,config),daemon=True).start()
                    except Exception:
                        task.outcome=("failed",dict(reason="worker_unavailable"),None)
            if not h.service.active:
                self.timer.stop()
            elif not self.timer.isActive():
                self.timer.start(120)
        for task,public in refresh:
            self.refresh(task,public)

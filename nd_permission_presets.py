# SPDX-License-Identifier: GPL-3.0-or-later
"""Local owner templates. Applying one copies modes, never a client, key or live reference."""
import json
import unicodedata

from nd_api import SCOPES, encode, policy

INITIAL = frozenset({"build.read", "workflows.read", "diagnostics.read"})
# Deliberately enumerate safe reads. A new action must not silently join this set.
READ_ONLY = INITIAL | {
    "runtime.read", "environment.read", "profiles.read", "process.read", "queue.read",
    "hardware.read", "packages.read", "models.read", "downloads.read", "backups.read",
    "model_files.read", "runtime.connect", "node.trash", "backup.compare",
}
OBSERVE = {"monitor.read", "monitor.cancel"}
CONTROL = {"runtime.start", "runtime.stop", "runtime.restart"}

BUILTINS = {
    "editor": ("Полный доступ к графам","Создание, запуск, вкладки и локальные ссылки. Перезапись и код сторонних нод требуют подтверждения."),
    "free_graph": ("Свободная генерация","Воркфлоу сборки и открытая вкладка, тексты, файлы и запуск. Сторонние ноды требуют подтверждения."),
    "graphs": ("Чтение графов и текстов", "Сохранённые графы и открытая вкладка, включая промпты и заметки. Без запуска."),
    "observe": ("Наблюдение", "Чтение, наблюдение и проверка версий без установки."),
    "create": ("Творчество", "Наблюдение, запуск ComfyUI и работа с заданиями генерации."),
    "maintain": ("Обслуживание", "Управление сборкой, загрузками и точками восстановления без генерации."),
    "none": ("Запретить всё", "Все права выключены. Ключ клиента сохранится."),
    "basic": ("Базовый доступ", "Версия лаунчера, воркфлоу и диагностика без запуска Python."),
    "read": ("Только чтение", "Отчёты, модели, ноды и бэкапы без запуска Python и управления сервером."),
    "control": ("Управление ComfyUI", "Чтение, наблюдение, запуск, остановка и перезапуск ComfyUI."),
    "assisted": ("Обслуживание с подтверждением", "Чтение и наблюдение сразу. Запуск Python и изменения по запросу."),
    "ask": ("Всегда спрашивать", "Все права в режиме «Спрашивать». Предпросмотр изменений доступен сразу."),
    "full": ("Полный доступ", "Без подтверждения, включая запуск кода, удаление пакетов и бэкапов."),
}


def templates():
    def modes(allowed=(), other="deny"):
        return policy({k: "allow" if k in allowed else other for k in SCOPES})
    observe = READ_ONLY | OBSERVE | {"node.check", "update.check"}
    return {
        "editor": dict(modes(observe | {"runtime.start","graph.read","editor.read","graph.text","graph.execute",
                                        "graph.edit","editor.open","graph.local"} |
                             {k for k in SCOPES if k.startswith("generation.") and k!="generation.free"}),
                       **{"graph.custom":"ask","graph.overwrite":"ask"}),
        "free_graph": dict(modes(observe | {"runtime.start","graph.read","editor.read","graph.text","graph.execute"} |
                                  {k for k in SCOPES if k.startswith("generation.") and k!="generation.free"}),
                           **{"graph.custom":"ask"}),
        "graphs": modes(INITIAL | {"graph.read","editor.read","graph.text"}),
        "observe": modes(observe),
        "create": modes(observe | {"runtime.start"} | {k for k in SCOPES if k.startswith("generation.")}),
        "maintain": modes({k for k in SCOPES if not k.startswith(("generation.","graph.","editor."))}),
        "none": modes(),
        "basic": modes(INITIAL),
        "read": modes(READ_ONLY),
        "control": modes(READ_ONLY | OBSERVE | CONTROL),
        "assisted": modes(READ_ONLY | OBSERVE, "ask"),
        "ask": modes(other="ask"),
        "full": modes(SCOPES),
    }


def clean_name(value):
    if not isinstance(value, str) or any(unicodedata.category(c).startswith("C") for c in value):
        raise ValueError("invalid_preset_name")
    name = " ".join(unicodedata.normalize("NFKC", value).split())
    if not 1 <= len(name) <= 48 or "<" in name or ">" in name or "nd4_" in name.casefold():
        raise ValueError("invalid_preset_name")
    return name


def saved(hub):
    """Missing rights in older templates are denied. Ignore invalid records independently."""
    result = {}
    with hub.lock:
        rows = hub.db.execute("SELECT name_key,name,modes FROM permission_presets ORDER BY name_key").fetchall()
    for key, name, raw in rows:
        try:
            if clean_name(name).casefold() != key:
                continue
            data = json.loads(raw)
            if isinstance(data, dict):
                result[key] = (name, policy(data))
        except (ValueError, TypeError, RecursionError):
            continue
    return result


def save(hub, name, modes, *, overwrite=False):
    name = clean_name(name)
    key = name.casefold()
    if not isinstance(modes, dict):
        raise ValueError("invalid_policy")
    values = key, name, encode(policy(modes))
    with hub.lock, hub.db:
        if overwrite:
            hub.db.execute("""INSERT INTO permission_presets VALUES(?,?,?)
                ON CONFLICT(name_key) DO UPDATE SET name=excluded.name, modes=excluded.modes""", values)
        else:
            row = hub.db.execute("INSERT OR IGNORE INTO permission_presets VALUES(?,?,?)", values)
            if not row.rowcount:
                raise FileExistsError(key)
    return key


def delete(hub, name):
    with hub.lock, hub.db:
        hub.db.execute("DELETE FROM permission_presets WHERE name_key=?", (clean_name(name).casefold(),))

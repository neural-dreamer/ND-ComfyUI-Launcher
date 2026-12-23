# SPDX-License-Identifier: GPL-3.0-or-later
"""Local package inventory and reversible directory operations. No package imports."""
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path, PureWindowsPath
from uuid import uuid4

try:
    import tomllib
except ImportError:
    import tomli as tomllib
from packaging.requirements import Requirement
from packaging.specifiers import SpecifierSet
from packaging.utils import canonicalize_name
from packaging.version import Version
from nd_inventory import linked, local, read
from nd_operations import build_id

BIN = ".nd-node-trash"
OFF = ".disabled"


def valid(name):
    return (isinstance(name, str) and bool(name) and not name.startswith((".", "__", " "))
            and not name.endswith((" ", ".")) and not re.search(r'[\\/:*?"<>|\x00-\x1f]', name)
            and not PureWindowsPath(name).is_reserved()
            and name.casefold() not in ("example_node.py.example", "node_modules")
            and (not name.lower().endswith(OFF) or
                 (name.endswith(OFF) and not name[:-len(OFF)].lower().endswith(OFF)
                  and valid(name[:-len(OFF)]))))


def directory(path):
    if linked(path) or not path.is_dir():
        raise ValueError("Папка недоступна или является ссылкой / Junction.")
    st = path.lstat()
    if not st.st_ino:
        raise ValueError("Нельзя проверить идентификатор папки.")
    return st.st_dev, st.st_ino


def folder(root, create=False):
    directory(root)
    directory(root / "ComfyUI")
    cn = local(root, "ComfyUI", "custom_nodes")
    if create:
        cn.mkdir(exist_ok=True)
    directory(cn)
    return cn


def unused(cn, name, exclude=None):
    if not valid(name):
        raise ValueError("Недопустимое имя пакета.")
    base = name.removesuffix(OFF).casefold()
    for p in cn.iterdir():
        if p.name != exclude and p.name.casefold().removesuffix(OFF) == base:
            raise ValueError("Имя уже занято. Проверь также отключённые пакеты.")


def inspect_tree(path):
    directory(path)
    stack = [path]
    total = 0
    stamp = hashlib.sha256()
    flags = set()
    while stack:
        current = stack.pop()
        for p in sorted(current.iterdir()):
            if linked(p):
                raise ValueError("В пакете есть ссылка / Junction. Операция заблокирована.")
            st = p.lstat()
            stamp.update(repr((str(p.relative_to(path)), st.st_ino, st.st_size, st.st_mtime_ns)).encode())
            if stat.S_ISDIR(st.st_mode):
                stack.append(p)
            elif stat.S_ISREG(st.st_mode):
                total += st.st_size
            else:
                raise ValueError("Особый тип файла.")
            if p.suffix.lower() in (".safetensors", ".bin", ".onnx", ".pt", ".pth", ".ckpt", ".gguf") or p.name.lower() == "models":
                flags.add("Модели")
            if p.suffix.lower() in (".json", ".ini", ".yaml", ".yml", ".toml", ".cfg", ".db"):
                flags.add("Настройки")
    return total, stamp.hexdigest(), sorted(flags)


@dataclass
class Package:
    path: Path
    build: str
    ids: tuple = ()
    size: int = 0
    stamp: str = ""
    flags: list = field(default_factory=list)
    error: str = ""
    git: bool = False
    url: str = ""
    branch: str = ""
    commit: str = ""
    dirty: bool | None = None
    version: str = ""
    update: str = ""
    state: str = ""
    classes: set = field(default_factory=set)
    graphs: set = field(default_factory=set)
    requirements: list = field(default_factory=list)
    problems: bool = False
    partial: bool = False

    @property
    def disabled(self):
        return self.path.name.endswith(OFF)

    @property
    def name(self):
        return self.path.name.removesuffix(OFF)


def repository(value):
    match = re.fullmatch(r"(?:https://|git@)([\w.-]+)[/:]([\w.-]+(?:/[\w.-]+)+)", value)
    if not match or any(part in (".", "..") for part in match[2].split("/")):
        return ""
    return "https://" + match[1] + "/" + match[2].removesuffix(".git")


GIT_OPTIONS = ["-c", "core.hooksPath=NUL" if os.name == "nt" else "core.hooksPath=/dev/null",
               "-c", "core.fsmonitor=false", "-c", "protocol.allow=never", "-c", "protocol.https.allow=always",
               "-c", "submodule.recurse=false", "-c", "credential.interactive=false"]


def git_read(git, path, *args):
    try:
        proc = subprocess.run([git, "--no-optional-locks", *GIT_OPTIONS, *args], cwd=path,
                              env=dict(os.environ, GIT_TERMINAL_PROMPT="0", GIT_NO_LAZY_FETCH="1"),
                              timeout=12, capture_output=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if not proc.returncode:
            return proc.stdout.decode("utf-8", "replace").strip()
    except (OSError, subprocess.TimeoutExpired):
        pass
    return None


def local_changes(state):
    if state is None:
        return None
    # NUL records avoid quoting and preserve filenames with whitespace or newlines.
    for entry in state.split("\0"):
        if entry and not re.fullmatch(r"\?\? (?:.*/)?__pycache__/[^/]+\.(?:cpython|pypy)-\d+[a-z]*(?:\.opt-\d+)?\.pyc",entry):
            return True
    return False


def describe(root, path, git=None, remote=False):
    row = Package(path, build_id(root))
    try:
        cn = folder(root)
        if path.parent != cn or not valid(path.name):
            raise ValueError("Ожидалась одна папка внутри custom_nodes.")
        row.ids = directory(cn), directory(path)
        row.size, row.stamp, row.flags = inspect_tree(path)
        try:
            project = tomllib.loads(read(path / "pyproject.toml")).get("project")
            if isinstance(project, dict):
                row.version = str(project.get("version") or "")[:64]
        except (OSError, ValueError, RecursionError):
            pass
        row.git = (path / ".git").exists()
        if row.git and git and (path / ".git").is_dir():
            def run(*args):
                return git_read(git, path, *args)
            top = run("rev-parse", "--show-toplevel")
            if top and Path(top).resolve() == path.resolve():
                row.commit = run("rev-parse", "--verify", "HEAD") or ""
                row.branch = run("symbolic-ref", "--short", "HEAD") or ""
                row.url = repository(run("remote", "get-url", "origin") or "")
                state = run("status", "--porcelain", "-z", "--ignore-submodules=all", "-uall")
                row.dirty = local_changes(state)
                if remote and row.url and row.branch and row.commit:
                    ref = "refs/heads/" + row.branch
                    head = (run("ls-remote", "--heads", row.url, ref) or "").split()
                    if len(head) == 2 and head[1] == ref:
                        if head[0] == row.commit:
                            row.update = "current"
                        elif run("merge-base", "--is-ancestor", head[0], "HEAD") == "":
                            row.update = "ahead"
                        else:
                            row.update = "different"
        unused(cn, path.name, path.name)
    except (OSError, ValueError) as exc:
        row.error = str(exc)
    return row


def verify(root, row, git=None, change=False):
    cn = folder(root)
    path = row.path
    if (row.error or not valid(path.name) or path.parent != cn or build_id(root) != row.build
            or (directory(cn), directory(path)) != row.ids):
        raise ValueError(row.error or "Папка или сборка изменилась. Обнови список.")
    unused(cn, path.name, path.name)
    if change:
        now = describe(root, path, git)
        if (now.error or (path / ".gitmodules").exists() or not now.url or not now.branch or not now.commit or now.dirty is not False
                or (now.url, now.branch, now.commit, now.dirty) != (row.url, row.branch, row.commit, row.dirty)):
            raise ValueError("Нужны чистый Git, ветка и проверяемый origin.")
        stamp = now.stamp
    else:
        stamp = inspect_tree(path)[1]
    if stamp != row.stamp:
        raise ValueError("Состав пакета изменился. Обнови список.")
    return path


def toggle(root, row):
    path = verify(root, row)
    path.rename(path.with_name(row.name if row.disabled else row.name + OFF))


def move_to_bin(root, row, reason="remove", actor="GUI"):
    path = verify(root, row)
    store = local(root, BIN)
    store.mkdir(exist_ok=True)
    directory(store)
    slot = store / uuid4().hex
    slot.mkdir()
    info = dict(build=row.build, original=path.name, enabled=not row.disabled, size=row.size,
                identity=list(row.ids[1]), date=datetime.now().astimezone().isoformat(timespec="seconds"),
                actor=actor, reason=reason, slot=slot.name,
                version=row.version, source=row.url, commit=row.commit)
    # Write-ahead record. The presence of the original directory in 'package' is the commit marker.
    with (slot / "record.json").open("x", encoding="utf-8") as f:
        json.dump(info, f, ensure_ascii=False)
        f.flush()
        os.fsync(f.fileno())
    directory(local(root, BIN, slot.name))
    verify(root, row).rename(slot / "package")
    return info


def record(root, key):
    if not isinstance(key, str) or not re.fullmatch("[a-f0-9]{32}", key):
        raise ValueError("Некорректная запись корзины.")
    directory(root)
    slot = local(root, BIN, key)
    directory(slot)
    data = json.loads(read(slot / "record.json"))
    path = slot / "package"
    if (not isinstance(data, dict) or data.get("slot") != key or data.get("build") != build_id(root)
            or not valid(data.get("original")) or data.get("identity") != list(directory(path))
            or data.get("enabled") is not (not data["original"].endswith(OFF))
            or not all(isinstance(data.get(k), str) for k in ("actor", "reason", "date"))
            or type(data.get("size")) is not int or data["size"] < 0):
        raise ValueError("Повреждена запись корзины или изменилась сборка.")
    return data


def trash(root):
    store = local(root, BIN)
    result, invalid = [], 0
    if store.exists():
        directory(store)
        for slot in store.iterdir():
            try:
                if linked(slot):
                    raise ValueError()
                if os.path.lexists(slot / "package"):
                    result.append(record(root, slot.name))
            except (ValueError, OSError, RecursionError):
                invalid += 1
    return sorted(result, key=lambda d: d["date"], reverse=True), invalid


def take(root, info, purge=False):
    key = info["slot"]
    if record(root, key) != info:
        raise ValueError("Запись корзины изменилась.")
    path = root / BIN / key / "package"
    size = inspect_tree(path)[0]
    if purge:
        def writable(fn, name, exc):
            if not isinstance(exc[1], PermissionError) or linked(Path(name)) or os.stat(name).st_nlink > 1:
                raise exc[1]
            os.chmod(name, stat.S_IWRITE)
            fn(name)
        if record(root, key) != info:
            raise ValueError("Запись корзины изменилась.")
        shutil.rmtree(path, onerror=writable)
    else:
        cn = folder(root)
        if shutil.disk_usage(cn).free < size:
            raise ValueError("Недостаточно места для восстановления.")
        unused(cn, info["original"])
        if record(root, key) != info:
            raise ValueError("Запись корзины изменилась.")
        path.rename(cn / info["original"])
    try:
        (path.parent / "record.json").unlink()
        path.parent.rmdir()
    except OSError:
        pass  # empty records are inert


def swap(root, row, fresh, git, actor="GUI"):
    if fresh.parent != local(root, BIN) or not re.fullmatch(r"new-[0-9a-f]{32}", fresh.name):
        raise ValueError("Неверная временная папка.")
    inspect_tree(fresh)
    if (repository(git_read(git, fresh, "remote", "get-url", "origin") or "") != row.url
            or not git_read(git, fresh, "rev-parse", "--verify", "HEAD")):
        raise ValueError("Не удалось проверить новую копию.")
    verify(root, row, git, True)
    old = move_to_bin(root, row, "reinstall", actor)
    try:
        unused(folder(root), row.path.name)
        fresh.rename(row.path)
    except (OSError, ValueError):
        take(root, old)
        raise
    return old


def dependencies(root, rows):
    installed, requests = defaultdict(list), defaultdict(list)
    try:
        site = local(root, "python_embeded", "Lib", "site-packages")
        for p in site.iterdir():
            if p.name.endswith(".dist-info") and not linked(p) and p.is_dir():
                name, _, version = p.name[:-10].rpartition("-")
                if name:
                    installed[canonicalize_name(name)].append(version)
    except OSError:
        installed = None
    env = {}
    try:
        text = read(local(root, "python_embeded", "Include", "patchlevel.h"))
        match = re.search(r'#define\s+PY_VERSION\s+"([^"]+)"', text)
        if match:
            env.update(python_full_version=match[1], python_version=".".join(match[1].split(".")[:2]))
    except (OSError, ValueError):
        pass
    for row in rows:
        if row.error:
            continue
        try:
            lines = read(row.path / "requirements.txt").replace("\\\n", "").splitlines()
        except FileNotFoundError:
            continue
        except (OSError, ValueError):
            row.partial = True
            continue
        for line in lines:
            line = line.split("#", 1)[0].strip()
            if not line:
                continue
            try:
                req = Requirement(line)
                if req.url or (req.marker and "python" in str(req.marker) and not env):
                    raise ValueError()
                if req.marker and not req.marker.evaluate(env):
                    continue
                requests[canonicalize_name(req.name)].append((row, req))
            except Exception:
                row.partial = True  # includes, pip options and arbitrary URLs are never followed
    for key, group in requests.items():
        try:
            conflict = SpecifierSet(",".join(str(r.specifier) for _, r in group)).is_unsatisfiable()
        except ValueError:
            conflict = None
        owners = [p.path.name + str(r.specifier) for p, r in group]
        versions = installed.get(key, []) if installed is not None else []
        for row, req in group:
            status = "unknown"
            if installed is not None and not versions:
                status = "missing"
            if len(versions) == 1:
                try:
                    status = "ok" if req.specifier.contains(Version(versions[0]), prereleases=True) else "mismatch"
                except ValueError:
                    pass
            if status != "ok" or conflict is not False:
                row.problems = True
            row.requirements.append((req.name + str(req.specifier), ", ".join(versions), status, conflict, owners))


def workflows(snap, rows):
    from nd_inspection import context
    from nd_resolution import _norm
    if not rows:
        return
    try:
        _, deps = context(snap, models=False, classes=True)
        if deps is None:
            raise ValueError()
        groups = defaultdict(list)
        for row in rows:
            groups[_norm(row.name)].append(row)
            row.state = deps.imports.get(row.path.name.casefold(), "")
            if deps.disabled:
                row.state = "off"
            if not deps.known:
                row.partial = True
        for name, sources in deps.providers.items():
            for item in sources:
                for row in groups[_norm(item["folder"])]:
                    row.classes.add(name)
        for name, meta in (deps.objects or {}).items():
            if isinstance(meta, dict):
                parts = str(meta.get("python_module", "")).split(".")
                if len(parts) > 1 and parts[0] == "custom_nodes":
                    for row in groups[_norm(parts[1])]:
                        row.classes.add(name)
        base = local(snap.root, "ComfyUI", "user", "default", "workflows")
        stack = [base]
        budget = 64 * 1024 * 1024
        count = 0
        while stack:
            for p in stack.pop().iterdir():
                count += 1
                if count > 16000 or budget <= 0:
                    raise ValueError()
                try:
                    if linked(p):
                        raise ValueError()
                    if p.is_dir():
                        stack.append(p)
                    elif p.suffix.lower() == ".json":
                        raw = read(p, min(budget, 8 * 1024 * 1024))
                        budget -= len(raw)
                        for node in deps.check(json.loads(raw)):
                            for row in rows:
                                if (_norm(node["package"]) == _norm(row.name) or node["name"] in row.classes):
                                    row.graphs.add(str(p.relative_to(base)))
                except (OSError, ValueError, AttributeError, TypeError, RecursionError, KeyError):
                    for row in rows:
                        row.partial = True
    except (OSError, ValueError, TypeError, AttributeError):
        for row in rows:
            row.partial = True


def ensure_stopped(root):
    """Also recognize a ComfyUI started outside this launcher."""
    import psutil
    main = (root / "ComfyUI" / "main.py").resolve()
    for proc in psutil.process_iter(["name"]):
        if not (proc.info.get("name") or "").lower().startswith("python"):
            continue
        try:
            for arg in proc.cmdline()[1:]:
                if arg.lower().endswith("main.py") and (Path(proc.cwd()) / arg).resolve() == main:
                    raise ValueError("Сначала останови внешний процесс ComfyUI этой сборки.")
        except (psutil.Error, OSError, RuntimeError):
            continue


def scan(snap, git, remote=False, cancelled=lambda: False):
    root = snap.root
    cn = folder(root)
    rows = []
    for p in sorted(cn.iterdir()):
        if cancelled():
            return [], ([], 0)
        if not p.name.startswith((".", "__")) and (linked(p) or p.is_dir()):
            rows.append(describe(root, p, git, remote))
    dependencies(root, rows)
    workflows(snap, [row for row in rows if not row.error])
    return rows, trash(root)

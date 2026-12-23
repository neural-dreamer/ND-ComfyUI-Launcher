# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Neural Dreamer
"""Точки восстановления портативной сборки ComfyUI (без Qt).

Что сохраняется (области):
  comfy   — код ComfyUI (вместе с .git) и папка update сборки;
  nodes   — ComfyUI/custom_nodes целиком, включая ноды без git;
  python  — python_embeded (все пакеты);
  user    — ComfyUI/user: настройки, воркфлоу, конфиги Manager.
Модели, input, output и temp не сохраняются; крупные файлы моделей (> 50 МБ) внутри нод и пакетов тоже.

Хранилище:
  <store>/objects/ab/<sha256>   — содержимое файлов; одинаковый файл хранится один раз
  <store>/points/<id>.json.gz    — точка: список файлов (путь → sha256, размер, время изменения) и сводка
  <store>/trash/<id>/...         — файлы, которых не было в точке: при восстановлении их не удаляем, а переносим сюда
Первая точка — полная копия, следующие добавляют только изменившиеся файлы.
Файлы в objects сжаты zlib (<sha256>.z; sha — от исходного содержимого). Уже сжатые форматы (zip, whl, png…)
лежат как есть (<sha256>). Несжатые объекты из старых версий читаются и при следующей точке пережимаются.
Для коммитов git отдельно записываются хеш и адрес репозитория — это только для сравнения точек:
восстановление идёт из файлов и не требует ни git, ни интернета.
"""
from contextlib import contextmanager
import datetime
import stat
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import threading
import time
import zlib
from weakref import WeakValueDictionary
from concurrent.futures import ThreadPoolExecutor

FORMAT = "nd-backup"
FORMAT_VERSION = 1
AREAS = ("comfy", "nodes", "python", "user")
MODEL_EXT = {".safetensors", ".ckpt", ".pt", ".pth", ".bin", ".onnx", ".gguf", ".pkl", ".sft", ".pb", ".h5",
             ".msgpack", ".npz", ".engine", ".trt"}
BIG_MODEL = 50 * 1024 * 1024
SKIP_DIRS = {"__pycache__"}
SKIP_SUFFIXES = (".pyc", ".ndpart", ".ndpart.json", ".tmp")
CHUNK = 4 * 1024 * 1024
LEVEL = 1   # zlib: на бинарниках почти как 6 (≈35% против 31% исходного), но в 3 раза быстрее
# Сжимать бессмысленно: внутри уже сжатые данные
NO_COMPRESS = {".zip", ".whl", ".gz", ".tgz", ".bz2", ".xz", ".7z", ".rar", ".zst", ".lzma", ".png", ".jpg", ".jpeg",
               ".webp", ".gif", ".mp4", ".webm", ".mp3", ".ogg", ".flac", ".woff", ".woff2", ".jar", ".egg", ".pack"}
WORKERS = max(1, min(4, (os.cpu_count() or 2)))


class Cancelled(Exception):
    pass


class BackupError(OSError):
    """A stable reason code for the presentation layer."""

    def __init__(self, reason, detail=""):
        self.reason = reason
        self.detail = str(detail)
        super().__init__(reason + (": " + self.detail if self.detail else ""))


@contextmanager
def store_lock(store):
    """OS byte lock shared by every build in this store. Never unlink a lock file."""
    try:
        store = Path(store).resolve()
        store.mkdir(parents=True, exist_ok=True)
        handle = (store / ".nd-backup.lock").open("a+b")
    except OSError as exc:
        raise BackupError("lock", exc) from exc
    with handle:
        try:
            if os.name == "nt":
                import msvcrt
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise BackupError("lock", exc) from exc
        # Closing the descriptor releases the lock even after process termination.
        yield


def _check_cancel(cancel):
    if cancel and cancel():
        raise Cancelled()


def default_store(root):
    return Path(root) / "Backups"


def area_roots(root):
    """(область, папка относительно корня сборки)."""
    return [("comfy", "ComfyUI"), ("comfy", "update"), ("nodes", "ComfyUI/custom_nodes"),
            ("python", "python_embeded"), ("user", "ComfyUI/user")]


# Внутри ComfyUI эти папки не код: модели, данные пользователя и то, что сохраняется отдельной областью.
COMFY_EXCLUDE = {"ComfyUI/models", "ComfyUI/input", "ComfyUI/output", "ComfyUI/temp",
                 "ComfyUI/custom_nodes", "ComfyUI/user"}


def _skip_file(name, size):
    low = name.lower()
    if low.endswith(SKIP_SUFFIXES):
        return True
    return os.path.splitext(low)[1] in MODEL_EXT and size > BIG_MODEL


def scan(root, areas=AREAS, store=None, cancel=None, errors=None):
    """Файлы сборки по областям: {область: {путь: (размер, mtime_ns)}}. Пути — относительно корня, через '/'."""
    root = Path(root)
    store_real = os.path.normcase(os.path.realpath(store)) if store else None
    def failed(exc):
        if errors is None:
            raise exc
        errors.append(str(exc))

    _check_cancel(cancel)
    result = {a: {} for a in areas}
    for area, rel in area_roots(root):
        if area not in areas:
            continue
        base = root / rel
        try:
            mode = base.stat().st_mode
            if not stat.S_ISDIR(mode):
                raise NotADirectoryError(str(base))
        except FileNotFoundError:
            continue
        except OSError as exc:
            failed(exc)
            continue
        for dirpath, dirnames, filenames in os.walk(base, onerror=failed):
            if cancel and cancel():
                raise Cancelled()
            rel_dir = Path(dirpath).relative_to(root).as_posix()
            keep = []
            for d in dirnames:
                sub = f"{rel_dir}/{d}"
                if d in SKIP_DIRS or d.startswith(".nd_hf_") or (area == "comfy" and sub in COMFY_EXCLUDE):
                    continue
                full = os.path.join(dirpath, d)
                if os.path.islink(full) or getattr(os.path, "isjunction", lambda _:False)(full):
                    continue
                if store_real and os.path.normcase(os.path.realpath(full)) == store_real:
                    continue
                keep.append(d)
            dirnames[:] = keep
            for f in filenames:
                full = os.path.join(dirpath, f)
                try:
                    st = os.stat(full, follow_symlinks=False)
                except OSError as exc:
                    failed(exc)
                    continue
                if not stat.S_ISREG(st.st_mode) or os.path.islink(full) or _skip_file(f, st.st_size):
                    continue
                result[area][f"{rel_dir}/{f}"] = (st.st_size, st.st_mtime_ns)
    return result


# ───────────────────────── сводка: версии и коммиты ─────────────────────────

def _git_info(repo):
    """Коммит, ветка и адрес origin из папки .git — без запуска git."""
    g = Path(repo) / ".git"
    if g.is_file():  # .git-файл со ссылкой на настоящую папку (worktree / submodule)
        m = re.match(r"gitdir:\s*(.+)", g.read_text(encoding="utf-8", errors="replace").strip())
        g = (Path(repo) / m.group(1)).resolve() if m else g
    if not g.is_dir():
        return None
    info = {}
    try:
        head = (g / "HEAD").read_text(encoding="utf-8", errors="replace").strip()
        if head.startswith("ref:"):
            ref = head[4:].strip()
            info["branch"] = ref.rsplit("/", 1)[-1]
            ref_file = g / ref
            if ref_file.is_file():
                info["commit"] = ref_file.read_text(encoding="utf-8").strip()
            elif (g / "packed-refs").is_file():
                for line in (g / "packed-refs").read_text(encoding="utf-8", errors="replace").splitlines():
                    parts = line.split()
                    if len(parts) == 2 and parts[1] == ref:
                        info["commit"] = parts[0]
        else:
            info["commit"] = head
    except OSError:
        pass
    try:
        cfg = (g / "config").read_text(encoding="utf-8", errors="replace")
        m = re.search(r'\[remote "origin"\][^\[]*?url\s*=\s*(\S+)', cfg)
        if m:
            info["remote"] = m.group(1)
    except OSError:
        pass
    return info


def _comfy_version(root):
    p = Path(root) / "ComfyUI" / "comfyui_version.py"
    try:
        m = re.search(r'__version__\s*=\s*["\']([^"\']+)', p.read_text(encoding="utf-8", errors="replace"))
        return m.group(1) if m else ""
    except OSError:
        return ""


def _packages(root):
    site = Path(root) / "python_embeded" / "Lib" / "site-packages"
    out = {}
    try:
        for d in site.iterdir():
            if d.is_dir() and d.name.endswith(".dist-info"):
                name, _, ver = d.name[:-10].rpartition("-")
                if name:
                    out[re.sub(r"[-_.]+", "-", name).lower()] = ver
    except OSError:
        pass
    return out


def summary(root):
    """Версия ComfyUI, коммиты нод, версии пакетов — для списка точек и сравнения."""
    root = Path(root)
    comfy = _git_info(root / "ComfyUI") or {}
    comfy["version"] = _comfy_version(root)
    nodes = {}
    cn = root / "ComfyUI" / "custom_nodes"
    try:
        for d in sorted(cn.iterdir(), key=lambda p: p.name.lower()):
            if d.is_dir() and d.name not in SKIP_DIRS and not d.name.startswith("."):
                name = d.name[:-9] if d.name.endswith(".disabled") else d.name
                nodes[name] = dict(enabled=not d.name.endswith(".disabled"), **(_git_info(d) or {}))
    except OSError:
        pass
    return {"comfy": comfy, "nodes": nodes, "packages": _packages(root)}


# ───────────────────────────── хранилище ─────────────────────────────

def _obj(store, sha):
    """Путь к содержимому файла в хранилище (сжатому .z или как есть) или None, если его нет."""
    base = Path(store) / "objects" / sha[:2] / sha
    z = base.with_name(sha + ".z")
    if z.is_file():
        return z
    return base if base.is_file() else None


def _compressible(name):
    return os.path.splitext(name.lower())[1] not in NO_COMPRESS


def _read_obj(path):
    """Поток кусков исходного содержимого объекта."""
    with open(path, "rb") as f:
        if path.suffix == ".z":
            d = zlib.decompressobj()
            for b in iter(lambda: f.read(CHUNK), b""):
                out = d.decompress(b)
                if out:
                    yield out
            if not d.eof or d.unused_data:
                raise zlib.error("invalid object stream")
            tail = d.flush()
            if tail:
                yield tail
        else:
            yield from iter(lambda: f.read(CHUNK), b"")


def _norm_root(root):
    return os.path.normcase(os.path.realpath(str(root)))


def _check_id(point_id):
    if not re.fullmatch(r"[a-zA-Z0-9_-]+", point_id):
        raise BackupError("invalid", point_id)


def load_point(store, point_id):
    _check_id(point_id)
    with gzip.open(Path(store) / "points" / f"{point_id}.json.gz", "rt", encoding="utf-8") as f:
        data = json.load(f)
    if data.get("format") != FORMAT or data.get("id") != point_id or data.get("version") != FORMAT_VERSION:
        raise ValueError("Not an ND backup point")
    return data


def _write_json(path, data, compress=False):
    tmp = Path(str(path) + ".tmp")
    opener = gzip.open if compress else open
    try:
        with opener(tmp, "wt", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
        with tmp.open("r+b") as handle:
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def list_points(store, root=None):
    """Точки (без списков файлов), новые сверху. С root — только точки этой сборки.
    Читает короткие <id>.info.json; полный манифест открывается, только если сводки нет."""
    pts = []
    folder = Path(store) / "points"
    if not folder.is_dir():
        return pts
    for p in folder.glob("*.json.gz"):
        pid = p.name[:-8]
        try:
            info = folder / f"{pid}.info.json"
            if info.is_file():
                data = json.loads(info.read_text(encoding="utf-8"))
            else:
                data = load_point(store, pid)
            if data.get("id") != pid or not isinstance(data.get("stats"), dict) or not data.get("areas"):
                continue
        except Exception:
            continue
        if root is not None and _norm_root(data.get("root", "")) != _norm_root(root):
            continue
        data.pop("files", None)
        pts.append(data)
    pts.sort(key=lambda d: (d.get("created", ""), d.get("created_ns", 0)), reverse=True)
    return pts


def _hash_cache(store, root):
    """Путь → (размер, mtime_ns, sha) из последней точки этой сборки: неизменённые файлы не перечитываем."""
    pts = list_points(store, root)
    if not pts:
        return {}
    try:
        files = load_point(store, pts[0]["id"])["files"]
    except Exception:
        return {}
    return {rel: tuple(v[1:3]) + (v[0],) for area in files.values() for rel, v in area.items()}


def estimate(root, store, areas=AREAS, cancel=None):
    """Сколько займёт новая точка: всего в сборке и сколько новых данных придётся записать."""
    files = scan(root, areas, store, cancel)
    cache = _hash_cache(store, root)
    total = new = count = new_count = 0
    for area in files.values():
        for rel, (size, mtime) in area.items():
            total += size
            count += 1
            c = cache.get(rel)
            if not (c and c[0] == size and c[1] == mtime and _obj(store, c[2])):
                new += size
                new_count += 1
    return {"files": count, "bytes": total, "new_files": new_count, "new_bytes": new}


_tmp_seq = iter(range(1 << 62))
_tmp_lock = threading.Lock()


def _tmp_name(tmp_dir):
    with _tmp_lock:
        n = next(_tmp_seq)
    return tmp_dir / f"{os.getpid()}_{threading.get_ident()}_{n}"


# store_lock excludes other writers, but the workers of one snapshot share the store.
# Keep locks only while there are holders or waiters, including during recompression.
_object_locks = WeakValueDictionary()


def _object_lock(sha):
    with _tmp_lock:
        return _object_locks.setdefault(sha, threading.Lock())


@contextmanager
def _staging(tmp_dir):
    path = _tmp_name(tmp_dir)
    stream = path.open("xb")
    try:
        with stream:
            yield path, stream
    finally:
        path.unlink(missing_ok=True)


def _put(chunks, store, tmp_dir, compress, cancel=None):
    """Return (digest, stored length). None marks reuse, 0 is a new empty raw object."""
    h = hashlib.sha256()
    c = zlib.compressobj(LEVEL) if compress else None
    with _staging(tmp_dir) as (tmp, fo):
        for block in chunks:
            _check_cancel(cancel)
            h.update(block)
            fo.write(c.compress(block) if c else block)
        if c:
            fo.write(c.flush())
        stored = fo.tell()
        fo.close()
        sha = h.hexdigest()
        with _object_lock(sha):
            _check_cancel(cancel)
            if _obj(store, sha):
                return sha, None
            dst = Path(store) / "objects" / sha[:2] / (sha + (".z" if compress else ""))
            dst.parent.mkdir(parents=True, exist_ok=True)
            os.replace(tmp, dst)
            return sha, stored


def _file_chunks(path):
    with open(path, "rb") as f:
        yield from iter(lambda: f.read(CHUNK), b"")


def _store_file(src, store, tmp_dir, cancel=None):
    return _put(_file_chunks(src), store, tmp_dir, _compressible(str(src)), cancel)


def _recompress(store, sha, name, tmp_dir, cancel):
    """Optional migration under the same digest lock as publication and verification."""
    raw = Path(store) / "objects" / sha[:2] / sha
    compressed = raw.with_name(sha + ".z")
    if not raw.is_file():
        return
    if not compressed.is_file():
        if not _compressible(name):
            return
        with _staging(tmp_dir) as (tmp, fo):
            c = zlib.compressobj(LEVEL)
            for block in _file_chunks(raw):
                _check_cancel(cancel)
                fo.write(c.compress(block))
            fo.write(c.flush())
            fo.close()
            _check_cancel(cancel)
            os.replace(tmp, compressed)
    _verify(store, sha, raw.stat().st_size, cancel)
    raw.unlink()


def _new_id():
    return datetime.datetime.now().strftime("%Y%m%d-%H%M%S-") + os.urandom(3).hex()


def complete(point):
    return not (point.get("errors") or point["stats"].get("errors") or point.get("incomplete"))


def _validate(point):
    """Never infer a missing area or a malformed file list as an empty snapshot."""
    files = point["files"]
    if not isinstance(point.get("root"), str) or not point["root"] or not files or set(files) != set(point["areas"]) or not set(files) <= set(AREAS):
        raise BackupError("invalid")
    if any(not isinstance(v, dict) for v in files.values()):
        raise BackupError("invalid")
    if sum(len(v) for v in files.values()) != point["stats"]["files"]:
        raise BackupError("invalid")
    seen = set()
    for area, entries in files.items():
        prefixes = tuple(rel + "/" for a, rel in area_roots(None) if a == area)
        for rel, (sha, size, mtime) in entries.items():
            key = os.path.normcase(rel)
            if (not rel.startswith(prefixes) or key in seen or ":" in rel or "\\" in rel
                    or any(not part or part.endswith((" ", ".")) for part in rel.split("/"))
                    or (area == "comfy" and any(rel.lower().startswith(d.lower() + "/") for d in COMFY_EXCLUDE))
                    or not re.fullmatch("[0-9a-f]{64}", sha) or not isinstance(size, int) or size < 0
                    or not isinstance(mtime, int)):
                raise BackupError("invalid", rel)
            seen.add(key)


def _verify(store, sha, size, cancel=None, output=None):
    path = _obj(store, sha)
    if not path:
        raise BackupError("missing", sha)
    digest = hashlib.sha256()
    count = 0
    try:
        for chunk in _read_obj(path):
            _check_cancel(cancel)
            count += len(chunk)
            if count > size:
                raise BackupError("damaged", sha)
            digest.update(chunk)
            if output is not None:
                output.write(chunk)
    except zlib.error as exc:
        raise BackupError("damaged", sha) from exc
    if count != size or digest.hexdigest() != sha:
        raise BackupError("damaged", sha)


def create(root, store, label="", reason="manual", areas=AREAS, keep=0, progress=None, cancel=None,
           extra=None, expected_prune=None):
    with store_lock(store):
        return _create(root, store, label, reason, areas, keep, progress, cancel, extra, expected_prune)


def _create(root, store, label="", reason="manual", areas=AREAS, keep=0, progress=None, cancel=None,
            extra=None, expected_prune=None, owned_locks=()):
    """Создаёт точку восстановления. progress(доля 0..1, текст). Возвращает сводку точки."""
    root, store = Path(root), Path(store)
    say = progress or (lambda *_: None)
    say(0.0, "scan")
    errors = []
    if (root / ".nd-restore-pending").exists():
        raise BackupError("pending", root / ".nd-restore-pending")
    if not root.is_dir():
        raise BackupError("invalid", root)
    def inventory(failures=None):
        files = scan(root, areas, store, cancel, failures)
        # Use the same inventory on both sides of the consistency check. Never
        # hide locks we did not acquire or put temporary locks into a restore.
        for lock in owned_locks:
            rel = lock.relative_to(root).as_posix()
            for entries in files.values():
                entries.pop(rel, None)
        return files

    files = inventory(errors)
    if not errors and not any(files.values()):
        errors.append("Empty snapshot")
    cache = _hash_cache(store, root)
    tmp_dir = store / "objects" / "tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    total = sum(s for a in files.values() for s, _ in a.values()) or 1
    progress_state = {"done": 0, "last": 0.0}
    lock = threading.Lock()

    def tick(size, rel):
        with lock:
            progress_state["done"] += size
            now = time.monotonic()
            if now - progress_state["last"] > 0.3:
                progress_state["last"] = now
                say(progress_state["done"] / total, rel)

    def work(rel, size, mtime):
        """Return the digest, newly stored bytes (None for reuse), and any error."""
        if cancel and cancel():
            raise Cancelled()
        c = cache.get(rel)
        try:
            src = root / rel
            cached = (c and c[0] == size and c[1] == mtime and _obj(store, c[2])
                      and _same(src, c[2], size))
            if cached:
                sha, stored = c[2], None
            else:
                sha, stored = _store_file(src, store, tmp_dir, cancel)
            with _object_lock(sha):
                _check_cancel(cancel)
                if cached:
                    try:
                        _recompress(store, sha, rel, tmp_dir, cancel)
                    except OSError:
                        pass  # Optional only. Verification of the selected object is mandatory.
                _verify(store, sha, size, cancel)
            st = src.stat()
            if (st.st_size, st.st_mtime_ns) != (size, mtime):
                raise BackupError("changed", rel)
            return sha, stored, None
        except OSError as e:
            return None, None, f"{rel}: {e}"
        finally:
            tick(size, rel)

    new_bytes = new_files = stored_bytes = 0
    manifest_files = {}
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        try:
            for area, entries in files.items():
                out = manifest_files[area] = {}
                jobs = [(rel, size, mtime, pool.submit(work, rel, size, mtime)) for rel, (size, mtime) in entries.items()]
                for rel, size, mtime, fut in jobs:
                    sha, stored, err = fut.result()
                    if err:
                        errors.append(err)
                        continue
                    out[rel] = [sha, size, mtime]
                    if stored is not None:
                        new_bytes += size
                        new_files += 1
                        stored_bytes += stored
        except BaseException:
            pool.shutdown(wait=True, cancel_futures=True)
            raise
    say(1.0, "summary")
    _check_cancel(cancel)
    if not errors and files != inventory():
        errors.append("Build changed during backup")
    pid = _new_id()
    data = {"format": FORMAT, "version": FORMAT_VERSION, "id": pid,
            "created": datetime.datetime.now().isoformat(timespec="seconds"), "created_ns": time.time_ns(),
            "label": label, "reason": reason, "root": str(root.resolve()), "areas": list(areas),
            "summary": summary(root),
            "stats": {"files": sum(len(v) for v in manifest_files.values()),
                      "bytes": sum(v[1] for a in manifest_files.values() for v in a.values()),
                      "new_files": new_files, "new_bytes": new_bytes, "stored_bytes": stored_bytes,
                      "disk_bytes": _disk_bytes(store, manifest_files), "errors": len(errors)},
            "errors": errors[:200], "files": manifest_files}
    if extra:
        if extra.keys() & data.keys():
            raise ValueError("Reserved point metadata")
        data.update(extra)
    data["incomplete"] = bool(errors)
    _validate(data)
    _check_cancel(cancel)
    pdir = store / "points"
    pdir.mkdir(parents=True, exist_ok=True)
    info = {k: v for k, v in data.items() if k not in ("files", "errors")}
    _write_json(pdir / f"{pid}.info.json", info)
    _write_json(pdir / f"{pid}.json.gz", data, compress=True)   # точка появляется только целиком
    _check_cancel(cancel)
    if keep and keep > 0 and not errors and reason != "before-restore" and set(areas) == set(AREAS):
        try:
            _prune(store, root, keep, pid, expected_prune, cancel)
        except (OSError, ValueError, KeyError, TypeError, EOFError, zlib.error) as exc:
            data["cleanup_deferred"] = str(exc)
    data.pop("files")
    return data


def _disk_bytes(store, files):
    """Сколько точка занимает на диске сама по себе: каждый её файл один раз, в том виде, как он лежит в хранилище."""
    total = 0
    for sha in {v[0] for area in files.values() for v in area.values()}:
        path = _obj(store, sha)
        if path:
            try:
                total += path.stat().st_size
            except OSError:
                pass
    return total


def fill_disk_sizes(store, points):
    """Для точек из прежних тестовых версий без stats.disk_bytes досчитывает его и сохраняет в <id>.info.json."""
    for p in points:
        st = p.setdefault("stats", {})
        if "disk_bytes" in st:
            continue
        try:
            st["disk_bytes"] = _disk_bytes(store, load_point(store, p["id"])["files"])
            info = Path(store) / "points" / f"{p['id']}.info.json"
            if info.is_file():
                with store_lock(store):
                    data = json.loads(info.read_text(encoding="utf-8"))
                    data.setdefault("stats", {})["disk_bytes"] = st["disk_bytes"]
                    _write_json(info, data)
        except Exception:
            pass
    return points


def delete_points(store, ids, collect=True):
    with store_lock(store):
        for pid in ids:
            _check_id(pid)
            _delete(store, pid)
        return _gc(store) if collect else 0


def delete_point(store, point_id, collect=True):
    return delete_points(store, (point_id,), collect)


def _delete(store, point_id):
    for p in (Path(store) / "points" / f"{point_id}.json.gz", Path(store) / "points" / f"{point_id}.info.json"):
        if p.is_file():
            p.unlink()



def retention_plan(points, keep, pending=True):
    """Input newest first. A regular full backup consumes one slot."""
    if keep <= 0:
        return []
    good = [p for p in points if complete(p) and set(p["areas"]) == set(AREAS)]
    return good[keep - int(pending):]


def prune(store, root, keep):
    with store_lock(store):
        return _prune(store, root, keep)


def _catalog(store):
    # Unlike glob, listdir must propagate access errors before garbage collection.
    folder = Path(store) / "points"
    for name in os.listdir(folder):
        if name.endswith(".json.gz"):
            point = load_point(store, name[:-8])
            _validate(point)
            yield point


def _prune(store, root, keep, new_id=None, expected=None, cancel=None):
    if keep <= 0:
        return 0
    current = []
    for point in _catalog(store):
        _check_cancel(cancel)
        if _norm_root(point["root"]) == _norm_root(root):
            point.pop("files")
            current.append(point)
    current.sort(key=lambda p: (p["created"], p.get("created_ns", 0)), reverse=True)
    if new_id and (not current or current[0]["id"] != new_id or not complete(current[0])):
        raise BackupError("changed")
    expired = retention_plan(current, keep, pending=False)
    if expected is not None and set(expected) != {p["id"] for p in expired}:
        raise BackupError("changed")
    _check_cancel(cancel)
    for point in expired:
        _delete(store, point["id"])
    return _gc(store) if expired else 0


def gc(store):
    with store_lock(store):
        return _gc(store)


def _linked(path):
    st = os.lstat(path)
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _gc(store):
    store = Path(store)
    used = set()
    try:
        for point in _catalog(store):
            for area in point["files"].values():
                used.update(v[0] for v in area.values())
    except Exception:
        return 0  # Any doubt about references means no object deletion.
    freed = 0
    objects = store / "objects"
    if not objects.is_dir() or _linked(objects):
        return 0
    for sub in objects.iterdir():
        if (not sub.is_dir() or _linked(sub)
                or not (sub.name == "tmp" or re.fullmatch("[0-9a-f]{2}", sub.name))):
            continue
        for f in sub.iterdir():
            if sub.name == "tmp":
                disposable = re.fullmatch(r"[0-9]+_[0-9]+_[0-9]+", f.name)
            else:
                sha = f.name.removesuffix(".z")
                disposable = re.fullmatch("[0-9a-f]{64}", sha) and sha not in used
            if disposable and f.is_file() and not _linked(f):
                try:
                    size = f.stat().st_size
                    f.unlink()
                    freed += size
                except OSError:
                    pass
    return freed


def store_size(store):
    total = 0
    for dirpath, _d, filenames in os.walk(Path(store) / "objects"):
        for f in filenames:
            try:
                total += os.path.getsize(os.path.join(dirpath, f))
            except OSError:
                pass
    return total


# ───────────────────────────── восстановление ─────────────────────────────

def _same(path, sha, size):
    try:
        st = os.stat(path)
    except FileNotFoundError:
        return False
    if st.st_size != size:
        return False
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(CHUNK), b""):
            h.update(b)
    return h.hexdigest() == sha


def _destination(root, rel, store):
    dst = root / rel
    resolved = dst.resolve()
    if resolved != dst or not resolved.is_relative_to(root) or resolved.is_relative_to(store):
        raise BackupError("invalid", rel)
    return dst


def restore(root, store, point_id, areas=AREAS, progress=None, cancel=None, *,
            save_first=False, keep=0, own_build=False, preflight=None):
    """Hold one store lock across preflight, optional insurance and rollback."""
    root, store = Path(root).resolve(), Path(store).resolve()
    with store_lock(store):
        point = load_point(store, point_id)
        _validate(point)
        if own_build and _norm_root(point["root"]) != _norm_root(root):
            raise BackupError("changed")
        if not complete(point):
            raise BackupError("partial")
        selected = tuple(dict.fromkeys(areas))
        if not selected or not set(selected) <= set(point["files"]):
            raise BackupError("invalid")
        if (root / ".nd-restore-pending").exists():
            raise BackupError("pending", root / ".nd-restore-pending")
        say = progress or (lambda *_: None)
        say(0.0, "scan")
        before = scan(root, selected, store, cancel)
        if preflight:
            preflight(point, before)
        targets = {rel: value for a in selected for rel, value in point["files"][a].items()}
        current = {rel: value for a in selected for rel, value in before[a].items()}
        for rel in current.keys() | targets.keys():
            _destination(root, rel, store)
        total = sum(v[1] for v in targets.values()) or 1
        verified = 0
        for rel, (sha, size, _) in targets.items():
            _check_cancel(cancel)
            try:
                _verify(store, sha, size, cancel)
            except BackupError as exc:
                if exc.reason != "damaged":
                    raise
                return dict(written=0, moved=0, errors=[rel], trash="", damaged=True)
            verified += size
            say(.3 * verified / total, "verify")

        safety = None
        if save_first:
            safety = _create(root, store, reason="before-restore", cancel=cancel,
                             progress=lambda frac, text: say(.3 + .3 * frac, "safety"))
            if not complete(safety):
                raise BackupError("partial")
        _check_cancel(cancel)
        target_names = {os.path.normcase(r) for r in targets}
        extras = [rel for rel in current if os.path.normcase(rel) not in target_names]
        trash = store / "trash" / _new_id()
        root.mkdir(parents=True, exist_ok=True)
        work = root / ".nd-restore-pending"
        work.mkdir()
        undo, changed = [], []
        preserve = False
        try:
            # Prepare all replacements before changing a single working file.
            done = 0
            for rel, (sha, size, mtime) in targets.items():
                _check_cancel(cancel)
                if not _same(root / rel, sha, size):
                    stage = work / "new" / rel
                    stage.parent.mkdir(parents=True, exist_ok=True)
                    with stage.open("xb") as out:
                        _verify(store, sha, size, cancel, out)
                    os.utime(stage, ns=(mtime, mtime))
                    changed.append(rel)
                done += size
                say(.6 + .35 * done / total, rel)
            for rel in extras:
                _check_cancel(cancel)
                target = trash / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(root / rel, target)
            if before != scan(root, selected, store, cancel):
                raise BackupError("changed")
            _check_cancel(cancel)
            # Record original names outside scanned areas for recovery after a forced exit.
            _write_json(work / "plan.json", dict(point=point_id, changed=changed, extras=extras,
                                                 safety=safety["id"] if safety else None))
            for rel in changed + extras:
                _check_cancel(cancel)
                dst = _destination(root, rel, store)
                dst.parent.mkdir(parents=True, exist_ok=True)
                old = None
                if dst.exists():
                    old = work / "old" / rel
                    old.parent.mkdir(parents=True, exist_ok=True)
                    os.replace(dst, old)
                undo.append((dst, old))
                if rel in targets:
                    os.replace(work / "new" / rel, dst)
            _check_cancel(cancel)
        except BaseException as exc:
            for dst, old in reversed(undo):
                try:
                    if old is None:
                        dst.unlink(missing_ok=True)
                    else:
                        os.replace(old, dst)
                except OSError:
                    preserve = True
            if preserve:
                raise BackupError("pending", work) from exc
            raise
        finally:
            if not preserve:
                shutil.rmtree(work, onerror=_remove_readonly)
                if work.exists():
                    raise BackupError("pending", work)
        _empty_dirs(root, selected, store, extras)
        say(1.0, "done")
        return dict(written=len(changed), moved=len(extras), errors=[],
                    trash=str(trash) if extras else "", safety=safety,
                    deferred=bool(safety and retention_plan(list_points(store, root), keep, pending=False)))


def _remove_readonly(fn, path, error):
    # Windows Git packs can carry a read-only attribute into the undo directory.
    if isinstance(error[1], PermissionError):
        try:
            os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
            fn(path)
        except OSError:
            pass


def _empty_dirs(root, areas, store, extras):
    # Only visit parents of files we actually moved. Do not walk model directories.
    bases = {root / rel for area, rel in area_roots(root) if area in areas}
    parents = set()
    for rel in extras:
        for folder in (root / rel).parents:
            if folder == root or folder in bases:
                break
            parents.add(folder)
    for folder in sorted(parents, key=lambda p: len(p.parts), reverse=True):
        try:
            if folder.resolve() != folder or folder.is_relative_to(store):
                continue
            cache = folder / "__pycache__"
            if os.listdir(folder) == ["__pycache__"] and not _linked(cache):
                shutil.rmtree(cache)
            folder.rmdir()
        except OSError:
            pass


# ───────────────────────────── сравнение ─────────────────────────────

def diff(old, new):
    """Разница сводок двух точек (или точки и текущего состояния — summary(root)).
    old/new — dict с ключами comfy, nodes, packages."""
    def short(c):
        return (c or "")[:8]
    res = {"comfy": None, "nodes": {"added": [], "removed": [], "changed": [], "toggled": []},
           "packages": {"added": [], "removed": [], "changed": []}}
    oc, nc = old.get("comfy", {}), new.get("comfy", {})
    if (oc.get("commit"), oc.get("version")) != (nc.get("commit"), nc.get("version")):
        res["comfy"] = {"old": f"{oc.get('version', '')} {short(oc.get('commit'))}".strip(),
                        "new": f"{nc.get('version', '')} {short(nc.get('commit'))}".strip()}
    on, nn = old.get("nodes", {}), new.get("nodes", {})
    for name in sorted(set(on) | set(nn), key=str.lower):
        a, b = on.get(name), nn.get(name)
        if a is None:
            res["nodes"]["added"].append(name)
        elif b is None:
            res["nodes"]["removed"].append(name)
        else:
            if a.get("commit") != b.get("commit"):
                res["nodes"]["changed"].append((name, short(a.get("commit")), short(b.get("commit"))))
            if a.get("enabled") != b.get("enabled"):
                res["nodes"]["toggled"].append((name, b.get("enabled")))
    op, np_ = old.get("packages", {}), new.get("packages", {})
    for name in sorted(set(op) | set(np_)):
        a, b = op.get(name), np_.get(name)
        if a is None:
            res["packages"]["added"].append((name, b))
        elif b is None:
            res["packages"]["removed"].append((name, a))
        elif a != b:
            res["packages"]["changed"].append((name, a, b))
    return res

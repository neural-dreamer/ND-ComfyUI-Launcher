# SPDX-License-Identifier: GPL-3.0-or-later
"""Read-only model and graph diagnostics. No Qt and no execution of workflow/package code."""
import hashlib
import os
from pathlib import Path, PureWindowsPath
import re
import shutil
import stat
import threading
import time
from collections import defaultdict

import nd_modelpaths as mp
import nd_wfinstall as wf
import nd_dependencies as evidence
import nd_workflow_downloads as downloads

_slots = threading.BoundedSemaphore(12)


def bounded(fn, timeout=1.5, default=None):
    """Do not let an offline share exhaust workers or block shutdown."""
    if timeout <= 0 or not _slots.acquire(False):
        return default
    done, result = threading.Event(), []

    def run():
        try:
            result.append(fn())
        except (OSError, RuntimeError, ValueError, TypeError, KeyError):
            pass
        finally:
            _slots.release()
            done.set()
    threading.Thread(target=run, daemon=True).start()
    return result[0] if done.wait(timeout) and result else default


def safe_name(value):
    if not isinstance(value, str) or not value or len(value) > 1024:
        return False
    return all(p and len(p) <= 255 and not p.endswith((".", " ")) and not re.search(r'[:<>|?*"\x00-\x1f]', p)
               and not PureWindowsPath(p).is_reserved() for p in value.replace("\\", "/").split("/"))


def signature(comfy):
    try:
        with (Path(comfy) / "extra_model_paths.yaml").open("rb") as stream:
            return hashlib.sha256(stream.read(1024 * 1024 + 1)).hexdigest()
    except FileNotFoundError:
        return "-"
    except OSError:
        return None


def card_match(paths, names, key, copies):
    name = key.rsplit("/", 1)[-1]
    found = paths.get(key) or names.get(name, [])
    if not found:
        return "none", None
    if len(found) > 1 or (key not in paths and copies > 1):
        return "ambiguous", None
    return ("exact" if key in paths else "name"), found[0]


def _key(p):
    return os.path.normcase(os.path.normpath(str(p)))


def _digest(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(2**20), b""):
            h.update(chunk)
    return h.hexdigest()


def _probe(root, rel, local):
    try:
        if not stat.S_ISDIR(root.stat().st_mode):
            return "unavailable"
    except FileNotFoundError:
        return "missing" if local and not os.path.lexists(root) else "unavailable"
    except OSError:
        return "unavailable"
    path = root / rel
    try:
        st = path.stat()
    except FileNotFoundError:
        return "unavailable" if os.path.lexists(path) else "missing"
    except OSError:
        return "unavailable"
    if not stat.S_ISREG(st.st_mode):
        return "review"
    return (path, st.st_size, (st.st_dev, st.st_ino) if st.st_ino else _key(path.resolve()))


def _read_yaml(comfy):
    path = comfy / "extra_model_paths.yaml"
    try:
        with path.open("rb") as f:
            data = f.read(1024 * 1024 + 1)
    except FileNotFoundError:
        return []
    if len(data) > 1024 * 1024:
        raise ValueError()
    text = data.decode("utf-8-sig")
    sections = mp.parse(text, str(comfy))
    if not sections and any(x.strip() and not x.strip().startswith("#") for x in text.splitlines()):
        raise ValueError()
    return sections


class Catalog:
    def __init__(self, comfy, *, live=None, launched=None, timeout=1.5, budget=7, sections=None):
        self.comfy = Path(comfy)
        self.timeout = timeout
        self.deadline = time.monotonic() + budget
        self.sections = self.call(lambda: _read_yaml(self.comfy)) if sections is None else sections
        self.running = live is not None
        self.live = live if live is not None else {}
        self.pending = launched is not None and launched != self.call(lambda: signature(self.comfy))
        self.cache = {}
        self.runtime_names = None

    def call(self, fn, timeout=None):
        return bounded(fn, min(timeout or self.timeout, self.deadline - time.monotonic()))

    def roots(self, kind):
        return mp.ordered_roots(self.comfy, self.sections or [], kind)

    def lookup(self, model):
        kind = model.get("folder") or model.get("directory") or ""
        name = model.get("name")
        result = dict(status="review", matches=[], priority=None, pending=self.pending)
        if model.get("source")=="dynamic":
            return result
        if not safe_name(kind) or len(PureWindowsPath(kind).parts) != 1 or not safe_name(name):
            return result
        if self.sections is None or kind.lower() in ("custom_nodes", "configs", "datasets"):
            return result
        rel = name.replace("\\", "/")
        key = mp.canonical(kind)
        roots = self.roots(kind)
        local_depth = key=="depthanything" and model.get("source") in ("loader","proxy")
        if local_depth:
            # This loader ignores extra paths, including duplicates in the YAML file.
            roots = [(self.comfy/"models"/kind, "build", False)]
        live = None if local_depth else self.live.get(key)
        confirmed = isinstance(live, list)
        expected = {_key(p): i for i, (p, _, _) in enumerate(roots)}
        rank = {_key(p): i for i, p in enumerate(live)} if confirmed else expected
        if confirmed:
            roots.sort(key=lambda r: rank.get(_key(r[0]), len(rank)))
        unknown, ambiguous, seen = [], False, set()
        matches = result["matches"]
        incomplete = False
        for root, _, _ in roots:
            local = root.parent == self.comfy / "models"
            probe_key = (_key(root), rel)
            if probe_key not in self.cache:
                self.cache[probe_key] = self.call(lambda r=root: _probe(r, rel, local))
            found = self.cache[probe_key]
            if found == "missing":
                continue
            pos = rank.get(_key(root))
            if not found or found == "unavailable":
                incomplete |= not found
                unknown.append(pos)
                continue
            if found == "review":
                ambiguous = True
                continue
            p, size, identity = found
            if identity not in seen:
                seen.add(identity)
                matches.append(dict(path=str(p), size=size, priority=pos + 1 if pos is not None else None))
        result["unavailable"] = len(unknown)
        if incomplete:
            result["incomplete"] = True
        result["source"] = "comfy" if confirmed else "disk"
        result["repeated"] = any(mp.canonical(t) == key for s in self.sections if s["enabled"] for t in s.get("repeated", ()))
        first = matches[0] if matches else None
        if first:
            result["priority"] = first["priority"]
        status = "found" if matches else "missing"
        if len(matches) > 1:
            result["different"] = len({m["size"] for m in matches}) > 1
            if not result["different"]:
                hashes = [self.call(lambda p=m["path"]: _digest(Path(p)), 5) for m in matches]
                result["different"] = None if None in hashes else len(set(hashes)) > 1
            status = "multiple"
        if first:
            size, sha = model.get("size"), model.get("sha256")
            if isinstance(size, int) and size > 0 and first["size"] != size:
                status = "different"
            elif sha:
                digest = self.call(lambda: _digest(Path(first["path"])), 5)
                if not digest or not re.fullmatch("[a-fA-F0-9]{64}", str(sha)):
                    status = "review"
                elif digest != sha.lower():
                    status = "different"
        if confirmed and (first and first["priority"] is None or
                          any(k not in expected and (not first or rank[k] < (first["priority"] or 0)) for k in rank)):
            status = "restart" if self.pending else "review"
            if not first and not self.pending and not ambiguous:
                if unknown:
                    status = "unavailable"
                elif self.runtime_names is not None:
                    names = self.call(lambda: self.runtime_names.get(key), 1.6)
                    if isinstance(names, set) and rel.casefold() not in names:
                        status = "missing"
        elif self.pending and (not confirmed or not first):
            status = "restart"
        elif ambiguous or (isinstance(live, set) and
                (rel.casefold() in live) != bool(first)):
            status = "review"
        elif unknown and (not first or any(i is not None and i < first["priority"] for i in unknown)):
            status = "unavailable"
        elif not local_depth and self.running and not confirmed and not isinstance(live, set) and not first:
            status = "review"
        result["status"] = status
        return result


def model_rows(graph, card=None, *, objects=None):
    return evidence.analyze(graph, card, objects=objects)


def installation_rows(graphs, *, objects=None):
    return evidence.combine(row for graph in graphs
                            for row in evidence.analyze(graph, objects=objects, include_manual=True))


def can_offer(model, state):
    return downloads.automatic(model, state)


def _text(path):
    try:
        if any(p.is_symlink() or getattr(p, "is_junction", lambda: False)() for p in (path, *path.parents[:3])) or path.stat().st_size > 512 * 1024:
            return ""
        return path.read_text("utf-8-sig", errors="replace")
    except OSError:
        return ""


def _norm(value):
    return re.sub("[^a-z0-9]", "", str(value).lower().rsplit("/", 1)[-1].removesuffix(".disabled"))


class Dependencies:
    def __init__(self, root, objects=None, imports=(), flags=()):
        self.objects = objects if objects else None
        self.imports = dict(imports)
        self.disabled = "--disable-all-custom-nodes" in flags
        self.index = defaultdict(list)
        self.providers = defaultdict(list)
        self.known = True
        folder = Path(root) / "ComfyUI/custom_nodes"
        site = Path(root) / "python_embeded/Lib/site-packages"
        try:
            packages = {_norm(p.name[:-10].rsplit("-", 1)[0]) for p in site.iterdir()
                        if p.name.endswith(".dist-info")}
        except OSError:
            packages = None
        try:
            entries = list(folder.iterdir())
        except OSError:
            entries = []
            self.known = False
        for d in entries:
            if d.name.startswith((".", "__")):
                continue
            if d.is_symlink() or getattr(d, "is_junction", lambda: False)():
                self.known = False
                continue
            meta = _text(d / "pyproject.toml")
            matches = dict(re.findall(r"""(?m)^(name|version)\s*=\s*["']([^"']+)""", meta))
            missing = []
            for line in _text(d / "requirements.txt").splitlines():
                req = re.fullmatch(r"([\w.-]+)(?:\[[\w,.-]+\])?(?:[<=>!~][^;#]*)?", line.split("#")[0].strip())
                if req and packages is not None and _norm(req[1]) not in packages:
                    missing.append(req[1])
            head = _text(d / ".git/HEAD").strip()
            if head.startswith("ref: refs/") and safe_name(head[5:]):
                head = _text(d / ".git" / head[5:]).strip()
            item = dict(folder=d.name, version=matches.get("version"), missing=missing,
                        commit=head if wf.HEX_RE.fullmatch(head) else None)
            remote = re.search(r"(?m)^\s*url\s*=\s*(\S+)", _text(d / ".git/config"))
            repo = remote[1].removesuffix(".git") if remote else ""
            for alias in {_norm(d.name.removesuffix(".py")), _norm(matches.get("name", "")), _norm(repo)} - {""}:
                self.index[alias].append(item)
            source = _text(d if d.suffix == ".py" else d / "__init__.py")
            for block in re.findall(r"NODE_CLASS_MAPPINGS\s*(?::[^=]*)?=\s*\{([^}]+)", source):
                for key in set(re.findall(r"""["']([^"']+)["']\s*:""", block)):
                    self.providers[key].append(item)

    def check(self, graph):
        result, seen = [], set()
        ids = wf.subgraph_ids(graph)
        for n in wf.walk_nodes(graph):
            name = n.get("type")
            if not isinstance(name, str) or not name or name in ids or name in wf.FRONTEND_TYPES:
                continue
            props = n.get("properties") or {}
            pkg = props.get("aux_id") or props.get("cnr_id")
            requested = str(props.get("ver") or "")
            key = name, str(pkg), requested
            if key in seen:
                continue
            seen.add(key)
            live = self.objects is not None and name in self.objects
            providers = self.providers.get(name, [])
            found = self.index.get(_norm(pkg), []) if pkg else providers
            if not found and pkg and props.get("cnr_id"):
                found = self.index.get(_norm(props["cnr_id"]), [])
            if not found and live:
                meta = self.objects.get(name)
                if isinstance(meta, dict):
                    found = self.index.get(_norm(str(meta.get("python_module", "")).split(".")[-1]), [])
            item = found[0] if len(found) == 1 else {}
            folder = item.get("folder", "")
            failed = self.imports.get(folder.casefold()) == "failed"
            ver = item.get("version")
            status = "found" if live else "review"
            if len(found) > 1 or len(providers) > 1 or (providers and item and item not in providers):
                status = "conflict"
            elif folder.endswith(".disabled") or (folder and self.disabled):
                status = "disabled"
            elif failed:
                status = "import_failed"
            elif item.get("missing") and not live:
                status = "library_missing"
            elif ver and requested and wf.SEMVER_RE.fullmatch(requested) and ver.lstrip("v") != requested.lstrip("v"):
                status = "different"
            elif wf.HEX_RE.fullmatch(requested) and item.get("commit"):
                if not item["commit"].lower().startswith(requested.lower()):
                    status = "different"
                elif not live and self.objects is not None:
                    status = "class_missing"
            elif not live and pkg and pkg != "comfy-core" and not found and self.known:
                status = "package_missing"
            elif not live and self.objects is not None:
                status = "class_missing"
            elif live and pkg and pkg != "comfy-core" and requested and not ver:
                status = "review"
            result.append(dict(name=name, status=status, package=folder or pkg, version=ver,
                               expected=requested, missing=item.get("missing", []), registered=live))
        return result


def _writable(folder):
    if os.name != "nt":
        return os.access(folder, os.W_OK | os.X_OK)
    import ctypes
    from ctypes import wintypes
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    create = kernel.CreateFileW
    create.restype = wintypes.HANDLE
    create.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                       wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    handle = create(str(folder), 2, 7, None, 3, 0x02000000, None)
    if handle == wintypes.HANDLE(-1).value:
        return False
    kernel.CloseHandle(wintypes.HANDLE(handle))
    return True


def volume(folder):
    parent = folder
    while True:
        try:
            st = parent.stat()
            if not stat.S_ISDIR(st.st_mode) or not _writable(parent):
                return None
            break
        except FileNotFoundError:
            if parent == parent.parent or os.path.lexists(parent):
                return None
            parent = parent.parent
    physical = parent.resolve(strict=True)
    return (physical.stat().st_dev, shutil.disk_usage(physical).free)


def capacity(path, root):
    physical = root.resolve()
    dest = path.resolve()
    if (not dest.is_relative_to(physical) or dest == physical or path.is_symlink()
            or (path.exists() and (not path.is_file() or not os.access(path, os.W_OK)))):
        return None
    if any(os.path.lexists(str(path) + ext) and
           Path(str(path) + ext).resolve() != Path(str(dest) + ext)
           for ext in (".ndpart", ".ndpart.json", ".ndpart.json.tmp")):
        return None
    return volume(path.parent)


def reserve(size, cli=False):
    # The direct .ndpart becomes the final file by rename. CLI may also stage a copy.
    return (size if isinstance(size, int) and size > 0 else 0) * (2 if cli else 1) + 16 * 1024 * 1024


class Planner:
    def __init__(self, catalog, queue=(), custom=()):
        self.catalog = catalog
        self.custom = {Path(p) for p in custom}
        self.reserved = defaultdict(int)
        self.busy = set()
        for q in queue:
            if q.get("status") in ("done", "error", "cancelled"):
                continue
            dest = Path(q["dest"])
            device = q.get("device")
            if device is None:
                info = self.catalog.call(lambda d=dest: volume(d.parent))
                device = info[0] if info else None
            if device is not None:
                self.reserved[device] += q.get("reserve") or reserve(q.get("size"), q.get("via") == "cli")
            self.busy.add(_key(dest))
            self.busy.add(_key(q.get("actual", dest)))

    def choose(self, model, *, once=None, saved=None, manager=(), cli=False, overwrite=False):
        kind, name = model.get("folder"), model.get("name")
        if not safe_name(name) or not safe_name(kind) or len(PureWindowsPath(kind).parts) != 1:
            raise ValueError("invalid")
        rows = self.catalog.roots(kind)
        allowed = {row[0] for row in rows} | self.custom
        pin = Path(once or saved) if once or saved else None
        if pin and pin not in allowed:
            raise ValueError("pinned")
        rules = [Path(p) for p in manager if isinstance(p, (str, Path))] + [p for p, _, default in rows if default]
        choices = []
        needed = reserve(model.get("size"), cli)
        for root in ([pin] if pin else list(dict.fromkeys(p for p, _, _ in rows))):
            dest = root / name.replace("\\", "/")
            if _key(dest) in self.busy:
                raise ValueError("queued")

            def check(d=dest, r=root):
                if r.parent != self.catalog.comfy / "models" and not r.is_dir():
                    return None
                info = capacity(d, r)
                if not info or (d.exists() and not overwrite):
                    return None
                return info, d.resolve()
            value = self.catalog.call(check)
            if not value:
                continue
            (device, free), actual = value
            if _key(actual) in self.busy:
                raise ValueError("queued")
            remaining = free - self.reserved[device] - needed
            if remaining >= 0:
                choices.append((rules.index(root) if root in rules else len(rules), -remaining,
                                dest, device, actual, root))
        if not choices:
            raise ValueError("pinned" if pin else "space")
        _, _, dest, device, actual, root = min(choices, key=lambda c: c[:2])
        self.busy.update((_key(dest), _key(actual)))
        self.reserved[device] += needed
        return dict(dest=dest, folder=dest.parent, device=device, actual=actual, allowed=root, reserve=needed,
                    overwrite=overwrite)


def still_valid(job):
    dest = job["dest"]
    check = capacity(dest, job["allowed"])
    return bool(check and check[0] == job["device"] and check[1] >= job["reserve"]
                and dest.resolve() == job["actual"] and (job["overwrite"] or not dest.exists()))

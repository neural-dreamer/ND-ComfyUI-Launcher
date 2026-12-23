# SPDX-License-Identifier: GPL-3.0-or-later
"""Read bounded, known metadata only. No execution, graph contents or external model traversal."""
from collections import defaultdict
import gzip
from itertools import islice
import json
import os
from pathlib import Path
import re
import stat

import nd_backup
import nd_modelpaths
import nd_resolution as resolution

LIMIT = 2048
SENSITIVE = re.compile(r"(?i)nd4_|hf_|gh[pousr]_|github_pat_|sk-|bearer|token|password|passwd|secret|"
                       r"api[_ -]?key|cookie|authorization|\d{10,}|[\w.-]+\.(com|net|ru)\b|"
                       r"(?<!\d)\d{1,3}(?:\.\d{1,3}){3}(?!\d)|(?:\+?\d[ ()-]*){10,}")


OPAQUE = re.compile(r"(?i)[a-z0-9_-]{36,}")


def label(value):
    if (not isinstance(value, str) or not re.fullmatch(r"[\w .()+\[\]#-]{1,96}", value)
            or SENSITIVE.search(value) or OPAQUE.search(value) or value in (".", "..")
            or value.casefold() in {os.environ.get(key, "").casefold() for key in ("USERNAME", "COMPUTERNAME")}):
        return "[hidden]"
    return value


def version(value):
    if isinstance(value, str) and len(value) <= 48 and re.fullmatch(r"[vV]?\d{1,4}(?:\.\d{1,8}){0,4}(?:[.+_-]?[a-zA-Z]+\d{0,8}){0,3}", value):
        if not re.search(r"(?i)token|secret|password|cookie|bearer", value):
            return value
    return None


def linked(path):
    st = path.lstat()
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_file_attributes", 0) & 0x400)


def local(root, *parts):
    path = root
    for part in parts:
        path = path / part
        try:
            if linked(path):
                raise PermissionError("linked")
        except FileNotFoundError:
            return root.joinpath(*parts)
    return path


def read(path, limit=256 * 1024, compressed=False):
    if linked(path) or not path.is_file():
        raise PermissionError("not_regular")
    with (gzip.open if compressed else open)(path, "rb") as f:
        raw = f.read(limit + 1)
    if len(raw) > limit:
        raise ValueError("too_large")
    return raw.decode("utf-8-sig")


def metadata(path, pattern):
    try:
        match = re.search(pattern, read(path), re.M)
        return version(match[1]) if match else None
    except (ValueError, OSError):
        return None


def entries(folder, issues, limit=LIMIT):
    try:
        items = list(islice(folder.iterdir(), limit + 1))
        if len(items) > limit:
            issues.add("limit")
        return sorted(items[:limit], key=lambda p: p.name.casefold())
    except FileNotFoundError:
        issues.add("directory_missing")
    except OSError:
        issues.add("directory_unreadable")
    return []


PUBLIC_PACKAGES = {"tokenizers", "tiktoken"} | {
    "comfyui-workflow-templates-media-" + part
    for part in ("api", "assets-01", "assets-02", "assets-03", "image", "video", "other")}


def distribution(name, ver):
    # Narrow exceptions for known public package formats, never arbitrary metadata.
    name = name.replace("_", "-")
    safe = name if name in PUBLIC_PACKAGES else label(name)
    value = version(ver)
    if name == "openai-whisper" and re.fullmatch(r"20\d\d(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])", ver):
        value = ver
    if name == "sageattention" and re.fullmatch(r"\d\.\d{1,2}\.\d{1,2}\+cu\d{3}torch\d\.\d{1,2}\.\d{1,2}andhigher\.post\d{1,3}", ver):
        value = ver
    return dict(name=safe, version=value)


def distributions(root, issues):
    site = local(root, "python_embeded", "Lib", "site-packages")
    for p in entries(site, issues, 8192):
        if p.name.endswith(".dist-info") and not linked(p) and p.is_dir():
            name, _, ver = p.name[:-10].rpartition("-")
            if name:
                yield distribution(name, ver)


def python_resource(exe):
    """Read the dotted ProductVersion string. Windows numeric build fields encode release flags."""
    if os.name != "nt":
        return None
    import ctypes as c
    try:
        dll = c.WinDLL("version.dll")
        name = c.c_wchar_p(str(exe))
        size = dll.GetFileVersionInfoSizeW(name, None)
        if not 0 < size <= 1024**2:
            return None
        buf = c.create_string_buffer(size)
        if not dll.GetFileVersionInfoW(name, 0, size, buf):
            return None
        def query(path):
            ptr, n = c.c_void_p(), c.c_uint()
            if dll.VerQueryValueW(buf, c.c_wchar_p(path), c.byref(ptr), c.byref(n)):
                offset = ptr.value - c.addressof(buf)
                if 0 <= offset < size:
                    return offset, n.value
            return 0,0
        start,length = query(r"\VarFileInfo\Translation")
        if length >= 4 and start+4 <= size:
            import struct
            lang,page = struct.unpack_from("<HH",buf,start)
            offset,count = query(fr"\StringFileInfo\{lang:04x}{page:04x}\ProductVersion")
            if 0 < count <= 32 and offset+2*count <= size:
                value = buf.raw[offset:offset+2*count].decode("utf-16-le").rstrip("\0")
                if re.fullmatch(r"3\.\d{1,2}\.\d{1,3}",value):
                    return value
    except (OSError, ValueError, TypeError):
        pass
    return None


def environment(snap, issues):
    root = snap.root
    py = local(root, "python_embeded")
    python = metadata(local(py, "Include", "patchlevel.h"), r'^\s*#define\s+PY_VERSION\s+"([^"]+)"')
    if not python:
        python = python_resource(local(py,"python.exe"))
    if not python:
        for p in entries(py, issues):
            m = re.fullmatch(r"python(3)(\d{1,2})\.zip", p.name)
            if m:
                python = f"{m[1]}.{m[2]}"
                issues.add("python_patch_unknown")
                break
    versions = {"launcher": snap.launcher_version, "python": python,
                "comfyui": metadata(local(root, "ComfyUI", "comfyui_version.py"),
                                    r"""^\s*__version__\s*=\s*["']([^'"]+)"""),
                "torch": None, "comfyui-frontend-package": None}
    for pkg in distributions(root, issues):
        if pkg["name"].lower() in ("torch", "comfyui-frontend-package", "numpy", "torchvision", "xformers"):
            versions[pkg["name"].lower()] = pkg["version"]
    if None in versions.values():
        issues.add("version_unknown")
    return dict(versions=versions, portable=local(py, "python.exe").is_file())


PROVIDERS = {
    "cv2": ("opencv-python", "opencv-python-headless", "opencv-contrib-python", "opencv-contrib-python-headless"),
    "onnxruntime": ("onnxruntime", "onnxruntime-gpu", "onnxruntime-directml", "onnxruntime-openvino"),
}


def packages(snap, issues):
    python = list(distributions(snap.root, issues))
    names = {pkg["name"].lower() for pkg in python}
    conflicts = []
    for module, providers in PROVIDERS.items():
        found = sorted(names.intersection(providers))
        if len(found) > 1:
            conflicts.append(dict(module=module, providers=found))
    imports = dict(snap.local.imports) if snap.local.pid else {}
    nodes = []
    for p in entries(local(snap.root, "ComfyUI", "custom_nodes"), issues):
        if p.name.startswith((".", "__")):
            continue
        if linked(p):
            issues.add("linked_entry_skipped")
            continue
        if not p.is_dir() and p.suffix not in (".py", ".disabled"):
            continue
        v = None
        if p.is_dir():
            v = metadata(p/"pyproject.toml", r"""(?s)^\[project\][^\[]*?^version\s*=\s*["']([^'"]+)""")
        disabled = p.name.endswith(".disabled")
        status = imports.get(p.name.casefold(), "unconfirmed")
        if status == "unconfirmed":
            if disabled:
                status = "disabled"
            elif snap.local.pid and "--disable-all-custom-nodes" in snap.local.flags:
                status = "disabled_by_flag"
        nodes.append(dict(name=label(p.name), version=v, disabled=disabled, import_status=status,
                          version_source="pyproject" if v else ("single_file" if p.is_file() else "unknown")))
    if any(p["version"] is None for p in python + nodes):
        issues.add("version_unknown")
    return dict(python=python, custom_nodes=nodes, potential_conflicts=conflicts)


def norm(key):
    return key.replace("\\", "/").strip().lstrip("./").casefold().removeprefix("workflows/")


def cards(root, issues, include_models=False):
    paths, names = defaultdict(list), defaultdict(list)
    utils = local(root, "utils")
    if not utils.exists():
        issues.add("ndesc_missing")
        return paths, names
    remaining = 16 * 1024 * 1024
    for p in entries(utils, issues):
        if not p.name.lower().endswith((".ndesc", ".ndesc.json")):
            continue
        try:
            remaining -= p.lstat().st_size
            if remaining < 0:
                issues.add("limit")
                break
            doc = json.loads(read(p, 8 * 1024 * 1024))
            if not isinstance(doc, dict) or doc.get("format") != "ndesc":
                raise ValueError()
            if str(doc.get("version", 1)) != "1":
                issues.add("unsupported_ndesc")
                continue
            rows = doc["workflows"]
            if isinstance(rows, list):
                rows = ((v.get("file"), v) for v in rows if isinstance(v, dict))
            elif isinstance(rows, dict):
                rows = rows.items()
            else:
                raise ValueError()
            for k, v in rows:
                if not k or not isinstance(k, str) or not isinstance(v, dict):
                    continue
                key = norm(k)
                card = dict(version=1, title=label(v["title"]) if v.get("title") else None,
                            category=label(v["category"]) if v.get("category") else None,
                            model_count=len(v["models"]) if isinstance(v.get("models"), list) else None)
                if include_models and isinstance(v.get("models"), list):
                    card["_models"] = v["models"][:128]
                paths[key].append(card)
                names[key.rsplit("/", 1)[-1]].append(card)
        except (KeyError, OSError, ValueError, RecursionError):
            issues.add("invalid_ndesc")
    return paths, names


def workflow_label(name):
    """Check the generated suffix separately, keeping opaque values private."""
    value = label(name)
    if value != "[hidden]":
        return value
    match = re.fullmatch(r"ND-(.{1,60})-([a-f0-9]{12}|[a-p]{12})\.json", name)
    if not match or SENSITIVE.search(name):
        return "[hidden]"
    title = match[1]
    # Only the opaque-token length check can be relaxed for readable compound
    # titles. Test all other private markers on the original, unsplit name.
    if OPAQUE.search(title) and re.fullmatch(r"[A-Za-z][a-z]{1,15}(?:[-_][A-Za-z][a-z]{1,15}){2,}[-_]?", title):
        title = re.sub("[-_]", " ", title)
    return name if label(title) != "[hidden]" else "[hidden]"


def workflows(snap, issues, selected=None):
    folder = local(snap.root, "ComfyUI", "user", "default", "workflows")
    import nd_inspection
    catalog, deps = nd_inspection.context(snap, snap.local.resolve_models, snap.local.resolve_classes)
    if selected and snap.local.resolve_classes and deps is None:
        issues.add("packages_unavailable")
    if selected and deps and snap.state == "ready" and deps.objects is None:
        issues.add("registration_unavailable")
    paths, names = cards(snap.root, issues, catalog is not None)
    files, stack = [], [folder]
    visited = 0
    while stack:
        current = stack.pop()
        for p in entries(current, issues):
            visited += 1
            if visited > 8192 or len(files) >= LIMIT:
                issues.add("limit")
                stack.clear()
                break
            if linked(p):
                issues.add("linked_entry_skipped")
            elif p.is_dir():
                if len(p.relative_to(folder).parts) < 16:
                    stack.append(p)
                else:
                    issues.add("limit")
            elif p.suffix.lower() == ".json" and p.is_file():
                files.append(p.relative_to(folder))
    by_name = defaultdict(int)
    for path in files:
        by_name[path.name.casefold()] += 1
    items = []
    budget, remaining = 512, 24 * 1024 * 1024
    for path in sorted(files):
        parts = [label(p) for p in path.parts[:-1]] + [workflow_label(path.name)]
        if selected is not None and (path.as_posix() != selected or "[hidden]" in parts):
            continue
        key, name = norm(path.as_posix()), path.name.casefold()
        match, card = resolution.card_match(paths, names, key, by_name[name])
        item = dict(path="/".join(parts), match=match, automation_verified=False,
                    ndesc={k: v for k, v in card.items() if k != "_models"} if card else None)
        items.append(item)
        if not (catalog or deps):
            continue
        if budget <= 0 or remaining <= 0:
            issues.add("limit")
            continue
        try:
            raw = read(folder/path, min(remaining, 8 * 1024 * 1024))
            remaining -= len(raw)
            graph = json.loads(raw)
            if not isinstance(graph, dict):
                raise ValueError()
            if catalog:
                rows = []
                for model in resolution.model_rows(graph, {"models": (card or {}).get("_models", [])},
                                                   objects=deps.objects if deps else None):
                    if budget <= 0:
                        issues.add("limit")
                        break
                    budget -= 1
                    state = catalog.lookup(model)
                    rows.append(dict(name=label(Path(model["name"]).name), kind=label(model.get("folder")),
                                     role=model["role"],profile_required=model["profile_required"],
                                     reasons=model["reasons"],
                                     status=state["status"], priority=state["priority"],
                                     matches=len(state["matches"]), different=state.get("different"),
                                     pending=state["pending"], unavailable=state.get("unavailable", 0)))
                    if selected:
                        relative = str(model["name"]).replace("\\", "/")
                        public = "/".join(label(p) for p in relative.split("/"))
                        rows[-1].update(relative=public if resolution.safe_name(relative) and len(public) <= 512 else "[hidden]",
                                        source=state.get("source"), candidates=[
                            dict(priority=m["priority"], size_bytes=m["size"]) for m in state["matches"][:16]])
                        if len(state["matches"]) > 16:
                            issues.add("limit")
                item["models"] = rows
            if deps:
                classes = []
                for row in deps.check(graph):
                    if budget <= 0:
                        issues.add("limit")
                        break
                    budget -= 1
                    classes.append(dict(name=label(row["name"]), status=row["status"],
                                        package=label(row["package"]) if row["package"] else None,
                                        version=version(row["version"]), expected=version(row["expected"]),
                                        missing=[label(k) for k in row["missing"][:4]], registered=row["registered"]))
                item["classes"] = classes
        except (OSError, ValueError, TypeError, AttributeError, KeyError, RecursionError):
            issues.add("invalid_workflow")
    if selected is not None:
        if not items:
            issues.add("workflow_not_found")
            return None
        item = items[0]
        item["coverage"] = dict(models="models" in item, classes="classes" in item)
        item["summary"] = {}
        for field in ("models", "classes"):
            if field in item:
                counts = defaultdict(int)
                for row in item[field]:
                    counts[row["status"]] += 1
                item["summary"][field] = dict(counts)
        if "models" in item:
            from collections import Counter
            rows = item["models"]
            item["summary"].update(
                roles=dict(Counter(m["role"] for m in rows)),
                active_models=dict(Counter(m["status"] for m in rows if m["role"] in resolution.evidence.ACTIVE)),
                profile_models=dict(Counter(m["status"] for m in rows if m["profile_required"])))
        return item
    return dict(items=items)


def directory_issue(exc):
    if isinstance(exc,PermissionError):
        return "directory_access_denied"
    if isinstance(exc,FileNotFoundError):
        return "directory_missing"
    if isinstance(exc,NotADirectoryError):
        return "not_directory"
    if getattr(exc,"winerror",None) in (53,64,67,121,1231):
        return "network_unavailable"
    return "directory_unreadable"


def directory_problem(path):
    try:
        return "" if stat.S_ISDIR(path.stat().st_mode) else "not_directory"
    except OSError as exc:
        return directory_issue(exc)


def models(snap, issues):
    import nd_inspection
    comfy = local(snap.root, "ComfyUI")
    folder = local(comfy, "models")
    catalog, _ = nd_inspection.context(snap, classes=False)
    if catalog.sections is None:
        issues.add("invalid_model_paths")
    rows = []
    for p in entries(folder, issues):
        link = linked(p)
        if link or p.is_dir():
            rows.append((p.name, p, "models/"+label(p.name), "link" if link else "local", True))
    for i, section in enumerate(catalog.sections or []):
        for j, (kind, path) in enumerate(nd_modelpaths.entry_paths(section)):
            if kind != "custom_nodes":
                rows.append((kind, Path(path), f"external/{i+1}/{j+1}", "yaml", section["enabled"]))
    if len(rows) > LIMIT:
        issues.add("limit")
    items = []
    for kind, path, alias, source, enabled in rows[:LIMIT]:
        if not resolution.safe_name(kind) or len(Path(kind).parts) != 1:
            continue
        order = [p for p, _, _ in catalog.roots(kind)]
        actual = catalog.live.get(nd_modelpaths.canonical(kind)) if not isinstance(catalog.live, nd_inspection.RuntimeFolders) else None
        rank = order.index(path)+1 if enabled and path in order else None
        live = [Path(p) for p in actual] if actual is not None else None
        problem = catalog.call(lambda p=path: directory_problem(p)) if enabled else None
        available = not problem if problem is not None else None
        if enabled and not available:
            problem = problem or "directory_timeout"
            issues.add(problem)
        items.append(dict(path=alias, kind=label(kind), source=source, enabled=enabled,
                          available=available, reason=problem or None, priority=rank == 1, expected_order=rank,
                          live_order=live.index(path)+1 if live and path in live else None,
                          pending=catalog.pending))
    return dict(items=items, pending=catalog.pending,
                source="legacy" if isinstance(catalog.live, nd_inspection.RuntimeFolders)
                else ("experiment" if catalog.live else "disk"))


def backups(snap, issues):
    store = snap.local.backup_store or nd_backup.default_store(snap.root)
    try:
        if linked(store):
            raise PermissionError()
    except FileNotFoundError:
        if store == nd_backup.default_store(snap.root):
            return dict(items=[])
        issues.add("directory_missing")
        return dict(items=[])
    folder = local(store, "points")
    try:
        folder.stat()
    except FileNotFoundError:
        # A preview may leave only the permanent OS lock in a new store.
        for entry in store.iterdir():
            if linked(entry):
                raise PermissionError()
            if entry.name != ".nd-backup.lock" or not entry.is_file() or entry.stat().st_size:
                issues.add("directory_missing")
                break
        return dict(items=[])
    points = []
    for p in entries(folder, issues):
        if not re.fullmatch(r"\d{8}-\d{6}-[0-9a-f]{6}\.json\.gz", p.name):
            continue
        pid = p.name[:-8]
        try:
            if linked(p):
                raise PermissionError()
            info = folder/(pid+".info.json")
            data = json.loads(read(info, 1024 * 1024) if info.exists() else read(p, 8 * 1024 * 1024, True))
            if (not isinstance(data, dict) or data.get("format") != nd_backup.FORMAT
                    or data.get("id") != pid or not isinstance(data.get("root"), str)):
                raise ValueError()
            if Path(data["root"]) != snap.root.resolve():
                continue
            stats = data["stats"]
            fields = {k: stats[k] if type(stats.get(k)) is int else None for k in ("files", "bytes", "errors")}
            points.append(dict(id=pid, areas=[a for a in nd_backup.AREAS if a in data["areas"]], **fields))
        except (OSError, ValueError, EOFError, KeyError, AttributeError, TypeError, RecursionError):
            issues.add("invalid_backup")
    return dict(items=sorted(points, key=lambda item: item["id"], reverse=True))

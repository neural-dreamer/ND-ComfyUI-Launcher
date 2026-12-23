# SPDX-License-Identifier: GPL-3.0-or-later
"""Bounded, read-only model file inventory. Only opaque IDs cross the detail lookup boundary."""
from collections import defaultdict
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
import os
import re
import stat
import threading
import time

import nd_inventory as disk
import nd_inspection
import nd_modelpaths as mp
import nd_resolution as res

EXTENSIONS = frozenset((".ckpt .pt .pt2 .pth .bin .safetensors .sft .gguf .onnx .pkl .pickle "
                        ".tflite .pb .torchscript .safetensor .ptl .engine .ggml .safetensors_index").split())
MAX_FILES = 50000
MAX_ENTRIES = 120000
TTL = 30


def model_label(name, directory):
    if disk.label(name) != "[hidden]":
        return True
    # Only relax the opaque-token length heuristic for structured weight
    # filenames. Never relax path components or the explicit secret rules.
    if directory or disk.SENSITIVE.search(name) or not re.fullmatch(r"[\w .()+\[\]#-]{1,255}", name):
        return False
    stem, _, ext = name.rpartition(".")
    return ("." + ext.lower() in EXTENSIONS and disk.OPAQUE.search(stem) is not None
            and all(len(part) < 36 for part in re.split(r"[_ .()-]", stem))
            and re.search(r"(?i)(?:^|[_ .-])(?:v\d+|fp\d+|bf\d+|int\d+|q\d+|\d{4,9}\b)", stem) is not None)


def allowed(kind):
    return (res.safe_name(kind) and "/" not in kind and "\\" not in kind and not kind.startswith(".")
            and mp.canonical(kind) not in {"custom_nodes", "configs", "datasets", "input", "output", "temp", "user"}
            and disk.label(kind) != "[hidden]")


def roots(catalog, issues):
    """Produce public aliases consistent with /models, never expose raw YAML values."""
    base = catalog.comfy / "models"
    kinds, sources = {}, {}
    if catalog.sections is None:
        issues.add("invalid_model_paths")
    for path in disk.entries(base, issues):
        if allowed(path.name) and (disk.linked(path) or path.is_dir()):
            kinds[mp.canonical(path.name)] = path.name
    for i, section in enumerate(catalog.sections or []):
        if section["enabled"]:
            for j, (kind, path) in enumerate(mp.entry_paths(section)):
                if allowed(kind):
                    kinds.setdefault(mp.canonical(kind), kind)
                    sources.setdefault(Path(path), f"external/{i+1}/{j+1}")
    for key, kind in sorted(kinds.items()):
        live = catalog.live.get(key) if not isinstance(catalog.live, nd_inspection.RuntimeFolders) else None
        order = [Path(p) for p in live] if isinstance(live, list) else None
        for rank, (root, _, _) in enumerate(catalog.roots(kind), 1):
            if root not in sources and root.parent != base:
                continue
            alias = sources[root] if root in sources else "models/" + disk.label(root.name)
            actual = order.index(root)+1 if order and root in order else None
            yield key, root, alias, rank, actual


def stamp(st):
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns


@dataclass(frozen=True)
class File:
    path: Path
    root: Path
    identity: tuple
    signature: tuple
    public: dict


def scan_root(description, file_limit, entry_limit, until):
    kind, root, alias, rank, live = description
    found, issues, visited = [], set(), 0
    external = alias.startswith("external/")
    try:
        if not external:
            try:
                root.lstat()
            except FileNotFoundError:
                return [], set(), 0
        source = "yaml" if external else ("link" if disk.linked(root) else "local")
        resolved = root.resolve(strict=True)
        if not resolved.is_dir():
            return [], {"not_directory"} if external else set(), 0
    except OSError as exc:
        return [], {disk.directory_issue(exc)}, 0
    stack = [(resolved, ())]
    while stack:
        folder, parts = stack.pop()
        try:
            with os.scandir(folder) as entries:
                for e in entries:
                    visited += 1
                    if visited > entry_limit or len(found) >= file_limit or time.monotonic() >= until:
                        return found, issues | {"limit"}, visited
                    if e.name.startswith("."):
                        continue
                    p = Path(e.path)
                    try:
                        st = e.stat(follow_symlinks=False)
                        if stat.S_ISLNK(st.st_mode) or getattr(st, "st_file_attributes", 0) & 0x400:
                            issues.add("linked_entry_skipped")
                            continue
                        directory = stat.S_ISDIR(st.st_mode)
                        if not directory and (not stat.S_ISREG(st.st_mode) or p.suffix.lower() not in EXTENSIONS):
                            continue
                        if not model_label(e.name, directory) or not res.safe_name(e.name):
                            issues.add("redacted")
                            continue
                        rel = parts + (e.name,)
                        name = "/".join(rel)
                        if len(name) > 512 or len(rel) > 16:
                            issues.add("limit")
                            continue
                        if directory:
                            stack.append((p, rel))
                            continue
                        # Windows DirEntry.stat may return zero for st_ino.
                        st = p.lstat()
                        if not stat.S_ISREG(st.st_mode) or getattr(st, "st_file_attributes", 0) & 0x400:
                            issues.add("linked_entry_skipped")
                            continue
                        ident = (st.st_dev, st.st_ino) if st.st_ino else (os.path.normcase(str(p)),)
                        token = sha256(repr((kind, alias, name, stamp(st))).encode()).hexdigest()[:32]
                        row = dict(model_id=token, kind=kind, name=e.name, path=name, root=alias, source=source,
                                   loader_name=os.sep.join(rel),
                                   size_bytes=st.st_size, expected_order=rank, live_order=live)
                        found.append(File(p, resolved, ident, stamp(st), row))
                    except OSError:
                        issues.add("access_restricted")
        except OSError as exc:
            issues.add(disk.directory_issue(exc))
    return found, issues, visited


def scan(catalog):
    issues, files, visited = set(), [], 0
    root_issues = []
    deadline = time.monotonic()+3
    descriptions = iter(roots(catalog, issues))
    for i, desc in enumerate(descriptions):
        if i >= 512 or len(files) >= MAX_FILES or visited >= MAX_ENTRIES or time.monotonic() >= deadline:
            issues.add("limit")
            break
        # A missing built-in alias such as t2i_adapter is normal.
        until = min(deadline, time.monotonic()+1.4)
        batch = res.bounded(lambda d=desc, u=until, f=MAX_FILES-len(files), n=MAX_ENTRIES-visited:
                            scan_root(d, f, n, u), until-time.monotonic()+.05)
        if batch is None:
            batch = [], {"directory_timeout"}, 0
        rows, warnings, count = batch
        visited += count
        if warnings:
            root_issues.append((desc[0], desc[2], tuple(sorted(warnings))))
        files.extend(rows)
    files.sort(key=lambda f: (f.public["kind"], f.public["live_order"] or 100000,
                              f.public["expected_order"], f.public["path"].casefold(), f.public["path"]))
    unique = {}
    for f in files:
        unique.setdefault((f.public["kind"], f.identity), f)
    return list(unique.values()), issues, root_issues


def report_roots(meta, issues, warnings, selected):
    # The snapshot is shared across filters. Never mutate its warnings in place.
    details = []
    for kind, alias, reasons in warnings:
        relevant = not selected or kind == selected
        if relevant:
            issues.update(reasons)
        details.append(dict(kind=kind, root=alias, reasons=list(reasons), affects_query=relevant))
    details.sort(key=lambda row: not row["affects_query"])
    meta.update(root_issues=details[:32], root_issues_total=len(details))


def digest(file, deadline):
    def read():
        p = file.path
        if not p.resolve(strict=True).is_relative_to(file.root) or disk.linked(p):
            return None
        h = sha256()
        with p.open("rb") as stream:
            if stamp(os.fstat(stream.fileno())) != file.signature:
                return None
            while time.monotonic() < deadline:
                chunk = stream.read(2**20)
                if not chunk:
                    if stamp(os.fstat(stream.fileno())) == stamp(p.lstat()) == file.signature:
                        return h.hexdigest()
                    return None
                h.update(chunk)
    return res.bounded(read, deadline-time.monotonic())


class Index:
    """One snapshot per launcher hub, shared only after authorization and tied to the current target."""
    def __init__(self):
        self.lock = threading.Lock()
        self.key = self.data = None
        self.created = 0

    def load(self, snap, refresh, issues):
        if not self.lock.acquire(timeout=.5):
            issues.add("scan_busy")
            return None
        try:
            comfy = disk.local(snap.root, "ComfyUI")
            disk.local(comfy, "models")
            signature = res.bounded(lambda: res.signature(comfy))
            key = (snap.target, snap.process_id, snap.state, snap.local.yaml_signature, signature)
            if (not refresh and signature and key == self.key and self.data is not None
                    and time.monotonic() - self.created < TTL):
                return self.data, True
            catalog, _ = nd_inspection.context(snap, classes=False)
            result = res.bounded(lambda: scan(catalog), 3.5)
            if result is None:
                issues.add("scan_timeout")
                return None
            files, warnings, root_issues = result
            if catalog.pending:
                warnings.add("restart_required")
            if not signature or signature != res.bounded(lambda: res.signature(comfy)):
                issues.add("settings_changed")
                return None
            self.data = files, warnings, root_issues, catalog.pending, time.time()
            self.created, self.key = time.monotonic(), key
            return self.data, False
        finally:
            self.lock.release()

    def query(self, snap, op, args, issues):
        result = self.load(snap, args.get("refresh"), issues)
        if result is None:
            return None
        (files, warnings, root_issues, pending, scanned), cached = result
        issues.update(warnings)
        meta = dict(cached=cached, scanned_at=scanned, pending=pending)
        deadline = time.monotonic()+3
        if op in ("model_info","model_metadata","model_sources"):
            file = next((f for f in files if f.public["model_id"] == args["model_id"]), None)
            if file is None:
                issues.add("unknown_model_id")
                return None
            if res.bounded(lambda: stamp(file.path.lstat()) if file.path.resolve(strict=True).is_relative_to(file.root) else None) != file.signature:
                issues.add("file_changed")
                return None
            if op!="model_info":
                from nd_library import header
                data = res.bounded(lambda: header(file,op))
                if data is None:
                    issues.add("header_unavailable")
                return data
            value = digest(file, deadline) if args.get("sha256") else None
            if args.get("sha256") and not value:
                issues.add("hash_unavailable")
            report_roots(meta, issues, root_issues, file.public["kind"])
            if args.get("manager"):
                import nd_lora_manager as lm
                manager=lm.status(snap)
                meta.update(manager=manager, card=lm.card(file.path, True, snap if manager["api"] else None))
            return dict(**meta, item=file.public, sha256=value)
        query = args.get("query","").casefold()
        kind = mp.canonical(args.get("kind",""))
        report_roots(meta, issues, root_issues, kind)
        if op=="find_models" and any(args.get(k) for k in ("manager","tag","base_model")):
            import nd_lora_manager as lm
            return lm.search(snap,files,args,kind,meta,issues)
        rows = [f for f in files if (not kind or f.public["kind"] == kind)
                and query in f.public["path"].casefold()]
        unique = {}
        for file in rows:
            unique.setdefault(file.identity, file)
        rows = list(unique.values())
        rows.sort(key=lambda f:(f.public["kind"], f.public["path"].casefold(),
                                f.public["live_order"] or 100000, f.public["expected_order"]))
        offset = args.get("offset", 0)
        end = offset + args.get("limit", 40)
        if op == "find_models":
            items = [f.public for f in rows[offset:end]]
            total = len(rows)
            meta["total_bytes"] = sum(f.public["size_bytes"] for f in rows)
        else:
            by = args.get("by","name")
            groups = defaultdict(list)
            for f in rows:
                key = f.public["name"].casefold() if by == "name" else f.public["size_bytes"]
                groups[key].append(f)
            candidates = [g for g in groups.values() if len(g)>1]
            total = len(candidates)
            items = []
            for group in candidates[offset:end]:
                shown = group[:32]
                if len(shown) < len(group):
                    issues.add("group_limit")
                copies = []
                for f in shown:
                    value = digest(f, deadline) if args.get("sha256") else None
                    if args.get("sha256") and not value:
                        issues.add("hash_unavailable")
                    copies.append(dict(**f.public, sha256=value))
                hashes = {c["sha256"] for c in copies if c["sha256"]}
                different = len({f.public["size_bytes"] for f in group}) > 1 or len(hashes)>1
                identical = len(shown)==len(group) and all(c["sha256"] for c in copies) and len(hashes)==1
                items.append(dict(count=len(group), comparison="different" if different else
                                  "identical" if identical else "unverified", copies=copies))
        return dict(**meta, items=items, total=total, next_offset=end if end < total else None)

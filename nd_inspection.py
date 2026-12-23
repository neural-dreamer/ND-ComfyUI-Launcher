# SPDX-License-Identifier: GPL-3.0-or-later
"""Shared, read-only inspection for the local owner and separately authorized API clients."""
from dataclasses import dataclass, field
from http.client import HTTPConnection, HTTPException
import json
from pathlib import Path
import platform
import re
import time

import psutil

import nd_inventory as disk
import nd_resolution as resolution
import nd_modelpaths
from nd_operations import build_id


@dataclass(frozen=True)
class LocalState:
    pid: int | None = None
    port: int | None = None
    configured_port: int | None = None
    profiles: tuple = ()
    gpu: tuple = ()
    downloads: tuple = ()
    backup_store: Path | None = None
    findings: tuple = ()
    started: bool = False
    events: tuple = ()
    imports: tuple = ()
    flags: tuple = ()
    root_identity: tuple | None = None
    yaml_signature: str | None = None
    resolve_models: bool = True
    resolve_classes: bool = True
    editor_key: str = field(default='',repr=False)


FLAGS = frozenset(("--cpu --lowvram --novram --highvram --normalvram --gpu-only --disable-smart-memory "
                   "--use-sage-attention --use-flash-attention --use-pytorch-cross-attention --force-fp16 "
                   "--force-fp32 --disable-xformers --disable-all-custom-nodes --offline --disable-assets "
                   "--listen --enable-manager --windows-standalone-build --disable-auto-launch").split())


def safe_flags(args):
    return tuple(sorted(FLAGS.intersection(a for a in args if isinstance(a, str))))


def run_event(events, code):
    events.append((time.time(), code))
    del events[:-32]


def observe_line(counts, events, imports, line):
    category = record(counts, line)
    if category:
        run_event(events, category)
    # Only names matched to a real disk entry can ever leave the collector.
    m = re.search(r"\b\d+\.\d+ seconds( \(IMPORT FAILED\))?: .*[\\/]custom_nodes[\\/]([^\\/]+)$",
                  line[-1024:].strip(), re.I)
    if m and len(imports) < disk.LIMIT:
        name = disk.label(m[2])
        if name != "[hidden]":
            imports[name.casefold()] = "failed" if m[1] else "loaded"
    if "Import times for custom nodes:" in line:
        run_event(events, "custom_imports")
    if "To see the GUI go to:" in line:
        if not events or events[-1][1] != "ready":
            run_event(events, "ready")


# Only these fixed signatures are retained, never log lines or exception messages.
SIGNATURES = {
    "memory": ("out of memory", "outofmemoryerror", "memoryerror", "cannot allocate memory",
               "not enough memory", "allocation on device", "paging file is too small"),
    "incompatible": ("incompatible", "version mismatch", "undefined symbol", "not compatible",
                     "size mismatch", "requires python", "compiled against", "binary incompatibility"),
    "cuda": ("cuda error", "cuda driver", "cuda initialization", "not compiled with cuda",
             "no nvidia driver", "cudnn_status_", "cublas_status_", "no kernel image"),
    "missing": ("modulenotfounderror", "no module named", "filenotfounderror", "no such file or directory",
                "missing dependency", "cannot find the file", "model not found"),
    "import": ("importerror", "cannot import", "failed to import", "import failed", "error importing"),
    "startup": ("failed to start", "address already in use", "error while attempting to bind", "winerror 10048"),
}


def record(counts, line):
    low = line.casefold()
    if "rgthree" in low and "node 2.0" in low and "may be incompatible" in low:
        counts["rgthree_rendering"] = 1
        return "rgthree_rendering"
    if "--enable-manager" in low and "comfyui-manager" in low and "must be installed" in low:
        counts["manager_missing"] = 1
        return "manager_missing"
    # Optional backend probes are informational. A traceback for the same module still counts.
    if ("found comfy_kitchen backend " in low and "unavailable_reason" in low
            or "no opengl_accelerate module loaded:" in low):
        return
    if "patchtritonvae requires triton" in low and "importerror:" in low:
        counts["patch_triton_vae"] = 1
    if "(import failed):" in low:
        counts["package_import_failed"] = 1
    if low.lstrip().startswith("raise "):
        return
    for category, phrases in SIGNATURES.items():
        if any(p in low for p in phrases):
            counts[category] = counts.get(category, 0) + 1
            return category


def environment(snap, issues):
    result = disk.environment(snap, issues)
    result.update(os=platform.system(), architecture=platform.machine(), os_release=platform.release())
    return result


def profiles(snap, issues):
    return dict(items=[dict(name=disk.label(name), selected=selected, kind=kind)
                       for name, selected, kind in snap.local.profiles], configured_port=snap.local.configured_port)


def process(snap, issues):
    local = snap.local
    data = dict(state=snap.state, process_id=snap.process_id, pid=local.pid, port=local.port,
                device=None, flags=list(safe_flags(local.flags)) if local.pid else [])
    if not local.pid:
        issues.add("not_running" if snap.state == "stopped" else "process_pending")
    elif not local.port:
        issues.add("server_not_ready")
    elif snap.state == "ready":
        stats = _managed(snap, issues, "/system_stats", 131072)
        if stats is not None:
            devices = stats.get("devices")
            device = devices[0] if isinstance(devices, list) and devices else None
            kind = device.get("type") if isinstance(device, dict) else None
            if isinstance(kind, str) and kind:
                data["device"] = kind.upper() if kind in ("cpu","cuda","mps","xpu","npu","privateuseone","mlu") else "OTHER"
            else:
                issues.add("device_unknown")
    else:
        issues.add("server_not_ready")
    return data


def queue(snap, issues):
    stats = _managed(snap, issues, "/prompt", 4096)
    if stats is not None:
        info = stats.get("exec_info")
        count = info.get("queue_remaining") if isinstance(info, dict) else None
        if type(count) is int and count >= 0:
            return dict(remaining=count, includes_running=True)
        issues.add("server_unavailable")
    return None


def _managed(snap, issues, route, limit):
    pid, port = snap.local.pid, snap.local.port
    if snap.state != "ready" or not pid or not port:
        issues.add("not_running" if snap.state == "stopped" else "server_not_ready")
        return None
    if snap.local.root_identity:
        import nd_runtime_io as io
        try:
            owner = io.listener(port)
            if not io.belongs(snap.local.root_identity,owner):
                raise io.ProbeError("unverified_process")
            return io.fetch(port,owner,route,limit)
        except (io.ProbeError,psutil.Error,OSError,HTTPException,ValueError,RecursionError):
            issues.add("unverified_process")
            return None
    # Never use an arbitrary host/URL from output, /queue includes graphs and prompts.
    conn = HTTPConnection("127.0.0.1", port, timeout=1.5)
    try:
        owner = psutil.Process(pid)
        def owns_socket():
            return owner.is_running() and any(
                c.status == psutil.CONN_LISTEN and c.laddr.port == port and c.laddr.ip in ("0.0.0.0", "127.0.0.1")
                for c in owner.net_connections("tcp"))
        if not owns_socket():
            issues.add("unverified_process")
            return None
        conn.request("GET", route)
        response = conn.getresponse()
        if response.status != 200:
            issues.add("server_unavailable")
            return None
        raw = response.read(limit+1)
        if len(raw) > limit:
            raise ValueError()
        data = json.loads(raw)
        if not isinstance(data, list if route.startswith(("/experiment/models", "/models")) else dict):
            raise ValueError()
        if not owns_socket():
            issues.add("unverified_process")
            return None
        return data
    except psutil.Error:
        issues.add("unverified_process")
    except (OSError, HTTPException, ValueError, KeyError, TypeError, RecursionError):
        issues.add("server_unavailable")
    finally:
        conn.close()
    return None


def context(snap, models=True, classes=True):
    """Only contact the socket owned by this launcher's process."""
    ready = snap.state == "ready" and snap.local.pid and snap.local.port
    live = None
    objects = None
    if ready and models:
        rows = _managed(snap, set(), "/experiment/models", 2**20)
        live = {}
        for entry in rows or ():
            if (isinstance(entry, dict) and isinstance(entry.get("name"), str)
                    and isinstance(entry.get("folders"), list)
                    and all(isinstance(p, str) for p in entry["folders"])):
                live[nd_modelpaths.canonical(entry["name"])] = entry["folders"]
        if not live:
            names = _managed(snap, set(), "/models", 256 * 1024)
            live = RuntimeFolders(snap, names or [])
    if ready and classes:
        objects = _managed(snap, set(), "/object_info", 32 * 1024 * 1024)
    catalog = resolution.Catalog(snap.root / "ComfyUI", live=live,
                                 launched=snap.local.yaml_signature if ready else None) if models else None
    if catalog and live and not isinstance(live, RuntimeFolders):
        # Some extra roots (e.g. output/vae) are registered by the server itself.
        # Ask only for names, never traverse paths supplied by a running server.
        catalog.runtime_names = RuntimeFolders(snap, live)
    deps = resolution.bounded(lambda: resolution.Dependencies(snap.root, objects, snap.local.imports,
                                                              snap.local.flags), 3) if classes else None
    return catalog, deps


class RuntimeFolders(dict):
    """Bounded fallback to the legacy per-type API. Never use an arbitrary URL."""
    def __init__(self, snap, names):
        super().__init__()
        self.snap = snap
        self.names = {n for n in names if isinstance(n, str)}

    def get(self, key, default=None):
        if key not in self and key in self.names and len(self) < 4 and re.fullmatch(r"[a-z0-9_-]+", key):
            values = _managed(self.snap, set(), "/models/" + key, 4 * 1024 * 1024)
            self[key] = (None if values is None else
                         {v.replace(chr(92), "/").casefold() for v in values if isinstance(v, str)})
        return super().get(key, default)


def disk_measurement(role, path):
    usage = psutil.disk_usage(str(path))
    drive = Path(path).drive.upper()
    level = "critical" if usage.free < 10 * 2**30 else "low" if usage.free < 50 * 2**30 else "ok"
    return dict(role=role, volume=drive if re.fullmatch("[A-Z]:", drive) else None,
                total_bytes=usage.total, free_bytes=usage.free, space=level)


def hardware(snap, issues):
    result = dict(gpu=[], ram=None, disks=[])
    for measured, name, used, total, utilization, temperature in snap.local.gpu:
        if time.time() - measured < 12:
            result["gpu"].append(dict(name=disk.label(name), measured_at=measured, vram_used_mib=used,
                                      vram_total_mib=total, utilization_pct=utilization, temperature_c=temperature))
            if utilization is None or temperature is None:
                issues.add("gpu_sensor_unavailable")
    if not result["gpu"]:
        issues.add("gpu_unavailable")
    try:
        ram = psutil.virtual_memory()
        result["ram"] = dict(total_bytes=ram.total, available_bytes=ram.available)
    except (OSError, psutil.Error):
        issues.add("ram_unavailable")
    volumes = {"build": snap.root}
    if snap.local.backup_store:
        volumes["backups"] = snap.local.backup_store
    for name, path in volumes.items():
        try:
            result["disks"].append(disk_measurement(name, path))
        except (OSError, psutil.Error):
            issues.add(name+"_disk_unavailable")
    return result


def downloads(snap, issues):
    if len(snap.local.downloads) > disk.LIMIT:
        issues.add("limit")
    return dict(items=[dict(state=state, size_bytes=size, progress_pct=pct)
                       for state, size, pct in snap.local.downloads[:disk.LIMIT]])


CONTROL_EVENTS = {
    "control": "Ошибка управления ComfyUI",
    "channel_listening": "Канал управления готов",
    "channel_closed": "Канал управления закрыт",
    "restart_requested": "Запрошен перезапуск",
    "stop_requested": "Запрошена остановка",
    "shutdown_sent": "Команда остановки передана в канал",
    "shutdown_received": "Python получил команду остановки",
    "shutdown_accepted": "Очередь пуста, остановка подтверждена",
    "restart_complete": "Перезапуск завершён",
    "stop_complete": "Штатная остановка завершена",
    "stop_failed": "Остановка не выполнена",
    "restart_failed": "Перезапуск не выполнен",
    "start_failed": "Команда запуска не выполнена",
}
CONTROL_ERRORS = {
    "stop_timeout": "Время ожидания остановки истекло",
    "ready_timeout": "Истекло время ожидания готовности",
    "check_timeout": "Истекло время проверки",
    "shutdown_unavailable": "Канал остановки недоступен",
    "unsupported_shutdown": "Штатная остановка недоступна",
    "shutdown_unconfirmed": "Штатный выход не подтверждён",
    "queue_busy": "Очередь занята",
    "queue_unknown": "Не удалось проверить очередь",
    "unverified_process": "Владелец процесса не подтверждён",
    "runtime_changed": "Управляемый процесс изменился",
    "process_exited": "Процесс завершился до окончания проверки",
    "port_busy": "Порт уже занят",
    "profile_mismatch": "Параметры запущенного процесса отличаются",
    "control_failed": "Команда управления не выполнена",
    "server_not_ready": "Сервер ещё не готов",
    "server_unavailable": "Нет ответа от сервера",
    "access_or_instance_changed": "Права или экземпляр изменились",
}

def diagnostics(snap, issues):
    counts = dict(snap.local.findings)
    if not snap.local.started:
        issues.add("no_run_history")
    missing = []
    for key, parts in (("python", ("python_embeded", "python.exe")), ("comfyui", ("ComfyUI", "main.py"))):
        if not disk.local(snap.root, *parts).is_file():
            missing.append(key)
    if missing:
        counts["missing"] = counts.get("missing", 0) + len(missing)
    hints = {
        "rgthree_rendering": "check_rgthree_node_2_rendering",
        "manager_missing": "disable_enable_manager_or_install_comfyui_manager",
        "patch_triton_vae": "check_patchtritonvae_requires_triton",
        "package_import_failed": "check_failed_package_dependencies",
        "startup": "check_build_and_port",
        "incompatible": "check_python_and_dependency_versions",
        "memory": "check_ram_and_vram",
        "cuda": "check_driver_and_torch",
    }
    explanations = [dict(code=k, next_action=v) for k,v in hints.items() if counts.get(k)]
    if counts.get("missing") or counts.get("import"):
        explanations.append(dict(code="import_or_missing",next_action="check_package_import_status"))
    return dict(explanations=explanations,findings=[dict(category=key, count=counts[key]) for key in (*SIGNATURES, "control", "rgthree_rendering", "manager_missing") if counts.get(key)],
                missing=missing, coverage="current_or_last_managed_run",
                events=[dict(ts=ts, code=code) for ts, code in snap.local.events
                        if code in SIGNATURES or code in CONTROL_EVENTS or code in CONTROL_ERRORS
                        or code in ("launch", "custom_imports", "ready", "stopped","rgthree_rendering","manager_missing")])


# Order also determines the sections in the client editor and the owner report.
READS = {
    "environment": ("disk+system", environment),
    "profiles": ("launcher", profiles),
    "process": ("launcher+comfyui", process),
    "queue": ("comfyui", queue),
    "hardware": ("system+gpu", hardware),
    "workflows": ("disk", disk.workflows),
    "packages": ("disk+launcher", disk.packages),
    "models": ("disk", disk.models),
    "downloads": ("launcher", downloads),
    "backups": ("disk", disk.backups),
    "diagnostics": ("disk+launcher", diagnostics),
}


def inspect_section(snap, name, args=None, index=None, *, check_models=False):
    import nd_catalog_contract as contract
    if name in contract.LIBRARY and not name.startswith("model_"):
        from nd_library import inspect_library
        source="disk+launcher"
        def reader(snapshot, issues):
            return inspect_library(snapshot,name,args,issues,check_models=check_models)
    elif name in contract.GRAPH:
        from nd_graph_view import inspect_graph
        source = "editor" if name=="editor_graph" or args.get("active") else "disk"
        def reader(snapshot, issues):
            return inspect_graph(snapshot, name, args, issues, source)
    elif name == "workflow_dependencies":
        source = "disk+launcher"
        def reader(snapshot, issues):
            return disk.workflows(snapshot, issues, args["path"])
    elif index is not None:
        source = "disk+launcher"
        def reader(snapshot, issues):
            return index.query(snapshot, name, args, issues)
    else:
        source, reader = READS[name]
    issues = set()
    data = None
    if not snap.root or build_id(snap.root) != snap.target.build_id:
        issues.add("build_unavailable")
    else:
        try:
            data = reader(snap, issues)
        except PermissionError:
            issues.add("access_restricted")
        except (OSError, ValueError, TypeError, RecursionError, RuntimeError, OverflowError):
            issues.add("metadata_unreadable")
    status = "unavailable" if data is None else ("partial" if issues else "ok")
    return dict(**snap.identity(), section=name, source=source, observed_at=time.time(),
                status=status, reasons=sorted(issues), data=data)

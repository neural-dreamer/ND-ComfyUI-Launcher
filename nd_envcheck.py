# SPDX-License-Identifier: GPL-3.0-or-later
"""Explicit checks only. Never call from passive inventory or ordinary report refreshes."""
import json
import re
import subprocess
import threading

from nd_inventory import PROVIDERS, PUBLIC_PACKAGES, distribution, label, local, version
from nd_operations import build_id

_BUSY = threading.Lock()
MAX_OUTPUT = 128 * 1024
MAX_ISSUES = 64
TIMEOUT = 25

# The interpreter, scripts and switches are fixed. No client-supplied command, file or module.
_PIP = """import importlib.util, runpy, sys
if importlib.util.find_spec("pip") is None:
    sys.exit(77)
sys.argv = ["pip", "--isolated", "--disable-pip-version-check", "--no-cache-dir", "check"]
runpy.run_module("pip", run_name="__main__")
"""
_NATIVE = r"""
import base64, hashlib, importlib, importlib.metadata as md, json, sys
from pathlib import Path

module, *names = sys.argv[1:]
rows = []
result = dict(status="import_failed", version=None, candidates=rows, providers=None)
dists = []
for name in names:
    try:
        dist = md.distribution(name)
    except md.PackageNotFoundError:
        continue
    row = dict(name=name, version=dist.version, record="unknown")
    rows.append(row)
    dists.append((dist, row))

def probe():
    try:
        package = importlib.import_module(module)
    except ModuleNotFoundError as exc:
        if exc.name == module:
            result["status"] = "missing"
        return
    except Exception:
        return
    result.update(version=getattr(package, "__version__", None), status="ok")
    if module == "onnxruntime":
        try:
            result["providers"] = package.get_available_providers()
        except Exception:
            pass
        native = importlib.import_module("onnxruntime.capi.onnxruntime_pybind11_state")
        expected = "onnxruntime/capi/onnxruntime_pybind11_state"
    else:
        native = getattr(package, "_native", package)
        expected = "cv2/cv2"
    # Only hash the actual imported extension. RECORD paths are data, never filenames to open.
    path = Path(native.__file__).resolve(strict=True)
    if path.suffix.lower() not in (".pyd", ".so") or not path.is_file():
        return
    def checksum(file):
        digest = hashlib.sha256()
        with file.open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(block)
        return base64.urlsafe_b64encode(digest.digest()).decode("ascii").rstrip("=")

    def compare(files, rel, value):
        hits = [p.hash for p in files if p.as_posix() == rel]
        if len(hits) == 1 and hits[0] and hits[0].mode == "sha256" and len(hits[0].value) == 43:
            return "match" if hits[0].value == value else "different"
        return "unknown"

    value = checksum(path)
    dll_hash = None
    if module == "onnxruntime" and path.name.lower().startswith("onnxruntime_pybind11_state."):
        # The companion file on disk need not be loaded by the binding.
        dll = path.with_name("onnxruntime.dll")
        try:
            if dll.is_file() and not getattr(dll.lstat(), "st_file_attributes", 0) & 0x400 and not dll.is_symlink():
                dll_hash = checksum(dll)
        except OSError:
            pass
    for dist, row in dists:
        try:
            rel = path.relative_to(Path(dist.locate_file("")).resolve()).as_posix()
            if not rel.startswith(expected + "."):
                continue
            files = dist.files or ()
            row["record"] = compare(files, rel, value)
            if dll_hash is not None:
                row["dll_record"] = compare(files, "onnxruntime/capi/onnxruntime.dll", dll_hash)
        except Exception:
            continue
try:
    probe()
except Exception:
    pass
print("\nND_ENV=" + json.dumps(result, ensure_ascii=True))
"""


def _invoke(exe, script, *args):
    try:
        proc = subprocess.Popen([str(exe), "-I", "-B", "-X", "utf8", "-c", script, *args],
            cwd=exe.parent, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except OSError:
        return "launch_failed", None, ""
    # A noisy module must not allocate unbounded memory or deadlock the GUI worker.
    output = bytearray()

    def drain():
        with proc.stdout:
            output.extend(proc.stdout.read(MAX_OUTPUT + 1))
            if len(output) > MAX_OUTPUT:
                proc.kill()

    reader = threading.Thread(target=drain, daemon=True)
    reader.start()
    try:
        proc.wait(TIMEOUT)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()
        reader.join(1)
        return "timeout", None, ""
    reader.join(1)
    if reader.is_alive() or len(output) > MAX_OUTPUT:
        return "incomplete", None, ""
    return None, proc.returncode, output.decode("utf-8", "replace").strip()


_NAME = r"[A-Za-z0-9][A-Za-z0-9._-]{0,95}"
_REQ = r"([a-zA-Z0-9][a-zA-Z0-9_.-]{0,95})((?:(?:===?|~=|[<>]=?|!=)[a-zA-Z0-9.*+_-]+,?)+)"
_MISSING = re.compile(rf"({_NAME}) (\S+) requires ({_NAME}), which is not installed\.")
_CONFLICT = re.compile(rf"({_NAME}) (\S+) has requirement {_REQ}, but you have ({_NAME}) (\S+)\.")


def _issue(line):
    if len(line) > 512:
        return None
    m = _MISSING.fullmatch(line)
    if m:
        owner, ver, dep = m.groups()
        requirement, installed = None, None
    else:
        m = _CONFLICT.fullmatch(line)
        if not m:
            return None
        owner, ver, dep, requirement, found, installed = m.groups()
        if (re.sub("[-_.]+", "-", dep.lower()) != re.sub("[-_.]+", "-", found.lower())
                or not version(installed) or len(requirement) > 128
                or any(not version(v.lstrip("~=<>!").removesuffix(".*")) for v in requirement.split(","))):
            return None
    # Check the original spelling before wheel name normalization can hide a sensitive prefix.
    for name in (owner, dep):
        if (name.replace("_", "-") not in PUBLIC_PACKAGES and label(name) == "[hidden]"
                or re.match(r"(?i)(?:nd4|hf|gh[pousr]|github[-_.]pat)[-_.]", name)):
            return None
    pkg, dependency = distribution(owner, ver), distribution(dep, installed)
    if not pkg["version"] or "[hidden]" in (pkg["name"], dependency["name"]):
        return None
    return dict(kind="missing" if installed is None else "conflict", package=pkg["name"], version=pkg["version"],
                dependency=dependency["name"], required=requirement, installed=installed)


def _pip(exe):
    error, rc, output = _invoke(exe, _PIP)
    issues = []
    if error:
        state = error
    elif rc == 77:
        state = "pip_missing"
    elif rc == 0 and output == "No broken requirements found.":
        state = "ok"
    elif rc == 1 and output:
        state = "issues"
        for line in output.splitlines():
            if len(issues) >= MAX_ISSUES:
                state = "incomplete"
                break
            issue = _issue(line)
            if issue:
                issues.append(issue)
            else:
                state = "incomplete"
    else:
        state = "check_failed"
    return dict(status=state, issues=issues)


_KNOWN_EP = {name+"ExecutionProvider" for name in (
    "CPU", "CUDA", "Tensorrt", "NvTensorRTRTX", "ROCM", "MIGraphX", "Dml", "Dnnl", "OpenVINO",
    "CoreML", "NNAPI", "Nnapi", "Rknpu", "VitisAI", "QNN", "Xnnpack", "CANN", "Azure",
    "WebGpu", "WebNN", "Js", "ACL", "ArmNN", "VSINPU", "Tvm", "SNPE", "Nuphar", "DNNL")}


def _native(exe, module):
    names = PROVIDERS[module]
    error, rc, output = _invoke(exe, _NATIVE, module, *names)
    result = dict(status=error or "check_failed", version=None, candidates=[], attribution="unverified", supplier=None)
    if module == "onnxruntime":
        result.update(providers=None, cuda=None)
    if error or rc != 0:
        return result
    try:
        _, marker, tail = output.rpartition("ND_ENV=")
        raw = json.loads(tail) if marker else {}
        if raw["status"] not in ("ok", "missing", "import_failed"):
            return result
        rows = []
        seen = set()
        for row in raw["candidates"]:
            name, record = row["name"], row["record"]
            if name not in names or name in seen or record not in ("match", "different", "unknown"):
                return result
            seen.add(name)
            candidate = dict(name=name, version=version(row["version"]), record=record)
            if module == "onnxruntime":
                dll = row.get("dll_record", "unknown")
                if dll not in ("match", "different", "unknown"):
                    return result
                candidate["dll_record"] = dll
            rows.append(candidate)
        result.update(status=raw["status"], candidates=rows, version=version(raw["version"]))
        if raw["status"] != "ok":
            return result
        matches = [r["name"] for r in rows if r["record"] == "match"]
        if len(matches) > 1:
            result.update(attribution="ambiguous")
        elif len(matches) == 1 and all(r["record"] != "unknown" for r in rows):
            result.update(attribution="verified", supplier=matches[0])
        if module == "onnxruntime":
            providers = raw.get("providers")
            if (isinstance(providers, list) and 0 < len(providers) <= 32
                    and all(isinstance(p, str) and p in _KNOWN_EP for p in providers)):
                result.update(providers=providers, cuda="CUDAExecutionProvider" in providers)
        return result
    except (KeyError, TypeError, ValueError, RecursionError):
        return result


def run(snap, check=lambda: None):
    def unavailable(reason):
        return dict(status="unavailable", reason=reason, pip=None, onnxruntime=None, cv2=None)

    if not _BUSY.acquire(blocking=False):
        return unavailable("busy")
    try:
        probes = {}
        for name in ("pip", "onnxruntime", "cv2"):
            check()
            if not snap.root or build_id(snap.root) != snap.target.build_id:
                return unavailable("wrong_build")
            try:
                exe = local(snap.root, "python_embeded", "python.exe")
                size = exe.stat().st_size
                if not exe.is_file():
                    return unavailable("python_missing")
                if not size:
                    return unavailable("empty_python")
            except FileNotFoundError:
                return unavailable("python_missing")
            except OSError:
                return unavailable("access_restricted")
            probes[name] = _pip(exe) if name == "pip" else _native(exe, name)
            if probes[name]["status"] == "launch_failed":
                return unavailable("launch_failed")
        check()
        if build_id(snap.root) != snap.target.build_id:
            return unavailable("wrong_build")
        complete = (not any(row["record"] == "match" and row["dll_record"] == "different"
                            for row in probes["onnxruntime"]["candidates"])
                    and probes["pip"]["status"] in ("ok", "issues") and probes["onnxruntime"]["cuda"] is not None
                    and all(probes[m]["attribution"] == "verified" for m in PROVIDERS))
        warnings = package_warnings(probes)
        return dict(status="ok" if complete else "partial", reason=None, warnings=warnings, **probes)
    finally:
        _BUSY.release()

def package_warnings(probes):
    warnings=[]
    for key in ("onnxruntime","cv2"):
        if len({c["name"] for c in probes[key]["candidates"]})>1:
            warnings.append(key+"_overlap")
    if probes["onnxruntime"]["cuda"] is False:
        warnings.append("onnxruntime_cuda_unavailable")
    return warnings

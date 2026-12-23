# SPDX-License-Identifier: GPL-3.0-or-later
"""Official stable ComfyUI updates. No caller-supplied commands, refs or locations."""
from contextlib import contextmanager, ExitStack
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

import nd_backup as backup
from nd_inventory import local
from nd_maintenance import fingerprint, interpreter, require
from nd_nodes import GIT_OPTIONS, ensure_stopped
from nd_service import Blocked

SOURCE = "https://github.com/Comfy-Org/ComfyUI.git"
TAG = re.compile(r"v([0-9]{1,6})\.([0-9]{1,6})\.([0-9]{1,6})")
OID = re.compile("[a-f0-9]{40}")
MIB = 1024**2


def run(argv, cwd, failure, timeout=90, **env):
    # Never pass Git overrides or the launcher's Python search path to the child.
    clean = {k:v for k,v in os.environ.items()
             if not k.upper().startswith(("GIT_", "PYTHON", "PIP_"))}
    clean.update(GIT_TERMINAL_PROMPT="0",
                 GIT_NO_LAZY_FETCH="1", PIP_CONFIG_FILE=os.devnull, **env)
    try:
        p = subprocess.run(argv, cwd=cwd, env=clean, stdin=subprocess.DEVNULL, capture_output=True,
                           timeout=timeout, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired:
        raise Blocked("command_timeout") from None
    except OSError:
        raise Blocked("command_start_failed") from None
    if p.returncode and failure=="git_failed" and b"detected dubious ownership" in (p.stderr or b"").lower():
        raise Blocked("git_ownership_mismatch")
    require(p.returncode == 0, failure)
    require(len(p.stdout) <= 8*MIB, "response_too_large")
    return p.stdout.decode("utf8", "replace").rstrip("\r\n")


def stable_refs(text):
    refs = {}
    for row in text.splitlines():
        oid, _, ref = row.partition("\trefs/tags/")
        tag = ref.removesuffix("^{}")
        if TAG.fullmatch(tag) and OID.fullmatch(oid):
            if tag not in refs or tag != ref:
                refs[tag] = oid
    require(refs, "source_unavailable")
    return refs


def number(tag):
    return tuple(map(int, TAG.fullmatch(tag).groups()))


def requirements(text):
    # Use only simple PyPI requirements from the pinned Git object, never a local
    # requirements file, a nested file, an alternate index or a direct URL.
    rows = set()
    for raw in text.splitlines():
        line = raw.partition("#")[0].strip()
        if not line:
            continue
        require(len(line) <= 200 and re.fullmatch(
            r"[a-zA-Z0-9][\w.-]*(?:\[[\w.,-]+\])?(?: *(?:~=|==|!=|>=|<=|>|<) *[\w.*+-]+(?: *, *(?:~=|==|!=|>=|<=|>|<) *[\w.*+-]+)*)?",
            line, re.ASCII), "unsupported_requirements")
        rows.add(line)
    require(0 < len(rows) <= 256, "unsupported_requirements")
    return rows


class Repo:
    def __init__(self, git, root, temp):
        require(git, "git_missing")
        self.git = git
        self.path = local(root, "ComfyUI")
        self.temp = temp
        require(local(self.path, ".git").is_dir(), "git_required")
        for part in ("objects","refs","HEAD","config","index"):
            local(self.path, ".git", part)
        require(not (self.path/".git/objects/info/alternates").exists(), "shared_objects")
        require(Path(self.call("rev-parse","--show-toplevel")) == self.path, "wrong_build")
        origin = self.call("config","--local","--get","remote.origin.url").lower().rstrip("/").removesuffix(".git")
        require(origin in ("https://github.com/comfy-org/comfyui", "https://github.com/comfyanonymous/comfyui"),
                "untrusted_source")

    def call(self, *args, remote=False, failure="git_failed", **env):
        # Internet operations always run outside the build and its Git configuration.
        if remote:
            env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_CEILING_DIRECTORIES=str(self.temp.parent))
        return run([self.git, "--no-optional-locks", *GIT_OPTIONS, "-c", "http.followRedirects=false",
                    "-c", "credential.helper=", "-c", "gc.auto=0", *args],
                   self.temp if remote else self.path, failure, **env)

    def releases(self):
        return stable_refs(self.call("ls-remote","--tags",SOURCE,"refs/tags/v*",
                                     remote=True, failure="source_unavailable"))

    def prepare(self, tag, target):
        # Fetching into a private repository does not write FETCH_HEAD, refs or
        # pack files in the portable build while planning or making the backup.
        self.call("init","--bare","--quiet",remote=True)
        self.alternate = dict(GIT_ALTERNATE_OBJECT_DIRECTORIES=str(self.path/".git/objects"))
        try:
            self.call("cat-file","-e",target+"^{commit}",remote=True, **self.alternate)
        except Blocked:
            # Negotiate from HEAD. Preserve existing shallow boundaries instead
            # of detaching each subsequent release from its parent history.
            objects = self.path/".git/objects"
            (self.temp/"objects/info").mkdir(exist_ok=True)
            (self.temp/"objects/info/alternates").write_bytes((objects.as_posix()+"\n").encode("utf8"))
            boundary = local(self.path,".git","shallow")
            if boundary.is_file():
                shutil.copyfile(boundary,self.temp/"shallow")
            self.call("update-ref","refs/heads/base",self.call("rev-parse","HEAD"),remote=True)
            self.call("fetch","--no-tags","--no-auto-maintenance",SOURCE,
                      "refs/tags/"+tag+":refs/tags/"+tag,remote=True,failure="source_unavailable")
            require(self.call("rev-parse","refs/tags/"+tag+"^{commit}",remote=True)==target,"plan_changed")
            self.fetched = True
        else:
            self.fetched = False

    def compare(self, *args):
        return self.call(*args, remote=True, **self.alternate)

    def status(self):
        return self.call("status","--porcelain=v1","--no-renames","--ignore-submodules=all","-z")

    def switch(self, tag, target):
        if self.fetched:
            self.call("-c","protocol.file.allow=always","fetch","--no-auto-maintenance","--update-shallow",
                      "--no-tags","--no-write-fetch-head",str(self.temp),"refs/tags/"+tag+":refs/tags/"+tag)
        elif not self.call("tag","--list",tag):
            self.call("tag",tag,target)
        require(self.call("rev-parse","refs/tags/"+tag+"^{commit}")==target,"plan_changed")
        self.call("checkout","--detach","--no-overwrite-ignore",target,failure="checkout_failed")


def storage(root, store):
    require(root.resolve()==root and store.is_absolute() and store.resolve()==store, "unsafe_store")
    for name in ("points","objects","trash",".nd-backup.lock"):
        local(store,name)
    for _,rel in backup.area_roots(root):
        area = local(root,*rel.split("/"))
        require(not store.is_relative_to(area), "unsafe_store")
    require(not (root/".nd-restore-pending").exists(),"pending")
    return next(p for p in (store,*store.parents) if p.exists())


def capacity(root, disk, reserve, required):
    free = shutil.disk_usage(root).free
    available = shutil.disk_usage(disk).free
    same = disk.stat().st_dev == root.stat().st_dev
    return dict(free_bytes=free, backup_free_bytes=available, backup_bytes=reserve,
                required_bytes=required, shared_volume=same,
                enough_space=available >= reserve and free >= required + (reserve if same else 0))


def changed_files(repo, current, target):
    return [p for p in repo.compare("diff","--no-ext-diff","--no-textconv","--no-renames",
                                    "--name-only","-z",current,target).split("\0") if p]


def describe(task, repo, store):
    root = task.snapshot.root
    disk = storage(root,store)
    mode = task.args.get("mode","core")
    current = repo.call("rev-parse","HEAD")
    require(OID.fullmatch(current),"invalid_revision")
    version = re.search(r'''__version__\s*=\s*['"]([\d.]+)['"]''',repo.call("show",current+":comfyui_version.py"))
    require(version and TAG.fullmatch("v"+version[1]), "unknown_version")
    tag = "v"+version[1]
    releases = repo.releases()
    latest = max(releases,key=number)
    dest = tag if mode=="dependencies" else latest
    target = releases.get(dest)
    require(target and releases.get(tag)==current,"unverified_current_release")
    require(number(dest)>=number(tag),"downgrade_blocked")
    task.check()
    repo.prepare(dest,target)
    previous = requirements(repo.compare("show",current+":requirements.txt"))
    wanted = requirements(repo.compare("show",target+":requirements.txt"))
    paths = changed_files(repo,current,target)
    dirty = repo.status()
    changes = [row for row in dirty.split("\0") if row]
    protected = {"models","user","input","output","temp","custom_nodes","extra_model_paths.yaml"}
    blockers = []
    if any(p.split("/")[0].lower() in protected for p in paths):
        blockers.append("protected_files")
    if any(row[:2]!="??" and row[3:].split("/")[0].lower() not in protected for row in changes):
        blockers.append("local_core_changes")
    if any(row[3:].rstrip("/") in paths for row in changes):
        blockers.append("local_conflict")
    if repo.call("tag","--list",dest) and repo.call("rev-parse","refs/tags/"+dest+"^{commit}")!=target:
        blockers.append("tag_conflict")
    exe, identity = interpreter(root)
    cancel = task.invalid.is_set
    size = backup.estimate(root,store,cancel=cancel)
    required = (512 if mode=="core" else 2048)*MIB
    space = capacity(root,disk,size["new_bytes"]+64*MIB,required)
    if not space["enough_space"]:
        blockers.append("insufficient_space")
    risks = ["verified_backup","gpu_guard"]
    if mode!="dependencies":
        risks.append("official_core")
    if mode!="core":
        risks.append("changes_shared_environment")
    elif previous!=wanted:
        risks.append("requirements_not_installed")
    if changes:
        risks.append("local_changes")
    data = dict(source=SOURCE,mode=mode,current_tag=tag,current_commit=current,target_tag=dest,
                target_commit=target,latest_tag=latest,update_available=current!=releases[latest],
                changed_files=len(paths),local_changes=len(changes),node_packages="separate",
                requirements_added=sorted(wanted-previous),requirements_removed=sorted(previous-wanted),
                risks=risks,rollback="safety_point",blockers=blockers,**space)
    if current==target and mode=="core":
        data["reason"]="already_current"
    # Free space and logs are volatile. Check capacity independently on every pass.
    sig = plan_signature(root,repo,store,data,identity,dirty,paths,wanted)
    return data,sig,exe,wanted



def plan_signature(root, repo, store, data, identity, dirty, paths, wanted):
    return fingerprint(root,store,identity,data["mode"],data["current_commit"],data["current_tag"],
                       data["target_commit"],data["target_tag"],dirty,paths,sorted(wanted),
                       repo.call("rev-parse","--abbrev-ref","HEAD"),environment_stamp(root))


def environment_stamp(root):
    site = local(root,"python_embeded","Lib","site-packages")
    return sorted((p.name, p.stat().st_mtime_ns) for p in site.glob("*.dist-info"))


@contextmanager
def git_barrier(root):
    """Prevent normal checkouts/index writes during the point, including node repos."""
    core = root/"ComfyUI"
    packages = core/"custom_nodes"
    repos = [core]
    if packages.is_dir():
        repos += [local(packages,p.name) for p in packages.iterdir() if p.is_dir()]
    with ExitStack() as held:
        locks = []
        for repo in repos:
            git = local(repo,".git")
            if not git.exists():
                continue
            require(git.is_dir(), "shared_objects")
            require(not any(git.rglob("*.lock")), "git_busy")
            for name in ("index.lock","HEAD.lock","packed-refs.lock"):
                lock = git/name
                try:
                    fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os,"O_TEMPORARY",0))
                except FileExistsError:
                    raise Blocked("git_busy") from None
                if not hasattr(os,"O_TEMPORARY"):
                    held.callback(lock.unlink)
                held.callback(os.close,fd)
                locks.append(lock)
        yield locks


def stopped(task):
    require(task.snapshot.state=="stopped" and not task.snapshot.process_id, "server_running")
    try:
        ensure_stopped(task.snapshot.root)
    except ValueError:
        raise Blocked("server_running") from None


def checkpoint(task, store, data):
    root = task.snapshot.root
    task.update(.1,"backup")
    with backup.store_lock(store), git_barrier(root) as locks:
        stopped(task)
        task.check()
        point = backup._create(root,store,reason="before-core-update",
            label=data["current_tag"]+" -> "+data["target_tag"]+" ("+data["mode"]+")",
            keep=0,cancel=task.invalid.is_set,owned_locks=locks,
            progress=lambda f,_: task.update(.1+.45*f,"backup"))
        actual = backup.load_point(store,point["id"])
        require(backup.complete(actual) and set(actual["files"])==set(backup.AREAS)
                and all(actual["files"][k] for k in ("comfy","python")), "partial")
        return point["id"]


PROBE = """import json, torch, importlib.metadata as md
gpu = torch.cuda.is_available()
if gpu:
    torch.empty(1,device='cuda')
    torch.cuda.synchronize()
names = ('torch','torchvision','torchaudio','triton','triton-windows')
versions = {name:md.version(name) for name in names if any(d for d in md.distributions(name=name))}
print(json.dumps(dict(torch=str(torch.__version__),cuda=torch.version.cuda,available=bool(gpu),pins=versions)))
"""


def gpu(exe,root):
    text = run([exe,"-I","-B","-c",PROBE],root,"torch_import_failed",120)
    try:
        data = json.loads(text.splitlines()[-1])
        require("torch" in data["pins"] and all(re.fullmatch(r"[\w.+-]{1,100}",v)
                    for v in data["pins"].values()), "torch_import_failed")
        require(not data["cuda"] or data["available"],"cuda_unavailable")
        return data
    except (ValueError,KeyError,IndexError,TypeError):
        raise Blocked("torch_import_failed") from None


def install(exe, root, wanted, before, temp):
    req = temp/"core.txt"
    pins = temp/"gpu.txt"
    req.write_text("\n".join(sorted(wanted))+"\n",encoding="utf8")
    pins.write_text("".join(k+"=="+v+"\n" for k,v in before["pins"].items()),encoding="utf8")
    run([exe,"-I","-B","-m","pip","--isolated","--disable-pip-version-check","--no-input",
         "--no-cache-dir","install","--only-binary=:all:","--index-url","https://pypi.org/simple",
         "--constraint",pins,"--requirement",req],root,"dependency_install_failed",900)


def verify(repo, exe, root, data, before):
    require(repo.call("rev-parse","HEAD")==data["target_commit"],"version_mismatch")
    version = local(repo.path,"comfyui_version.py").read_text(encoding="utf8")
    require(re.search(r'''__version__\s*=\s*['"]'''+re.escape(data["target_tag"][1:])+r'''['"]''',version),
            "version_mismatch")
    run([exe,"-I","-B","-m","pip","--isolated","--disable-pip-version-check","check"],root,"pip_check_failed",180)
    after = gpu(exe,root)
    require(after==before,"gpu_changed")
    return dict(pip_check="ok",gpu=after,version=data["target_tag"],commit=data["target_commit"],
                server="stopped",next_checks=["start","environment_check","workflow_dependencies"])


def apply(task, repo, store, data, sig, exe, wanted):
    root = task.snapshot.root
    require(sig==task.expected,"plan_changed")
    stopped(task)
    task.check()
    task.update(.05,"gpu_check")
    before = gpu(exe,root)
    task.check()
    original = repo.status()
    point = checkpoint(task,store,data)
    if task.record_point:
        task.record_point(task,point)
    result = dict(point=point,rollback=point,mode=data["mode"],reconcile=True)
    areas = []
    try:
        task.update(.6,"revalidate")
        current = repo.call("rev-parse","HEAD")
        require(current==data["current_commit"] and repo.status()==original,"plan_changed")
        paths = changed_files(repo,current,data["target_commit"])
        require(plan_signature(root,repo,store,data,interpreter(root)[1],original,paths,wanted)==sig,"plan_changed")
        require(capacity(root,store,0,data["required_bytes"])["enough_space"],"insufficient_space")
        task.check()
        stopped(task)
        if current != data["target_commit"]:
            task.update(.65,"checkout")
            areas.append("comfy")
            repo.switch(data["target_tag"],data["target_commit"])
        task.check()
        if data["mode"]!="core":
            task.update(.72,"dependencies")
            areas.append("python")
            install(exe,root,wanted,before,repo.temp)
        task.check()
        task.update(.9,"verify")
        result["diagnostics"] = verify(repo,exe,root,data,before)
        require(repo.status()==original,"local_changes_changed")
        task.check()
    except Exception as exc:
        result.update(reason=str(exc) if isinstance(exc,Blocked) else "update_failed",
                      phase=task.phase,recovery="unchanged")
        if areas:
            task.update(.95,"rollback")
            try:
                stopped(task)
                undone = backup.restore(root,store,point,areas=tuple(areas),own_build=True)
                require(not undone["errors"] and repo.call("rev-parse","HEAD")==data["current_commit"]
                        and repo.status()==original,"rollback_failed")
                if "python" in areas:
                    require(gpu(exe,root)==before,"rollback_failed")
                result.update(recovery="restored",reconcile=False)
            except Exception:
                result.update(recovery="manual_restore_required")
        task.outcome = ("failed",result,None)
        return None
    task.update(1,"done")
    result.update(reconcile=False,recovery="not_needed")
    return result


def execute(task, config):
    root = task.snapshot.root
    store = task.snapshot.local.backup_store or backup.default_store(root)
    if task.expected:
        stopped(task)
    with tempfile.TemporaryDirectory(prefix="nd-release-") as tmp:
        repo = Repo(config.get("git"),root,Path(tmp))
        data,sig,exe,wanted = describe(task,repo,store)
        if task.op=="update_check":
            return dict(diagnostics=data)
        if task.expected:
            require(sig==task.expected,"plan_changed")
        if task.op=="update_plan" and data.get("reason")=="already_current":
            return dict(reason="already_current",update_available=False,diagnostics=data)
        if data["blockers"]:
            task.outcome = ("failed",dict(reason=data["blockers"][0],plan=data),None)
            return None
        if task.op=="update_plan":
            return data,sig
        require(task.op=="update_apply" and task.expected,"plan_expired")
        return apply(task,repo,store,data,sig,exe,wanted)

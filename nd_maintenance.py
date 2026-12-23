# SPDX-License-Identifier: GPL-3.0-or-later
"""Maintenance workers. Only primitive, redacted results cross the API boundary."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from urllib.error import HTTPError, URLError
import ssl
from uuid import uuid4

import nd_backup as backup
import nd_inventory as inv
import nd_nodes as nodes
import nd_service_contract as sc
from nd_service import Blocked


def fingerprint(*values):
    return hashlib.sha256(json.dumps(values, sort_keys=True,default=str).encode()).hexdigest()


def require(condition, code):
    if not condition:
        raise Blocked(code)


def command(exe, args, cwd, timeout=300, *, failure="command_failed"):
    try:
        proc = subprocess.run([str(exe),*args], cwd=cwd, timeout=timeout,
            stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0),
            env=dict(os.environ,GIT_TERMINAL_PROMPT="0",PIP_NO_INPUT="1"))
    except subprocess.TimeoutExpired:
        raise Blocked("command_timeout") from None
    except OSError:
        raise Blocked("command_start_failed") from None
    require(proc.returncode==0,failure)


def interpreter(root):
    exe=inv.local(root,"python_embeded","python.exe")
    require(exe.is_file(),"missing_python")
    st=exe.stat()
    require(st.st_size>0,"empty_python")
    return exe,(st.st_dev,st.st_ino,st.st_size,st.st_mtime_ns)


def check_interpreter(task, exe):
    # Executing even a probe requires an approved operation, never just a preview.
    task.phase="python_check"
    command(exe,["-I","-B","-c","import sys; sys.exit(sys.version_info.major != 3)"],
            exe.parent,15,failure="python_unusable")
    task.check()
    if task.op=="node_dependencies":
        task.phase="pip_check"
        command(exe,["-I","-X","utf8","-B","-m","pip","--version"],exe.parent,30,failure="pip_unavailable")
        task.check()


def github(url):
    return isinstance(url,str) and url.startswith("https://github.com/") and bool(
        re.fullmatch(sc.REPO["pattern"],url[19:])) and not url.endswith(".")


def revision(git, cn, url, branch):
    require(git and github(url),"unsupported_source")
    ref="refs/heads/"+branch if branch else "HEAD"
    head=(nodes.git_read(git,cn,"ls-remote","--exit-code",url,ref) or "").split()
    require(len(head)==2 and head[1]==ref and re.fullmatch("[a-f0-9]{40}",head[0]),"source_unavailable")
    return head[0]


GUIDANCE = {
    "submodules_present": "review_submodules_manually",
    "local_changes": "review_local_edits",
    "git_ownership_mismatch": "verify_repository_owner_and_windows_account",
    "git_failed": "check_repository_and_git_access",
    "git_status_unknown": "check_git_access",
    "git_required": "check_git_installation",
    "not_git_package": "check_package_source",
    "detached_head": "review_branch",
    "unsupported_source": "check_origin",
    "backup_permission_required": "allow_backup_create",
    "invalid_revision": "check_git_history",
    "source_unavailable": "check_remote_branch_and_network",
    "invalid_package": "refresh_package_list",
    "package_changed": "refresh_package_list",
    "plan_changed": "review_new_plan",
    "invalid_or_changed_target": "refresh_target_and_check_access",
    "name_conflict": "check_disabled_and_installed_packages",
}


def node_plan(task, config):
    op, args, snap=task.op,task.args,task.snapshot
    root=snap.root
    cn=nodes.folder(root)
    git=config["git"]
    row=record=None
    if op=="node_check":
        name=args["package"]
        require(nodes.valid(name),"invalid_package")
        require(git,"git_required")
        row=nodes.describe(root,cn/name,git)
        require(not row.error and row.git,"not_git_package")
        require(row.url,"unsupported_source")
        require(row.branch,"detached_head")
        require(re.fullmatch("[a-f0-9]{40}",row.commit or ""),"invalid_revision")
        tip=revision(git,cn,row.url,row.branch)
        blockers=[]
        if (row.path/".gitmodules").exists():
            blockers.append("submodules_present")
        if row.dirty is not False:
            blockers.append("local_changes" if row.dirty else "git_status_unknown")
        return dict(package=inv.label(name),commit=row.commit,target_commit=tip,
                    update_available=tip!=row.commit,blockers=blockers,
                    next_action=GUIDANCE.get(blockers[0]) if blockers else
                    ("review_update" if tip!=row.commit else "none")),None,None
    if op=="node_trash":
        items,invalid=nodes.trash(root)
        return dict(items=[dict(package=inv.label(r["original"]),slot=r["slot"],size=r["size"],
                         enabled=r["enabled"]) for r in items[:500]],invalid=invalid,total=len(items)),None,None
    risks=["workflow_detection_incomplete"]
    undo={"node_install":"node_remove","node_enable":"node_disable","node_disable":"node_enable",
          "node_remove":"node_restore","node_restore":"node_remove","node_update":"restore_previous_slot",
          "node_reinstall":"restore_previous_slot","node_dependencies":"backup_if_available",
          "node_script":"backup_if_available"}.get(op,"none")
    extra=None
    if op in ("node_restore","node_purge"):
        record=nodes.record(root,args["slot"])
        name=record["original"]
        size,stamp,flags=nodes.inspect_tree(root/nodes.BIN/record["slot"]/"package")
        row=nodes.Package(cn/name,snap.target.build_id,stamp=stamp,size=size,flags=flags,
                          version=record.get("version",""),commit=record.get("commit",""),url=record.get("source",""))
        extra=record
        if op=="node_restore":
            try:
                nodes.unused(cn,name)
            except ValueError:
                raise Blocked("name_conflict")
            require(shutil.disk_usage(cn).free>=size,"insufficient_space")
        else:
            risks.append("permanent_deletion")
    elif op=="node_install":
        name=args["repository"].split("/")[1].removesuffix(".git")
        require(nodes.valid(name) and not name.endswith(nodes.OFF),"invalid_package")
        try:
            nodes.unused(cn,name)
        except ValueError:
            raise Blocked("name_conflict")
        row=nodes.Package(cn/name,snap.target.build_id,url="https://github.com/"+args["repository"].removesuffix(".git"))
    else:
        name=args["package"]
        require(nodes.valid(name),"invalid_package")
        row=nodes.describe(root,cn/name,git)
        require(not row.error,"invalid_package")
        if op in ("node_update","node_reinstall"):
            require(git,"git_required")
            require(row.git,"not_git_package")
            require(row.url,"unsupported_source")
            require(row.branch,"detached_head")
            require(re.fullmatch("[a-f0-9]{40}", row.commit or ""),"invalid_revision")
        try:
            nodes.verify(root,row,git)
        except ValueError:
            raise Blocked("package_changed")
        if op in ("node_disable","node_enable"):
            require(row.disabled==(op=="node_enable"),"already_in_state")
        if op in ("node_dependencies","node_script"):
            script="requirements.txt" if op=="node_dependencies" else "install.py"
            require((row.path/script).is_file(),"missing_script")
            _,signature=interpreter(root)
            extra=(signature,hashlib.sha256(inv.read(row.path/script,8*1024*1024).encode()).hexdigest())
            risks.extend(["third_party_code","changes_shared_environment","no_automatic_rollback"])
    nodes.workflows(snap,[row])
    tip=None
    blockers=[]
    if op in ("node_install","node_update","node_reinstall"):
        tip=revision(git,cn,row.url,row.branch)
        if op!="node_install":
            if (row.path/".gitmodules").exists():
                blockers.append("submodules_present")
            if row.dirty is not False:
                blockers.append("local_changes" if row.dirty else "git_status_unknown")
            if op=="node_reinstall" or tip!=row.commit:
                if not blockers:
                    try:
                        nodes.verify(root,row,git,True)
                    except ValueError:
                        raise Blocked("package_changed")
        if not blockers and (op!="node_update" or tip!=row.commit):
            require(shutil.disk_usage(cn).free>row.size+16*1024**2,"insufficient_space")
        risks.append("external_git_content")
    if op in ("node_install","node_enable","node_update","node_reinstall","node_restore"):
        risks.append("third_party_code_on_next_launch")
    if op=="node_remove":
        risks.append("whole_package_including_settings")
    if row.dirty:
        risks.append("local_changes")
    if row.graphs:
        risks.append("dependent_workflows")
    public=dict(action=op,package=inv.label(name),source=row.url if github(row.url) else "local_or_unknown",
                version=inv.version(row.version),commit=row.commit if re.fullmatch("[0-9a-f]{40}",row.commit or "") else None,
                target_commit=tip,bytes=row.size,local_changes=row.dirty,flags=row.flags,
                workflows=[inv.label(Path(p).name) for p in sorted(row.graphs)[:100]],workflow_count=len(row.graphs),
                risks=risks,rollback=undo,slot=args.get("slot"),automatic_scripts=False)
    if op in ("node_update","node_reinstall"):
        public.update(update_available=tip!=row.commit,blockers=blockers)
        if blockers or (op=="node_update" and tip==row.commit):
            require(not task.expected,"plan_changed")
            reason="already_current" if op=="node_update" and tip==row.commit else blockers[0]
            public.update(reason=reason,next_action=GUIDANCE.get(blockers[0]) if blockers else "none",
                          rollback="none",risks=[r for r in risks if not r.startswith(("external_git","third_party"))])
            return public,None,None
    sig=fingerprint(public,nodes.directory(cn),row.ids,row.stamp,row.branch,sorted(row.graphs),extra,config["git"])
    return public,sig,(row,record,extra)


def apply_node(task, config, public, context):
    root,op=task.snapshot.root,task.op
    row,info,extra=context
    cn=nodes.folder(root)
    actor="API-"+task.client
    old=None
    git=config["git"]
    path=row.path
    if op in ("node_install","node_update","node_reinstall"):
        store=inv.local(root,nodes.BIN)
        store.mkdir(exist_ok=True)
        nodes.directory(store)
        dest=store/("new-"+uuid4().hex)
        task.phase="cloning"
        try:
            branch=["--branch",row.branch] if row.branch else []
            command(git,[*nodes.GIT_OPTIONS,"-c","http.followRedirects=false","clone","--no-recurse-submodules",
                         *branch,"--",row.url,str(dest)],store)
            nodes.inspect_tree(dest)
            head=nodes.git_read(git,dest,"rev-parse","--verify","HEAD")
            require(head==public["target_commit"] and not (dest/".gitmodules").exists(),"plan_changed")
            if op=="node_update":
                require(nodes.git_read(git,dest,"merge-base","--is-ancestor",row.commit,"HEAD")=="","not_fast_forward")
            task.check()
            nodes.ensure_stopped(root)
            if op=="node_install":
                nodes.unused(nodes.folder(root),path.name)
                dest.rename(path)
            else:
                old=nodes.swap(root,row,dest,git,actor)
        finally:
            if dest.exists() and not inv.linked(dest) and dest.resolve().parent==store:
                shutil.rmtree(dest, onerror=backup._remove_readonly)
    elif op in ("node_enable","node_disable"):
        nodes.toggle(root,row)
        path=cn/(row.name if row.disabled else row.name+nodes.OFF)
    elif op=="node_remove":
        old=nodes.move_to_bin(root,row,actor=actor)
    elif op in ("node_restore","node_purge"):
        nodes.take(root,info,op=="node_purge")
    else:
        exe,signature=interpreter(root)
        require(signature==extra[0],"plan_changed")
        check_interpreter(task,exe)
        require(interpreter(root)[1]==signature,"plan_changed")
        nodes.ensure_stopped(root)
        path=nodes.verify(root,row)
        task.check()
        task.phase="applying"
        command(exe,["-s","-X","utf8","install.py"] if op=="node_script" else
                ["-I","-X","utf8","-m","pip","install","-r","requirements.txt"],path,900)
    task.phase="diagnostics"
    result=dict(rollback=public["rollback"],previous_slot=old["slot"] if old else None)
    if old:
        require(nodes.record(root,old["slot"])==old,"verification_failed")
    if op=="node_remove":
        require(not os.path.lexists(path),"verification_failed")
        result.update(in_trash=True)
    elif op=="node_purge":
        require(not (root/nodes.BIN/info["slot"]/"package").exists(),"verification_failed")
        result.update(in_trash=False)
    else:
        after=nodes.describe(root,path,git)
        require(not after.error and (not public["target_commit"] or after.commit==public["target_commit"]),"verification_failed")
        nodes.dependencies(root,[after])
        nodes.workflows(task.snapshot,[after])
        result.update(package=inv.label(after.path.name),enabled=not after.disabled,version=inv.version(after.version),
                      dependency_issues=after.problems,workflow_count=len(after.graphs),imports="requires_launch")
    return dict(diagnostics=result)


def point_data(root, store, pid):
    inv.local(store,"points",pid+".json.gz")
    point=backup.load_point(store,pid)
    backup._validate(point)
    require(backup._norm_root(point["root"])==backup._norm_root(root),"wrong_build")
    return point


def stats(point):
    return dict(point=point["id"],areas=point["areas"],complete=backup.complete(point),
                files=point["stats"]["files"],bytes=point["stats"]["bytes"])


def flatten(areas):
    return {k:v for files in areas.values() for k,v in files.items()}


def differences(a,b):
    return dict(added=len(b.keys()-a.keys()),removed=len(a.keys()-b.keys()),
                changed=sum(a[k][0]!=b[k][0] for k in a.keys() & b.keys()))


def backups(task, config):
    root,op,args=task.snapshot.root,task.op,task.args
    store=task.snapshot.local.backup_store or backup.default_store(root)
    keep=config["keep"]
    if op in ("backup_create","backup_restore"):
        require(not (root/".nd-restore-pending").exists(),"pending")
    require(store.is_absolute() and store.resolve()==store and root.resolve()==root,"unsafe_store")
    for folder in ("points","objects","trash",".nd-backup.lock"):
        inv.local(store,folder)
    for area,rel in backup.area_roots(root):
        inv.local(root,*rel.split("/"))
    def say(frac,text):
        task.update(frac,text if text in ("scan","verify","safety","summary","done") else "files")
    def cancel():
        return task.invalid.is_set()
    def collect():
        task.check()
        if op=="backup_compare":
            a,b=(point_data(root,store,args[k]) for k in ("point","other"))
            return dict(before=stats(a),after=stats(b),areas={
                area:differences(a["files"].get(area,{}),b["files"].get(area,{})) for area in backup.AREAS})
        if op=="backup_create":
            current=backup.scan(root,store=store,cancel=cancel)
            estimate=backup.estimate(root,store,cancel=cancel)
            require(shutil.disk_usage(store).free>=estimate["new_bytes"]+16*1024**2,"insufficient_space")
            stale=[p["id"] for p in backup.retention_plan(backup.list_points(store,root),keep)]
            prune=stale if task.prune else []
            public=dict(action=op,**estimate,prune=prune,cleanup_deferred=bool(stale and not task.prune),
                        rollback="backup_delete",risks=["retention_deletes_points"] if prune else [])
            sig=fingerprint(public,store,current,keep,stale)
            if not task.expected:
                return public,sig
            require(sig==task.expected,"plan_changed")
            task.check()
            point=backup._create(root,store,reason="api",keep=keep if task.prune else 0,
                                 progress=say,cancel=cancel,expected_prune=prune)
            actual=point_data(root,store,point["id"])
            require(backup.complete(actual),"partial")
            return dict(diagnostics=stats(actual),cleanup_deferred=bool(
                point.get("cleanup_deferred") or public["cleanup_deferred"]),rollback="backup_delete")
        point=point_data(root,store,args["point"])
        if op=="backup_delete":
            public=dict(action=op,**stats(point),rollback="none",risks=["permanent_deletion"])
            sig=fingerprint(public,store,point)
            if not task.expected:
                return public,sig
            require(sig==task.expected,"plan_changed")
            task.check()
            backup._delete(store,point["id"])
            released=backup._gc(store)
            require(not (store/"points"/(point["id"]+".json.gz")).exists(),"verification_failed")
            return dict(diagnostics=dict(deleted=True,released_bytes=released),rollback="none")
        return restore_plan(point,backup.scan(root,point["areas"],store,cancel))

    def restore_plan(point,current):
        target=flatten(point["files"])
        actual=flatten(current)
        conflicts=[]
        for rel in target.keys() | actual.keys():
            require(Path(rel).name.lower() not in ("access.sqlite3","access.sqlite3-wal","access.sqlite3-shm",
                                                   "nd_launcher.json"),"protected_file")
            dst=backup._destination(root,rel,store)
            if dst.is_dir() or any(p.is_file() for p in dst.parents if p!=root and p.is_relative_to(root)):
                conflicts.append(rel)
        extra=actual.keys()-target.keys()
        changed=sum(tuple(v[1:])!=actual.get(k) for k,v in target.items() if k in actual)
        need=sum(actual[p][0] for p in extra)+backup.estimate(root,store)["new_bytes"]
        same=root.stat().st_dev==store.stat().st_dev
        require(shutil.disk_usage(root).free>=point["stats"]["bytes"]+(need if same else 0)
                and shutil.disk_usage(store).free>=need,"insufficient_space")
        public=dict(action=op,**stats(point),new=len(target.keys()-actual.keys()),move_to_trash=len(extra),
                    possibly_replaced=changed,conflicts=len(conflicts),rollback="safety_point",
                    risks=["replace_code_and_settings","third_party_code_on_next_launch","cleanup_deferred"])
        return public,fingerprint(public,store,point,current,keep)

    if op=="backup_restore" and task.expected:
        def check(point, before):
            public,sig=restore_plan(point,before)
            require(sig==task.expected and not public["conflicts"],"plan_changed")
            task.check()
        result=backup.restore(root,store,args["point"],save_first=True,own_build=True,keep=keep,
                              preflight=check,progress=say,cancel=cancel)
        require(not result["errors"],"damaged")
        require(result["safety"] and backup.complete(result["safety"]),"verification_failed")
        return dict(diagnostics=dict(written=result["written"],moved=result["moved"],
                    pending=(root/".nd-restore-pending").exists()),rollback=result["safety"]["id"],
                    cleanup_deferred=result["deferred"])
    with backup.store_lock(store):
        data=collect()
        if op=="backup_restore":
            require(data[0]["complete"],"partial")
            require(not data[0]["conflicts"],"restore_conflict")
        return data


def protect_node(task):
    from nd_core_update import checkpoint, storage
    require(task.can_backup,"backup_permission_required")
    root=task.snapshot.root
    store=task.snapshot.local.backup_store or backup.default_store(root)
    storage(root,store)
    point=checkpoint(task,store,dict(current_tag="API",target_tag="custom_nodes",mode=task.op))
    if task.record_point:
        task.record_point(task,point)
    return point


def run(task,config):
    safety=None
    op=task.op
    try:
        task.check()
        task.phase="checking"
        if op in sc.UPDATES:
            from nd_core_update import execute
            result=execute(task,config)
            if task.outcome is not None:
                return
        elif op.startswith("backup_"):
            if task.expected:
                nodes.ensure_stopped(task.snapshot.root)
            result=backups(task,config)
        elif op=="environment_check":
            import nd_envcheck
            result=dict(diagnostics=nd_envcheck.run(task.snapshot, task.check))
        elif op=="download_model":
            from nd_model_transfer import download
            result=download(task,config)
        else:
            public,sig,context=node_plan(task,config)
            if op in ("node_update","node_reinstall") and sig is None:
                state="completed" if public["reason"]=="already_current" else "failed"
                task.outcome=(state,public,None)
                return
            result=public if op in sc.READ else (public,sig)
            if task.expected:
                require(sig==task.expected,"plan_changed")
                nodes.ensure_stopped(task.snapshot.root)
                task.check()
                if config.get("protect") and op in {"node_install","node_update","node_reinstall",
                        "node_dependencies","node_script","node_remove","node_restore"}:
                    safety=protect_node(task)
                    task.check()
                    public,sig,context=node_plan(task,config)
                    require(sig==task.expected,"plan_changed")
                    nodes.ensure_stopped(task.snapshot.root)
                task.phase="applying"
                result=apply_node(task,config,public,context)
                if safety:
                    result["point"]=safety
        if op=="update_plan" and isinstance(result,dict) and result.get("reason")=="already_current":
            task.outcome=("completed",result,None)
        elif op=="update_plan" or (not task.expected and op in sc.WRITE):
            task.outcome=("planned",result[0],result[1])
        else:
            task.outcome=("completed",result,None)
    except Exception as exc:
        code=(str(exc) if isinstance(exc,Blocked) else exc.reason if isinstance(exc,backup.BackupError)
              else "cancelled" if isinstance(exc,backup.Cancelled) else "access_denied" if isinstance(exc,PermissionError)
              else "http_"+str(exc.code) if isinstance(exc,HTTPError)
              else "tls_failed" if isinstance(getattr(exc,"reason",exc),ssl.SSLError)
              else "source_timeout" if isinstance(getattr(exc,"reason",exc),TimeoutError)
              else "source_unavailable" if isinstance(exc,URLError)
              else "invalid_or_changed_target" if isinstance(exc,ValueError)
              else "metadata_invalid" if isinstance(exc,(TypeError,KeyError))
              else "file_unavailable" if isinstance(exc,OSError)
              else "missing_component" if isinstance(exc,ImportError)
              else "operation_failed")
        task.outcome=("cancelled" if code=="cancelled" else "failed",
                      dict(reason=code,phase=task.phase,reconcile=bool(task.expected),
                           **({"point":safety} if safety else {}),
                           **({"next_action":GUIDANCE[code]} if code in GUIDANCE else {})),None)

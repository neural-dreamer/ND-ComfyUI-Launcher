# SPDX-License-Identifier: GPL-3.0-or-later
"""Owner-installed adapter for a managed loopback ComfyUI session."""
import hashlib
import json
from pathlib import Path
import secrets
import tempfile

import psutil
import requests

from nd_graphs import Refused
from nd_graph_view import Invalid, MAX_BYTES
from nd_inventory import local, linked

NAME="ND_Launcher_Editor"
FILES=("__init__.py","web/nd_editor.js")
BUNDLE=Path(__file__).resolve().parent/"editor_bridge"


def requested(modes):
    return any(modes.get(key) in ("ask", "allow") for key in ("editor.read", "editor.open"))


def location(root):
    if not root:
        raise ValueError("build_unavailable")
    parent=local(root,"ComfyUI","custom_nodes")
    if not parent.is_dir():
        raise ValueError("build_unavailable")
    return parent/NAME


def installed(root):
    try:
        dest=location(root)
        return dest.is_dir() and not linked(dest) and all(
            local(dest,*Path(name).parts).read_bytes()==(BUNDLE/name).read_bytes() for name in FILES)
    except (OSError,ValueError):
        return False


# Upgrade only known, unmodified bundles.
_V17 = ('56a792c60cf7201df809f620cc96753d1ff860e754940f73b2efc628b45b2290', '5d8f38a8ef77495fe98c920a69f19984ea2e97435fa4b3dc0ff4ca99261454df')
_PREVIOUS = ("a5d36f2839b5216c1dd625472a2ed936b96e49bae7497f609136251fcd036c21",
             "323077c3f66a086a99372fa61233c6558c12865edc28014c21070ef297a64ace")


_V16 = ("56a792c60cf7201df809f620cc96753d1ff860e754940f73b2efc628b45b2290", "9de1a3467fcc8d78bc91808fd186b81e9c688461d0642ed377aa994b46bc5651")


def previous(dest):
    if not dest.is_dir() or linked(dest):
        return False
    actual=[]
    for name in FILES:
        path=local(dest,*Path(name).parts)
        if not path.is_file() or path.stat().st_size>65536 or path.stat().st_nlink!=1:
            return False
        actual.append(hashlib.sha256(path.read_bytes().replace(b"\r\n",b"\n")).hexdigest())
    return tuple(actual) in (_PREVIOUS,_V16,_V17)


def install(root):
    dest=location(root)
    if installed(root):
        return
    upgrade=previous(dest)
    if not upgrade and (dest.exists() or dest.is_symlink()):
        raise FileExistsError(NAME)
    with tempfile.TemporaryDirectory(dir=dest.parent) as temp:
        new=Path(temp)/NAME
        (new/"web").mkdir(parents=True)
        for name in FILES:
            (new/name).write_bytes((BUNDLE/name).read_bytes())
        if not upgrade:
            new.rename(dest)
            return
        if not previous(dest):
            raise FileExistsError(NAME)
        backup=Path(temp)/"old.py"
        backup.write_bytes((dest/FILES[0]).read_bytes())
        (new/FILES[0]).replace(dest/FILES[0])
        try:
            (new/FILES[1]).replace(dest/FILES[1])
        except OSError:
            backup.replace(dest/FILES[0])
            raise


def session(root,env):
    env.remove("ND_EDITOR_SESSION")
    if not installed(root):
        return ""
    key=secrets.token_hex(32)
    env.insert("ND_EDITOR_SESSION",key)
    return key


def current(snap, *, parameters=False, binding=False):
    import time
    try:
        return _snapshot(snap,parameters=parameters,binding=binding)
    except Invalid as exc:
        if str(exc)!="editor_busy":
            raise
        time.sleep(0.25)
        return _snapshot(snap,parameters=parameters,binding=binding)


def _snapshot(snap, *, parameters=False, binding=False):
    from nd_generation import LiveServer
    if snap.state!="ready" or not snap.local.editor_key:
        raise Invalid("editor_not_connected")
    server=LiveServer(snap,lambda:None)
    try:
        url=server.verify()+"/nd-editor/snapshot"
        with server.http.post(url,headers={"X-ND-Session":snap.local.editor_key,"X-ND-Parameters":"tab" if binding else "1" if parameters else "0"},stream=True,
                              timeout=(2,7),allow_redirects=False) as response:
            if response.status_code!=200:
                raise Invalid({408:"editor_tab_unavailable",409:"multiple_visible_tabs",
                               429:"editor_busy"}.get(response.status_code,"editor_not_connected"))
            raw=response.raw.read(MAX_BYTES+1,decode_content=True)
            if len(raw)>MAX_BYTES:
                raise Invalid("graph_too_large")
            doc=json.loads(raw)
            if doc=={"error":"version_changed"}:
                raise Invalid("version_changed")
            if binding:
                if not (isinstance(doc,dict) and isinstance(doc.get("workflow"),dict) and
                        isinstance(doc.get("tab"),str) and len(doc["tab"])==36):
                    raise Invalid("editor_update_required")
                return doc["workflow"],doc["tab"]
            if parameters and isinstance(doc,dict) and "workflow" in doc:
                live=doc
                doc=live.pop("workflow")
            else:
                live={}
            if not isinstance(doc,dict) or not isinstance(doc.get("nodes"),list):
                raise Invalid("graph_too_large" if doc=={"error":"graph_too_large"} else "unsupported_graph")
            return (doc,live) if parameters else doc
    except (Refused,psutil.Error,requests.RequestException) as exc:
        raise Invalid("editor_not_connected") from exc
    finally:
        server.http.close()


def capture(snap):
    return current(snap,binding=True)


def open_copy(snap,tab,doc,title,guard):
    from nd_generation import LiveServer
    server=LiveServer(snap,guard)
    try:
        url=server.verify()+"/nd-editor/snapshot"
        headers={"X-ND-Session":snap.local.editor_key,"X-ND-Parameters":"open","X-ND-Tab":tab}
        body=json.dumps(dict(workflow=doc,title=title),ensure_ascii=False,separators=(",",":")).encode()
        with server.http.post(url,headers=headers,data=body,timeout=(2,10),allow_redirects=False) as response:
            if response.status_code==200:
                status=response.json().get("state")
                if status in ("opened","version_changed","unsupported_frontend","busy","open_failed"):
                    return status
            return "open_unconfirmed"
    except (ValueError,AttributeError,psutil.Error,requests.RequestException):
        return "open_unconfirmed"
    finally:
        server.http.close()

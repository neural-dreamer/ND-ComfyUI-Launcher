# SPDX-License-Identifier: GPL-3.0-or-later
"""Optional ComfyUI frontend relay. Snapshots and new tabs only. Never queue a workflow."""
import asyncio
import os
import secrets

from aiohttp import web
from server import PromptServer

WEB_DIRECTORY = "./web"
NODE_CLASS_MAPPINGS = {}
_key = os.environ.pop("ND_EDITOR_SESSION", "")
_pending = {}
_copies = {}
_server = PromptServer.instance


def local(request):
    ip,port = request.transport.get_extra_info("sockname")[:2]
    if ip!="127.0.0.1" or request.remote!="127.0.0.1" or request.host!=f"127.0.0.1:{port}":
        raise web.HTTPForbidden()


@_server.routes.post("/nd-editor/snapshot")
async def snapshot(request):
    local(request)
    if (not _key or "Origin" in request.headers or
            not secrets.compare_digest(request.headers.get("X-ND-Session","").encode(),_key.encode())):
        raise web.HTTPForbidden()
    if len(_pending)>=4:
        raise web.HTTPTooManyRequests()
    action=request.headers.get("X-ND-Parameters")
    nonce=secrets.token_hex(24)
    if action=="open":
        if request.content_length is None or request.content_length>17*1024*1024:
            raise web.HTTPBadRequest()
        _copies[nonce]=(request.headers["X-ND-Tab"],await request.read())
    ready=asyncio.Event()
    answers=[]
    _pending[nonce]=(ready,answers)
    try:
        _server.send_sync("nd-launcher.snapshot",{"nonce":nonce,"parameters":action=="1","bind":action=="tab","open":action=="open"})
        try:
            await asyncio.wait_for(ready.wait(),8 if action=="open" else 4)
        except asyncio.TimeoutError:
            raise web.HTTPRequestTimeout()
        await asyncio.sleep(.18)
        if len(answers)!=1:
            raise web.HTTPConflict()
        return web.Response(body=answers[0],content_type="application/json",headers={"Cache-Control":"no-store"})
    finally:
        _pending.pop(nonce,None)
        _copies.pop(nonce,None)


@_server.routes.post("/nd-editor/reply")
async def reply(request):
    local(request)
    nonce=request.headers.get("X-ND-Request","")
    if (request.headers.get("Origin")!="http://"+request.host or nonce not in _pending or
            request.content_type!="application/json" or request.headers.get("Content-Encoding")):
        raise web.HTTPForbidden()
    ready,answers=_pending[nonce]
    if request.content_length is None or request.content_length>16*1024*1024:
        raise web.HTTPBadRequest()
    if answers:
        answers.append(b"")
    else:
        answers.append(await request.read())
    ready.set()
    return web.Response(status=204)


@_server.routes.post("/nd-editor/copy")
async def copy_for_tab(request):
    local(request)
    nonce=request.headers.get("X-ND-Request","")
    if request.headers.get("Origin")!="http://"+request.host or nonce not in _copies:
        raise web.HTTPForbidden()
    key,body=_copies[nonce]
    if not secrets.compare_digest(key.encode(),request.headers.get("X-ND-Tab","").encode()):
        raise web.HTTPForbidden()
    _copies.pop(nonce)
    return web.Response(body=body,content_type="application/json",headers={"Cache-Control":"no-store"})

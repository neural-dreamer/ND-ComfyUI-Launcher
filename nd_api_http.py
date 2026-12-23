# SPDX-License-Identifier: GPL-3.0-or-later
"""Loopback-only HTTP transport, independent of the Chrome download bridge."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import base64
import re
import socket
import sqlite3
from threading import BoundedSemaphore, Event, Thread
import time

from nd_api import ApiError, FINAL, PREFIX, VERSION, encode, uid
from nd_operations import Target
from nd_runtime import ACTIONS
import nd_service_contract as sc
import nd_generation_contract as gc
from nd_inspection import READS
from nd_catalog_contract import OPERATIONS

HOST = "127.0.0.1"
ROUTES = {("GET", "/info"): "info", ("GET", "/openapi.json"): "schema",
          ("GET", "/build"): "build", ("GET", "/runtime"): "runtime",
          ("POST", "/jobs"): "observe"}
ROUTES.update({("POST","/generation/"+op[8:]):op for op in gc.RIGHTS})
ROUTES.update({("POST","/service/"+op): op for op in sc.RIGHTS})
ROUTES.update({("GET", "/" + op): op for op in READS})
ROUTES.update({("POST", "/catalog/" + op): op for op in OPERATIONS})
ROUTES.update({("POST", "/runtime/" + op): op for op in ACTIONS})


class _Server(ThreadingHTTPServer):
    allow_reuse_address = False
    daemon_threads = True

    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def process_request(self, request, address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, address)
        except Exception:
            self.slots.release()
            raise

    def process_request_thread(self, request, address):
        try:
            super().process_request_thread(request, address)
        finally:
            self.slots.release()

    def handle_error(self, request, client_address):
        # Do not log the request line or user-supplied headers.
        pass


class Handler(BaseHTTPRequestHandler):
    server_version = "ND-Local"
    sys_version = ""
    timeout = 5

    def log_message(self, *args):
        pass

    def send_error(self, code, message=None, explain=None):
        self.rid = uid()
        self._error(code, "invalid_http")

    def _headers(self, status, mime):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Request-ID", self.rid)
        self.send_header("X-ND-API", VERSION)
        self.send_header("Connection", "close")
        self.close_connection = True

    def _json(self, status, data):
        body = encode(data).encode()
        self._headers(status, "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _error(self, status, code):
        self._json(status, {"error": {"code": code, "request_id": self.rid}})

    def _route(self):
        port = self.server.server_address[1]
        h = self.headers
        if (self.client_address[0] != HOST or h.get_all("Host") != [f"{HOST}:{port}"]
                or any(k in h for k in ("Origin", "Referer", "Sec-Fetch-Site", "Forwarded",
                                        "X-Forwarded-For", "X-Forwarded-Host", "Transfer-Encoding"))):
            raise ApiError(403, "invalid_origin")
        for name in ("Authorization", "Content-Length", "Content-Type", "X-Request-ID",
                     "X-Build-ID", "X-Instance-ID", "Last-Event-ID"):
            if len(h.get_all(name, [])) > 1:
                raise ApiError(400, "duplicate_header")
        if not self.path.startswith(PREFIX + "/") or not self.requestline.split()[1].startswith(PREFIX + "/"):
            raise ApiError(404, "not_found")
        path = self.path[len(PREFIX):]
        op = ROUTES.get((self.command, path))
        args = {}
        binary=re.fullmatch(r"/generation/files/([a-f0-9]{32})/([a-f0-9]{32})/([a-f0-9]{32})",path) if self.command=="GET" else None
        if binary:
            ranges=h.get_all("Range",[])
            bounds=re.fullmatch(r"bytes=([0-9]{1,13})-([0-9]{1,13})",ranges[0]) if len(ranges)==1 else None
            if not bounds or not 0<=int(bounds[2])-int(bounds[1])<gc.CHUNK:
                raise ApiError(416,"invalid_range")
            op="comfyui_result"
            args=dict(ticket=binary[1],file_id=binary[2],link_id=binary[3],transfer="read",
                      offset=int(bounds[1]),length=int(bounds[2])-int(bounds[1])+1)
        if not op:
            match = re.fullmatch(r"/jobs/([0-9a-f]{32})(/cancel|/events)?", path)
            if match:
                args = {"job_id": match[1]}
                op = {("GET", None): "job", ("GET", "/events"): "events",
                      ("POST", "/cancel"): "cancel"}.get((self.command, match[2]))
        if not op:
            raise ApiError(404, "not_found")
        rid = h.get("X-Request-ID", "" if self.command == "POST" else self.rid)
        if not re.fullmatch("[0-9a-f]{32}", rid):
            raise ApiError(400, "invalid_request_id")
        self.rid = rid
        length = h.get("Content-Length", "0")
        if not re.fullmatch(r"[0-9]{1,5}", length) or int(length) > (64000 if op=="workflow_edit" else 61440 if op in ("comfyui_run","comfyui_input","comfyui_check") else 2048):
            raise ApiError(413, "body_too_large")
        if binary:
            if int(length):
                raise ApiError(400,"unexpected_body")
        elif op == "observe" or op in ACTIONS or op in OPERATIONS or op in sc.RIGHTS or op in gc.RIGHTS:
            if h.get_content_type() != "application/json":
                raise ApiError(415, "json_required")
            try:
                self._body_read = True
                args = json.loads(self.rfile.read(int(length)).decode("utf-8"))
            except (ValueError, RecursionError):
                raise ApiError(400, "invalid_json") from None
        elif int(length):
            raise ApiError(400, "unexpected_body")
        token = re.fullmatch(r"Bearer (nd4_[a-zA-Z0-9_-]{43})", h.get("Authorization", ""))
        key = token[1] if token else ""
        target = Target(h.get("X-Build-ID"), h.get("X-Instance-ID"))
        if self.server.stopping.is_set():
            raise ApiError(503, "offline")
        if op == "events" and not re.fullmatch(r"[0-9]{1,9}", h.get("Last-Event-ID", "0")):
            raise ApiError(400, "invalid_cursor")
        status, data = self.server.hub.request(key, rid, target, op, args)
        if binary:
            if data.get("status")!="ok":
                raise ApiError(416 if data.get("reason")=="invalid_offset" else 403,data.get("reason","not_granted"))
            body=base64.b64decode(data["base64"],validate=True)
            start=args["offset"]
            self._headers(206,"application/octet-stream")
            self.send_header("Content-Disposition","attachment")
            self.send_header("Content-Length",str(len(body)))
            self.send_header("Content-Range",f"bytes {start}-{start+len(body)-1}/{data['file']['bytes']}")
            self.send_header("X-Chunk-SHA256",data["chunk_sha256"])
            self.end_headers()
            self.wfile.write(body)
        elif op == "events":
            self._events(key, data, int(h.get("Last-Event-ID", "0")))
        else:
            self._json(status, data)

    def _events(self, key, data, cursor):
        if cursor > data["revision"]:
            raise ApiError(409, "invalid_cursor")
        if not self.server.streams.acquire(blocking=False):
            raise ApiError(429, "stream_limit")
        try:
            self._headers(200, "text/event-stream")
            self.end_headers()
            end = time.monotonic() + 30
            heartbeat = 0
            while not self.server.stopping.is_set() and time.monotonic() < end:
                try:
                    data = self.server.hub.stream_view(key, data["job_id"], self.rid)
                except (ApiError, sqlite3.Error):
                    break
                if data["revision"] > cursor:
                    cursor = data["revision"]
                    self.wfile.write(f"id: {cursor}\nevent: progress\ndata: {encode(data)}\n\n".encode())
                elif time.monotonic() >= heartbeat:
                    self.wfile.write(b": alive\n\n")
                    heartbeat = time.monotonic()+5
                self.wfile.flush()
                if data["state"] in FINAL:
                    break
                self.server.stopping.wait(.15)
        finally:
            self.server.streams.release()

    def _discard_rejected_body(self):
        # Windows can reset a connection closed with unread data before a
        # client sees the rejection. Never parse or store a rejected body.
        sizes = self.headers.get_all("Content-Length", [])
        if (self.command != "POST" or self._body_read or len(sizes) != 1
                or "Transfer-Encoding" in self.headers or "Expect" in self.headers
                or not re.fullmatch(r"[0-9]{1,5}", sizes[0])):
            return
        remaining = min(int(sizes[0]), 65536)
        deadline = time.monotonic() + .2
        try:
            while remaining:
                wait = deadline - time.monotonic()
                if wait <= 0:
                    break
                self.connection.settimeout(wait)
                part = self.rfile.read1(min(remaining, 8192))
                if not part:
                    break
                remaining -= len(part)
        except OSError:
            pass
        finally:
            self.connection.settimeout(self.timeout)

    def _handle(self):
        self._body_read = False
        self.rid = uid()
        try:
            self._route()
        except ApiError as exc:
            self._discard_rejected_body()
            self._error(exc.status, exc.code)
        except (OSError, TimeoutError):
            pass
        except sqlite3.Error:
            self._error(503, "storage_unavailable")
        except Exception:
            self._error(500, "internal_error")

    do_GET = do_POST = do_OPTIONS = _handle


class Listener:
    def __init__(self, hub, port):
        self.httpd = _Server((HOST, port), Handler)
        self.port = self.httpd.server_address[1]
        self.httpd.hub = hub
        self.httpd.slots = BoundedSemaphore(32)
        self.httpd.streams = BoundedSemaphore(12)
        self.stopping = self.httpd.stopping = Event()
        self.worker = Thread(target=self._work, daemon=True)
        self.http = Thread(target=self.httpd.serve_forever, args=(.05,), daemon=True)
        try:
            hub.set_online(True)
            self.worker.start()
            self.http.start()
        except Exception:
            self.stopping.set()
            self.httpd.server_close()
            raise

    def _work(self):
        while not self.stopping.wait(.1):
            try:
                self.httpd.hub.tick()
            except sqlite3.Error:
                self.stopping.wait(1)

    def close(self):
        if self.stopping.is_set():
            return
        self.stopping.set()
        self.httpd.shutdown()
        self.httpd.server_close()
        self.worker.join(timeout=1)
        self.httpd.hub.set_online(False)

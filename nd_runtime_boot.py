# SPDX-License-Identifier: GPL-3.0-or-later
"""Fixed bootstrap for embedded Python. Never installed into ComfyUI."""
BOOT = r'''
import os, sys, threading, runpy, time
sys.argv = sys.argv[1:]

def _nd_install():
    # Claim the launcher's pipe synchronously. Manager startup helpers must
    # never inherit it as stdin. os.dup returns non-inheritable descriptors.
    stream = os.fdopen(os.dup(0), "rb", buffering=0)
    out = os.dup(1)
    with open(os.devnull, "rb") as null:
        os.dup2(null.fileno(), 0)

    def send(message):
        os.write(out, ("\nND_CONTROL " + message + "\n").encode("ascii"))

    def request(server, ticket, deadline):
        try:
            queue = server.prompt_queue
            with queue.mutex:
                if queue.currently_running or queue.queue or queue.get_tasks_remaining() != 0:
                    send(ticket + " queue_busy")
                    return
                if time.monotonic_ns() >= deadline:
                    send(ticket + " expired")
                    return
                send(ticket + " accepted")
                raise KeyboardInterrupt
        except Exception:
            send(ticket + " unsupported_shutdown")

    def watch():
        with stream:
            try:
                # No stop is authorized before the server is initialized.
                while True:
                    server = getattr(sys.modules.get("__main__"), "prompt_server", None)
                    if server is not None:
                        break
                    time.sleep(.05)
                send("listening")
                while True:
                    line = stream.readline(96)
                    if not line:
                        return
                    parts = line.split()
                    if len(parts) != 3 or parts[0] != b"ND_STOP" or not line.endswith(b"\n"):
                        continue
                    token, expires = parts[1:]
                    if (len(token) != 32 or any(c not in b"0123456789abcdef" for c in token)
                            or not expires.isdigit() or len(expires) > 20):
                        continue
                    ticket = token.decode("ascii")
                    send(ticket + " received")
                    server.loop.call_soon_threadsafe(request, server, ticket, int(expires))
            finally:
                try:
                    send("closed")
                except OSError:
                    pass

    threading.Thread(target=watch, name="nd-shutdown", daemon=True).start()

_nd_install()
runpy.run_path(sys.argv[0], run_name="__main__")
'''


def controlled_args(argv):
    return [argv[0], "-c", BOOT, *argv[1:]]

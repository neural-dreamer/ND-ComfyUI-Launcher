# SPDX-License-Identifier: GPL-3.0-or-later
"""Local runtime command contract. No client-supplied programs, paths or argv."""
from dataclasses import dataclass
import re

ACTIONS = ("connect", "start", "stop", "restart")
RIGHTS = {op: "runtime."+op for op in ACTIONS}
LABELS = {"connect": "Проверить подключение", "start": "Запустить ComfyUI",
          "stop": "Остановить ComfyUI", "restart": "Перезапустить ComfyUI"}
FINAL = {"ready", "external", "stopped", "failed", "interrupted"}
ID = dict(type="string", pattern="^[0-9a-f]{32}$")
PROFILE = dict(type="string", maxLength=48,
               pattern="^(?:Стандарт|Экономия VRAM|Максимум скорости|Видео и большие модели|Только CPU|custom|profile-[0-9a-f]{16})$")
PREVIEWS = ("auto", "latent2rgb", "taesd", "none")
RESERVE = (0, 512, 1024, 1536, 2048, 3072, 4096, 6144, 8192)


def contract(op):
    fields = {}
    if op == "start":
        fields.update(profile=PROFILE, preview=dict(type="string", enum=list(PREVIEWS)),
                      reserve_vram_mib=dict(type="integer", enum=list(RESERVE)))
    elif op in ("stop", "restart"):
        fields["process_id"] = ID
    required = ["process_id"] if "process_id" in fields else []
    return dict(type="object", properties=fields, required=required, additionalProperties=False)


def valid(op, args):
    spec = contract(op)
    if not isinstance(args, dict) or not set(spec["required"]) <= args.keys() <= spec["properties"].keys():
        return False
    for name, value in args.items():
        field = spec["properties"][name]
        if type(value) is not (int if field["type"] == "integer" else str):
            return False
        if "enum" in field and value not in field["enum"]:
            return False
        if "pattern" in field and not re.fullmatch(field["pattern"], value):
            return False
    return True


@dataclass(frozen=True)
class Launch:
    profile: str
    port: int
    argv: tuple
    options: dict


def setup(db):
    db.execute("""CREATE TABLE IF NOT EXISTS controls(
        client TEXT, rid TEXT, operation TEXT, instance TEXT, fingerprint TEXT,
        state TEXT, reason TEXT, process_id TEXT, profile TEXT, port INTEGER,
        PRIMARY KEY(client,rid))""")


def interrupt(db, client):
    db.execute("""UPDATE controls SET state='interrupted',reason='access_or_instance_changed'
               WHERE state IN ('queued','checking','starting','stopping')
               AND (? IS NULL OR client=?)""", (client, client))


def receipt(hub, client, rid):
    row = hub.db.execute("SELECT * FROM controls WHERE client=? AND rid=?", (client,rid)).fetchone()
    if row:
        return dict(**hub.snapshot.identity(), request_id=rid, operation=row["operation"],
                    origin_instance_id=row["instance"], state=row["state"], reason=row["reason"],
                    process_id=row["process_id"], profile=row["profile"], port=row["port"])


def submit(hub, client, rid, op, params):
    # Executed inside the same transaction as the idempotency record.
    busy = hub.db.execute("SELECT 1 FROM controls WHERE state IN ('queued','checking','starting','stopping')").fetchone()
    state, reason = ("failed", "busy") if busy else ("queued", None)
    snap = hub.snapshot
    hub.db.execute("INSERT INTO controls VALUES(?,?,?,?,?,?,?,NULL,NULL,NULL)",
                   (client,rid,op,snap.target.instance_id,snap.fingerprint,state,reason))
    hub.db.execute("UPDATE requests SET job='control' WHERE client=? AND rid=?", (client,rid))
    hub._audit(client,rid,op,params,reason or state)
    return (200 if busy else 202), receipt(hub,client,rid)

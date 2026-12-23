# SPDX-License-Identifier: GPL-3.0-or-later
"""Local, owner-confirmed MCP config edits. No commands are read from client settings."""
from dataclasses import dataclass, replace
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
import uuid

try:
    import tomllib
except ImportError:  # Python 3.10
    import tomli as tomllib

import nd_mcp_profile as profiles


@dataclass(frozen=True)
class App:
    title: str
    kind: str = "json"
    executable: str = ""


APPS = {
    "codex": App("Codex", "toml", "codex"),
    "desktop": App("Claude Desktop", "json", "Claude"),
    "code": App("Claude Code", "json", "claude"),
    "build": App("Grok Build", "json", "grok"),
    "bot": App("Grok Bot", "guide"),
    "generic": App("Другой MCP-клиент", "export"),
    "rest": App("Приложение с REST API", "rest"),
    "custom": App("Пользовательская конфигурация"),
}


@dataclass(frozen=True)
class Link:
    app: str
    path: str = ""
    kind: str = "json"
    section: str = "mcpServers"
    # Digest of our own most recently written entry. An existing manual entry is never owned.
    receipt: str = ""


def default_link(app):
    home = Path.home()
    env = os.environ
    config = Path(env.get("CODEX_HOME") or home/".codex")/"config.toml"
    locations = {
        "codex": config,
        "desktop": Path(env.get("APPDATA") or home/"AppData"/"Roaming")/"Claude"/"claude_desktop_config.json",
        "code": Path(env["CLAUDE_CONFIG_DIR"])/".claude.json" if env.get("CLAUDE_CONFIG_DIR") else home/".claude.json",
        "build": home/".cursor"/"mcp.json",
    }
    kind = APPS[app].kind
    path = str(locations[app].absolute()) if app in locations else ""
    return Link(app, path, kind, "mcp_servers" if kind == "toml" else "mcpServers")


def installed(app):
    exe = APPS[app].executable
    if app == "desktop":
        return any((Path(os.environ[k])/"AnthropicClaude"/"claude.exe").is_file()
                   for k in ("LOCALAPPDATA", "ProgramFiles") if k in os.environ)
    return bool(exe and shutil.which(exe))


def server_name(profile):
    return "nd_launcher_" + profile.split("-")[1][:8]


def entry(profile, link):
    command, *args = profiles.command(profile)
    result = dict(command=command, args=args)
    if link.kind == "toml":
        result["startup_timeout_sec"] = 30
    if link.app in ("code", "build"):
        result["type"] = "stdio"
    return result


def export(profile, link):
    if not re.fullmatch(r"[a-zA-Z_][\w-]{0,63}", link.section, re.ASCII):
        raise ValueError("section")
    name = server_name(profile)
    data = entry(profile, link)
    if link.kind == "toml":
        return f"[{link.section}.{name}]\n" + "".join(
            f"{k} = {json.dumps(v, ensure_ascii=False)}\n" for k, v in data.items())
    return json.dumps({link.section: {name: data}}, ensure_ascii=False, indent=2)


def _unique(pairs):
    result = dict(pairs)
    if len(pairs) != len(result):
        raise ValueError("duplicate key")
    return result


def _invalid(_):
    raise ValueError("invalid number")


def parse(text, kind):
    if kind == "toml":
        return tomllib.loads(text)
    if kind != "json":
        raise ValueError("format")
    value = json.loads(text, object_pairs_hook=_unique, parse_constant=_invalid)
    if not isinstance(value, dict):
        raise ValueError("not an object")
    return value


def _members(text, start):
    """Find exact object member spans so unrelated JSON survives byte-for-byte."""
    decoder = json.JSONDecoder()
    def skip(pos):
        return re.compile(r"\s*").match(text, pos).end()
    pos = skip(start)
    if text[pos] != "{":
        raise ValueError("object expected")
    pos = skip(pos + 1)
    rows = {}
    comma = None
    while text[pos] != "}":
        key, end = decoder.raw_decode(text, pos)
        value = skip(skip(end) + 1)
        _, stop = decoder.raw_decode(text, value)
        rows[key] = (comma, pos, value, stop)
        pos = skip(stop)
        if text[pos] == "}":
            break
        comma, pos = pos, skip(pos + 1)
    return rows, pos


def _json_edit(text, section, name, data):
    rows, end = _members(text, 0)
    key = section
    if section in rows:
        rows, end = _members(text, rows[section][2])
        key = name
    else:
        data = {name: data}
    if key in rows:
        comma, start, value, stop = rows[key]
        if data is None:
            if comma is not None:
                start = comma
            elif len(rows) > 1:
                stop = text.index(",", stop) + 1
            return text[:start] + text[stop:]
        return text[:value] + json.dumps(data, ensure_ascii=False) + text[stop:]
    newline = "\r\n" if "\r\n" in text else "\n"
    pos = list(rows.values())[-1][3] if rows else end
    indent = "  " if key == section else "    "
    block = json.dumps({key:data}, ensure_ascii=False, indent=2)[2:-2]
    block = newline.join(indent + line[2:] for line in block.split("\n"))
    return text[:pos] + ("," if rows else "") + newline + block + newline + text[pos:]


def _toml_edit(text, section, name, old, block):
    newline = "\r\n" if "\r\n" in text else "\n"
    block = block.replace("\n", newline)
    if old is None:
        return text + (newline if text and not text.endswith("\n") else "") + block
    # Only contiguous launcher tables. Reject ambiguous quoted, inline or nested structures.
    headers = list(re.finditer(r"(?m)^[ \t]*\[[^\r\n]+?\][ \t]*(?:#[^\r\n]*)?\r?$", text))
    for i, match in enumerate(headers):
        if match.group().strip().split("#", 1)[0].strip() != f"[{section}.{name}]":
            continue
        end = headers[i+1].start() if i+1 < len(headers) else len(text)
        chunk = text[match.start():end]
        chunk = re.sub(r"(?m)(?:^[ \t]*(?:#[^\r\n]*)?\r?\n)+\Z", "", chunk)
        if tomllib.loads(chunk) == {section:{name:old}}:
            return text[:match.start()] + block + text[match.start()+len(chunk):]
    raise ValueError("unsupported table")


def _digest(value):
    return sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()


def _read(path):
    if path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction()):
        raise ValueError("link")
    try:
        with path.open("rb") as stream:
            raw = stream.read(4*1024*1024+1)
    except FileNotFoundError:
        return None
    if len(raw) > 4*1024*1024:
        raise ValueError("size")
    return raw


@dataclass(frozen=True)
class Change:
    link: Link
    original: bytes | None
    updated: bytes
    state: str
    changed: tuple
    result: Link


def related_entries(profile,link,original):
    if not original or link.app!="codex":
        return []
    group=parse(original.decode("utf-8-sig"),link.kind).get(link.section,{})
    return sorted(k for k,v in group.items() if k!=server_name(profile)
                  and re.fullmatch(r"nd_launcher_[a-f0-9]{8}",k) and isinstance(v,dict))


def prepare(profile, link, remove=False):
    """Prepare a side-effect-free preview. Re-read the target before commit."""
    path = Path(link.path)
    if not path.is_absolute() or path.suffix.lower() != "." + link.kind or link.kind not in ("json","toml"):
        raise ValueError("path")
    block = export(profile, link)
    name = server_name(profile)
    original = _read(path)
    initial = b"{}" if link.kind == "json" else b""
    raw = original if original is not None else initial
    bom = b"\xef\xbb\xbf" if raw.startswith(b"\xef\xbb\xbf") else b""
    text = raw[len(bom):].decode("utf8")
    expected = parse(text, link.kind)
    group = expected.setdefault(link.section, {})
    if not isinstance(group, dict):
        raise ValueError("group")
    old = group.get(name)
    if name in group and not isinstance(old, dict):
        raise ValueError("entry")
    if old is not None and isinstance(old.get("args"),list):
        args = old["args"]
        if "--profile" in args and args[args.index("--profile")+1:][:1] != [profile]:
            raise ValueError("unowned")
    desired = entry(profile, link)
    changed = tuple(k for k in sorted(set(old or {}) | set(desired))
                    if k not in (old or {}) or k not in desired or _digest(old[k]) != _digest(desired[k]))
    if old is not None and not link.receipt:
        if not changed and not remove:
            return Change(link, original, raw, "manual", (), link)
        raise ValueError("unowned")
    if remove and not link.receipt:
        raise ValueError("unowned")
    if old is not None and not changed and not remove:
        return Change(link, original, raw, "current", (), link)
    if remove and old is None:
        return Change(link, original, raw, "absent", (), replace(link,receipt=""))
    if old is None:
        state = "repair" if link.receipt else "add"
    else:
        state = "edited" if _digest(old) != link.receipt else "update"
    if remove:
        del group[name]
        desired, block = None, ""
    else:
        group[name] = desired
    if link.kind == "toml":
        edited = _toml_edit(text, link.section, name, old, block)
        if not group and not re.search(r"(?m)^\s*\["+re.escape(link.section)+r"\]", edited):
            expected.pop(link.section)
    else:
        edited = _json_edit(text, link.section, name, desired)
    if len(bom)+len(edited.encode("utf8")) > 4*1024*1024 or _digest(parse(edited, link.kind)) != _digest(expected):
        raise ValueError("unsafe edit")
    result = replace(link, receipt="" if remove else _digest(desired))
    return Change(link, original, bom+edited.encode("utf8"), state, changed if old is not None else (), result)


def _atomic(path, data, before):
    tmp = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
    try:
        with tmp:
            tmp.write(data)
            tmp.flush()
            os.fsync(tmp.fileno())
        if _read(path) != before:
            raise ValueError("conflict")
        os.replace(tmp.name, path)
    finally:
        Path(tmp.name).unlink(missing_ok=True)


def apply(change, remember):
    """Commit only the previewed bytes. Retain the backup on rollback."""
    path = Path(change.link.path)
    if _read(path) != change.original:
        raise ValueError("conflict")
    if change.original == change.updated or change.state == "absent":
        remember(change.result)
        return None
    path.parent.mkdir(parents=True, exist_ok=True)
    backup = None
    if change.original is not None:
        backup = path.with_name(path.name + ".nd-" + uuid.uuid4().hex[:12] + ".bak")
        with backup.open("xb") as stream:
            stream.write(change.original)
            stream.flush()
            os.fsync(stream.fileno())
    _atomic(path, change.updated, change.original)
    try:
        if _read(path) != change.updated:
            raise ValueError("conflict")
        remember(change.result)
    except Exception:
        if _read(path) == change.updated:
            if change.original is None:
                path.unlink()
            else:
                _atomic(path, change.original, change.updated)
        raise
    return backup

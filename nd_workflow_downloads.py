# SPDX-License-Identifier: GPL-3.0-or-later
"""Source selection for the local workflow installer. Never fetch links during analysis."""
from pathlib import PureWindowsPath
import re
from urllib.parse import parse_qsl, unquote, urlencode, urlsplit

from nd_browser import red_url
from nd_wfinstall import MODEL_DIRS, MODEL_EXT

FOLDERS = (*MODEL_DIRS, "veda", "diffusers", "ipadapter", "grounding-dino", "clipseg")
ACTIVE = ("required", "enabled")


def inspect_link(value):
    """Return canonical URL, 'file'/'page', and the remote basename if known."""
    if not isinstance(value, str) or len(value) > 4096 or re.search(r'[\x00-\x1f\\]', value):
        return None
    value = value.strip().replace("https://hf.co/", "https://huggingface.co/", 1)
    if not red_url(value) or "@" in urlsplit(value).netloc:
        return None
    u = urlsplit(value)
    host = u.hostname.removeprefix("www.")
    path = unquote(u.path)
    if any(part in (".", "..") for part in path.split("/")) or re.search(r'[\x00-\x1f\\]', path):
        return None
    link = u._replace(fragment="", query="").geturl()
    if host in ("civitai.com", "civitai.red"):
        if re.fullmatch(r"/api/download/models/[0-9]+/?", path):
            # Variant parameters can identify a different file. Reject private
            # tokens and unknown options instead of falling back to the default.
            params = parse_qsl(u.query, keep_blank_values=True)
            if (len(params) != len(dict(params)) or u.query and not params or
                    any(k not in ("type","format","size","fp") or not re.fullmatch(r"[A-Za-z0-9 ._-]{1,48}",v)
                        for k,v in params)):
                return None
            return link + ("?"+urlencode(sorted(params)) if params else ""), "file", None
        if re.match(r"/models/[0-9]+(?:/|$)", path):
            version = re.search(r"(?:^|&)modelVersionId=(\d+)(?:&|$)",u.query)
            return link + ("?modelVersionId="+version[1] if version else ""), "page", None
        return None
    if host == "huggingface.co":
        link = link.replace("/blob/", "/resolve/", 1)
        plain = path.replace("/blob/", "/resolve/", 1)
        direct = re.fullmatch(r"/(?:datasets/)?[\w.-]+/[\w.-]+/resolve/[^/]+/.+", plain)
    else:
        direct = re.fullmatch(r"/models/[\w.-]+/[\w.-]+/resolve/[^/]+/.+", path)
    if direct and path.lower().endswith(MODEL_EXT):
        return link.replace(" ", "%20"), "file", path.rsplit("/", 1)[1]
    return link, "page", None


def attach_sources(rows):
    """Keep alternative locations as hints, never as an automatic URL."""
    by_name = {}
    for row in rows:
        by_name.setdefault(PureWindowsPath(row["name"]).name.casefold(), []).append(row)
    for candidates in by_name.values():
        hints = [(m.get("folder"), s) for m in candidates for s in m.get("sources", ())]
        for row in candidates:
            if row["name"] == "(unresolved)":
                continue
            for folder, source in hints:
                if len(row["sources"]) >= 32:
                    break
                if folder and row["folder"] and folder != row["folder"]:
                    continue
                if not any(s["url"] == source["url"] for s in row["sources"]):
                    row["sources"].append(dict(source, hint=True))
    return rows


def options(row):
    """Group URLs without losing source-specific size or checksum."""
    choices = {}
    for source in row.get("sources", []):
        key = source["url"], source.get("size"), source.get("sha256")
        choices.setdefault(key, source)
    return list(choices.values())


def valid_target(row):
    from nd_resolution import safe_name
    return (row.get("folder") in FOLDERS and safe_name(row["name"])
            and row["name"].lower().endswith(MODEL_EXT))


def reason(row, state):
    if row.get("_sent"):
        return "sent"
    if not valid_target(row):
        return "page" if any(s["kind"]=="page" for s in row.get("sources",())) else "target"
    if state.get("pending"):
        return "pending"
    if state["status"] != "missing" or state.get("unavailable"):
        if not row.get("_destination"):
            return "destination" if state["status"] == "unavailable" or state.get("unavailable") else "existing"
    if row.get("_chosen"):
        return None
    choices = options(row)
    direct = [s for s in choices if s["kind"] == "file"]
    if not direct:
        return "page" if choices else "url"
    if len(direct) != 1:
        return "choose"
    item = direct[0]
    if item.get("remote") and PureWindowsPath(row["name"]).name.casefold() != item["remote"].casefold():
        return "rename"
    return None


def selected(row):
    if row.get("_chosen"):
        return row["_chosen"]
    return next((s for s in options(row) if s["kind"] == "file"), None)


def automatic(row, state):
    if row["role"] not in ACTIVE or reason(row, state) or state["status"] != "missing":
        return False
    item = selected(row)
    return bool(item and not item.get("hint") and item["origin"] in ("loader", "proxy")
                and item.get("remote") and len(options(row)) == 1 and not row.get("_chosen"))


def prepare(row):
    if reason(row, row["resolution"]):
        raise ValueError("selection")
    source = selected(row)
    check = inspect_link(source.get("url")) if source else None
    if not check or check[1] != "file":
        raise ValueError("source")
    return dict(name=row["name"], folder=row["folder"], url=check[0], size=source.get("size"),
                sha256=source.get("sha256"), destination=row.get("_destination"),
                replace=bool(row.get("_replace")), source=row.get("source"))

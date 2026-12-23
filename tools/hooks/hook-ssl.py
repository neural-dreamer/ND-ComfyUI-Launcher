# SPDX-License-Identifier: GPL-3.0-or-later
"""Preserve the optional distrust list required by the build interpreter."""
from pathlib import Path
import ssl

source = Path(ssl.__file__)
policy = source.with_name("codex-rejected-cas.pem")
datas = []
if source.suffix == ".py" and policy.name in source.read_text(encoding="utf-8"):
    if not policy.is_file():
        raise FileNotFoundError("Missing TLS policy required by this Python runtime")
    datas.append((str(policy), "."))

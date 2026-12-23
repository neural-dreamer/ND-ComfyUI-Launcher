# SPDX-License-Identifier: GPL-3.0-or-later
"""Bind model selectors without changing text, arbitrary enums or the files."""
import os
from nd_graphs import require
from nd_resolution import safe_name


def selector(value, choices=None):
    """Keep the server's exact spelling. Only separator differences are equivalent."""
    if not isinstance(value,str) or not ("/" in value or "\\" in value):
        return value
    require(safe_name(value),"unsafe_model")
    path=value.replace("\\","/")
    if choices is None:
        return path.replace("/",os.sep)
    if value in choices:
        return value
    hits={s for s in choices if isinstance(s,str) and s.replace("\\","/")==path}
    require(len(hits)<=1,"model_ambiguous")
    return next(iter(hits),value)


def bind_widgets(node, schemas, index=None):
    """Only known model widgets in a new node or the explicitly edited slot."""
    from nd_user_graph import NODES, MODELS
    from nd_parameters import unpack
    kind=node["type"]
    if kind not in NODES:
        return
    values=node["widgets_values"]
    for i,name in enumerate(NODES[kind][2].split()):
        if name not in MODELS or i>=len(values) or index not in (None,i):
            continue
        value=values[i]
        if not isinstance(value,str) or not ("/" in value or "\\" in value):
            continue
        spec=None
        info=(schemas() or {}).get(kind,{}) if schemas else {}
        fields=info.get("input",{})
        for group in ("required","optional"):
            if name in fields.get(group,{}):
                spec=fields[group][name]
                break
        t,_,choices=unpack(spec)
        if t=="enum" and choices:
            values[i]=selector(value,choices)
            require(values[i] in choices,"model_choice_missing")
        else:
            values[i]=selector(value)


def typed_value(value, spec):
    """ComfyUI validates FLOAT literals as floats before recording the prompt."""
    if spec and spec[0]=="FLOAT" and type(value) is int:
        require(abs(value)<=2**53,"invalid_number")
        return float(value)
    return value

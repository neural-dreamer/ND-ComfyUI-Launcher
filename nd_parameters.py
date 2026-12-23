# SPDX-License-Identifier: GPL-3.0-or-later
"""Read-only parameter binding. A preview never grants access or modifies the editor."""
import copy
import json
import math
import re
from collections import defaultdict

import psutil
import requests

from nd_graph_view import Invalid, label, mapping, seq, chunks
from nd_graphs import Refused

MISSING=object()
TYPES={"INT":"integer","FLOAT":"number","BOOLEAN":"boolean","STRING":"string","COMBO":"enum"}
NUMERIC=(int,float)


def schemas(snap):
    from nd_generation import LiveServer
    if snap.state!="ready":
        return None
    server=LiveServer(snap,lambda:None)
    try:
        data=server.request("/object_info")
        return data if isinstance(data,dict) else None
    except (Refused,psutil.Error,OSError,requests.RequestException,ValueError):
        return None
    finally:
        server.http.close()


def scalar(value):
    return type(value) in (str,bool,int,float) and (type(value)!=float or math.isfinite(value))


def matches(kind,value,options):
    if kind=="integer":
        return type(value)==int
    if kind=="number":
        return type(value) in NUMERIC and math.isfinite(value)
    if kind=="boolean":
        return type(value)==bool
    if kind=="string":
        return type(value)==str
    return kind=="enum" and any(type(value)==type(v) and value==v for v in options)


def unpack(spec):
    spec=seq(spec)
    raw=spec[0] if spec else None
    opts=mapping(spec[1]) if len(spec)>1 else {}
    values=raw if isinstance(raw,list) else seq(opts.get("options"))
    kind="enum" if isinstance(raw,list) else TYPES.get(label(raw),"opaque")
    return kind,opts,values


def pointer(obj,path):
    for part in path:
        if isinstance(obj,dict) and isinstance(part,str):
            obj=obj.get(part,MISSING)
        elif isinstance(obj,list) and type(part)==int and 0<=part<len(obj):
            obj=obj[part]
        else:
            return MISSING
    return obj


def decoded(value):
    if isinstance(value,str) and value.lstrip().startswith(("{","[")):
        try:
            return json.loads(value)
        except (ValueError,RecursionError):
            pass
    return value


def dimensions(state):
    ratio=state.get("ratio","custom")
    raw=state.get("custom","") if ratio=="custom" else ratio
    parts=re.split(r"[:/x×]",str(raw).strip().lower().replace(",","."))
    if len(parts)>2 or not all(re.fullmatch(r"\s*\d{1,8}(?:\.\d{1,8})?\s*",p) and float(p)>0 for p in parts):
        return None
    r=float(parts[0])/(float(parts[1]) if len(parts)>1 else 1)
    method=state.get("method","long side")
    step=state.get("multiple",16)
    if step not in (8,16,32,64):
        return None
    if method=="megapixels":
        mp=state.get("mp",1)
        if type(mp) not in NUMERIC or not 0.01<=mp<=64:
            return None
        h=math.sqrt(mp*1024**2/r)
        w=h*r
    elif method in ("long side","short side"):
        use_long=method=="long side"
        size=state.get("long" if use_long else "short",1024)
        if type(size) not in NUMERIC or not 16<=size<=16384:
            return None
        w,h=(size,size/r) if (r>=1)==use_long else (size*r,size)
    else:
        return None
    return [step*max(1,math.floor(x/step+0.5)) for x in (w,h)]


def components(kind,name,value,opts,prop):
    # Descriptors are data, never Python, JavaScript, paths on disk or expressions.
    if kind=="NDResolution" and name=="state":
        dims=dimensions(value) if isinstance(value,dict) else None
        if dims:
            for field,v in zip(("width","height"),dims):
                yield field,["custom"],v,"integer",dict(min=16,max=16384,multipleOf=value.get("multiple",16)),[]
            yield "ratio",["ratio"],value.get("ratio"),"string",{},[]
        return
    if kind=="NDValueSlider" and name=="state" and isinstance(value,dict):
        yield "value",["value"],value.get("value"),"integer" if value.get("integer") else "number",value,[]
        return
    if kind=="NDLoraStack" and name=="stack":
        for i,entry in enumerate(seq(value)):
            if i>=1024:
                raise Invalid("graph_too_large")
            for field,t in (("name","string"),("on","boolean"),("sm","number"),("sc","number")):
                yield f"stack.{i}.{field}",[i,field],mapping(entry).get(field),t,{},[]
        return
    fields=opts.get("nd_parameters",mapping(prop.get("nd_parameters")).get(name))
    for entry in seq(fields)[:128]:
        f=mapping(entry)
        key=label(f.get("name"))
        path=seq(f.get("path"))
        t,limits,choices=unpack([f.get("type"),f])
        if (key and len(key)<=192 and t!="opaque" and 0<len(path)<=12 and
                all(type(p)==int and 0<=p<100000 or isinstance(p,str) and label(p) for p in path)):
            yield key,path,pointer(value,path),t,limits,choices


def reason(row,code,options=()):
    row.update(status="unresolved",reason=code)
    if options:
        row["candidates"]=list(options)[:16]
    return row


class Resolver:
    def __init__(self,graph,doc,objects,live):
        self.g=graph
        self.objects=objects
        self.live=live
        self.bindings=defaultdict(list)
        uids=defaultdict(list)
        for key,raw in graph.raw.items():
            uid=label(mapping(mapping(raw.get("properties")).get("nd_ui_src")).get("uid"))
            if uid:
                uids[uid].append(key)
        ui=mapping(mapping(doc.get("extra")).get("nd_ui"))
        for w in seq(ui.get("widgets"))[:4096]:
            for slot in mapping(mapping(w).get("slots")).values():
                slot=mapping(slot)
                nodes=uids.get(label(slot.get("src")),[])
                name={"variantsel":"multi_variant","lorastack":"stack"}.get(label(slot.get("kind")),label(slot.get("name")))
                for key in nodes[:2]:
                    if name:
                        self.bindings[key,name].append(dict(id=label(w.get("id")),hidden=bool(w.get("hidden")),
                                                           ambiguous=len(nodes)>1))
        self.cache={}
        self.inactive={}
        try:
            from nd_dependencies import Routes,read_graph
            body=doc.get("prompt",doc) if graph.format=="api" else doc
            flat,index=read_graph(body)
            routes=Routes(flat,index["nodes"])
            roles=routes.classify(objects,index.get("uncertain",()))
            for node,role in roles.items():
                if role=="disabled":
                    path=node.replace(":","/") if graph.format=="ui" else node
                    self.inactive[path]=routes.gates.get(node)
        except (Refused,KeyError,ValueError,TypeError,IndexError,AttributeError,RecursionError):
            # Structure-only inspection can outlive a missing frontend adapter.
            pass

    def inputs(self,key):
        n=self.g.raw[key]
        kind=self.g.rows[key]["type"]
        sub=self.g.defs.get(kind)
        info=mapping((self.objects or {}).get(kind))
        spec=mapping(info.get("input"))
        schema={**mapping(spec.get("required")),**mapping(spec.get("optional"))}
        ports=seq((sub or n).get("inputs"))
        if sub:
            schema={label(p.get("name")):[p.get("type")] for p in ports}
            # Subgraph sockets may omit promoted widgets. Use the definition slot,
            # and the inner consumer schema for the actual enum and numeric bounds.
            for slot,dst,j in self.g.outputs[key]:
                if slot>=0 or -1-slot>=len(ports) or dst not in self.g.raw:
                    continue
                inner=self.g.raw[dst]
                sockets=seq(inner.get("inputs"))
                if not 0<=j<len(sockets):
                    continue
                port=ports[-1-slot]
                name=port.get("name")
                inputs=mapping(mapping((self.objects or {}).get(inner.get("type"))).get("input"))
                target=sockets[j].get("name")
                spec=mapping(inputs.get("required")).get(target) or mapping(inputs.get("optional")).get(target)
                if spec and unpack(spec)[0]==unpack(schema.get(name))[0]:
                    if schema[name]!=[port.get("type")] and schema[name]!=spec:
                        schema[name]=[None]
                    else:
                        schema[name]=spec
        return n,kind,sub,info,schema,ports

    def raw_fields(self,key):
        n,kind,sub,info,schema,ports=self.inputs(key)
        if self.g.rows[key]["kind"]=="group":
            return
        prop=mapping(n.get("properties"))
        vals=n.get("widgets_values")
        named={**mapping(vals),**mapping(n.get("widgets_values_named"))}
        widgets=seq(mapping(self.live.get("widgets")).get(key))
        converted=mapping(mapping(self.live.get("output")).get(key.replace("/",":")))
        native=mapping(converted.get("inputs")) if converted.get("class_type")==kind else {}
        by_name=defaultdict(list)
        for widget in widgets:
            by_name[label(mapping(widget).get("name"))].append(widget)
        sockets=defaultdict(list)
        for i,p in enumerate(ports):
            sockets[label(mapping(p).get("name"))].append(i)
        known=bool(info or sub)
        if not schema and known and mapping(info.get("input")).get("hidden"):
            yield dict(node=key,parameter="",status="unresolved",reason="hidden_input")
            return
        if not schema and not known:
            for name in list(named)+list(by_name)+list(sockets):
                if name:
                    schema[name]=[None]
        if not schema:
            if not known or seq(vals):
                yield dict(node=key,parameter="",status="unresolved",reason=(
                    "opaque_widget" if known else "server_unavailable" if self.objects is None else "missing_node"))
            return
        ordered=[]
        for name,spec in schema.items():
            t,opt,_=unpack(spec)
            described=opt.get("nd_parameters") or mapping(prop.get("nd_parameters")).get(name)
            if (t!="opaque" or described) and not opt.get("forceInput") and not opt.get("hidden"):
                ordered.append(name)
                if opt.get("control_after_generate"):
                    ordered.append(None)
        positional=bool(ordered) and len(ordered)==len(seq(vals))
        position={k:i for i,k in enumerate(ordered)}
        for name,spec in schema.items():
            if not label(name) or len(name)>192:
                continue
            t,opts,choices=unpack(spec)
            row=dict(node=key,parameter=name,input=name,type=t,status="resolved")
            if len(sockets[name])>1 or len(by_name[name])>1:
                yield reason(row,"ambiguous_widget",[f"{key}.{name}#{i}" for i in range(max(len(sockets[name]),len(by_name[name])))])
                continue
            slot=sockets[name][0] if sockets[name] else None
            port=mapping(ports[slot]) if slot is not None else {}
            if label(port.get("label")):
                row["label"]=label(port["label"])
            if name=="multi_variant" and kind=="NDVariantPreviewSelector":
                row.update(label=label(prop.get("nd_toggle_label")) or "4-Variants",counts=[1,4])
            widget=mapping(by_name[name][0]) if by_name[name] else {}
            if (opts.get("hidden") or widget.get("hidden") or widget.get("type")=="hidden"):
                row["hidden"]=True
            if slot is not None and (key,slot) in self.g.inputs:
                row["sources"]=self.g.origin(key,slot)
                row["_sink"]=(t,opts,choices)
                yield row
                continue
            v=MISSING
            if name in native and not (isinstance(native[name],list) and len(native[name])==2 and
                                       isinstance(native[name][0],str) and type(native[name][1])==int):
                v=native[name]
                row["via"]="editor"
            elif scalar(widget.get("value")):
                v=widget["value"]
                row["via"]="live_widget"
            elif name in named:
                if positional and name in position and named[name]!=vals[position[name]]:
                    yield reason(row,"ambiguous_widget",["named",f"widgets_values.{position[name]}"])
                    continue
                v=named[name]
                row["via"]="named"
            elif positional and name in position:
                v=vals[position[name]]
                row["via"]="ordered"
            elif (not seq(vals) or self.g.format=="api") and "default" in opts and not opts.get("forceInput"):
                v=opts["default"]
                row["via"]="default"
            if not known:
                yield reason(row,"server_unavailable" if self.objects is None else "missing_node")
                continue
            if v is MISSING:
                if (t=="opaque" and slot is None and not widget and name not in named and
                        name in mapping(mapping(info.get("input")).get("optional"))):
                    continue
                if t!="opaque" and seq(vals) and name in position:
                    yield reason(row,"ambiguous_widget",[f"widgets_values.{i}" for i in range(min(16,len(vals)))])
                else:
                    yield reason(row,"connection_required" if opts.get("forceInput") or port and not port.get("widget") and t=="opaque" else "opaque_widget")
                continue
            state=decoded(v)
            parts=list(components(kind,name,state,opts,prop))
            if parts:
                for field,path,current,typ,lim,enum in parts:
                    yield dict(row,parameter=field,path=path,type=typ,_value=current,_opts=lim,_choices=enum,_state=state)
            elif (isinstance(state,(dict,list)) or t=="opaque" or (t=="enum" and not choices and not sub)
                  or "nd_parameters" in opts or name in mapping(prop.get("nd_parameters"))):
                yield reason(row,"opaque_widget")
            else:
                yield dict(row,_value=v,_opts=opts,_choices=choices)

    def fields(self,key):
        if key not in self.cache:
            self.cache[key]=list(self.raw_fields(key))
        return self.cache[key]

    def source(self,row):
        if "sources" not in row:
            return row
        route=row["sources"]
        if not route or len(route)>=32 or "duplicate_input" in self.g.warnings or "cycle" in self.g.warnings:
            return reason(row,"ambiguous_link")
        end=route[-1]
        key=end["node"]
        packed=""
        visited=set()
        # Follow explicit ND bundle field names. The params output itself is
        # never presumed to be its first member.
        while key in self.g.rows and self.g.rows[key]["type"] in ("NDUnpack","NDPack"):
            if key in visited or len(route)>=32:
                return reason(row,"ambiguous_link")
            visited.add(key)
            n=self.g.raw[key]
            values=seq(n.get("widgets_values"))
            binding=seq(decoded(values[0])) if values else []
            if self.g.rows[key]["type"]=="NDUnpack":
                if not 0<=end["slot"]<len(binding) or packed:
                    return reason(row,"ambiguous_source")
                packed=label(binding[end["slot"]])
                if not packed:
                    return reason(row,"ambiguous_source")
                slot=0
            else:
                ports=[mapping(p).get("slot") for p in binding if packed and mapping(p).get("name")==packed]
                slots=[i for i,p in enumerate(seq(n.get("inputs"))) if mapping(p).get("name") in ports]
                if len(slots)!=1:
                    return reason(row,"ambiguous_source")
                slot=slots[0]
                packed=""
            more=self.g.origin(key,slot)
            if not more:
                return reason(row,"source_unresolved")
            route=route+more
            end=more[-1]
            key=end["node"]
        if key not in self.g.rows:
            return reason(row,"missing_source")
        if self.g.rows[key]["type"] in ("Reroute","Reroute (rgthree)"):
            return reason(row,"ambiguous_link")
        fields=[x for x in self.fields(key) if "sources" not in x and x.get("status")=="resolved"]
        same=[]
        if end["slot"]<0 and self.g.rows[key]["kind"]=="subgraph":
            ports=self.inputs(key)[-1]
            i=-end["slot"]-1
            fields=[x for x in fields if i<len(ports) and x["input"]==ports[i].get("name")]
        elif packed:
            fields=[x for x in fields if x["parameter"]==packed]
        else:
            outputs=seq(self.g.raw[key].get("outputs"))
            out=outputs[end["slot"]] if 0<=end["slot"]<len(outputs) else {}
            field=label(mapping(out).get("name"))
            same=[x for x in fields if field and x["parameter"]==field]
            if same:
                fields=same
        if len(fields)!=1:
            return reason(row,"ambiguous_source" if fields else "source_unresolved",
                          [dict(node=key,parameter=x["parameter"]) for x in fields[:16]])
        f=fields[0]
        if self.g.rows[key]["kind"]!="subgraph" and self.g.rows[key]["type"] not in ("NDResolution","NDVariantPreviewSelector","NDValueSlider"):
            output_types=seq(mapping((self.objects or {}).get(self.g.rows[key]["type"])).get("output"))
            if len(output_types)>1 and not packed and not same:
                return reason(row,"ambiguous_source",[dict(node=key,parameter=f["parameter"])])
        if row["type"]!="opaque" and row["type"]!=f["type"] and not (row["type"]=="number" and f["type"]=="integer"):
            return reason(row,"incompatible_source")
        return dict(f,source=dict(node=key,parameter=f["parameter"]),node=row["node"],
                    _sink=row["_sink"],hidden=bool(row.get("hidden") or f.get("hidden")),
                    parameter=row["parameter"],sources=route)

    def describe(self,key):
        fields=self.fields(key)
        for field in fields:
            row=self.source(field.copy())
            actual=row.get("source",row)
            source=actual["node"]
            name=actual["parameter"]
            aliases=self.bindings.get((source,name)) or self.bindings.get((source,row.get("input")))
            if aliases:
                row["nd_ui"]=[x["id"] for x in aliases[:16]]
                if all(x["hidden"] for x in aliases):
                    row["hidden"]=True
                if any(x["ambiguous"] for x in aliases):
                    reason(row,"ambiguous_nd_ui",row["nd_ui"])
            inactive=next((k for n in (key,source) for k in self.g.parents(self.g.rows[n])+[n]
                           if k in self.inactive or self.g.rows[k].get("mode") in (2,4)),None)
            if inactive:
                if self.inactive.get(inactive):
                    row["gate"]=self.inactive[inactive]
                row.update(inactive=True)
                reason(row,"inactive_branch")
            if row.get("hidden"):
                reason(row,"hidden_widget")
            if self.objects is not None and self.g.rows[key]["kind"]=="node" and self.g.rows[key]["type"] not in self.objects:
                reason(row,"missing_node")
            yield row

def validate(row,value):
    kind=row["type"]
    if not matches(kind,value,row.get("_choices",[])):
        raise Invalid("invalid_choice" if kind=="enum" else "invalid_type")
    opts=row.get("_opts",{})
    if kind in ("integer","number"):
        if ((type(opts.get("min")) in NUMERIC and value<opts["min"]) or
            (type(opts.get("max")) in NUMERIC and value>opts["max"])):
            raise Invalid("out_of_range")
        unit=opts.get("multipleOf")
        if type(unit)==int and unit>0 and value%unit:
            raise Invalid("invalid_multiple")
    if row.get("input")=="state" and row.get("path")==["ratio"] and (
            value!="custom" and not re.fullmatch(r"[1-9]\d{0,5}:[1-9]\d{0,5}",value)):
        raise Invalid("invalid_ratio")


def preview(row,value):
    """Apply one typed override to a detached source value, never to the graph itself."""
    if row["status"]!="resolved":
        raise Invalid(row["reason"])
    if row["type"]=="enum" and not row.get("path"):
        from nd_user_graph import MODELS
        if row.get("input") in MODELS:
            from nd_loader_values import selector
            try:
                value=selector(value,row.get("_choices",[]))
            except Refused as exc:
                raise Invalid(str(exc)) from exc
    validate(row,value)
    if "_sink" in row:
        t,opts,choices=row["_sink"]
        if t!="opaque" and (t!="enum" or choices):
            validate(dict(type=t,_opts=opts,_choices=choices),value)
    path=row.get("path")
    if not path:
        return value
    state=copy.deepcopy(row["_state"])
    if path==["custom"] and row.get("input")=="state":
        sides=list(map(str,dimensions(state)))
        sides[0 if row.get("source",row)["parameter"]=="width" else 1]=str(value)
        state.update(custom=":".join(sides),ratio="custom",method="long side",long=max(map(int,sides)))
    elif path==["ratio"] and row["input"]=="state" and value!="custom":
        state.update(custom=value,ratio="custom")
    else:
        pointer(state,path[:-1])[path[-1]]=value
        if row.get("input")=="stack" and path[-1] in ("sm","sc"):
            entry=state[path[0]]
            if entry.get("link"):
                entry.update(sm=value,sc=value)
    return state


def parameters(snap,doc,graph,args,private,live):
    key=args["node"]
    objects=schemas(snap)
    resolver=Resolver(graph,doc,objects,live)
    if objects is None:
        graph.warnings.add("server_unavailable")
    if live and live.get("output") is None:
        graph.warnings.add("editor_conversion_unavailable")
    rows=list(resolver.describe(key))
    focus=args.get("parameter")
    if focus:
        rows=[x for x in rows if x["parameter"]==focus]
        if not rows:
            raise Invalid("parameter_missing")
    grouped=defaultdict(list)
    for row in rows:
        grouped[row["parameter"]].append(row)
    for name,duplicates in grouped.items():
        row=duplicates[0]
        if len(duplicates)>1:
            reason(row,"ambiguous_binding",[dict(input=x["input"],path=x["path"]) for x in duplicates if "path" in x])
        value=row.get("_value",MISSING)
        choices=row.get("_choices",[])
        if row["status"]=="resolved" and (not scalar(value) or not matches(row["type"],value,choices)):
            from nd_user_graph import MODELS
            from nd_loader_values import selector
            if private and row["input"] in MODELS and row["type"]=="enum" and choices and isinstance(value,str):
                try:
                    candidate=selector(value,choices)
                except Refused as exc:
                    raise Invalid(str(exc)) from exc
                if candidate!=value:
                    row["loader_name"]=candidate
                    row["next_action"]="Set loader_name in the model widget before running in the editor."
            if "proposed" not in args or "loader_name" not in row:
                reason(row,"missing_choices" if row["type"]=="enum" and not choices else "value_mismatch")
        if "proposed" in args:
            if not private:
                raise Invalid("text_required")
            after=json.loads(args["proposed"])
            new=preview(row,after)
            if not row.get("path") and row.get("type")=="enum":
                after=new
            row.update(preview=True,changed=new!=row.get("_state",value),proposed=after)
            if row.get("input")=="state" and row.get("path") in (["custom"],["ratio"]):
                row["result_size"]=dimensions(new)
        out={k:v for k,v in row.items() if not k.startswith("_")}
        for k in ("min","max","step","multipleOf"):
            v=row.get("_opts",{}).get(k)
            if type(v) in NUMERIC and math.isfinite(v):
                out[k]=v
        if choices:
            out["choice_count"]=len(choices)
        if isinstance(value,str) and not private and row.get("reason")=="value_mismatch":
            out["reason"]="check_binding"
        if scalar(value):
            if isinstance(value,str):
                out["private"]=True
                if private:
                    out["value"]=value[:2048]
                    out["truncated"]=len(value)>2048
            else:
                out["value"]=value
        if out.get("reason","").startswith("ambiguous"):
            out["next_action"]="Ask which candidate controls this input. Do not choose by position."
        yield out
        if focus and private and isinstance(value,str) and len(value)>2048:
            for chunk in chunks(name,value):
                if chunk["start"]:
                    yield dict(kind="continuation",**chunk)
        if focus and private:
            for i,choice in enumerate(choices):
                if scalar(choice):
                    if isinstance(choice,str) and len(choice)>2048:
                        for chunk in chunks(name,choice):
                            yield dict(kind="choice",index=i,**chunk)
                    else:
                        yield dict(kind="choice",index=i,value=choice)

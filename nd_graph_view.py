# SPDX-License-Identifier: GPL-3.0-or-later
"""Read-only structural projection of local ComfyUI documents. Never evaluate a widget."""
from collections import defaultdict
import hashlib
import json
import math
from pathlib import Path
import re

import nd_inventory as disk

MAX_BYTES = 16 * 1024 * 1024
MAX_NODES = 20000
MAX_EDGES = 100000


class Invalid(ValueError):
    pass


def saved(root, name):
    parts = name.split("/")
    if (not name.lower().endswith(".json") or len(parts)>32 or
            any(not p or p in (".","..") or p.endswith((" ", ".")) or
                re.search(r'[\\:<>"|?*\x00-\x1f]',p) or
                re.match(r"(?i)^(con|aux|prn|nul|com\d|lpt\d)(\.|$)",p) for p in parts)):
        raise Invalid("invalid_path")
    folder = disk.local(root, "ComfyUI", "user", "default", "workflows")
    path = disk.local(folder,*parts)
    if not path.is_file():
        raise Invalid("workflow_missing")
    before = path.stat()
    if before.st_nlink > 1 or not path.resolve().is_relative_to(folder.resolve()):
        raise Invalid("linked_workflow")
    if before.st_size > MAX_BYTES:
        raise Invalid("graph_too_large")
    raw = disk.read(path,MAX_BYTES)
    after = path.stat()
    if (before.st_ino,before.st_size,before.st_mtime_ns)!=(after.st_ino,after.st_size,after.st_mtime_ns):
        raise Invalid("version_changed")
    return json.loads(raw)


def mapping(value):
    return value if isinstance(value,dict) else {}


def seq(value):
    return value if isinstance(value,list) else []


def ident(v):
    if type(v) not in (str,int) or not re.fullmatch(r"[\w.:-]{1,96}",str(v)):
        raise Invalid("invalid_id")
    return str(v)


def label(v):
    if not isinstance(v,str) or len(v)>240 or re.search(r"[\x00-\x1f\ud800-\udfff]",v):
        return ""
    return v


def geometry(value,n):
    if isinstance(value,dict):
        value = [value.get(str(i)) for i in range(n)]
    if isinstance(value,list) and len(value)==n and all(type(x) in (int,float) and math.isfinite(x) for x in value):
        return value
    return []


def address(prefix,key):
    path = prefix+"/"+key if prefix else key
    if len(path)>512:
        raise Invalid("graph_too_deep")
    return path


def api_graph(doc):
    nodes, links = [], []
    for key,entry in doc.items():
        if key.startswith("_") and not mapping(entry).get("class_type"):
            continue
        if not isinstance(mapping(entry).get("class_type"),str) or not isinstance(entry.get("inputs"),dict):
            raise Invalid("unsupported_graph")
        item=dict(id=key,type=entry["class_type"],title=mapping(entry.get("_meta")).get("title"),
                  inputs=[],outputs=[],widgets_values={})
        nodes.append(item)
        for name,value in entry["inputs"].items():
            slot=len(item["inputs"])
            item["inputs"].append({"name":name})
            if isinstance(value,list) and len(value)==2 and isinstance(value[0],str) and type(value[1])==int:
                links.append([len(links),value[0],value[1],key,slot])
            else:
                item["widgets_values"][name]=value
    return dict(nodes=nodes,links=links)


def link_parts(link):
    if isinstance(link,dict):
        return (link["origin_id"],link["origin_slot"],link["target_id"],link["target_slot"])
    if isinstance(link,list) and len(link)>=5:
        return link[1:5]
    raise Invalid("invalid_link")


def area(rect):
    return rect[2]*rect[3]


def contains(outer,inner):
    return (outer and inner and outer[0]<=inner[0] and outer[1]<=inner[1] and
            outer[0]+outer[2]>=inner[0]+inner[2] and outer[1]+outer[3]>=inner[1]+inner[3])


class Graph:
    def __init__(self,doc):
        if not isinstance(doc,dict):
            raise Invalid("unsupported_graph")
        self.format="ui" if isinstance(doc.get("nodes"),list) else "api"
        if self.format=="api":
            body=doc.get("prompt")
            doc=api_graph(body if isinstance(body,dict) and not isinstance(body.get("class_type"),str) else doc)
        self.defs={}
        for item in seq(mapping(doc.get("definitions")).get("subgraphs")):
            key=ident(item["id"])
            if key in self.defs:
                raise Invalid("duplicate_definition")
            self.defs[key]=item
        self.rows={}
        self.raw={}
        self.inputs={}
        self.outputs=defaultdict(list)
        self.warnings=set()
        self.cost=0
        self.visit(doc,"",())
        for src,slot in self.inputs.values():
            if src not in self.rows:
                self.warnings.add("missing_source")

    def add(self,key,row,raw):
        if key in self.rows:
            raise Invalid("duplicate_id")
        if len(self.rows)>=MAX_NODES:
            raise Invalid("graph_too_large")
        self.rows[key]=dict(node=key,**row)
        self.raw[key]=raw

    def visit(self,doc,prefix,chain):
        if len(chain)>20:
            raise Invalid("graph_too_deep")
        groups=seq(doc.get("groups"))
        nodes=seq(doc.get("nodes"))
        self.cost+=len(seq(doc.get("links")))+len(groups)*(len(groups)+len(nodes))+len(nodes)
        if self.cost>4000000:
            raise Invalid("graph_too_large")
        boxes=[]
        for i,g in enumerate(groups):
            key=address(prefix,"@"+ident(g.get("id",i)))
            boxes.append((geometry(g.get("bounding"),4),key,g))
        def owner(rect):
            if not rect:
                return prefix
            candidates=((area(b),k) for b,k,_ in boxes if contains(b,rect) and area(b)>area(rect))
            return min(candidates,default=(0,prefix))[1]
        for rect,key,g in boxes:
            self.add(key,dict(kind="group",type="group",title=label(g.get("title")),aliases=[],
                parent=owner(rect),pos=rect[:2],size=rect[2:],color=label(g.get("color"))),g)
        for item in nodes:
            key=address(prefix,ident(item["id"]))
            kind=label(item.get("type"))
            sub=self.defs.get(kind)
            prop=mapping(item.get("properties"))
            title=label(item.get("title")) or label(mapping(sub).get("name")) or kind
            aliases=[label(v) for v in (prop.get("Node name for S&R"),prop.get("alias"),item.get("alias"),
                     prop.get("title"),mapping(sub).get("name"),*seq(prop.get("aliases"))[:12],*seq(item.get("aliases"))[:12])]
            pos,size=geometry(item.get("pos"),2),geometry(item.get("size"),2)
            row=dict(kind="subgraph" if sub else "node",type=kind,title=title,
                     aliases=list(dict.fromkeys(a for a in aliases if a and a!=title)),
                     pos=pos,size=size,parent=owner(pos+(size or [0,0]) if pos else []),
                     color=label(item.get("color")),bgcolor=label(item.get("bgcolor")),
                     mode=item["mode"] if type(item.get("mode"))==int else 0)
            self.add(key,row,item)
            if sub:
                if kind in chain:
                    raise Invalid("recursive_subgraph")
                self.visit(sub,key,chain+(kind,))
        for link in seq(doc.get("links")):
            if len(self.inputs)>=MAX_EDGES:
                raise Invalid("graph_too_large")
            a,i,b,j=link_parts(link)
            if type(i)is not int or type(j)is not int or min(i,j)<0 or max(i,j)>100000:
                raise Invalid("invalid_link")
            src=prefix if prefix and str(a)=="-10" else address(prefix,ident(a))
            dst=prefix if prefix and str(b)=="-20" else address(prefix,ident(b))
            # Negative slot -(n+1) denotes the inner side of the instance boundary.
            if src==prefix:
                i=-1-i
            if dst==prefix:
                j=-1-j
            if (dst,j) in self.inputs:
                self.warnings.add("duplicate_input")
            self.inputs[dst,j]=(src,i)
            self.outputs[src].append((i,dst,j))

    def parents(self,row):
        current=row["parent"]
        result=[]
        while current:
            if len(result)>=64:
                raise Invalid("graph_too_deep")
            result.append(current)
            current=self.rows[current]["parent"]
        return result[::-1]

    def search(self,query,group):
        for row in self.rows.values():
            if query and not any(query in s.casefold() for s in [row["title"],row["type"],*row["aliases"]]):
                continue
            parents=self.parents(row)
            if group and not any(group in s.casefold() for k in parents+[row["node"]]
                    if self.rows[k]["kind"]!="node" for s in [k,self.rows[k]["title"],*self.rows[k]["aliases"]]):
                continue
            yield dict(row,ancestors=parents)

    def origin(self,key,slot):
        seen=set()
        result=[]
        while (key,slot) in self.inputs and len(result)<32:
            if (key,slot) in seen:
                self.warnings.add("cycle")
                break
            seen.add((key,slot))
            key,i=self.inputs[key,slot]
            result.append(dict(node=key,slot=i))
            row=self.rows.get(key,{})
            if row.get("kind")=="subgraph":
                slot=-i-1
            elif row.get("type") in ("Reroute","Reroute (rgthree)"):
                slot=0
            else:
                break
        return result

    def details(self,key):
        row=self.rows[key]
        item=self.raw[key]
        yield dict(row,ancestors=self.parents(row))
        for kind in ("inputs","outputs"):
            ports=seq(item.get(kind))
            incoming=kind=="inputs"
            connected={slot for dst,slot in self.inputs if dst==key and slot>=0} if incoming else {
                       slot for slot,dst,j in self.outputs[key] if slot>=0}
            for slot in sorted(set(range(len(ports))) | connected):
                port=mapping(ports[slot]) if slot<len(ports) else {}
                info=dict(kind=kind[:-1],slot=slot,name=label(port.get("name")),label=label(port.get("label")),
                          type=label(port.get("type")),widget=label(mapping(port.get("widget")).get("name")))
                if incoming or row["kind"]=="subgraph":
                    info["sources"]=self.origin(key,slot if incoming else -1-slot)
                yield info
        for i,dst,j in self.outputs[key]:
            yield dict(kind="link",slot=i,target=dst,target_slot=j)
        for name,value in values(item):
            yield dict(kind="widget",name=name,value=value if type(value) in (int,float,bool) else None,
                       private=type(value) in (str,list,dict))

    def text(self,key):
        obj=self.raw[key]
        sub=self.defs.get(self.rows[key]["type"],{})
        for name,value in [("description",obj.get("description")),("properties.description",mapping(obj.get("properties")).get("description")),
                           ("subgraph.description",sub.get("description")),("note",obj.get("text"))]:
            if isinstance(value,str):
                yield from chunks(name,value)
        for name,value in values(obj):
            if isinstance(value,(list,dict)):
                value=json.dumps(value,ensure_ascii=False,separators=(",",":"))
            if isinstance(value,str):
                yield from chunks(name,value)


def values(item):
    for attr in ("widgets_values","widgets_values_named"):
        raw=item.get(attr)
        for key,value in (raw.items() if isinstance(raw,dict) else enumerate(seq(raw))):
            yield attr+"."+label(str(key)),value


def chunks(key,value):
    for start in range(0,max(1,len(value)),2048):
        yield dict(name=key,start=start,text=value[start:start+2048])


def inspect_graph(snap,op,args,issues,source):
    try:
        live={}
        if source=="editor":
            from nd_editor import current
            if args.get("parameters"):
                doc,live=current(snap,parameters=True)
            else:
                doc=current(snap)
        else:
            doc=saved(snap.root,args["path"])
        canonical=json.dumps(doc,sort_keys=True,ensure_ascii=False,allow_nan=False,separators=(",",":")).encode()
        version=hashlib.sha256(canonical).hexdigest()
        if version!=args.get("version",version):
            raise Invalid("version_changed")
        graph=Graph(doc)
        key=args.get("node")
        if key and key not in graph.rows:
            raise Invalid("node_missing")
        rows=(graph.text(key) if op=="workflow_text" else graph.details(key) if key else
              graph.search(args.get("query","").casefold(),args.get("group","").casefold()))
        if args.get("parameters"):
            from nd_parameters import parameters
            rows=parameters(snap,doc,graph,args,op=="workflow_text",live)
        offset,limit=args.get("offset",0),args.get("limit",16)
        items=[]
        total=size=0
        for row in rows:
            total+=1
            if total<=offset or len(items)>=limit or size>=48000:
                continue
            size+=len(json.dumps(row,ensure_ascii=False).encode())
            items.append(row)
        if total and offset>=total or offset and not total:
            raise Invalid("invalid_offset")
        end=offset+len(items)
        return dict(version=version,format=graph.format,total=total,items=items,
                    next_offset=end if end<total else None,warnings=sorted(graph.warnings))
    except Invalid as exc:
        issues.add(str(exc))
    except (TypeError,KeyError,IndexError,AttributeError,ValueError,OverflowError,RecursionError):
        issues.add("malformed_graph")
    return None

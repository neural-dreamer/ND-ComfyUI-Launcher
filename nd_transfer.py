# SPDX-License-Identifier: GPL-3.0-or-later
"""Per-ticket file store. Paths never come from a network request."""
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import stat
import threading
import time
from uuid import uuid4

from nd_graphs import require, Refused, sha, digest

MIB=1024**2
BLOCK=4*MIB
CHUNK=256*1024
UPLOAD=32*1024
RESERVE=512*MIB
DEFAULT=(2048,8192,32768)
LONG=(16384,32768,65536)
TTL=86400
MAX_BYTES=1024**4
TYPES={"png":"image/png","jpg":"image/jpeg","flac":"audio/flac","wav":"audio/wav",
       "mp4":"video/mp4","exr":"image/x-exr","glb":"model/gltf-binary","gltf":"model/gltf+json",
       "obj":"model/obj","mtl":"model/mtl","bin":"application/octet-stream"}
_QUOTA=threading.RLock()
_LOCKS=[threading.RLock() for _ in range(67)]


def lock(folder):
    return _LOCKS[hash(str(folder))%len(_LOCKS)]


def check_path(p, *, folder=False):
    p=Path(p).absolute()
    require(p.resolve(strict=True)==p,"linked_entry")
    s=p.lstat()
    require(not getattr(s,"st_file_attributes",0)&1024 and
            (stat.S_ISDIR(s.st_mode) if folder else stat.S_ISREG(s.st_mode) and s.st_nlink==1),"linked_entry")
    return s


def fingerprint(s):
    return [s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns]


def identity(p):
    return fingerprint(check_path(p))


def stream_hash(path,guard=lambda:None):
    initial=identity(path)
    h=hashlib.sha256()
    parts=[]
    with path.open("rb") as f:
        require(fingerprint(os.fstat(f.fileno()))==initial,"file_changed")
        while data:=f.read(BLOCK):
            guard()
            h.update(data)
            parts.append(sha(data))
    require(initial==identity(path),"file_changed")
    return h.hexdigest(),parts


def space(path,size,intermediate=0):
    free=shutil.disk_usage(path).free
    needed=size+intermediate+RESERVE
    require(free>=needed,"disk_space_required")
    return dict(free_bytes=free,required_bytes=needed)


def policy(values):
    require(isinstance(values,(list,tuple)) and len(values)==3 and
            all(type(v)==int and 1<=v<=MAX_BYTES//MIB for v in values)
            and values[0]<=values[1]<=values[2],"invalid_quota")
    return tuple(v*MIB for v in values)


def safe_name(name):
    require(isinstance(name,str) and 0<len(name)<=240 and not re.search(r'[\x00-\x1f<>:"/\\|?*]',name)
            and not name.endswith((" ",".")) and name not in (".",".."),"unsafe_name")
    return name


def measure(folder):
    total=0
    if folder.exists():
        check_path(folder,folder=True)
        for p in folder.iterdir():
            if p.is_file():
                total+=check_path(p).st_size
    return total


def purge(directory):
    folder=directory/"files"
    with lock(directory):
        if not folder.is_dir() or folder.resolve()!=folder:
            return
        for p in folder.iterdir():
            if re.fullmatch(r"(?:[0-9a-f]{32}\.(?:part|blob|png|jpg|flac|wav|mp4|exr|glb|gltf|obj|mtl|bin)|assets.db(?:-journal)?)",p.name):
                p.unlink(missing_ok=True)
        folder.rmdir()


class Vault:
    def __init__(self,directory,values=DEFAULT,guard=lambda:None):
        self.directory=directory.absolute()
        self.folder=self.directory/"files"
        self.guard=guard
        self.limits=policy(values)
        self.db=None

    def __enter__(self):
        self.mutex=lock(self.directory)
        self.mutex.acquire()
        try:
            self.guard()
            check_path(self.directory,folder=True)
            self.folder.mkdir(exist_ok=True)
            check_path(self.folder,folder=True)
            db=self.folder/"assets.db"
            if db.exists() or db.is_symlink():
                check_path(db)
            self.db=sqlite3.connect(db,isolation_level=None)
            self.db.row_factory=sqlite3.Row
            self.db.execute("""CREATE TABLE IF NOT EXISTS assets(
                id TEXT PRIMARY KEY, token TEXT UNIQUE, role TEXT, state TEXT, name TEXT,
                size INTEGER, hash TEXT, stamp TEXT, parts TEXT, extra TEXT, changed REAL)""")
            self.reap()
            return self
        except BaseException:
            self.__exit__()
            raise

    def __exit__(self,*exc):
        if self.db:
            self.db.close()
        self.mutex.release()

    def reap(self):
        for r in self.db.execute("SELECT id FROM assets WHERE state='pending' AND changed<?",(time.time()-TTL,)).fetchall():
            self.discard(r[0])

    def discard(self,key):
        self.db.execute("DELETE FROM assets WHERE id=? AND state='pending'",(key,))
        (self.folder/(key+".part")).unlink(missing_ok=True)

    def row(self,key):
        r=self.db.execute("SELECT * FROM assets WHERE id=?",(key,)).fetchone()
        require(r,"unknown_file")
        return r

    def path(self,r):
        ext=r["name"].rsplit(".",1)[-1].lower()
        return self.folder/(r["id"]+"."+(ext if ext in TYPES else "blob"))

    def verified(self,r):
        require(r["state"]=="ready","incomplete_transfer")
        path=self.path(r)
        require(json.loads(r["stamp"])==identity(path),"file_changed")
        return path

    def info(self,r):
        ext=r["name"].rsplit(".",1)[-1].lower()
        return dict(file_id=r["id"],name=r["name"],bytes=r["size"],sha256=r["hash"],
                    mime=TYPES.get(ext,"application/octet-stream"),**{k:v for k,v in json.loads(r["extra"]).items() if k!="source_stamp"})

    def allocate(self,token,role,name,size,expected,extra):
        safe_name(name)
        require(0<size<=self.limits[0],"file_quota")
        with _QUOTA:
            r=self.db.execute("SELECT * FROM assets WHERE token=?",(token,)).fetchone()
            if r:
                require((r["size"],r["name"],r["role"])==(size,name,role)
                        and (not expected or r["hash"]==expected),"transfer_conflict")
                return r
            used=self.db.execute("SELECT coalesce(sum(size),0) FROM assets").fetchone()[0]
            used+=measure(self.directory/"verified")
            require(used+size<=self.limits[1],"ticket_quota")
            total=reserved=0
            for d in self.directory.parent.iterdir():
                if not re.fullmatch("[a-f0-9]{32}",d.name):
                    continue
                check_path(d,folder=True)
                total+=measure(d/"verified")
                index=d/"files"/"assets.db"
                if index.exists():
                    check_path(index)
                    other=sqlite3.connect(index.as_uri()+"?mode=ro",uri=True,timeout=1)
                    try:
                        used,hold=other.execute("SELECT coalesce(sum(size),0),coalesce(sum(CASE WHEN state='pending' THEN size ELSE 0 END),0) FROM assets").fetchone()
                        total+=used
                        reserved+=hold
                    finally:
                        other.close()
            require(total+size<=self.limits[2],"cache_quota")
            space(self.folder,size+reserved)
            key=uuid4().hex
            self.db.execute("INSERT INTO assets VALUES(?,?,?,'pending',?,?,?,NULL,NULL,?,?)",
                            (key,token,role,name,size,expected,json.dumps(extra),time.time()))
            return self.row(key)

    def finish(self,r):
        key=r["id"]
        if r["state"]=="ready":
            self.verified(r)
            return self.info(r)
        path=self.folder/(key+".part")
        final=self.path(r)
        source=path if path.exists() else final
        require(source.exists() and check_path(source).st_size==r["size"],"incomplete_transfer")
        value,parts=stream_hash(source,self.guard)
        require(not r["hash"] or r["hash"]==value,"checksum_mismatch")
        self.guard()
        if source!=final:
            require(not final.exists(),"file_collision")
            path.rename(final)
        self.db.execute("UPDATE assets SET state='ready',hash=?,parts=?,stamp=?,changed=? WHERE id=?",
                        (value,json.dumps(parts),json.dumps(identity(final)),time.time(),key))
        return self.info(self.row(key))

    def capture(self,path,role,token,extra=None,inspect=None):
        initial=identity(path)
        r=self.allocate(token,role,path.name,initial[2],None,dict(extra or {},source_stamp=initial))
        require(json.loads(r["extra"])["source_stamp"]==initial,"file_changed")
        if r["state"]!="ready" and not self.path(r).exists():
            key=r["id"]
            tmp=self.folder/(key+".part")
            if tmp.exists():
                check_path(tmp)
            with path.open("rb") as src,tmp.open("a+b") as out:
                require(fingerprint(os.fstat(src.fileno()))==initial,"file_changed")
                out.seek(0)
                while old:=out.read(BLOCK):
                    self.guard()
                    require(old==src.read(len(old)),"file_changed")
                last=time.monotonic()
                while data:=src.read(BLOCK):
                    self.guard()
                    now=time.monotonic()
                    require(now-last<60,"transfer_timeout")
                    last=now
                    space(self.folder,len(data))
                    out.write(data)
                out.flush()
                os.fsync(out.fileno())
            require(initial==identity(path),"file_changed")
            if inspect:
                try:
                    fields=inspect(tmp)
                except Exception:
                    self.discard(key)
                    raise
                self.db.execute("UPDATE assets SET extra=? WHERE id=?",(json.dumps(dict(json.loads(r["extra"]),**fields)),key))
        return self.finish(r)

    def read(self,key,offset,length=CHUNK,*,output=True):
        r=self.row(key)
        require(not output or r["role"] in ("output","preview","attachment"),"unknown_file")
        path=self.verified(r)
        require(0<=offset<r["size"] and 1<=length<=CHUNK,"invalid_offset")
        hashes=json.loads(r["parts"])
        chunks=[]
        end=min(offset+length,r["size"])
        with path.open("rb") as f:
            for n in range(offset//BLOCK,(end-1)//BLOCK+1):
                f.seek(n*BLOCK)
                block=f.read(BLOCK)
                require(sha(block)==hashes[n],"checksum_mismatch")
                chunks.append(block[max(0,offset-n*BLOCK):end-n*BLOCK])
        raw=b"".join(chunks)
        self.guard()
        self.verified(r)
        require(len(raw)==end-offset,"file_changed")
        return dict(file=self.info(r),offset=offset,next_offset=end if end<r["size"] else None,
                    chunk_sha256=sha(raw),base64=base64.b64encode(raw).decode("ascii"))

    def incoming(self,a,role,ext):
        action=a["transfer"]
        if action=="begin":
            r=self.allocate(digest(["input",role,a["sha256"]]),role,"reference."+ext,a["bytes"],a["sha256"],{})
        else:
            r=self.row(a["file_id"])
            require(r["role"]==role,"unknown_file")
        key=r["id"]
        part=self.folder/(key+".part")
        if action=="cancel":
            require(r["state"]=="pending","already_complete")
            self.discard(key)
            return dict(state="cancelled")
        if action=="finish":
            return dict(state="ready",file=self.finish(r))
        if r["state"]=="ready":
            self.verified(r)
            return dict(state="ready",file_id=key,next_offset=r["size"],file=self.info(r))
        size=check_path(part).st_size if part.exists() else 0
        if action=="chunk":
            try:
                data=base64.b64decode(a["base64"],validate=True)
            except ValueError:
                raise Refused("invalid_chunk") from None
            at=a["offset"]
            require(0<len(data)<=UPLOAD and sha(data)==a["chunk_sha256"],"checksum_mismatch")
            require(at<=size and at+len(data)<=r["size"],"invalid_offset")
            if at<size:
                with part.open("rb") as f:
                    f.seek(at)
                    require(f.read(len(data))==data,"transfer_conflict")
            else:
                space(self.folder,len(data))
                with part.open("ab" if size else "xb") as f:
                    f.write(data)
                    f.flush()
                    os.fsync(f.fileno())
                size+=len(data)
            self.db.execute("UPDATE assets SET changed=? WHERE id=?",(time.time(),key))
        return dict(state="pending",file_id=key,next_offset=size,chunk_bytes=UPLOAD)

    def manifest(self,a):
        offset=a.get("offset",0)
        n=min(a.get("length",32),128)
        rows=self.db.execute("""SELECT * FROM assets WHERE state='ready'
            AND role IN ('output','preview','attachment') ORDER BY rowid LIMIT ? OFFSET ?""",
            (n+1,offset)).fetchall()
        files=[]
        for row in rows[:n]:
            self.verified(row)
            files.append(self.info(row))
        return dict(files=files,next_offset=offset+n if len(rows)>n else None)

    def deliver(self,a,grant):
        if a["transfer"]=="list":
            return self.manifest(a)
        key=a["file_id"]
        if a["transfer"]=="link" or "link_id" in a:
            require(grant.get("links"),"links_not_granted")
            self.db.execute("CREATE TABLE IF NOT EXISTS links(id TEXT PRIMARY KEY, asset TEXT, expires REAL)")
            self.db.execute("DELETE FROM links WHERE expires<=?",(time.time(),))
            if a["transfer"]=="link":
                r=self.row(key)
                require(r["role"] in ("output","preview","attachment"),"unknown_file")
                path=self.verified(r)
                require(stream_hash(path,self.guard)[0]==r["hash"],"file_changed")
                token=uuid4().hex
                until=time.time()+600
                self.db.execute("INSERT INTO links VALUES(?,?,?)",(token,key,until))
                return dict(file=self.info(r),link_id=token,expires=until,
                            route="/api/v1/generation/files/"+a["ticket"]+"/"+key+"/"+token,
                            local_uri=path.as_uri() if grant.get("local_links") and path.suffix!=".blob" else None)
            require(self.db.execute("SELECT 1 FROM links WHERE id=? AND asset=? AND expires>?",
                    (a["link_id"],key,time.time())).fetchone(),"link_expired")
        return self.read(key,a["offset"],a.get("length",CHUNK))

    def install(self,r,root,ref,graph):
        """Stock LoadVideo enumerates files in input/ itself. Never accept a destination."""
        source=self.verified(r)
        ext=ref["type"].lower()
        require(r["name"].lower().endswith("."+ext),"wrong_format")
        info=inspect_file(source,ext,True)
        if ext=="png":
            import psutil
            require(psutil.virtual_memory().available>=info["width"]*info["height"]*24,"insufficient_ram")
            from nd_user_graph import validate_sizes
            validate_sizes(graph,info)
        dest=root/"ComfyUI"/"input"
        check_path(dest,folder=True)
        path=dest/("nd-"+r["id"]+"."+ext)
        if not path.exists():
            space(dest,r["size"])
            temp=dest/("nd-"+uuid4().hex+".part")
            try:
                with temp.open("xb") as out,source.open("rb") as src:
                    while data:=src.read(BLOCK):
                        self.guard()
                        out.write(data)
                    out.flush()
                    os.fsync(out.fileno())
                require(stream_hash(temp,self.guard)[0]==r["hash"],"checksum_mismatch")
                self.guard()
                # Atomic no-replace publication, even on POSIX.
                if os.name=="nt":
                    temp.rename(path)
                else:
                    os.link(temp,path)
                    temp.unlink()
            finally:
                temp.unlink(missing_ok=True)
        require(stream_hash(path,self.guard)[0]==r["hash"],"input_changed")
        return dict(name=path.name,sha256=r["hash"],file_id=r["id"],**info)


def inspect_file(p,ext,reference=False):
    """Bounded metadata checks; never use a decoder to transport unknown formats."""
    try:
        if ext=="png":
            from PIL import Image
            with Image.open(p,formats=["PNG"]) as im:
                require(im.width*im.height<=8192**2 and im.n_frames==1,"invalid_dimensions")
                size=dict(width=im.width,height=im.height)
                im.verify()
                return size
        if ext=="exr":
            with p.open("rb") as f:
                require(f.read(4)==b"\x76\x2f\x31\x01","invalid_exr")
            return {}
        if ext=="wav":
            import wave
            with wave.open(str(p)) as w:
                rate=w.getframerate()
                require(w.getnchannels() in (1,2) and w.getsampwidth()==2 and
                        8000<=rate<=96000 and 0<w.getnframes()<=rate*3600,"invalid_audio")
                w.setpos(w.getnframes()-1)
                require(len(w.readframes(1))==2*w.getnchannels(),"invalid_audio")
                return dict(audio_seconds=w.getnframes()/rate)
        if ext not in ("mp4","flac"):
            return {}
        import av
        with p.open("rb") as f,av.open(f,mode="r",format=ext,options={"protocol_whitelist":"pipe"}) as player:
            tracks=[s.type for s in player.streams]
            require(sorted(tracks) in ([["video"],["audio","video"]] if ext=="mp4" else [["audio"]]),"wrong_tracks")
            info=dict(tracks=tracks)
            if player.streams.audio:
                a=player.streams.audio[0]
                seconds=float(a.duration*a.time_base) if a.duration else (player.duration or 0)/av.time_base
                info.update(sample_rate=a.rate,samples=round(seconds*a.rate),audio_seconds=seconds)
            if ext=="mp4":
                v=player.streams.video[0]
                require(0<v.width<=8192 and 0<v.height<=8192 and v.duration and v.duration>0,"incomplete_media")
                if reference:
                    require(v.codec_context.name in ("h264","hevc","av1","vp9"),"unsupported_codec")
                info.update(width=v.width,height=v.height,frames=v.frames,video_seconds=float(v.duration*v.time_base),
                            fps=float(v.average_rate or 0),codec=v.codec_context.name)
                # Check the final indexed packet, including non-faststart MP4.
                player.seek(max(0,v.duration-1),stream=v,backward=True)
                require(any(packet.size for packet in player.demux(v)),"incomplete_media")
            return info
    except (ValueError,OSError,EOFError,OverflowError,TypeError,ZeroDivisionError):
        raise Refused("invalid_media") from None


def contact_sheet(vault,info):
    if info.get("mime")!="video/mp4" or info.get("width",0)*info.get("height",0)>4096*2160:
        return
    import av
    from PIL import Image
    import tempfile
    key=info["file_id"]
    source=vault.verified(vault.row(key))
    with source.open("rb") as f,av.open(f,format="mp4",options={"protocol_whitelist":"pipe"}) as player:
        stream=player.streams.video[0]
        stream.thread_count=2
        sheet=Image.new("RGB",(960,180),"black")
        for i,percent in enumerate((0,.5,.98)):
            vault.guard()
            target=int(stream.duration*percent)
            player.seek(target,stream=stream)
            for j,frame in enumerate(player.decode(stream)):
                if j>=240 or frame.pts is None or frame.pts>=target:
                    break
            else:
                raise Refused("preview_failed")
            size=min(320/frame.width,180/frame.height)
            image=frame.reformat(width=max(1,int(frame.width*size)),height=max(1,int(frame.height*size)),format="rgb24").to_image()
            sheet.paste(image,(320*i+(320-image.width)//2,(180-image.height)//2))
    with tempfile.TemporaryDirectory(dir=vault.folder) as folder:
        path=Path(folder)/"preview.jpg"
        sheet.save(path,quality=85)
        preview=vault.capture(path,"preview","preview-"+key,dict(original_id=key,kind="contact_sheet"))
        return preview["file_id"]

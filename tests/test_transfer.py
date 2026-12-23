# SPDX-License-Identifier: GPL-3.0-or-later
import base64
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import nd_generation_contract as gc
from nd_graphs import Refused, sha
import nd_transfer as t


class Transfers(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve()
        self.a=self.root/("a"*32)
        self.b=self.root/("b"*32)
        self.a.mkdir()
        self.b.mkdir()
        self.p=self.root/"model.glb"
        self.p.write_bytes(b"glTF"+os.urandom(400))

    def test_quota_boundaries(self):
        for mb in (100,999,1025,2049):
            limit=mb*t.MIB
            with t.Vault(self.a,(mb,mb,mb)) as v,patch("nd_transfer.space"):
                item=v.allocate("one","input:1","input.png",limit,None,{})
                with self.assertRaisesRegex(Refused,"file_quota"):
                    v.allocate("two","input:2","input.png",limit+1,None,{})
                with self.assertRaisesRegex(Refused,"ticket_quota"):
                    v.allocate("two","input:2","input.png",1,None,{})
                with t.Vault(self.b,(mb,mb,mb)) as other,self.assertRaisesRegex(Refused,"cache_quota"):
                    other.allocate("two","input:2","input.png",1,None,{})
                v.discard(item["id"])
        with patch("nd_transfer.shutil.disk_usage") as usage,self.assertRaisesRegex(Refused,"disk_space"):
            usage.return_value.free=t.RESERVE+20
            t.space(self.root,10,11)

    def test_authorization_and_tamper(self):
        with t.Vault(self.a) as v:
            info=v.capture(self.p,"output","1")
            k=info["file_id"]
            link=dict(ticket=self.a.name,transfer="link",file_id=k)
            with self.assertRaisesRegex(Refused,"links_not_granted"):
                v.deliver(link,{})
            route=v.deliver(link,dict(links=True))
            self.assertIsNone(route["local_uri"])
            self.assertNotIn("?",route["route"])
            read=dict(link,transfer="read",offset=0,link_id=route["link_id"])
            self.assertEqual(v.deliver(read,dict(links=True))["file"],info)
            v.db.execute("UPDATE links SET expires=0")
            with self.assertRaisesRegex(Refused,"link_expired"):
                v.deliver(read,dict(links=True))
            with t.Vault(self.b) as other,self.assertRaisesRegex(Refused,"unknown_file"):
                other.read(k,0)
            p=v.verified(v.row(k))
            stamp=p.stat()
            p.write_bytes(b"x"*info["bytes"])
            os.utime(p,ns=(stamp.st_atime_ns,stamp.st_mtime_ns))
            with self.assertRaisesRegex(Refused,"checksum_mismatch|file_changed"):
                v.read(k,0)

    def test_sets(self):
        names=["mesh.glb","mesh.gltf","mesh.bin","light.png","scene.obj","scene.mtl","albedo.png","future.unknown"]
        with t.Vault(self.a) as v:
            for name in names:
                p=self.root/name
                p.write_bytes(name.encode())
                f=v.capture(p,"attachment",name)
                self.assertEqual(base64.b64decode(v.read(f["file_id"],0)["base64"]),p.read_bytes())
            self.assertEqual(names,[f["name"] for f in v.manifest({})["files"]])
            self.assertEqual(v.manifest(dict(length=2))["next_offset"],2)
            self.assertEqual(f["mime"],"application/octet-stream")
            self.assertIsNone(v.deliver(dict(ticket=self.a.name,file_id=f["file_id"],transfer="link"),
                dict(links=True,local_links=True))["local_uri"])
            with self.assertRaises(Refused):
                t.safe_name("../other")
            os.link(self.p,self.root/"copy")
            with self.assertRaisesRegex(Refused,"linked_entry"):
                v.capture(self.p,"output","copy")

    def test_revoked_and_resumed_capture(self):
        with self.p.open("wb") as f:
            f.write(b'a'*t.BLOCK+b'b'*7)
        allowed=True
        def guard():
            if not allowed:raise Refused("permissions_changed")
        with t.Vault(self.a,guard=guard) as v:
            allowed=False
            with self.assertRaisesRegex(Refused,"permissions_changed"):
                v.capture(self.p,'output','1')
            self.assertFalse(v.manifest({})["files"])
        allowed=True
        with t.Vault(self.a,guard=guard) as v:
            k=v.capture(self.p,'output','1')["file_id"]
            self.assertEqual(base64.b64decode(v.read(k,t.BLOCK-1)["base64"]),b'abbbbbbb')
            allowed=False
            with self.assertRaisesRegex(Refused,"permissions_changed"):
                v.read(k,0)

    def test_chunks(self):
        data=self.p.read_bytes()
        common=dict(transfer="begin",bytes=len(data),sha256=sha(data))
        role="input:1"
        def send(a):
            self.assertTrue(gc.valid("comfyui_input",dict(a,role="1",ticket=self.a.name)))
            return vault.incoming(a,role,"png")
        with t.Vault(self.a) as vault:
            key=send(common)["file_id"]
            chunk=dict(transfer="chunk",file_id=key,offset=0,base64=base64.b64encode(data[:25]).decode(),
                       chunk_sha256=sha(data[:25]))
            self.assertEqual(send(chunk)["next_offset"],25)
        with t.Vault(self.a) as vault:
            self.assertEqual(send(common)["file_id"],key)
            self.assertEqual(send(chunk)["next_offset"],25)
            with self.assertRaisesRegex(Refused,"incomplete"):
                send(dict(transfer="finish",file_id=key))
            with self.assertRaisesRegex(Refused,"checksum"):
                send(dict(chunk,chunk_sha256=sha(data)))
            with self.assertRaisesRegex(Refused,"invalid_offset"):
                send(dict(chunk,offset=60))
            send(dict(chunk,offset=25,base64=base64.b64encode(data[25:]).decode(),chunk_sha256=sha(data[25:])))
            self.assertEqual(send(dict(transfer="finish",file_id=key))["state"],"ready")
            with self.assertRaisesRegex(Refused,"unknown_file"):
                vault.read(key,0)
            self.assertEqual(vault.manifest({})["files"],[])
            k=send(dict(common,sha256=sha(b'other')))["file_id"]
            self.assertEqual(send(dict(transfer="cancel",file_id=k))["state"],"cancelled")
            k=send(dict(common,sha256=sha(b'other')))["file_id"]
            vault.db.execute("UPDATE assets SET changed=0")
            vault.reap()
            with self.assertRaises(Refused):
                vault.row(k)

    def test_contract(self):
        a=dict(ticket=self.a.name,transfer="read",file_id=self.b.name,offset=2**32+5,length=16)
        self.assertTrue(gc.valid("comfyui_result",a))
        for change in [dict(path="a"),dict(offset=True),dict(length=t.CHUNK+1),dict(transfer="link"),dict(ticket="../")]:
            self.assertFalse(gc.valid("comfyui_result",dict(a,**change)))
        self.assertTrue(gc.valid("comfyui_result",dict(ticket=self.a.name,stage="first",index=1)))
        self.assertTrue(gc.valid("comfyui_input",dict(ticket=self.a.name)))

    def test_launch(self):
        from nd_launcher import upload_arg
        self.assertIsNone(upload_arg([]))
        for n in (100,999,1025,2049,16384):
            self.assertEqual(upload_arg(["--max-upload-size",str(n)]),n)
            self.assertEqual(upload_arg(["--max-upload-size="+str(n)]),n)
        for args in [["--max-upload-size"],["--max-upload-size=0"],["--max-upload-size=-1"],
                     ["--max-upload-size=100","--max-upload-size","999"]]:
            self.assertIs(upload_arg(args),False)

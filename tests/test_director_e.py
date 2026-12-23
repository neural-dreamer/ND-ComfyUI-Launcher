import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch,Mock
import nd_editor as editor
import nd_free_graph as f
import nd_connections as con
import nd_mcp_profile as profiles


class DirectorE(unittest.TestCase):
    def test_presets(self):
        schema={"input":{"required":{"schema":["STRING"],"preset":["STRING"]},"optional":{"values":["STRING"]}}}
        args=dict(schema="s",preset="p",values="{}", **{"UI | Choice":"blue"})
        f.input_fields("ValuePresets (obvpm)",schema,args)
        self.assertEqual(args,dict(schema="s",preset="p",values="{}"))
        for k,v in (("url","hidden"),("link",["1",0])):
            with self.assertRaises(f.Refused):
                f.input_fields("ValuePresets (obvpm)",schema,{**args,k:v})

    def test_access(self):
        with patch.object(f.user,"model_stamp",side_effect=PermissionError("private")):
            with self.assertRaisesRegex(f.Refused,"model_access_denied") as e:
                f.checked_stamp(None,"vae","private","3","Loader","name")
            self.assertEqual(e.exception.diagnostic["node"],"3")
            self.assertNotIn("private",str(e.exception.diagnostic))

    def test_alias(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            (root/"model.safetensors").write_bytes(b"x")
            catalog=Mock()
            catalog.roots.return_value=[(root,"build",False)]
            with patch.object(f.user.disk,"local",side_effect=PermissionError("linked")):
                self.assertTrue(f.user.model_stamp(catalog,"vae","model.safetensors"))
                with patch.object(Path,"resolve",side_effect=[root.parent/"model.safetensors",root]):
                    with self.assertRaisesRegex(f.Refused,"model_link_outside_roots"):
                        f.user.model_stamp(catalog,"vae","model.safetensors")

    def test_editor_retry(self):
        with patch.object(editor,"_snapshot",side_effect=[editor.Invalid("editor_busy"),42]):
            self.assertEqual(editor.current(None),42)
        with patch.object(editor,"_snapshot",side_effect=editor.Invalid("version_changed")) as read:
            with self.assertRaises(editor.Invalid):
                editor.current(None)
            self.assertEqual(read.call_count,1)

    def test_profiles(self):
        link=con.Link("codex","","toml","mcp_servers")
        raw=b"[mcp_servers.nd_launcher_aaaaaaaa]\n[mcp_servers.nd_launcher_bbbbbbbb]\n"
        self.assertEqual(con.related_entries("x-aaaaaaaa",link,raw),["nd_launcher_bbbbbbbb"])
        self.assertFalse(profiles.stale_wake({}))
        self.assertTrue(profiles.stale_wake(dict(executable=__file__,wake_sha256="0"*64)))

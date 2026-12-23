"""File transactions and per-client isolation. No user's application is started here."""
from dataclasses import asdict, replace
from pathlib import Path
import json
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import nd_connections as C
from nd_api import Hub, Snapshot, Target, uid, ApiError


class RegistrationTests(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.root = Path(td.name)
        self.profile = uid()[:24]+"-"+uid()
        self.name = C.server_name(self.profile)

    def target(self, app="codex"):
        link = C.default_link(app)
        self.path = self.root / ("настройки 1."+link.kind)
        return replace(link,path=str(self.path))

    def commit(self, link, remove=False):
        change = C.prepare(self.profile,link,remove)
        written = []
        backup = C.apply(change,written.append)
        self.assertEqual(written,[change.result])
        return written[0],backup

    def test_codex_bom_crlf_nested_settings_and_comments(self):
        link=self.target()
        original = b'\xef\xbb\xbf# owner\r\n[project]\r\nname="one"\r\n[mcp_servers.other]\r\nargs = ["my arg"]\r\n'
        self.path.write_bytes(original)
        saved,backup=self.commit(link)
        self.assertEqual(backup.read_bytes(),original)
        self.assertTrue(self.path.read_bytes().startswith(original))
        self.assertEqual(C.prepare(self.profile,saved).state,"current")
        self.assertIsNone(self.commit(saved)[1])
        self.assertEqual(len(list(self.root.glob("*.bak"))),1)
        new,_=self.commit(saved,True)
        self.assertEqual(self.path.read_bytes(),original)
        self.assertFalse(new.receipt)

    def test_json_app_templates_and_custom_root(self):
        for app in ("desktop","code","build","custom"):
            with self.subTest(app=app):
                link=self.target(app)
                if app=="custom":
                    link=replace(link,section="servers")
                existing = '{"other": 9.25e+02, "'+link.section+'":{"prior":{"key":"нет"}},"settings":[1,2]}'
                self.path.write_text(existing,encoding="utf8")
                saved,backup=self.commit(link)
                raw=self.path.read_text(encoding="utf8")
                self.assertIn("9.25e+02",raw)
                self.assertEqual(json.loads(raw)[link.section][self.name],C.entry(self.profile,link))
                self.assertEqual(backup.read_text(encoding="utf8"),existing)
                self.commit(saved,True)
                self.assertEqual(json.loads(self.path.read_text(encoding="utf8")),json.loads(existing))

    def test_restore_missing_entry_and_fix_moved_binary(self):
        for app in ("codex","desktop"):
            link=self.target(app)
            with patch.object(C.profiles,"command",return_value=["old.exe","--profile",self.profile]):
                saved,_=self.commit(link)
            self.assertEqual(C.prepare(self.profile,saved).state,"update")
            saved,_=self.commit(saved)
            self.assertEqual(C.prepare(self.profile,saved).state,"current")
            self.path.unlink()
            self.assertEqual(C.prepare(self.profile,saved).state,"repair")
            saved,_=self.commit(saved)
            self.assertTrue(self.path.is_file())

    def test_manually_added_entry_never_owned(self):
        for app in ("codex","desktop"):
            link=self.target(app)
            self.path.write_text(C.export(self.profile,link),encoding="utf8")
            self.assertEqual(C.prepare(self.profile,link).state,"manual")
            with self.assertRaisesRegex(ValueError,"unowned"):
                C.prepare(self.profile,link,True)
            with patch.object(C.profiles,"command",return_value=["new.exe"]):
                with self.assertRaisesRegex(ValueError,"unowned"):
                    C.prepare(self.profile,link)

    def test_foreign_entry_with_matching_id_is_never_overwritten(self):
        link=self.target("build")
        self.path.write_text(json.dumps({"mcpServers":{self.name:{"command":"other"}}}))
        with self.assertRaisesRegex(ValueError,"unowned"):
            self.commit(link)
        self.assertFalse(list(self.root.glob("*.bak")))

    def test_edited_entry_is_flagged_without_leaking_secrets(self):
        for app in ("codex","code"):
            link=self.target(app)
            saved,_=self.commit(link)
            text=self.path.read_text(encoding="utf8").replace("--profile","user-value")
            self.path.write_text(text,encoding="utf8")
            for delete in (False,True):
                plan=C.prepare(self.profile,saved,delete)
                self.assertEqual(plan.state,"edited")
                self.assertIn("args",plan.changed)
                self.assertNotIn("user-value",str(plan.changed))
            self.assertEqual(self.path.read_text(encoding="utf8"),text)

    def test_renamed_foreign_profile_cannot_be_deleted_with_old_receipt(self):
        link=self.target()
        saved,_=self.commit(link)
        text=self.path.read_text(encoding="utf8").replace(self.profile,uid()[:24]+"-"+uid())
        self.path.write_text(text,encoding="utf8")
        for remove in (False,True):
            with self.assertRaisesRegex(ValueError,"unowned"):
                self.commit(saved,remove)
        self.assertEqual(self.path.read_text(encoding="utf8"),text)

    def test_invalid_duplicate_and_wrong_structure(self):
        for app,bad in [("codex","[broken"),("codex","k=1\nk=2"),("desktop",'{"a":1,"a":2}'),
                        ("build",'{"mcpServers": []}'),("desktop","[]"),("code",'{"x":NaN}')]:
            link=self.target(app)
            self.path.write_text(bad)
            with self.assertRaises(ValueError):
                self.commit(link)
            self.assertEqual(self.path.read_text(),bad)
        self.assertFalse(list(self.root.glob("*.bak")))

    def test_concurrent_change_is_preserved(self):
        link=self.target()
        plan=C.prepare(self.profile,link)
        self.path.write_text("user=1")
        with self.assertRaisesRegex(ValueError,"conflict"):
            C.apply(plan,lambda _:None)
        self.assertEqual(self.path.read_text(),"user=1")

    def test_failed_commit_restores_original_or_removes_new(self):
        link=self.target()
        def fail(_):
            raise OSError("disk full")
        for before in (None,b"test=1\n"):
            if before is not None:
                self.path.write_bytes(before)
            with self.assertRaises(OSError):
                C.apply(C.prepare(self.profile,link),fail)
            self.assertEqual(C._read(self.path),before)

    def test_failed_replace_leaves_settings_intact(self):
        link=self.target()
        self.path.write_bytes(b"# comments")
        with patch.object(C.os,"replace",side_effect=PermissionError()):
            with self.assertRaises(PermissionError):
                self.commit(link)
        self.assertEqual(self.path.read_bytes(),b"# comments")

    def test_unknown_and_non_config_paths_do_not_execute(self):
        link=self.target("custom")
        for bad in ("cmd.exe", "path.bat", "settings.toml"):
            with self.assertRaises(ValueError):
                self.commit(replace(link,path=str(self.root/bad)))
        with self.assertRaises(ValueError):
            self.commit(replace(link,section="key]\ncommand"))
        self.assertEqual(list(self.root.iterdir()),[])

    def test_custom_toml_header_and_following_table(self):
        link=replace(self.target(),app="custom",section="custom_servers")
        saved,_=self.commit(link)
        with self.path.open("a",encoding="utf8") as f:
            f.write("# untouched\n[another]\nname='ok'\n")
        self.commit(saved,True)
        text=self.path.read_text(encoding="utf8")
        self.assertIn("# untouched",text)
        self.assertEqual(C.parse(text,"toml"),{"another":{"name":"ok"}})

    def test_discovery_environment_overrides(self):
        with patch.dict(os.environ,dict(CODEX_HOME=str(self.root),APPDATA=str(self.root))):
            self.assertEqual(Path(C.default_link("codex").path),self.root/"config.toml")
            self.assertEqual(Path(C.default_link("desktop").path),self.root/"Claude"/"claude_desktop_config.json")

    def test_ownership_remains_after_revoke_for_cleanup(self):
        snap=Snapshot(Target(uid(),uid()),"test")
        hub=Hub(self.root,snap)
        cid,key=hub.create("app",{"build.read":"allow"})
        data=asdict(self.target())
        hub.save_connection(cid,data)
        hub.set_online(True)
        hub.request(key,uid(),snap.target,"info",{})
        self.assertIsNone(hub.last_call(cid))
        with self.assertRaises(ApiError):
            hub.request(key,uid(),snap.target,"runtime",{})
        self.assertIsNone(hub.last_call(cid))
        hub.request(key,uid(),snap.target,"build",{})
        self.assertTrue(hub.last_call(cid))
        hub.change(cid,"revoke")
        hub.close()
        hub=Hub(self.root,snap)
        self.addCleanup(hub.close)
        self.assertEqual(hub.connection(cid),data)
        hub.delete_clients([cid])
        self.assertIsNone(hub.connection(cid))

    def test_export_contains_no_key(self):
        for app in ("codex","generic","desktop","code","build"):
            link=C.default_link(app)
            contents=C.export(self.profile,link)
            self.assertNotIn("nd4_",contents)
            self.assertIn(self.profile,contents)

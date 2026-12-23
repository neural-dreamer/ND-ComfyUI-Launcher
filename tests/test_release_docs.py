# SPDX-License-Identifier: GPL-3.0-or-later
"""Check published guides against shipped routes, tools and localized files."""
from pathlib import Path
import json
import re
import unittest
from urllib.parse import unquote

import nd_api_spec
import nd_mcp

ROOT = Path(__file__).resolve().parents[1]
GUIDES = ("SETUP", "CONNECTIONS", "MCP", "LOCAL_API", "OPERATIONS", "SERVICE",
          "GENERATION", "GRAPH_PILOT", "DATA", "RELEASE")
LANGUAGES = ("", ".ru", ".zh-CN")


class ReleaseDocs(unittest.TestCase):
    def test_guides_have_equivalent_examples_and_navigation(self):
        for stem in GUIDES:
            variants = [f"{stem}{s}.md" for s in LANGUAGES]
            reference = None
            for name in variants:
                text = (ROOT / "docs" / name).read_text("utf8")
                for variant in variants:
                    self.assertIn(f"]({variant})", text)
                code = re.findall(r"^```.*?^```|`([^`\n]+)`",text,re.M|re.S)
                examples = re.findall(r"^```.*?^```",text,re.M|re.S)
                technical = (sorted(code), examples)
                if reference is None:
                    reference = technical
                self.assertEqual(reference, technical, name)

    def test_documented_routes_scopes_and_arguments(self):
        spec = nd_api_spec.specification()
        self.assertEqual(spec, json.loads((ROOT/"docs/openapi.json").read_text("utf8")))
        by_op = {op: name for name,(op,_) in nd_mcp.TOOLS.items()}
        expected = set()
        for path,routes in spec["paths"].items():
            for method,route in routes.items():
                op = route["operationId"]
                tool = by_op.pop(op,None)
                scope = route.get("x-required-permission","—")
                args = "—"
                if tool:
                    self.assertEqual(scope,nd_mcp.scope(op))
                    args = ", ".join(nd_mcp.schema(op)["properties"]) or "—"
                else:
                    self.assertIn(op, ("schema", "discover"))
                expected.add(f"| {method.upper()} {path} | {tool or '—'} | {scope} | {args} |")
        self.assertFalse(by_op)
        for suffix in LANGUAGES:
            lines = (ROOT/"docs"/f"LOCAL_API{suffix}.md").read_text("utf8").splitlines()
            self.assertEqual(expected, {line for line in lines if line.startswith(("| GET ", "| POST "))})

    def test_local_build_instructions(self):
        for suffix, script in zip(LANGUAGES, ("build_exe_EN.bat", "build_exe.bat", "build_exe_ZH.bat")):
            for stem in ("README", "docs/SETUP", "docs/RELEASE"):
                page = ROOT / f"{stem}{suffix}.md"
                text = page.read_text("utf8")
                self.assertIn(script, text, page)
                if stem != "docs/RELEASE":
                    for item in ("Source code (zip)", "ND_Launcher.exe", "ND_Launcher_MCP.exe",
                                 "python_embeded", "dist", ".build_venv"):
                        self.assertIn(item, text, page)
                self.assertNotRegex(text, r"(?i)windows-x64[.]zip|SHA256SUMS|EXE-SHA256", page)

    def test_both_launchers_built_in_all_languages(self):
        for lang in ("", "_EN", "_ZH"):
            script = (ROOT/f"build_exe{lang}.bat").read_text("utf8")
            self.assertLess(script.index('set "PYTHONIOENCODING=utf-8"'), script.index("--fetch-icons"))
            self.assertLess(script.index("tools\\make_version_info.py"), script.index("ND_Launcher_MCP.spec"))
            self.assertLess(script.index("ND_Launcher_MCP.spec"), script.index("ND_Launcher.spec"))
        for exe,metadata in (("ND_Launcher","version_info.txt"),("ND_Launcher_MCP","mcp_version_info.txt")):
            spec = (ROOT/f"{exe}.spec").read_text("utf8")
            self.assertIn(f"version='{metadata}'", spec)
        self.assertIn("'chrome_extension'",(ROOT/"ND_Launcher.spec").read_text("utf8"))

    def test_local_links_and_fragments(self):
        paths = [*ROOT.glob("*.md"), *ROOT.glob("docs/**/*.md"), *ROOT.glob("chrome_extension/*.md")]
        for page in paths:
            text = page.read_text("utf8")
            for match in re.finditer(r'\]\(([^)\n]+)\)|<img[^>]+src="([^"]+)"',text):
                url = (match[1] or match[2]).strip("<>")
                if re.match(r"^[a-z]+:", url):
                    continue
                rel,_,anchor = unquote(url).partition("#")
                target = page.parent / rel if rel else page
                location = f"{page.name} -> {url}"
                self.assertTrue(target.is_file(), location)
                self.assertTrue(target.resolve().is_relative_to(ROOT), location)
                current = page.parent
                for part in Path(rel).parts:
                    if part == "..":
                        current = current.parent
                    else:
                        self.assertIn(part,{p.name for p in current.iterdir()},location)
                        current = current/part
                if anchor:
                    body = target.read_text("utf8")
                    ids = set(re.findall(r'<a id="([^"]+)"',body))
                    ids.update(re.sub(r"[^\w\- ]","",s.lower()).replace(" ","-")
                               for s in re.findall(r"^#+ (.+)$",body,re.M))
                    self.assertIn(anchor,ids,location)

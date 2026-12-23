# SPDX-License-Identifier: GPL-3.0-or-later
import unittest
from unittest.mock import Mock
from nd_graph_run import Assignment, Managed, compatible_server, Refused


class ComfyVersions(unittest.TestCase):
    def test_versions(self):
        for version in ("0.48.0", "0.48.1", "0.49.0", "0.49.3", "0.50.0", "0.100.0", "1.0.0", "10.0.0"):
            self.assertTrue(compatible_server(version))
        for version in ("0.48.0rc1", "0.48.0.dev1", "v0.49.3-15-gabc", "0.49.3+local",
                        "0.49.3-dev", "0.50.0rc1", "0.50.0.dev42", "0.50.0+git.abcd", "0.49.3-15-gabc"):
            self.assertTrue(compatible_server(version), version)
        for version in (None, 42, [], "", " ", "git\nbranch", "x"*129, "0.47.9", "0.47.9.dev1",
                        "v0.47.99-15-gabc", "ComfyUI 0.47.9rc1", "0.47+local", "0.047.1", "0.9.99"):
            self.assertFalse(compatible_server(version), version)
        self.assertFalse(compatible_server("0.49.3", "0.47.0"))

    def test_label_requires_live_queue_and_schema(self):
        from unittest.mock import call
        doc = dict(comfy="0.48.0", components=["EmptyImage"], model_sha256=None)
        graph = {"1": dict(class_type="EmptyImage", inputs={"width": 64})}
        for label in ("master", "nightly", "custom build", "git-745ef2a", "dev", "RC"):
            for field in ("width", "other"):
                server = Mock()
                server.request.side_effect = [
                    {"system": {"comfyui_version": label}},
                    {"exec_info": {"queue_remaining": 2}},
                    {"EmptyImage": {"input": {"required": {field: ["INT"]}}}},
                ]
                if field == "width":
                    self.assertEqual(Managed.check(server, doc, graph), label)
                else:
                    with self.assertRaisesRegex(Refused, "schema_changed"):
                        Managed.check(server, doc, graph)
                self.assertEqual(server.request.call_args_list,
                                 [call("/system_stats"), call("/prompt"), call("/object_info/EmptyImage")])

    def test_unknown_label_bad_prompt_response(self):
        for response in (None, [], {}, ValueError(), {"exec_info": []},
                         *({"exec_info": {"queue_remaining": n}} for n in (True, None, -1, "0"))):
            server = Mock()
            server.request.side_effect = [{"system": {"comfyui_version": "nightly"}}, response]
            with self.assertRaisesRegex(Refused, "queue_unknown"):
                Managed.check(server, {"comfy": "0.48.0"}, {})
            server.request.assert_called_with("/prompt")
            self.assertEqual(server.request.call_count, 2)

    def test_live_schema_still_checked(self):
        server = Mock()
        doc = dict(comfy="0.48.0", components=["EmptyImage"], model_sha256=None)
        graph = {"1": dict(class_type="EmptyImage", inputs={"width": 64})}
        for field, error in (("width", None), ("unknown", "schema_changed")):
            server.request.side_effect = [
                {"system": {"comfyui_version": "1.0.0"}},
                {"EmptyImage": {"input": {"required": {field: ["INT"]}}}},
            ]
            if error:
                with self.assertRaisesRegex(Refused, error):
                    Managed.check(server, doc, graph)
            else:
                self.assertEqual(Managed.check(server, doc, graph), "1.0.0")

    def test_cancel_checks_server_and_only_addresses_the_owned_job(self):
        for version, expected in (("0.48.0", True), ("0.49.3", True), ("0.50.0", True), ("1.0.0", True), ("0.47.9", False),
                                  ("master", True), ("0.48.0rc1", True), ("0.47.9+local", False)):
            with self.subTest(version=version):
                service = Mock()
                row = {"ticket": "ticket", "first": {"prompt_id": "job"}}
                service.reserve.return_value = row
                service.server.locate.return_value = ("running", None)
                service.server.request.side_effect = [
                    {"system": {"comfyui_version": version}}, {"cancelled": True}]
                state = Assignment.cancel(service, row, "first")
                self.assertEqual(state, {"halted": True, "dispatched": expected})
                if expected:
                    service.server.request.assert_called_with("/api/jobs/job/cancel", json={})
                else:
                    service.server.request.assert_called_once_with("/system_stats")
                self.assertEqual(Assignment.cancel(service, row, "first"), state)
                self.assertEqual(service.server.request.call_count, 2 if expected else 1)

    def test_unreadable_version(self):
        for response in (None, [], {}, {"system": []}, {"system": {}}):
            server = Mock()
            server.request.return_value = response
            with self.assertRaisesRegex(Refused, "unsupported_server"):
                Managed.check(server, {"comfy": "0.48.0"}, {})
            server.request.assert_called_once_with("/system_stats")

    def test_changed_video_api(self):
        doc = dict(name="media", comfy="0.48.0", components=["SaveVideo"], model_sha256=None)
        graph = {"1": dict(class_type="SaveVideo", inputs={"format": "mp4"})}
        for info in ([], {"SaveVideo": {"input": {"required": []}}},
                     {"SaveVideo": {"input": {"required": {"format": ["STRING"]}}}}):
            server = Mock()
            server.request.side_effect = [{"system": {"comfyui_version": "0.50.0"}}, info]
            with self.assertRaisesRegex(Refused, "schema_changed"):
                Managed.check(server, doc, graph)

    def test_cancel_unavailable_observes_without_global_interrupt_or_retry(self):
        from unittest.mock import call
        for receipt in (Refused("not_confirmed"), None, [], {}, {"cancelled": "yes"}, {"cancelled": False}):
            service = Mock()
            row = {"ticket": "ticket", "first": {"prompt_id": "owned"}}
            service.reserve.return_value = row
            service.server.locate.return_value = ("queued", None)
            service.server.request.side_effect = [{"system": {"comfyui_version": "1.0.0"}}, receipt]
            for _ in range(2):
                self.assertEqual(Assignment.cancel(service, row, "first"), dict(halted=True, dispatched=False))
            service.write.assert_called_once_with(row, "observe_only")
            self.assertEqual(service.server.request.call_args_list,
                             [call("/system_stats"), call("/api/jobs/owned/cancel", json={})])

"""Admission and completion for Launcher operations. No UI, network or real installs."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import nd_operations as ops  # noqa: E402


class OperationsTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.a, self.b = [Path(temp.name) / part / "ComfyUI" for part in ("one", "two")]
        for folder in self.a, self.b:
            folder.mkdir(parents=True)
        self.launch = Mock()
        self.busy = Mock(return_value=False)
        self.release = Mock()
        self.acquire = Mock(return_value=self.release)
        self.s = self.service(self.a)
        self.client = self.s.register_client(allow_start=True)

    def service(self, root):
        return ops.Operations(root, launch=self.launch, busy=self.busy, acquire=self.acquire)

    def start(self, client=None, target=None):
        return self.s.start(client or self.client, ops.Request(target or self.s.target))

    def test_ids_are_distinct_and_bound_to_target(self):
        job = self.start()
        self.assertEqual(job.state, "starting")
        ids = {job.client_id, job.request.request_id, job.request.target.instance_id,
               job.request.target.build_id, job.job_id, job.process_id}
        self.assertEqual(len(ids), 6)
        self.assertNotIn(None, ids)
        self.launch.assert_called_once_with(job)
        self.s.ready(job)
        self.assertEqual(job.state, "ready")
        self.s.finish(job)
        self.assertEqual(job.state, "finished")
        self.assertIsNone(self.s.active)
        self.release.assert_called_once_with()

    def test_auth_precedes_busy_and_never_takes_lease(self):
        self.busy.return_value = True
        for client in (self.s.register_client(), ops.Client(self.client.client_id)):
            denied = self.start(client)
            self.assertEqual(denied.state, "forbidden")
            self.assertIsNone(denied.job_id)
        self.busy.assert_not_called()
        self.acquire.assert_not_called()
        self.launch.assert_not_called()

    def test_revocation_is_checked_for_each_request(self):
        self.s.revoke(self.client)
        self.assertEqual(self.start().state, "forbidden")
        self.launch.assert_not_called()

    def test_same_folder_name_and_other_launcher_are_not_authority(self):
        second = self.service(self.a)
        other = self.service(self.b)
        self.assertEqual(second.target.build_id, self.s.target.build_id)
        self.assertNotEqual(second.target.instance_id, self.s.target.instance_id)
        self.assertNotEqual(other.target.build_id, self.s.target.build_id)
        for target in (second.target, ops.Target(other.target.build_id, self.s.target.instance_id)):
            self.assertEqual(self.start(target=target).state, "wrong_target")
        self.launch.assert_not_called()

    def test_directory_replaced_in_place(self):
        self.a.rename(self.a.with_name("saved"))
        self.a.mkdir()
        self.assertEqual(self.start().state, "wrong_target")
        self.launch.assert_not_called()

    def test_missing_root(self):
        s = self.service(None)
        self.assertEqual(s.start(s.owner, ops.Request(s.target)).state, "no_build")
        self.launch.assert_not_called()

    def test_switch_rejects_stale_target_and_old_grant(self):
        old = self.s.target
        self.assertTrue(self.s.bind(self.b))
        self.assertEqual(self.start(self.s.owner, old).state, "wrong_target")
        self.assertEqual(self.start().state, "forbidden")
        self.launch.assert_not_called()

    def test_ui_then_client_and_reverse(self):
        for first, second in ((self.s.owner, self.client), (self.client, self.s.owner)):
            job = self.start(first)
            self.assertEqual(job.state, "starting")
            self.assertEqual(self.start(second).state, "busy")
            self.s.ready(job)
            self.assertEqual(self.start(second).state, "busy")
            self.assertFalse(self.s.bind(self.b))
            self.s.finish(job)
        self.assertEqual(self.launch.call_count, 2)

    def test_busy_backend_and_other_instance(self):
        self.busy.return_value = True
        for client in (self.s.owner, self.client):
            self.assertEqual(self.start(client).state, "busy")
        self.acquire.assert_not_called()
        self.busy.return_value = False
        self.acquire.return_value = None
        self.assertEqual(self.start().state, "busy")
        self.assertIsNone(self.s.active)
        self.launch.assert_not_called()

    def test_reentrant_start_is_blocked_before_dispatch(self):
        nested = []
        self.launch.side_effect = lambda _: nested.append(self.start())
        self.start(self.s.owner)
        self.assertEqual(nested[0].state, "busy")
        self.launch.assert_called_once()

    def test_start_exception_releases_and_allows_retry(self):
        self.launch.side_effect = RuntimeError("launch")
        with self.assertRaises(RuntimeError):
            self.start()
        self.release.assert_called_once()
        self.launch.side_effect = None
        self.assertEqual(self.start().state, "starting")

    def test_late_completion_cannot_release_next_job(self):
        old = self.start()
        self.s.finish(old, failed=True)
        current = self.start()
        self.s.finish(old)
        self.s.ready(old)
        self.assertIs(self.s.active, current)
        self.assertEqual(old.state, "failed")
        self.assertNotEqual(old.process_id, current.process_id)
        self.assertEqual(current.state, "starting")
        self.release.assert_called_once()

    def test_client_cannot_run_maintenance(self):
        for op in ops.MAINTENANCE:
            result = self.s.begin_maintenance(self.client, op, ops.Request(self.s.target))
            self.assertEqual(result.state, "forbidden")
        self.acquire.assert_not_called()

    def test_exclusive_pairs_including_duplicate_install_and_update_restore(self):
        def begin(op):
            if op == ops.START:
                return self.start()
            return self.s.begin_maintenance(self.s.owner, op, ops.Request(self.s.target))

        for first in (ops.START, *ops.MAINTENANCE):
            current = begin(first)
            self.assertIsNotNone(current.job_id)
            for second in (ops.START, *ops.MAINTENANCE):
                with self.subTest(first=first, second=second):
                    self.assertEqual(begin(second).state, "busy")
            self.s.finish(current)
        self.assertEqual(self.release.call_count, 4)

    def test_worker_cannot_bypass_owner_thread(self):
        with ThreadPoolExecutor(max_workers=1) as pool:
            with self.assertRaises(RuntimeError):
                pool.submit(self.start).result()
        self.launch.assert_not_called()

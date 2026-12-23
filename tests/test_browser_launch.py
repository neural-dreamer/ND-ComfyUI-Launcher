"""Browser readiness belongs to the current ComfyUI process, not each log line."""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, call, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import nd_launcher as launcher  # noqa: E402

Window = launcher.MainWindow
Process = launcher.QProcess


class Console:
    feed = launcher.Console.feed
    reset_stream = getattr(launcher.Console, "reset_stream", None)

    def __init__(self, window):
        self._buf = {}
        self.append_line = Mock()
        self.system = Mock()
        self.line_received = Mock()
        self.line_received.emit.side_effect = window._on_line


class Session:
    """Use actual launcher slots and console framing without a GUI or network."""
    start_comfy = Window.start_comfy
    _launch_comfy = Window._launch_comfy
    _schedule_start = Window._schedule_start
    _operation_busy = Window._operation_busy
    _service_busy = Window._service_busy
    restart_comfy = Window.restart_comfy
    stop_comfy = Window.stop_comfy
    running = Window.running
    handle_remote = Window.handle_remote
    open_browser = Window.open_browser
    _on_line = Window._on_line
    _on_comfy_error = Window._on_comfy_error
    _on_comfy_finished = Window._on_comfy_finished

    def __init__(self):
        self.root = Path(".")
        self.python_exe = Path("python.exe")
        self.proc = self.server_url = None
        self._restart_pending = self.transferring = False
        self.tasks = Mock(busy=False)
        self.operations = launcher.ops.Operations(self.root, launch=self._launch_comfy,
                                                  busy=self._operation_busy, acquire=lambda _: Mock())
        self.current_options = Mock(return_value={"attention": ""})
        self._clear_generation_progress = Mock()
        self._ensure_example_image = Mock()
        self.build_args = Mock(return_value=[])
        self.command_text = Mock(return_value="python.exe")
        self.console = Console(self)
        self.upload_state = Mock()
        self.chk_browser = Mock()
        self.chk_browser.isChecked.return_value = True
        self.set_status = Mock()
        self.go = Mock()
        self.bring_to_front = Mock()
        self.open_url = Mock()


def emit(signal, *args):
    signal.connect.call_args.args[0](*args)


def output(proc, data):
    proc.readAllStandardOutput.return_value = data.encode()
    emit(proc.readyReadStandardOutput)


def ready(proc, url):
    output(proc, f"[INFO] To see the GUI go to: {url}\r\n")


class BrowserLaunchTests(unittest.TestCase):
    def setUp(self):
        self.w = Session()
        self.p = self.start()

    def start(self, fail=False):
        p = Mock()
        p.state.return_value = Process.Running
        if fail:
            p.start.side_effect = lambda: emit(p.errorOccurred, Process.FailedToStart)
        with patch.object(launcher, "QProcess", return_value=p,
                          FailedToStart=Process.FailedToStart, NotRunning=Process.NotRunning):
            self.w.start_comfy()
        p.start.assert_called_once()
        return p

    def test_listen_dual_stack_and_repeated_line(self):
        for url in ("http://0.0.0.0:8188", "http://[::]:8188", "http://0.0.0.0:8188"):
            ready(self.p, url)
        self.w.open_url.assert_called_once_with("http://127.0.0.1:8188")

    def test_first_address_stays_selected_in_reverse_order(self):
        ready(self.p, "http://[::1]:18288")
        ready(self.p, "http://127.0.0.1:18288")
        self.w.open_url.assert_called_once_with("http://[::1]:18288")
        self.assertEqual(self.w.server_url, "http://[::1]:18288")

    def test_ipv6_only_wildcard_uses_ipv6_loopback(self):
        ready(self.p, "http://[::]:8188")
        self.w.open_url.assert_called_once_with("http://[::1]:8188")

    def test_fragmented_readiness_and_unrelated_output(self):
        self.w._on_line("To see the GUI go to: localhost:8188", "task")
        output(self.p, "To see the GUI ")
        self.w.open_url.assert_not_called()
        output(self.p, "go to: localhost:8188\nTo see the GUI go to: localhost:8188\n")
        self.w.open_url.assert_called_once_with("http://localhost:8188")

    def test_disabled_does_not_replay_when_enabled_later(self):
        self.w.chk_browser.isChecked.return_value = False
        ready(self.p, "http://127.0.0.1:8188")
        self.w.chk_browser.isChecked.return_value = True
        ready(self.p, "http://[::1]:8188")
        self.w.open_url.assert_not_called()
        self.w.open_browser()
        self.w.open_url.assert_called_once_with("http://127.0.0.1:8188")

    def test_explicit_open_and_shortcut_are_independent(self):
        url = "https://127.0.0.1:8189"
        ready(self.p, url)
        self.w.open_browser()
        self.w.handle_remote(["--autostart", "--minimized"])
        self.w.handle_remote([])
        self.w.bring_to_front.assert_called_once()
        self.assertEqual(self.w.open_url.call_args_list, [call(url)] * 3)

    def test_finish_resets_readiness_and_discards_partial_line(self):
        ready(self.p, "localhost:8188")
        output(self.p, "To see the GUI go to: ")
        emit(self.p.finished, 0, Process.NormalExit)
        self.assertIsNone(self.w.server_url)
        new = self.start()
        output(new, "old.invalid:8188\n")
        ready(new, "localhost:8189")
        self.assertEqual(self.w.open_url.call_args_list,
                         [call("http://localhost:8188"), call("http://localhost:8189")])

    def test_late_output_error_and_exit_cannot_change_new_session(self):
        emit(self.p.finished, 1, Process.CrashExit)
        new = self.start()
        ready(self.p, "old.invalid:8188")
        emit(self.p.errorOccurred, Process.FailedToStart)
        emit(self.p.finished, 1, Process.CrashExit)
        self.assertIs(self.w.proc, new)
        ready(new, "localhost:8189")
        self.w.open_url.assert_called_once_with("http://localhost:8189")

    def test_failed_start_can_retry(self):
        emit(self.p.errorOccurred, Process.FailedToStart)
        failed = self.start(fail=True)
        self.w.set_status.assert_called_with("stopped")
        self.assertIsNone(self.w.proc)
        self.assertIsNone(self.w.server_url)
        ready(failed, "old.invalid:8188")
        ready(self.start(), "localhost:8188")
        self.w.open_url.assert_called_once_with("http://localhost:8188")

    def test_delayed_shortcut_cannot_start_a_newly_selected_build(self):
        emit(self.p.finished, 0, Process.NormalExit)
        with patch.object(launcher, "QTimer") as timer, tempfile.TemporaryDirectory() as folder:
            self.w.handle_remote(["--autostart", "--minimized"])
            self.assertTrue(self.w.operations.bind(Path(folder)))
            with patch.object(self.w, "start_comfy") as start:
                timer.singleShot.call_args.args[-1]()
                start.assert_not_called()

    def test_stopping_ignores_last_readiness_and_releases_job(self):
        job = self.w.operations.active
        self.w.stop_comfy()
        ready(self.p, "localhost:8188")
        self.w.open_url.assert_not_called()
        emit(self.p.finished, 1, Process.CrashExit)
        self.assertEqual(job.state, "finished")
        self.assertIsNone(self.w.operations.active)

    def test_failed_process_releases_and_late_exit_preserves_next_job(self):
        job = self.w.operations.active
        emit(self.p.errorOccurred, Process.FailedToStart)
        self.assertEqual(job.state, "failed")
        new = self.start()
        current = self.w.operations.active
        emit(self.p.finished, 1, Process.CrashExit)
        ready(new, "localhost:8188")
        self.assertIs(self.w.operations.active, current)
        self.assertEqual(current.state, "ready")

    def test_restart_gets_one_new_auto_open(self):
        ready(self.p, "localhost:8188")
        self.w.restart_comfy()
        self.p.kill.assert_called_once()
        with patch.object(launcher, "QTimer") as timer:
            emit(self.p.finished, 1, Process.CrashExit)
            timer.singleShot.assert_called_once()
            with patch.object(self.w, "start_comfy") as start:
                timer.singleShot.call_args.args[-1]()
                start.assert_called_once_with()
        new = self.start()
        ready(new, "localhost:8188")
        ready(new, "localhost:8188")
        self.assertEqual(self.w.open_url.call_args_list, [call("http://localhost:8188")] * 2)

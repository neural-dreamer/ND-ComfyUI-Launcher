# SPDX-License-Identifier: GPL-3.0-or-later
"""No real drive probes, GUI windows or network filesystem access."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication, QObject

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from nd_notifications import DiskMonitor, volumes


class DiskMonitorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def setUp(self):
        self.owner = QObject()
        self.owner.root = "E:/build"
        self.owner.cfg = {"disk_alerts_enabled": False, "model_paths": ["X:/models", "Z:/vae"]}
        self.probe = self.enterContext(patch("nd_notifications.disk_measurement"))
        self.thread = self.enterContext(patch("nd_notifications.Thread"))
        self.monitor = DiskMonitor(self.owner)
        self.addCleanup(self.monitor.timer.stop)

    def configure(self, **cfg):
        self.owner.cfg.update(disk_alerts_enabled=True)
        self.owner.cfg.update(cfg)
        self.monitor.configure()

    def run_worker(self, level):
        self.probe.return_value = {"space": level}
        self.thread.call_args.kwargs["target"]()

    def test_disabled_has_no_timer_or_probe(self):
        self.monitor.refresh()
        self.assertFalse(self.monitor.timer.isActive())
        self.thread.assert_not_called()
        self.probe.assert_not_called()

    def test_same_drive_and_unc_share_only_once(self):
        self.assertEqual(volumes("E:/build", "e:/backups"), {"E:": ("both", "E:/build")})
        self.assertEqual(len(volumes("//Nas/Shared/build", "//NAS/shared/store")), 1)
        self.assertEqual(len(volumes("//Nas/a/build", "//NAS/b/store")), 2)
        self.configure(backup_dir="e:/backups")
        self.run_worker("low")
        self.probe.assert_called_once_with("build", self.owner.root)
        self.assertEqual(self.monitor.timer.interval(), 30000)

    def test_per_drive_exclusion_stops_io_and_model_paths_never_polled(self):
        self.configure(backup_dir="Y:/archive", disk_alerts_ignored=["E:"])
        self.run_worker("critical")
        self.probe.assert_called_once_with("backups", "Y:/archive")
        self.assertEqual(list(self.monitor.warnings), ["Y:"])
        self.configure(disk_alerts_ignored=["E:", "Y:"])
        self.assertFalse(self.monitor.timer.isActive())
        self.assertFalse(self.monitor.warnings)

    def test_disabled_while_measurement_in_flight(self):
        self.configure(backup_dir="Y:/archive")
        old = self.monitor.generation
        self.configure(disk_alerts_enabled=False)
        self.monitor.finish(old, {"E:": {"space": "critical"}})
        self.assertFalse(self.monitor.busy)
        self.assertFalse(self.monitor.warnings)
        self.assertEqual(self.thread.call_count, 1)

    def test_path_switch_rejects_stale_results(self):
        self.configure()
        old = self.monitor.generation
        self.owner.root = "D:/build"
        self.configure()
        self.monitor.finish(old, {"E:": {"space": "critical"}})
        self.assertFalse(self.monitor.warnings)
        self.run_worker("low")
        self.assertEqual(list(self.monitor.warnings), ["D:"])

    def test_dismiss_recovery_and_escalation_are_independent(self):
        self.configure(backup_dir="Y:/archive")
        self.run_worker("low")
        self.monitor.dismiss("E:")
        self.monitor.refresh()
        self.run_worker("low")
        self.assertEqual(list(self.monitor.warnings), ["Y:"])
        self.monitor.refresh()
        self.run_worker("critical")
        self.assertEqual(len(self.monitor.warnings), 2)
        self.monitor.dismiss("E:")
        for level in ("critical", "low", "ok"):
            self.monitor.refresh()
            self.run_worker(level)
            self.assertNotIn("E:", self.monitor.warnings)
        self.monitor.refresh()
        self.run_worker("low")
        self.assertEqual(len(self.monitor.warnings), 2)

"""Theme contract and adaptive card geometry (Qt isolated from QCoreApplication)."""
import os
from pathlib import Path
import subprocess
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import nd_launcher as ui


def luminance(rgb):
    channels = [int(rgb[i:i+2], 16) / 255 for i in (1, 3, 5)]
    def linear(x):
        return x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4
    return sum(linear(x) * weight for x, weight in zip(channels, (.2126, .7152, .0722)))


def contrast(a, b):
    dark, light = sorted((luminance(a), luminance(b)))
    return (light + .05) / (dark + .05)


class Themes(unittest.TestCase):
    def test_saved_names_and_fallback(self):
        self.assertEqual(list(ui.THEMES), ["neon", "fog", "classic", "sakura", "frost", "lime_noir"])
        self.assertEqual(ui.DEFAULT_THEME, "neon")

    def test_translations_and_tokens(self):
        for theme in ui.THEMES.values():
            self.assertEqual(set(theme["tokens"]), set(ui.THEMES["neon"]["tokens"]))
            for lang in ("en", "zh"):
                for key in ("name", "desc"):
                    self.assertTrue(ui.TRANSLATIONS[lang][theme[key]])

    def test_new_themes_contrast(self):
        for key in ("sakura", "frost", "lime_noir"):
            c = ui.THEMES[key]["tokens"]
            for fg in ("TEXT", "MUTED", "GREEN", "YELLOW", "RED", "CYAN", "PINK"):
                for bg in ("BG", "SURFACE", "SURFACE2", "ALT_ROW"):
                    self.assertGreaterEqual(contrast(c[fg], c[bg]), 4.5, (key, fg, bg))
            for end in ("CYAN", "PINK", "ACC_H1", "ACC_H2"):
                self.assertGreaterEqual(contrast(c[end], c["ON_ACCENT"]), 4.5)
            self.assertGreaterEqual(contrast(c["CONSOLE_TEXT"], c["CONSOLE_BG"]), 7)
            self.assertGreaterEqual(contrast(c["DIS_TEXT"], c["DIS_BG"]), 3)
        lime = ui.THEMES["lime_noir"]["tokens"]
        self.assertGreater(ui.QColor(lime["GREEN"]).hue() - ui.QColor(lime["CYAN"]).hue(), 70)

    def test_theme_change_keeps_notifications_embedded(self):
        result = subprocess.run([sys.executable, "-B", __file__, "--notifications"],
                                env=dict(os.environ, QT_QPA_PLATFORM="offscreen", PYTHONUTF8="1"),
                                capture_output=True, encoding="utf8", errors="replace", timeout=120)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)

    def test_card_reflow(self):
        result = subprocess.run([sys.executable, "-B", __file__, "--grid"],
                                env=dict(os.environ, QT_QPA_PLATFORM="offscreen", PYTHONUTF8="1"),
                                capture_output=True, encoding="utf8", errors="replace", timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)


if __name__ == "__main__" and "--notifications" in sys.argv:
    from tempfile import TemporaryDirectory
    from PySide6.QtCore import QEvent, QObject

    class WindowWatch(QObject):
        def eventFilter(self, obj, event):
            if event.type() == QEvent.Show and isinstance(obj, ui.QWidget) and obj.isWindow():
                popups.append(type(obj).__name__)
            return False

    with TemporaryDirectory() as folder:
        ui.CONFIG_PATH = Path(folder) / "nd_launcher.json"
        ui.detect_root = lambda: None
        ui.ApiControl.restore_listener = lambda self: None
        for name in ("_setup_tray", "_check_launcher_update", "_start_browser_bridge", "_platform_startup"):
            setattr(ui.MainWindow, name, lambda self: None)
        app = ui.QApplication([])
        window = ui.MainWindow()
        window.show()
        app.processEvents()
        popups = []
        watch = WindowWatch()
        app.installEventFilter(watch)
        window.disk_monitor.warnings = {"D:": dict(space="low", volume="D:", total_bytes=500 << 30,
                                                  free_bytes=42 << 30, role="build")}
        window.notices.render()
        window.nav_buttons["settings"].click()
        for index, theme in enumerate([*list(ui.THEMES)[1:], "neon"]):
            if index == 2:
                window.api.pending_ids = {"test"}
            if index == 4:
                window.disk_monitor.warnings.clear()
            window.theme_buttons[theme].click()
            app.processEvents()
            assert ui.get_theme() == theme
            assert window.notices.isVisible() and not window.notices.isWindow()
            assert window.notices.review.isVisible() == (index >= 2)
        window.api.pending_ids.clear()
        window.notices.sync()
        assert not window.notices.isVisible()
        app.removeEventFilter(watch)
        assert not popups, popups


if __name__ == "__main__" and "--grid" in sys.argv:
    app = ui.QApplication([])
    app.setStyle(ui.LauncherStyle())
    tokens = ui.C
    ui.apply_theme("obsolete")
    assert ui.get_theme() == "neon"
    for lang in ("ru", "en", "zh"):
        ui.set_lang(lang)
        for theme in ui.THEMES:
            ui.apply_theme(theme)
            assert tokens is ui.C and tokens == ui.THEMES[theme]["tokens"]
            assert "@CYAN" not in app.styleSheet()
            cards = [ui.ThemeCard(k, v) for k, v in ui.THEMES.items()]
            grid = ui.ThemeGrid(cards)
            grid.show()
            for width, cols in ((1160, 3), (760, 2), (380, 1), (1160, 3)):
                grid.resize(width, grid.height())
                for _ in range(3):
                    app.processEvents()
                assert grid.cols == cols, (lang, theme, width, grid.cols)
                for i, card in enumerate(cards):
                    assert grid.rect().contains(card.geometry()), (width, card.geometry())
                    assert not any(card.geometry().intersects(other.geometry()) for other in cards[:i])
                    d, t = card.description, card.title
                    assert d.height() >= d.heightForWidth(d.width()), (lang, width, d.text(), d.geometry())
                    assert t.width() >= t.sizeHint().width(), (lang, width, t.text(), t.geometry())
            grid.close()

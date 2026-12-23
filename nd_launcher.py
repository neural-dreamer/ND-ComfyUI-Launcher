#!/usr/bin/env python
# -*- coding: utf-8 -*-
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Neural Dreamer
"""
ND · ComfyUI Launcher — https://github.com/neural-dreamer/ND-ComfyUI-Launcher
Лаунчер для портативной сборки ComfyUI (python_embeded).

Положи файл в корень сборки — рядом с папками python_embeded и ComfyUI.
Описания воркфлоу читаются из utils/*.ndesc (формат — см. docs/NDESC_FORMAT.md).

This program is free software: you can redistribute it and/or modify it under the terms of the
GNU General Public License as published by the Free Software Foundation, either version 3 of the
License, or (at your option) any later version. It is distributed WITHOUT ANY WARRANTY.
See the LICENSE file or <https://www.gnu.org/licenses/>.
"""
import sys
import os
import re
import json
import html
import math
import time
import stat
import shlex
import shutil
import codecs
import subprocess
import base64
import hashlib
import getpass
import secrets
from pathlib import Path

from PySide6.QtCore import (QTranslator, QLibraryInfo, QLocale, Qt, QObject, QProcess, QProcessEnvironment, QSharedMemory, QTimer, QUrl, QRectF, QPointF, QSize,
                            QThread, Signal, QEvent, QVariantAnimation, QEasingCurve)
from PySide6.QtGui import (QColor, QFont, QPainter, QPainterPath, QLinearGradient, QPen, QBrush, QIcon, QPixmap,
                           QDesktopServices, QImage, QTextCursor, QTextCharFormat, QTextDocument, QGuiApplication, QPalette, QRegion)
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QFrame, QVBoxLayout, QHBoxLayout, QGridLayout, QLabel,
    QPushButton, QComboBox, QDialog, QDialogButtonBox, QCheckBox, QSpinBox, QDoubleSpinBox, QLineEdit, QPlainTextEdit, QTextBrowser,
    QStackedWidget, QFileDialog, QMessageBox, QProgressBar, QTreeWidget, QTreeWidgetItem,
    QHeaderView, QInputDialog, QProxyStyle, QStyle, QGraphicsDropShadowEffect, QScrollArea, QButtonGroup, QTableWidget,
    QTableWidgetItem, QAbstractItemView, QSizePolicy, QSystemTrayIcon, QMenu, QAbstractButton, QRadioButton,
)

# ─────────────────────────────── локализация ──────────────────────────────────
# Исходные строки в коде — русские; они же ключи словарей в nd_i18n.py.
if not getattr(sys, "frozen", False):
    sys.path.insert(0, str(Path(__file__).resolve().parent))  # python_embeded (._pth) не видит папку скрипта
from nd_browser import BrowserServer, PORT as BROWSER_PORT
from nd_extension_install import STORE_URL, load_catalog, browser_spec, extension_browsers, prepare_extension, open_store_page, needs_store_addon
import nd_backup as backup
import nd_backend as penv
import nd_backend_install as penv_install
import nd_modelpaths as modelpaths
import nd_resolution as resolution
import nd_inspection
import nd_operations as ops
import nd_nodes as nodes
from nd_nodes_qt import Packages
from nd_layout_qt import adjustable, columns, panes, workflow_heading, WorkflowSectionButton
from nd_api_qt import ApiControl
from nd_inspection import observe_line, run_event, safe_flags
from nd_notifications import DiskMonitor, DiskSettings, NotificationBar
import nd_wfinstall as wfi
import nd_workflow_downloads as wf_downloads

try:
    from nd_i18n import TRANSLATIONS
except Exception:
    TRANSLATIONS = {}

LANGS = [("ru", "РУ", "Русский"), ("en", "EN", "English"), ("zh", "中文", "中文")]  # подпись кнопки — на своём языке
QT_LOCALES = {"ru": "ru", "en": "en", "zh": "zh_CN"}
_LANG = "ru"
_qt_translator = None


def set_lang(code):
    global _LANG
    _LANG = code if code in {c for c, _, _ in LANGS} else "ru"


def get_lang():
    return _LANG


def tr(s, *args, **kw):
    """Перевод строки интерфейса. Шаблоны используют {0}, {1}… как str.format."""
    if _LANG != "ru":
        s = TRANSLATIONS.get(_LANG, {}).get(s, s)
    if args or kw:
        try:
            return s.format(*args, **kw)
        except Exception:
            return s
    return s


def install_qt_translator(code):
    """Стандартные кнопки Qt (Да/Нет, Отмена) на выбранном языке, если файлы переводов Qt доступны."""
    global _qt_translator
    app = QApplication.instance()
    if not app:
        return
    if _qt_translator:
        app.removeTranslator(_qt_translator)
        _qt_translator = None
    t = QTranslator(app)
    loc = QT_LOCALES.get(code, "en")
    try:
        path = QLibraryInfo.path(QLibraryInfo.TranslationsPath)
    except Exception:
        path = ""
    if loc != "en" and t.load(f"qtbase_{loc}", path):
        app.installTranslator(t)
        _qt_translator = t
    QLocale.setDefault(QLocale(loc))


APP_TITLE = "ND · ComfyUI Launcher"
VERSION = "1.4.0"
DEFAULT_PORT = 8188
BRAND_NAME = "Neural Dreamer"
REPO_URL = "https://github.com/neural-dreamer/ND-ComfyUI-Launcher"
# аргументы, которые добавляются к любому пресету запуска
# Флаги, включаемые галочками на вкладке «Запуск» (по умолчанию все включены): ключ конфига → аргументы.
LAUNCH_FLAGS = [("arg_manager", ["--enable-manager"]),
                ("arg_manager_legacy", ["--enable-manager-legacy-ui"])]

def upload_arg(argv):
    values=[]
    for i,a in enumerate(argv):
        if a.split("=",1)[0]=="--max-upload-size":
            values.append(a.partition("=")[2] if "=" in a else argv[i+1] if i+1<len(argv) else "")
    if not values:
        return None
    if len(values)!=1 or not re.fullmatch("[0-9]{1,7}",values[0]) or not 1<=int(values[0])<=1048576:
        return False
    return int(values[0])


def valid_upload(argv):
    return upload_arg(argv) is not False


def upload_caption(argv,active=None):
    if not valid_upload(argv):
        return tr("Проверьте --max-upload-size. Укажите один положительный лимит в МБ.")
    def label(args):
        n=upload_arg(args)
        return str(n)+" "+tr("МБ") if n else tr("По умолчанию ComfyUI")
    if active is None:
        return label(argv)
    return tr("Применено")+ " · "+label(active)+(" → "+label(argv) if upload_arg(active)!=upload_arg(argv) else "")


# ─────────────────────────────────── темы ─────────────────────────────────────
# CYAN / PINK — два конца фирменного градиента; где они равны, акцент плоский.
THEMES = {
    "neon": dict(
        name="Неон", desc="Фирменный неон Neural Dreamer",
        tokens=dict(
            BG="#0a0a12", SURFACE="#11111c", SURFACE2="#191928", BORDER="#26263a", BORDER_STRONG="#3a3a55",
            TEXT="#e9e9f4", MUTED="#8b8ba6", CYAN="#00e5ff", PINK="#ff2bd6", GREEN="#3dffa0", YELLOW="#ffd84d",
            RED="#ff4d6d", ON_ACCENT="#07070d", ACC_H1="#66f2ff", ACC_H2="#ff73e6",
            SEL="rgba(0,229,255,90)", SEL_MID="rgba(0,229,255,60)", SEL_SOFT="rgba(0,229,255,45)",
            NAV1="rgba(0,229,255,48)", NAV2="rgba(255,43,214,10)", ACC2_SOFT="rgba(255,43,214,30)",
            LINK_HOVER="rgba(255,43,214,22)", DIS_TEXT="#4f4f66", DIS_BORDER="#1c1c2b", DIS_BG="#13131f",
            CONSOLE_BG="#05050a", CONSOLE_TEXT="#c4c4d6", ALT_ROW="#141422",
            R_SM="6px", R_IN="8px", R_BTN="10px", R_LG="12px", R_PANEL="14px", R_PILL="16px",
            GLOW1=(0, 229, 255, 150), GLOW2=(255, 43, 214, 110),
        )),
    "fog": dict(
        name="Туманная ночь", desc="Спокойные серо-синие тона, как мокрый асфальт",
        tokens=dict(
            BG="#181b20", SURFACE="#1f2329", SURFACE2="#272c33", BORDER="#333942", BORDER_STRONG="#46505c",
            TEXT="#d6dbe2", MUTED="#8b939f", CYAN="#86a4bf", PINK="#9a9ec4", GREEN="#88b59c", YELLOW="#cbb87a",
            RED="#c7848c", ON_ACCENT="#13161a", ACC_H1="#9bb6cd", ACC_H2="#adb0d0",
            SEL="rgba(134,164,191,95)", SEL_MID="rgba(134,164,191,70)", SEL_SOFT="rgba(134,164,191,50)",
            NAV1="rgba(134,164,191,40)", NAV2="rgba(134,164,191,6)", ACC2_SOFT="rgba(154,158,196,28)",
            LINK_HOVER="rgba(134,164,191,22)", DIS_TEXT="#59616c", DIS_BORDER="#262b31", DIS_BG="#1c2025",
            CONSOLE_BG="#13161a", CONSOLE_TEXT="#c2c8d0", ALT_ROW="#22262c",
            R_SM="5px", R_IN="7px", R_BTN="8px", R_LG="10px", R_PANEL="12px", R_PILL="14px",
            GLOW1=(134, 164, 191, 45), GLOW2=(0, 0, 0, 0),
        )),
    "classic": dict(
        name="Классик", desc="Классическая тёмная тема Windows",
        tokens=dict(
            BG="#202020", SURFACE="#2b2b2b", SURFACE2="#323232", BORDER="#3d3d3d", BORDER_STRONG="#575757",
            TEXT="#ffffff", MUTED="#a6a6a6", CYAN="#4cc2ff", PINK="#4cc2ff", GREEN="#6ccb5f", YELLOW="#fce100",
            RED="#ff99a4", ON_ACCENT="#000000", ACC_H1="#47b1e8", ACC_H2="#47b1e8",
            SEL="rgba(76,194,255,80)", SEL_MID="rgba(76,194,255,60)", SEL_SOFT="rgba(255,255,255,22)",
            NAV1="rgba(255,255,255,18)", NAV2="rgba(255,255,255,18)", ACC2_SOFT="rgba(76,194,255,30)",
            LINK_HOVER="rgba(255,255,255,14)", DIS_TEXT="#6e6e6e", DIS_BORDER="#353535", DIS_BG="#2a2a2a",
            CONSOLE_BG="#0c0c0c", CONSOLE_TEXT="#cccccc", ALT_ROW="#2f2f2f",
            R_SM="4px", R_IN="4px", R_BTN="4px", R_LG="6px", R_PANEL="8px", R_PILL="4px",
            GLOW1=(0, 0, 0, 0), GLOW2=(0, 0, 0, 0),
        )),
    "sakura": dict(
        name="Сакура", desc="Розовые лепестки и сирень на сливовом фоне",
        tokens=dict(
            BG="#160f19", SURFACE="#211724", SURFACE2="#302135", BORDER="#49334a", BORDER_STRONG="#865c80",
            TEXT="#fff1f6", MUTED="#c4a8bf", CYAN="#ffabc9", PINK="#c6a6ff", GREEN="#67e5bc", YELLOW="#ffda83",
            RED="#ff8276", ON_ACCENT="#230e23", ACC_H1="#ffc7d9", ACC_H2="#d6c1ff",
            SEL="rgba(255,171,201,66)", SEL_MID="rgba(255,171,201,52)", SEL_SOFT="rgba(255,171,201,38)",
            NAV1="rgba(255,171,201,54)", NAV2="rgba(198,166,255,12)", ACC2_SOFT="rgba(198,166,255,35)",
            LINK_HOVER="rgba(198,166,255,23)", DIS_TEXT="#91788d", DIS_BORDER="#372638", DIS_BG="#241a27",
            CONSOLE_BG="#120c15", CONSOLE_TEXT="#ecdbe6", ALT_ROW="#281c2b",
            R_SM="6px", R_IN="9px", R_BTN="12px", R_LG="14px", R_PANEL="16px", R_PILL="18px",
            GLOW1=(255, 140, 184, 85), GLOW2=(185, 128, 255, 55),
        )),
    "frost": dict(
        name="Иней", desc="Ледяной голубой и лаванда на глубоком синем",
        tokens=dict(
            BG="#0c1829", SURFACE="#13253b", SURFACE2="#1c334d", BORDER="#405e7c", BORDER_STRONG="#789cbd",
            TEXT="#f0f8ff", MUTED="#b2c8df", CYAN="#89e4ff", PINK="#bbaaff", GREEN="#64e7b5", YELLOW="#ffdc85",
            RED="#ff918d", ON_ACCENT="#09172e", ACC_H1="#bcf0ff", ACC_H2="#d4caff",
            SEL="rgba(137,228,255,58)", SEL_MID="rgba(137,228,255,46)", SEL_SOFT="rgba(137,228,255,35)",
            NAV1="rgba(137,228,255,55)", NAV2="rgba(187,170,255,12)", ACC2_SOFT="rgba(187,170,255,35)",
            LINK_HOVER="rgba(187,170,255,26)", DIS_TEXT="#7891ad", DIS_BORDER="#29415b", DIS_BG="#17293e",
            CONSOLE_BG="#071323", CONSOLE_TEXT="#d4e7fa", ALT_ROW="#172c44",
            R_SM="4px", R_IN="6px", R_BTN="8px", R_LG="10px", R_PANEL="12px", R_PILL="14px",
            GLOW1=(137, 228, 255, 70), GLOW2=(187, 170, 255, 45),
        )),
    "lime_noir": dict(
        name="Lime Noir", desc="Яркий лайм на матовом чёрном",
        tokens=dict(
            BG="#090b09", SURFACE="#121510", SURFACE2="#1e221b", BORDER="#343a2c", BORDER_STRONG="#717f58",
            TEXT="#f2f6e9", MUTED="#afb9a3", CYAN="#ccff4a", PINK="#91e74c", GREEN="#45e7c0", YELLOW="#ffc65b",
            RED="#ff807d", ON_ACCENT="#0d1605", ACC_H1="#dfff82", ACC_H2="#aaf673",
            SEL="rgba(204,255,74,58)", SEL_MID="rgba(204,255,74,47)", SEL_SOFT="rgba(204,255,74,32)",
            NAV1="rgba(204,255,74,48)", NAV2="rgba(145,231,76,9)", ACC2_SOFT="rgba(145,231,76,32)",
            LINK_HOVER="rgba(145,231,76,24)", DIS_TEXT="#7b856e", DIS_BORDER="#293021", DIS_BG="#151911",
            CONSOLE_BG="#050705", CONSOLE_TEXT="#e1e8d9", ALT_ROW="#171b14",
            R_SM="3px", R_IN="5px", R_BTN="6px", R_LG="8px", R_PANEL="10px", R_PILL="12px",
            GLOW1=(204, 255, 74, 55), GLOW2=(145, 231, 76, 20),
        )),
}
DEFAULT_THEME = "neon"
C = dict(THEMES[DEFAULT_THEME]["tokens"])
_THEME = DEFAULT_THEME


def apply_theme(tid):
    """Меняет текущие цвета (C) и таблицу стилей приложения."""
    global _THEME
    _THEME = tid if tid in THEMES else DEFAULT_THEME
    C.clear()
    C.update(THEMES[_THEME]["tokens"])
    app = QApplication.instance()
    if app:
        app.setStyleSheet(build_qss())


def get_theme():
    return _THEME


def glow_effect(parent, rgba, blur):
    """Свечение по цвету темы; в темах без неона — без эффекта."""
    if not rgba or rgba[3] == 0:
        return None
    g = QGraphicsDropShadowEffect(parent)
    g.setBlurRadius(blur)
    g.setOffset(0, 0)
    g.setColor(QColor(*rgba))
    return g


# Приглушённая палитра для карточек описаний воркфлоу: длинный текст читается легче, чем на неоновых акцентах.
DESC = dict(TEXT="#d3d3e0", HEAD="#93c9d6", TAG="#bfa5d3", OK="#8cc9a4", BAD="#d98e98", LINK="#a3c2e6")


# ─────────────────────────────── пути и конфиг ───────────────────────────────

def app_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


CONFIG_PATH = app_dir() / "nd_launcher.json"


def brand_dir() -> Path:
    """Папка brand: в собранном .exe она зашита внутрь (распаковывается PyInstaller во временную папку),
    при запуске из исходников лежит рядом с nd_launcher.py."""
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS) / "brand"
    return app_dir() / "brand"


def load_links(bdir: Path = None):
    bdir = Path(bdir or brand_dir())
    try:
        data = json.loads((bdir / "links.json").read_text("utf-8-sig"))
        links = data.get("links", []) if isinstance(data, dict) else data
        return [l for l in links if isinstance(l, dict) and str(l.get("url", "")).strip()]
    except Exception:
        return []


def link_host(url: str) -> str:
    m = re.match(r"^(?:[a-z]+://)?([^/?#]+)", url.strip(), re.I)
    return (m.group(1) if m else url).lower()


def link_slug(url: str) -> str:
    host = link_host(url)
    host = re.sub(r"^(www|m)\.", "", host)
    return re.sub(r"[^a-z0-9]+", "", host.split(".")[0]) or "link"


def fetch_link_icons(bdir: Path, links=None, force=False, log=print):
    """Скачивает иконки сайтов (favicon) для ссылок в brand/icons. Только stdlib — работает без Qt."""
    import urllib.request
    bdir = Path(bdir)
    links = load_links(bdir) if links is None else links
    (bdir / "icons").mkdir(parents=True, exist_ok=True)
    changed = False
    for l in links:
        url = str(l.get("url", "")).strip()
        if not url:
            continue
        rel = l.get("icon") or f"icons/{link_slug(url)}.png"
        target = bdir / rel
        if target.exists() and not force:
            continue
        host = link_host(url)
        for src in (f"https://www.google.com/s2/favicons?domain={host}&sz=64",
                    f"https://icons.duckduckgo.com/ip3/{host}.ico"):
            try:
                req = urllib.request.Request(src, headers={"User-Agent": "Mozilla/5.0 ND-Launcher"})
                with urllib.request.urlopen(req, timeout=15) as r:
                    data = r.read()
                if len(data) < 60 or not (data[:8] == b"\x89PNG\r\n\x1a\n" or data[:4] == b"\x00\x00\x01\x00"):
                    continue
                if data[:4] == b"\x00\x00\x01\x00" and target.suffix.lower() == ".png":
                    target = target.with_suffix(".ico")
                    rel = str(Path(rel).with_suffix(".ico")).replace("\\", "/")
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
                if l.get("icon") != rel:
                    l["icon"] = rel
                    changed = True
                log(f"иконка: {l.get('title') or host} ← {src.split('/')[2]}")
                break
            except Exception:
                pass
        else:
            log(f"не удалось скачать иконку для {host}")
    return changed


def is_root(p) -> bool:
    try:
        p = Path(p)
        return (p / "python_embeded" / "python.exe").exists() and (p / "ComfyUI" / "main.py").exists()
    except Exception:
        return False


def detect_root():
    base = app_dir()
    for c in (base, base.parent, base.parent.parent):
        if is_root(c):
            return c
    return None


def resolve_comfy(path):
    """Папка ComfyUI по пути к корню портативки или к самой папке ComfyUI."""
    try:
        p = Path(path)
        if (p / "ComfyUI" / "main.py").exists():
            return p / "ComfyUI"
        if (p / "main.py").exists():
            return p
    except Exception:
        pass
    return None


def find_git(root):
    g = shutil.which("git")
    if g:
        return g
    cands = [Path(r"C:\Program Files\Git\cmd\git.exe"), Path(r"C:\Program Files (x86)\Git\cmd\git.exe")]
    if root:
        cands += [Path(root) / "git" / "cmd" / "git.exe", Path(root) / "PortableGit" / "cmd" / "git.exe"]
    for c in cands:
        if c.exists():
            return str(c)
    return None


def node_base_name(name: str) -> str:
    return name[: -len(".disabled")] if name.endswith(".disabled") else name


def list_node_dirs(comfy: Path):
    cn = Path(comfy) / "custom_nodes"
    if not cn.exists() or nodes.linked(Path(comfy)) or nodes.linked(cn):
        return []
    return sorted([d for d in cn.iterdir() if not nodes.linked(d) and d.is_dir() and not d.name.startswith((".", "__"))],
                  key=lambda d: d.name.lower())


def parse_repo_url(text: str):
    """Ссылка на репозиторий ноды → dict(name, owner, host, branch, clone, zip, page) или None.
    Понимает: https://github.com/a/b, …/b.git, …/tree/<ветка>, git@github.com:a/b.git, a/b (сокращение GitHub)."""
    t = (text or "").strip().strip('"\'<>').rstrip("/")
    if not t:
        return None
    if re.match(r"^[\w.-]+/[\w.-]+$", t) and "." not in t.split("/")[0]:
        t = "https://github.com/" + t
    elif re.match(r"^(?:www\.)?[\w-]+(?:\.[\w-]+)+/", t, re.I):  # github.com/a/b без https://
        t = "https://" + t
    m = re.match(r"^(?:git\+)?(?:(https?)://(?:www\.)?|git@)([^/:\s]+)[/:]([^/\s]+)/([^/#?\s]+?)(?:\.git)?"
                 r"(?:/(?:tree|blob|src|-/tree)/([^?#\s]+))?/?(?:[?#]\S*)?$", t, re.I)
    if not m:
        return None
    scheme, host, owner, repo, branch = m.groups()
    host = host.lower()
    if not nodes.valid(repo) or not re.fullmatch(r"[\w.-]+", host) or not nodes.valid(owner) or not re.match(r"^[\w.-]+$", repo) or repo.lower() in ("archive", "releases"):
        return None
    branch = branch.split("/")[0] if branch else None
    clone = t if (not scheme and t.startswith("git@")) else f"https://{host}/{owner}/{repo}.git"
    zip_url = None
    if host == "github.com":
        zip_url = f"https://github.com/{owner}/{repo}/archive/" + (f"refs/heads/{branch}.zip" if branch else "HEAD.zip")
    return dict(name=repo, owner=owner, host=host, branch=branch, clone=clone, zip=zip_url,
                page=f"https://{host}/{owner}/{repo}")


def split_urls(text: str):
    return [u for u in re.split(r"[\s,;]+", text or "") if u.strip()]


# Проверка requirements.txt нод: каких пакетов не хватает в python_embeded (запускается через него же).
DEPS_CHECK_SCRIPT = r"""
import sys, json, os
from importlib import metadata
try:
    from packaging.requirements import Requirement
except Exception:
    from pip._vendor.packaging.requirements import Requirement
res = {}
for d in json.loads(sys.argv[1]):
    miss = []
    f = os.path.join(d, "requirements.txt")
    if os.path.isfile(f):
        for line in open(f, encoding="utf-8", errors="replace"):
            line = line.split(" #")[0].strip()
            if not line or line.startswith(("#", "-", "git+", "http")) or "://" in line:
                continue
            try:
                r = Requirement(line)
            except Exception:
                continue
            if r.marker is not None and not r.marker.evaluate():
                continue
            try:
                v = metadata.version(r.name)
            except metadata.PackageNotFoundError:
                miss.append(r.name)
                continue
            if r.specifier and not r.specifier.contains(v, prereleases=True):
                miss.append(r.name + str(r.specifier) + " (" + v + ")")
    res[d] = miss
print(json.dumps(res))
"""


# Скачивание ноды архивом, если git не установлен (запускается через python_embeded).
ZIP_INSTALL_SCRIPT = r"""
import sys, io, os, shutil, tempfile, zipfile, urllib.request
url, dest = sys.argv[1], sys.argv[2]
print("↓", url, flush=True)
req = urllib.request.Request(url, headers={"User-Agent": "ND-Launcher"})
data = urllib.request.urlopen(req, timeout=180).read()
tmp = tempfile.mkdtemp(prefix="nd_node_")
zipfile.ZipFile(io.BytesIO(data)).extractall(tmp)
items = [os.path.join(tmp, d) for d in os.listdir(tmp)]
src = items[0] if len(items) == 1 and os.path.isdir(items[0]) else tmp
shutil.move(src, dest)
print("✓", dest, flush=True)
"""

# ───────────────────────────── загрузка моделей ───────────────────────────────

MODEL_FOLDERS = ["checkpoints", "diffusion_models", "unet", "loras", "vae", "text_encoders", "clip", "clip_vision",
                 "controlnet", "model_patches", "upscale_models", "latent_upscale_models", "embeddings", "LLM",
                 "ipadapter", "style_models", "audio_encoders", "animatediff_models", "hypernetworks"]

CIVITAI_TYPE_FOLDER = {"checkpoint": "checkpoints", "lora": "loras", "locon": "loras", "dora": "loras",
                       "lycoris": "loras", "textualinversion": "embeddings", "vae": "vae", "controlnet": "controlnet",
                       "upscaler": "upscale_models", "hypernetwork": "hypernetworks",
                       "motionmodule": "animatediff_models"}

MODEL_EXTS = (".safetensors", ".gguf", ".ckpt", ".pt", ".pth", ".bin", ".sft", ".onnx")


def suggest_folder(path, model_type="", file_type=""):
    """Папка внутри ComfyUI/models для файла: по типу Civitai, по папкам в репозитории, по имени файла."""
    if (file_type or "").lower() == "vae":
        return "vae"
    mt = re.sub(r"[^a-z]", "", (model_type or "").lower())
    if CIVITAI_TYPE_FOLDER.get(mt):
        return CIVITAI_TYPE_FOLDER[mt]
    path = (path or "").replace("\\", "/")
    for seg in reversed([x.lower() for x in path.split("/")[:-1]]):
        for f in MODEL_FOLDERS:
            if seg == f.lower():
                return f
        if seg in ("text_encoder", "text_encoder_2", "text_encoder_3", "tokenizer_encoder"):
            return "text_encoders"
        if seg in ("transformer", "transformers"):
            return "diffusion_models"
        if seg in ("lora", "lycoris"):
            return "loras"
    name = path.rsplit("/", 1)[-1].lower()
    if not name.endswith(MODEL_EXTS):
        return ""
    if "lora" in name:
        return "loras"
    if re.search(r"(^|[_.-])vae([_.-]|$)|^ae\.", name):
        return "vae"
    if "controlnet" in name:
        return "controlnet"
    if re.search(r"(^|[^a-z0-9])\d+x[^a-z]|esrgan|upscal", name):
        return "upscale_models"
    if name.endswith(".gguf") and re.search(r"instruct|chat|-it[-_.]|gemma|llama|mistral|qwen\d", name):
        return "LLM"
    if re.search(r"t5xxl|umt5|clip_[lg]|text_?enc|qwen_?2\.5_?vl|qwen\d?_?vl|byt5|llava", name):
        return "text_encoders"
    return "diffusion_models"


def parse_model_url(text: str):
    """Ссылка → {"kind": "hf", repo, repo_type, revision, file, subdir} или {"kind": "civitai", host, model_id, version_id}."""
    import urllib.parse
    t = (text or "").strip().strip('"\'<>')
    if not t:
        return None
    m = re.match(r"^(?:https?://)?(?:www\.)?(civitai\.(?:com|red))/(.*)$", t, re.I)
    if m:
        host, rest = m.group(1).lower(), m.group(2)
        query = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit("http://x/" + rest).query))
        mv = re.match(r"api/download/models/(\d+)", rest)
        if mv:
            return dict(kind="civitai", host=host, model_id=None, version_id=int(mv.group(1)))
        mm = re.match(r"models/(\d+)", rest)
        if mm:
            vid = query.get("modelVersionId", "")
            return dict(kind="civitai", host=host, model_id=int(mm.group(1)), version_id=int(vid) if vid.isdigit() else None)
        return None
    m = re.match(r"^(?:https?://)?(?:www\.)?(?:huggingface\.co|hf\.co)/(.*)$", t, re.I)
    if m:
        rest = m.group(1).split("?")[0].split("#")[0].strip("/")
    elif re.match(r"^[\w.-]+/[\w.-]+$", t) and "." not in t.split("/")[0]:
        rest = t
    else:
        return None
    repo_type = "model"
    if rest.startswith("datasets/"):
        repo_type, rest = "dataset", rest[len("datasets/"):]
    elif rest.startswith(("spaces/", "docs/", "api/", "settings/")):
        return None
    parts = rest.split("/")
    if len(parts) < 2 or not all(parts[:2]):
        return None
    info = dict(kind="hf", repo="/".join(parts[:2]), repo_type=repo_type, revision="main", file=None, subdir=None)
    if len(parts) >= 4 and parts[2] in ("blob", "resolve", "tree"):
        info["revision"] = urllib.parse.unquote(parts[3])
        tail = "/".join(urllib.parse.unquote(x) for x in parts[4:]) or None
        info["subdir" if parts[2] == "tree" else "file"] = tail
    return info


class HttpError(Exception):
    def __init__(self, code, msg=""):
        super().__init__(msg or f"HTTP {code}")
        self.code = code


def http_get(url, headers=None, timeout=30):
    import urllib.request
    import urllib.error
    req = urllib.request.Request(url, headers={"User-Agent": f"ND-Launcher/{VERSION}", "Accept": "application/json",
                                               **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read(), r.headers
    except urllib.error.HTTPError as e:
        raise HttpError(e.code) from None
    except (urllib.error.URLError, OSError) as e:
        raise HttpError(0, str(getattr(e, "reason", e))) from None


def launcher_version_key(value):
    """Compare numeric release versions; ignore prereleases and unrelated tags."""
    match = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)", str(value).strip())
    return tuple(map(int, match.groups())) if match else None


def check_launcher_update():
    """Read release metadata and default-branch VERSION without running remote code."""
    api = "https://api.github.com/repos/neural-dreamer/ND-ComfyUI-Launcher"
    current = launcher_version_key(VERSION)
    candidates, errors = [], []
    try:
        data, _ = http_get(api + "/releases/latest", timeout=10)
        release = json.loads(data)
        version = launcher_version_key(release.get("tag_name", ""))
        if version and not release.get("draft") and not release.get("prerelease"):
            candidates.append((version, REPO_URL + "/releases/latest"))
    except Exception as exc:
        if getattr(exc, "code", None) != 404:
            errors.append(exc)
    # Works for repositories that publish source updates without GitHub Releases.
    try:
        data, _ = http_get(api + "/contents/nd_launcher.py", timeout=10)
        content = json.loads(data)
        if content.get("encoding") != "base64":
            raise ValueError("Unsupported GitHub content encoding")
        source = base64.b64decode(content["content"]).decode("utf-8-sig")
        match = re.search(r'^VERSION\s*=\s*[\'"]([^\'"]+)[\'"]', source, re.M)
        version = launcher_version_key(match.group(1)) if match else None
        if version is None:
            raise ValueError("Launcher VERSION not found")
        candidates.append((version, REPO_URL))
    except Exception as exc:
        errors.append(exc)
    newer = [item for item in candidates if current and item[0] > current]
    if newer:
        version, url = max(newer, key=lambda item: item[0])
        return {"version": ".".join(map(str, version)), "url": url}
    if errors and not candidates:   # ошибка — только если ни один источник не ответил
        raise errors[0]
    return None


def hf_resolve_url(repo, path, revision="main", repo_type="model"):
    """Прямая ссылка на файл Hugging Face (та же, что у кнопки «скачать» на сайте)."""
    import urllib.parse
    pre = "datasets/" if repo_type == "dataset" else ""
    return (f"https://huggingface.co/{pre}{repo}/resolve/{urllib.parse.quote(revision or 'main', safe='')}/"
            f"{urllib.parse.quote(path, safe='/')}")


def hf_fetch(info, token=""):
    """Список файлов репозитория Hugging Face (с учётом ветки и подпапки из ссылки)."""
    import urllib.parse
    base = "datasets" if info["repo_type"] == "dataset" else "models"
    url = (f"https://huggingface.co/api/{base}/{info['repo']}/tree/"
           f"{urllib.parse.quote(info['revision'], safe='')}?recursive=true&expand=false")
    hdr = {"Authorization": f"Bearer {token}"} if token else {}
    files, pages = [], 0
    while url and pages < 100:
        body, headers = http_get(url, hdr)
        for it in json.loads(body.decode("utf-8")):
            if it.get("type") != "file":
                continue
            lfs = it.get("lfs") or {}
            size = lfs.get("size") or it.get("size") or 0
            files.append({"path": it["path"], "size": int(size), "sha256": str(lfs.get("oid") or "")})
        m = re.search(r'<([^>]+)>;\s*rel="next"', headers.get("Link", "") or "")
        url = m.group(1) if m else None
        pages += 1
    if info.get("subdir"):
        pre = info["subdir"].rstrip("/") + "/"
        files = [f for f in files if f["path"].startswith(pre)]
    out = []
    for f in sorted(files, key=lambda x: x["path"].lower()):
        out.append(dict(name=f["path"], size=f["size"], note="", folder=suggest_folder(f["path"]),
                        checked=(f["path"] == info.get("file")), hf_path=f["path"], sha256=f["sha256"]))
    if info.get("file") and not any(f["checked"] for f in out):
        raise HttpError(404)
    title = info["repo"]
    sub = "Hugging Face" + (f" · {info['revision']}" if info["revision"] != "main" else "")
    return dict(source="hf", title=title, subtitle=sub, repo=info["repo"], repo_type=info["repo_type"],
                revision=info["revision"], versions=[dict(id=info["revision"], name=info["revision"], files=out)],
                selected=0)


def _civitai_api(host, path, token):
    hdr = {"Authorization": f"Bearer {token}"} if token else {}
    body, _ = http_get(f"https://{host}/api/v1/{path}", hdr)
    return json.loads(body.decode("utf-8"))


def civitai_fetch(info, token=""):
    """Версии и файлы модели Civitai. civitai.com отдаёт только часть каталога —
    если там модели нет, пробуем civitai.red (тот же аккаунт и те же id)."""
    hosts = [info["host"]] + [h for h in ("civitai.red", "civitai.com") if h != info["host"]]
    last = HttpError(404)
    for host in hosts:
        try:
            if info.get("model_id"):
                model = _civitai_api(host, f"models/{info['model_id']}", token)
            else:
                ver = _civitai_api(host, f"model-versions/{info['version_id']}", token)
                try:
                    model = _civitai_api(host, f"models/{ver['modelId']}", token)
                except HttpError:
                    m = ver.get("model") or {}
                    model = dict(name=m.get("name") or f"#{ver.get('modelId')}", type=m.get("type", ""),
                                 modelVersions=[ver])
            if not model.get("modelVersions"):
                raise HttpError(404)
            return civitai_normalize(model, host, info.get("version_id"))
        except HttpError as e:
            last = e
            if e.code != 404:
                raise
    raise last


def civitai_normalize(model, host, version_id=None):
    mtype = model.get("type") or ""
    versions, selected = [], 0
    for v in model.get("modelVersions") or []:
        files = []
        for f in v.get("files") or []:
            url = f.get("downloadUrl") or v.get("downloadUrl")
            if not url:
                continue
            url = re.sub(r"^https?://(?:www\.)?civitai\.(?:com|red)", f"https://{host}", url)
            meta = f.get("metadata") or {}
            note = " · ".join(str(x) for x in (f.get("type"), meta.get("fp"), meta.get("size"), meta.get("format")) if x)
            size = int(float(f.get("sizeKB") or f.get("sizeKb") or 0) * 1024)
            files.append(dict(name=f.get("name") or f"file_{f.get('id')}", size=size, note=note, url=url,
                              sha256=str((f.get("hashes") or {}).get("SHA256") or "").lower(),
                              folder=suggest_folder(f.get("name") or "", mtype, f.get("type")),
                              checked=bool(f.get("primary"))))
        if files and not any(x["checked"] for x in files):
            files[0]["checked"] = True
        if version_id and v.get("id") == version_id:
            selected = len(versions)
        label = " · ".join(str(x) for x in (v.get("name"), v.get("baseModel")) if x) or f"#{v.get('id')}"
        versions.append(dict(id=v.get("id"), name=label, files=files))
    return dict(source="civitai", host=host, title=model.get("name") or "Civitai",
                subtitle=f"Civitai · {mtype}" if mtype else "Civitai", versions=versions, selected=selected)


def disk_free(path):
    """(свободно байт, корень диска) для папки, даже если она ещё не создана."""
    p = Path(path)
    while not p.exists() and p != p.parent:
        p = p.parent
    try:
        return shutil.disk_usage(p).free, (p.anchor or str(p))
    except OSError:
        return None, (p.anchor or str(p))


FOLDER_ALIASES = {"text_encoders": ("clip",), "clip": ("text_encoders",),
                  "diffusion_models": ("unet",), "unet": ("diffusion_models",)}


def _yaml_unquote(v):
    v = v.strip()
    if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
        inner = v[1:-1]
        return inner.replace("\\\\", "\\") if v[0] == '"' else inner
    return v


def _is_abs_path(pth):
    return os.path.isabs(pth) or bool(re.match(r"^[A-Za-z]:[\\/]|^\\\\", pth))


def parse_extra_model_paths(text, yaml_dir):
    roots = []
    for s in modelpaths.parse(text, yaml_dir):
        folders = list(dict.fromkeys((k, p) for k, p in modelpaths.entry_paths(s) if k != "custom_nodes"))
        if s["enabled"] and folders:
            roots.append(dict(name=s["key"], base=s["base"], folders=folders, default=s["is_default"]))
    return roots


# Запуск hf CLI внутри python_embeded — работает и со старым huggingface-cli, и с новым hf.
HF_CLI_SHIM = r"""
import sys, types
# python_embeded has no venv module, but recent huggingface_hub imports it on every hf run
# (only needed to install CLI extensions). An empty stub is enough for downloads.
for _name in ("venv", "ensurepip"):
    try:
        __import__(_name)
    except ImportError:
        sys.modules[_name] = types.ModuleType(_name)
try:
    from huggingface_hub.cli.hf import main
except ImportError:
    try:
        from huggingface_hub.commands.huggingface_cli import main
    except ImportError:
        print("huggingface_hub is not installed", flush=True)
        sys.exit(9)
sys.argv = ["hf"] + sys.argv[1:]
sys.exit(main())
"""

# Многопоточная загрузка (Civitai): одна подписанная ссылка на хранилище, файл качается кусками в N соединений.
# Коды выхода: 3 — нет доступа (нужен токен), 4 — не найдено, 5 — ошибка HTTP, 6 — сеть, 7 — размер не совпал,
# 11 — сервер ограничил частоту запросов (HTTP 429) и не пустил даже после ожидания.
FAST_DL_SCRIPT = r"""
import os, sys, json, time, hashlib, threading, urllib.request, urllib.error, urllib.parse
url, dest, conns = sys.argv[1], sys.argv[2], max(1, min(32, int(sys.argv[3])))
want_sha = (sys.argv[4] if len(sys.argv) > 4 else "").strip().lower()
if os.environ.get("ND_DL_NO_OVERWRITE") == "1" and os.path.exists(dest):
    print("Destination already exists; not overwritten", flush=True)
    sys.exit(10)
token = os.environ.get("ND_DL_TOKEN", "")
refresh_url = os.environ.get("ND_DL_REFRESH_URL", "")
refresh_token = os.environ.get("ND_DL_REFRESH_TOKEN", "")
fallback_url = os.environ.get("ND_DL_FALLBACK_URL", "")
UA = "ND-Launcher"
def fmt(n):
    for u in ("B", "KB", "MB", "GB"):
        if n < 1024 or u == "GB":
            return ("%.0f %s" if u in ("B", "KB") else "%.1f %s") % (n, u)
        n /= 1024.0
class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None
opener = urllib.request.build_opener(NoRedirect)
def req(u, auth, rng=None):
    h = {"User-Agent": UA}
    if auth:
        h["Authorization"] = "Bearer " + auth
    if rng:
        h["Range"] = "bytes=%d-%d" % rng
    return urllib.request.Request(u, headers=h)
class Fatal(Exception):
    def __init__(self, code, msg):
        Exception.__init__(self, msg)
        self.code = code
TRANSIENT = (429, 500, 502, 503, 504)
def host_of(u):
    return urllib.parse.urlsplit(u).hostname or "?"
def retry_wait(e, attempt):
    # Retry-After от сервера (Civitai при лимите загрузок), иначе 5, 10, 20, 40 с.
    try:
        ra = int(e.headers.get("Retry-After", "")) if getattr(e, "headers", None) else 0
    except ValueError:
        ra = 0
    return max(1, min(120, ra or 5 * 2 ** attempt))
def open_hop(cur, auth):
    # Один шаг цепочки ссылок: временные ошибки (429, 5xx, обрыв сети) повторяем с паузой, остальные отдаём наверх.
    for attempt in range(5):
        try:
            return opener.open(req(cur, auth, (0, 0)), timeout=60)
        except urllib.error.HTTPError as e:
            if e.code not in TRANSIENT or attempt == 4:
                raise
            wait = retry_wait(e, attempt)
            print("HTTP %d from %s, retrying in %d s" % (e.code, host_of(cur), wait), flush=True)
        except (urllib.error.URLError, OSError) as e:
            if attempt == 4:
                raise
            wait = 5 * 2 ** attempt
            print("network error at %s (%s), retrying in %d s" % (host_of(cur), e, wait), flush=True)
        time.sleep(wait)
def resolve():
    # Редиректы проходим сами: после перехода на хранилище токен не отправляем, ссылка там уже подписана.
    cur, auth = url, token
    refreshed = False
    used_fallback = False
    for _ in range(10):
        try:
            resp = open_hop(cur, auth)
            return cur, auth, resp
        except urllib.error.HTTPError as e:
            if e.code in (401, 403) and fallback_url and not used_fallback:
                cur, auth, used_fallback = fallback_url, "", True
                continue
            if e.code in (401, 403) and refresh_url and not refreshed:
                cur, auth, refreshed = refresh_url, refresh_token, True
                continue
            loc = e.headers.get("Location") if e.code in (301, 302, 303, 307, 308) else None
            if not loc:
                raise Fatal(3 if e.code in (401, 403) else 4 if e.code == 404 else 11 if e.code == 429 else 5, "HTTP %d from %s" % (e.code, host_of(cur)))
            previous = cur
            cur = urllib.parse.urljoin(cur, loc)
            if urllib.parse.urlsplit(cur).netloc != urllib.parse.urlsplit(previous).netloc:
                auth = ""
    raise Fatal(5, "too many redirects")
started_at = time.monotonic()
def stage(message):
    print("[ND-DL +%.2fs] %s" % (time.monotonic() - started_at, message), flush=True)
stage("Resolving download URL")
try:
    cur, auth, resp = resolve()
except Fatal as e:
    print(e, flush=True)
    sys.exit(e.code)
except (urllib.error.URLError, OSError) as e:
    print("network:", e, flush=True)
    sys.exit(6)
status, cr, cl = resp.status, resp.headers.get("Content-Range", ""), resp.headers.get("Content-Length", "")
content_type = resp.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
resp.close()
stage("Response received; preparing partial file")
if os.environ.get("ND_DL_NO_OVERWRITE") == "1" and content_type in ("text/html", "application/json", "text/json"):
    print("Server returned a page instead of a model; check access and Civitai token", flush=True)
    sys.exit(3)
total = cr.rsplit("/", 1)[-1]
size = int(total) if status == 206 and total.isdigit() else (int(cl) if status == 200 and cl.isdigit() else 0)
ranged = status == 206 and size > 0
tmp, state_path = dest + ".ndpart", dest + ".ndpart.json"
CHUNK = 32 * 1024 * 1024
# Докачка: в .ndpart.json для каждого куска записано, до какого байта он уже скачан.
# Пауза в лаунчере просто останавливает процесс, а при следующем запуске качаются только недостающие байты.
parts = None
if ranged and os.path.exists(tmp) and os.path.exists(state_path):
    try:
        with open(state_path, encoding="utf-8") as fs:
            st = json.load(fs)
        if st.get("size") == size and st.get("chunk") == CHUNK and os.path.getsize(tmp) <= size:
            candidate_parts = {int(k): int(v) for k, v in st["parts"].items()}
            actual_size = os.path.getsize(tmp)
            if (set(candidate_parts) == set(range(0, size, CHUNK)) and
                all(start <= pos <= min(start + CHUNK, size) and
                    (pos == start or pos <= actual_size) for start, pos in candidate_parts.items())):
                parts = candidate_parts
    except Exception:
        parts = None
if parts is None:
    for f_ in (tmp, state_path):
        if os.path.exists(f_):
            os.remove(f_)
done, lock, errors, finished = [0], threading.Lock(), [], threading.Event()
link = {"cur": cur, "auth": auth, "at": time.time()}
def refresh_link(seen_at):
    # Подписанная ссылка на хранилище живёт ограниченное время: при 401/403 берём новую (один раз на всех).
    with lock:
        if link["at"] != seen_at:
            return
        try:
            c, a, r = resolve()
            r.close()
            link.update(cur=c, auth=a, at=time.time())
            print("\n[link refreshed]", flush=True)
        except Exception as e:
            print("\nrefresh failed:", e, flush=True)
def progress():
    hist = []
    while not finished.wait(1.0):
        now, d = time.time(), done[0]
        hist.append((now, d))
        hist = [h for h in hist if now - h[0] <= 8]
        speed = (d - hist[0][1]) / max(1e-3, now - hist[0][0]) if len(hist) > 1 else 0
        pct = int(d * 100 / size) if size else 0
        sys.stdout.write("\r%3d%%|%-20s| %s/%s [%s/s]" % (pct, "#" * (pct // 5), fmt(d), fmt(size) if size else "?", fmt(speed)))
        sys.stdout.flush()
threading.Thread(target=progress, daemon=True).start()
def prepare_random_access():
    # Never pre-size the file: Python/CRT truncate can write zeros on Windows.
    # Sparse mode only handles gaps between concurrently downloaded chunks.
    with open(tmp, "a+b") as f:
        if os.name == "nt":
            import ctypes, msvcrt
            from ctypes import wintypes
            ioctl = ctypes.WinDLL("kernel32", use_last_error=True).DeviceIoControl
            ioctl.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.c_void_p,
                              wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
                              ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
            ioctl.restype = wintypes.BOOL
            returned = wintypes.DWORD()
            if not ioctl(msvcrt.get_osfhandle(f.fileno()), 0x900C4,
                         None, 0, None, 0, ctypes.byref(returned), None):
                return False
    return True
if ranged and not prepare_random_access():
    print("Sparse files unavailable; using sequential download", flush=True)
    ranged = False
    parts = None
    for f_ in (tmp, state_path):
        if os.path.exists(f_):
            os.remove(f_)
stage("Partial file ready; mode=" + ("parallel ranges" if ranged else "sequential"))
if ranged:
    if parts is None:
        parts = {s: s for s in range(0, size, CHUNK)}
    else:
        done[0] = sum(p - s for s, p in parts.items())
        print("Resuming: %s of %s already downloaded" % (fmt(done[0]), fmt(size)), flush=True)
    queue = [(s, min(s + CHUNK, size) - 1) for s in sorted(parts) if parts[s] < min(s + CHUNK, size)]
    def save_state():
        with lock:
            data = json.dumps({"size": size, "chunk": CHUNK, "url": url, "parts": parts})
        try:
            with open(state_path + ".tmp", "w", encoding="utf-8") as fs:
                fs.write(data)
            os.replace(state_path + ".tmp", state_path)
        except OSError:
            pass
    def saver():
        while not finished.wait(2.0):
            save_state()
    save_state()
    threading.Thread(target=saver, daemon=True).start()
    def worker():
        while True:
            with lock:
                if not queue or errors:
                    return
                start, end = queue.pop(0)
            pos, tries = parts[start], 0
            while pos <= end:
                seen = link["at"]
                try:
                    # buffering=0: байты сразу уходят в ОС, поэтому записанный в .ndpart.json прогресс
                    # никогда не опережает реально записанные данные, даже если процесс остановят посреди куска.
                    with urllib.request.urlopen(req(link["cur"], link["auth"], (pos, end)), timeout=60) as r, open(tmp, "r+b", buffering=0) as f:
                        if r.status != 206:
                            raise IOError("no range support")
                        f.seek(pos)
                        while pos <= end:
                            b = r.read(min(1 << 20, end - pos + 1))
                            if not b:
                                break
                            written = f.write(b)
                            if written != len(b):
                                raise IOError("short disk write")
                            pos += len(b)
                            with lock:
                                if done[0] == 0:
                                    stage("First data block written")
                                done[0] += len(b)
                                parts[start] = pos
                    if pos <= end:
                        raise IOError("short read")
                except Exception as e:
                    if isinstance(e, urllib.error.HTTPError) and e.code in (401, 403, 410):
                        refresh_link(seen)
                    tries += 1
                    if tries > 6:
                        with lock:
                            errors.append(e)
                        return
                    if isinstance(e, urllib.error.HTTPError) and e.code in TRANSIENT:
                        time.sleep(retry_wait(e, min(tries, 3)))
                    else:
                        time.sleep(min(2 * tries, 10))
    threads = [threading.Thread(target=worker, daemon=True) for _ in range(conns)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    finished.set()
    save_state()
else:
    try:
        with urllib.request.urlopen(req(link["cur"], link["auth"]), timeout=60) as r, open(tmp, "wb") as f:
            while True:
                b = r.read(1 << 20)
                if not b:
                    break
                f.write(b)
                if done[0] == 0:
                    stage("First data block written")
                done[0] += len(b)
    except Exception as e:
        errors.append(e)
finished.set()
time.sleep(0.05)
sys.stdout.write("\n")
if errors:
    print("download failed:", errors[0], flush=True)
    sys.exit(11 if isinstance(errors[0], urllib.error.HTTPError) and errors[0].code == 429 else 6)
if size and os.path.getsize(tmp) != size:
    print("size mismatch", flush=True)
    sys.exit(7)
if want_sha:
    print("Checking SHA-256...", flush=True)
    h, got, t_last = hashlib.sha256(), 0, 0
    with open(tmp, "rb") as f:
        while True:
            b = f.read(8 << 20)
            if not b:
                break
            h.update(b)
            got += len(b)
            if size and time.time() - t_last > 1:
                t_last = time.time()
                sys.stdout.write("\rcheck %3d%%| %s/%s" % (got * 100 // size, fmt(got), fmt(size)))
                sys.stdout.flush()
    sys.stdout.write("\n")
    if h.hexdigest() != want_sha:
        print("SHA-256 mismatch: got %s, expected %s" % (h.hexdigest(), want_sha), flush=True)
        os.remove(tmp)
        if os.path.exists(state_path):
            os.remove(state_path)
        sys.exit(8)
    print("SHA-256 OK", flush=True)
if os.environ.get("ND_DL_NO_OVERWRITE") == "1":
    # On Windows rename fails atomically if another process created the target.
    try:
        os.rename(tmp, dest)
    except FileExistsError:
        print("Destination already exists; not overwritten", flush=True)
        sys.exit(10)
else:
    os.replace(tmp, dest)
if os.path.exists(state_path):
    os.remove(state_path)
print("OK", dest, flush=True)
"""


# ───────────────────────────── токены (шифрование) ────────────────────────────

def _dpapi(data: bytes, encrypt: bool) -> bytes:
    """Windows DPAPI: расшифровать может только этот пользователь Windows на этом компьютере."""
    import ctypes
    from ctypes import wintypes

    class BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]
    buf = ctypes.create_string_buffer(data, len(data))
    inp = BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    out = BLOB()
    fn = ctypes.windll.crypt32.CryptProtectData if encrypt else ctypes.windll.crypt32.CryptUnprotectData
    if not fn(ctypes.byref(inp), None, None, None, None, 0x1, ctypes.byref(out)):  # CRYPTPROTECT_UI_FORBIDDEN
        raise OSError("DPAPI failed")
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(ctypes.cast(out.pbData, ctypes.c_void_p))


def protect_secret(text: str) -> str:
    if not text:
        return ""
    if sys.platform == "win32":
        try:
            return "dpapi:" + base64.b64encode(_dpapi(text.encode("utf-8"), True)).decode("ascii")
        except Exception:
            pass
    return "b64:" + base64.b64encode(text.encode("utf-8")).decode("ascii")


def unprotect_secret(value: str) -> str:
    try:
        if value.startswith("dpapi:"):
            return _dpapi(base64.b64decode(value[6:]), False).decode("utf-8")
        if value.startswith("b64:"):
            return base64.b64decode(value[4:]).decode("utf-8")
    except Exception:
        return ""
    return value or ""


# ───────────────────────────────── браузеры ───────────────────────────────────

CHROMIUM_EXES = {"chrome.exe", "msedge.exe", "brave.exe", "opera.exe", "launcher.exe", "vivaldi.exe",
                 "browser.exe", "chromium.exe", "thorium.exe", "yandex.exe", "arc.exe"}


def detect_browsers():
    """Установленные браузеры Windows из реестра (StartMenuInternet): [(название, путь к exe)]."""
    if sys.platform != "win32":
        return []
    import winreg
    found, seen = [], set()
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        for base in (r"SOFTWARE\Clients\StartMenuInternet", r"SOFTWARE\WOW6432Node\Clients\StartMenuInternet"):
            try:
                root = winreg.OpenKey(hive, base)
            except OSError:
                continue
            i = 0
            while True:
                try:
                    sub = winreg.EnumKey(root, i)
                except OSError:
                    break
                i += 1
                try:
                    name = winreg.QueryValue(root, sub) or sub
                    cmd = winreg.QueryValue(root, sub + r"\shell\open\command")
                except OSError:
                    continue
                m = re.match(r'\s*"([^"]+)"|\s*(.+?\.exe)(?:\s|$)', cmd or "", re.I)
                exe = (m.group(1) or m.group(2)) if m else ""
                if exe and os.path.isfile(exe) and exe.lower() not in seen:
                    seen.add(exe.lower())
                    found.append((name, exe))
            winreg.CloseKey(root)
    return sorted(found, key=lambda x: x[0].lower())


def browser_args(exe, url, app_mode=False):
    name = re.split(r"[\\/]", exe)[-1].lower()
    if app_mode and name in CHROMIUM_EXES:
        return [f"--app={url}"]
    if "firefox" in name or "waterfox" in name or "librewolf" in name:
        return ["-new-tab", url]
    return [url]



def parse_post_update_commands(text):
    """One Windows-style Python invocation per line; no shell expansion."""
    commands = []
    for number, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith('#'):
            continue
        args, word, quoted, started, i = [], [], False, False, 0
        while i < len(line):
            char = line[i]
            if char in ' 	' and not quoted:
                if started:
                    args.append(''.join(word)); word, started = [], False
                i += 1
                continue
            if char == '\\':
                end = i
                while end < len(line) and line[end] == '\\':
                    end += 1
                count = end - i
                if end < len(line) and line[end] == '"':
                    word.extend('\\' * (count // 2))
                    if count % 2:
                        word.append('"'); i = end + 1
                    else:
                        i = end
                else:
                    word.extend('\\' * count); i = end
                started = True
                continue
            if char == '"':
                if quoted and i + 1 < len(line) and line[i + 1] == '"':
                    word.append('"'); i += 2
                else:
                    quoted = not quoted; i += 1
                started = True
                continue
            word.append(char); started = True; i += 1
        if quoted:
            raise ValueError(tr('Строка {0}: не закрыты двойные кавычки.', number))
        if started:
            args.append(''.join(word))
        if args and re.split(r'[\\/]', args[0])[-1].lower() in ('python', 'python.exe', 'python3', 'python3.exe'):
            args.pop(0)
        if args and args[0].lower() in ('pip', 'pip.exe'):
            args[:1] = ['-m', 'pip']
        if not args or args in (['-m'], ['-c']):
            raise ValueError(tr('Строка {0}: укажи аргументы Python или путь к скрипту.', number))
        commands.append((number, args))
    return commands


def fmt_size(n):
    n = float(n)
    for unit in (tr('Б'), tr('КБ'), tr('МБ'), tr('ГБ')):
        if n < 1024 or unit == tr('ГБ'):
            return f"{n:.0f} {unit}" if unit in (tr('Б'), tr('КБ')) else f"{n:.1f} {unit}"
        n /= 1024


DEFAULT_OPTIONS = dict(vram="", attention="", preview="", fast=False, fp8_unet=False, fp16_vae=False,
                       no_smart_mem=False, reserve_vram=0.0)

BUILTIN_PRESETS = {
    "Стандарт": {},
    "Экономия VRAM": dict(vram="--lowvram", fp8_unet=True, fp16_vae=True, preview="latent2rgb"),
    "Максимум скорости": dict(vram="--highvram", attention="--use-sage-attention", fast=True, preview="auto"),
    "Видео и большие модели": dict(reserve_vram=1.0, no_smart_mem=True, preview="latent2rgb"),
    "Только CPU": dict(vram="--cpu", preview="latent2rgb"),
}
CUSTOM = "Свой"

DEFAULT_CONFIG = dict(
    api_sound_enabled=True,
    root="", preset="Стандарт", options=dict(DEFAULT_OPTIONS), listen=False, port=DEFAULT_PORT,
    browser_capture=False, browser_pairing_key="", browser_show_downloads=True,
    check_launcher_updates=True,
    post_update_enabled=False, post_update_commands="", post_update_comfy=True, post_update_nodes=False,
    auto_browser=True, extra_args="", user_presets={}, deps_after_nodes_update=True,
    transfer_source="", transfer_policy="skip", transfer_models_mode="copy", transfer_node_deps=True, transfer_gentle=True,
    transfer_input_mode="copy", transfer_output_mode="copy",
    browser="", browser_app_mode=False,
    hf_token="", civitai_token="", dl_connections=8, dl_hf_cli=False, dl_last_folder="checkpoints", dl_custom_folders=[],
    minimize_to_tray=False, shortcut_name="ComfyUI Neural Dreamer", shortcut_minimized=False,
    arg_manager=True, arg_manager_legacy=False, arg_upload=True, upload_mib=999, legacy_ui_migrated=True,
    example_replace=True, example_custom="",
    install_deps=True, install_history=[], keep_cuda_torch=True, lang="ru", theme=DEFAULT_THEME,
    backend_extract="auto", backend_options={}, disk_alerts_enabled=True, disk_alerts_ignored=[],
)

VRAM_MODES = [
    ("Авто (по умолчанию)", ""),
    ("Low VRAM — мало видеопамяти", "--lowvram"),
    ("High VRAM — держать модели в VRAM", "--highvram"),
    ("GPU only — всё на видеокарте", "--gpu-only"),
    ("No VRAM — минимум видеопамяти", "--novram"),
    ("Только процессор (CPU)", "--cpu"),
]
ATTENTION_MODES = [
    ("Авто", ""),
    ("PyTorch SDPA", "--use-pytorch-cross-attention"),
    ("SageAttention", "--use-sage-attention"),
    ("FlashAttention", "--use-flash-attention"),
    ("Split cross-attention", "--use-split-cross-attention"),
    ("Quad cross-attention", "--use-quad-cross-attention"),
]
PREVIEW_MODES = [
    ("По умолчанию", ""),
    ("Авто", "auto"),
    ("Latent2RGB — быстро", "latent2rgb"),
    ("TAESD — качественно", "taesd"),
    ("Выключено", "none"),
]

FOLDERS = [
    ("ComfyUI", "ComfyUI"),
    ("Модели", "ComfyUI/models"),
    ("Checkpoints", "ComfyUI/models/checkpoints"),
    ("Diffusion models", "ComfyUI/models/diffusion_models"),
    ("LoRA", "ComfyUI/models/loras"),
    ("VAE", "ComfyUI/models/vae"),
    ("Text encoders", "ComfyUI/models/text_encoders"),
    ("LLM", "ComfyUI/models/LLM"),
    ("Upscale", "ComfyUI/models/upscale_models"),
    ("Кастом-ноды", "ComfyUI/custom_nodes"),
    ("Input", "ComfyUI/input"),
    ("Output", "ComfyUI/output"),
    ("Воркфлоу", "ComfyUI/user/default/workflows"),
    ("Описания (utils)", "utils"),
]

RESERVE_VRAM_STEPS = [0.0, 0.5, 1.0, 1.5, 2.0, 3.0, 4.0, 6.0, 8.0]

PAGES = [  # ключ, подпись, иконка, обернуть в прокрутку
    ("launch", "Запуск", "launch", True),
    ("console", "Консоль", "console", False),
    ("workflows", "Воркфлоу", "workflows", False),
    ("updates", "Обновления", "updates", True),
    ("backups", "Бэкапы", "backup", True),
    ("install", "Кастомные ноды", "install", True),
    ("models", "Загрузка моделей", "cloud", True),
    ("modelpaths", "Пути к моделям", "link", True),
    ("transfer", "Перенос", "transfer", True),
    ("folders", "Папки и ссылки", "folder", True),
    ("settings", "Настройки", "settings", True),
]


def encode_profile(d) -> str:
    raw = json.dumps(d, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def decode_profile(s: str):
    s = s.strip().strip('"')
    return json.loads(base64.urlsafe_b64decode(s + "=" * (-len(s) % 4)).decode("utf-8"))


def parse_cli(argv):
    """--autostart — сразу запустить ComfyUI; --minimized — стартовать свёрнутым;
    --profile=<base64> — настройки запуска, сохранённые в ярлыке."""
    cli = dict(autostart="--autostart" in argv, minimized="--minimized" in argv, profile=None)
    for a in argv:
        if a.startswith("--profile="):
            try:
                cli["profile"] = decode_profile(a.split("=", 1)[1])
            except Exception:
                pass
    return cli


def instance_key() -> str:
    # один экземпляр на каждую папку лаунчера (две разные сборки друг другу не мешают)
    h = hashlib.md5(str(app_dir()).lower().encode("utf-8")).hexdigest()[:10]
    try:
        user = re.sub(r"\W+", "", getpass.getuser()) or "user"
    except Exception:
        user = "user"
    return f"ND_ComfyUI_Launcher_{user}_{h}"


def load_config():
    cfg = json.loads(json.dumps(DEFAULT_CONFIG))
    try:
        if CONFIG_PATH.exists():
            data = json.loads(CONFIG_PATH.read_text("utf-8"))
            if isinstance(data, dict):
                opts = data.pop("options", {}) or {}
                migrate = "legacy_ui_migrated" not in data
                cfg.update(data)
                cfg["options"].update(opts)
                if migrate:   # в 1.3.0 классический интерфейс Manager выключен по умолчанию (раньше был включён)
                    cfg["arg_manager_legacy"] = False
    except Exception:
        pass
    return cfg


def save_config(cfg):
    try:
        CONFIG_PATH.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), "utf-8")
    except Exception:
        pass


# ─────────────────────────── описания воркфлоу (.ndesc) ───────────────────────

NDESC_NOT_FOUND = "Описания воркфлоу не найдены."


def norm_key(s: str) -> str:
    return str(s).replace(chr(92), "/").strip().lstrip("./").casefold().removeprefix("workflows/")


def resolution_text(code):
    return {
        "found": tr("Найдена"), "missing": tr("Не найдена"), "unavailable": tr("Каталог недоступен"),
        "multiple": tr("Несколько совпадений"), "different": tr("Другая версия"),
        "restart": tr("Требуется перезапуск"), "review": tr("Требуется проверка"),
        "package_missing": tr("Пакет не найден"), "disabled": tr("Пакет отключён"),
        "import_failed": tr("Ошибка импорта"), "library_missing": tr("Не найдена библиотека Python"),
        "class_missing": tr("Класс не зарегистрирован"), "conflict": tr("Конфликт пакетов"),
        "exact": tr("Точный путь"), "name": tr("Совпадение имени"), "ambiguous": tr("Неоднозначная карточка"),
        "none": tr("Нет карточки"), "checking": tr("Проверяю…")
    }.get(code, code)


def model_status(row):
    text = resolution_text(row["status"])
    if row.get("priority"):
        text += " · №" + str(row["priority"])
    if row.get("unavailable") and row["status"] != "unavailable":
        text += " · " + tr("Каталог недоступен")
    if row.get("different") is True:
        text += " · " + tr("Разное содержимое")
    elif row.get("different", False) is None:
        text += " · " + tr("Требуется проверка")
    if row.get("pending") and row["status"] != "restart":
        text += " · " + tr("Требуется перезапуск")
    return text


def model_details(row):
    return "\n".join(("№" + str(m["priority"] or "—") + "  " + m["path"]) for m in row.get("matches", []))


def model_role(model):
    roles = {"required": tr("Обязательная"), "enabled": tr("Включено"),
             "disabled": tr("Ветка выключена"), "alternative": tr("Альтернатива"),
             "documentation": tr("Упоминание"), "uncertain": tr("Требуется проверка")}
    text = roles[model["role"]]
    if model["profile_required"] and model["role"] not in resolution.evidence.ACTIVE:
        text += " · " + tr("Нужна для регистрации")
    return text


def model_origins(model):
    origins = {"proxy": tr("Вход подграфа"), "widget": tr("Исходный виджет"),
               "loader": tr("Загрузчик"), "stack": tr("Стек LoRA"),
               "dynamic": tr("Значение неизвестно"), "metadata": tr("Метаданные"),
               "note": tr("заметка"), "card": "NDESC"}
    return [f'{origins[r["origin"]]} · {r["node"]} · {r["field"]}'
            + (" · ND UI" if r.get("nd_ui") else "")
            + (" ← "+r["gate"] if r.get("gate") else "") for r in model["reasons"]]


def model_counts(pairs):
    current = [state for m,state in pairs if m["role"] in resolution.evidence.ACTIVE]
    missing = sum(s["status"]=="missing" for s in current)
    check = sum(s["status"] not in ("missing","found") or s["pending"] for s in current)
    unknown = sum(m["role"]=="uncertain" for m,s in pairs)
    return tr("Активные модели · {0}   Отсутствуют · {1}   Проверить · {2}   Неясная ветка · {3}",
              len(current),missing,check,unknown)


def render_classes(rows):
    lines = []
    for row in rows:
        status = tr("Зарегистрирован") if row["status"] == "found" else resolution_text(row["status"])
        if row.get("registered") and row["status"]!="found":
            status = tr("Зарегистрирован") + " · " + status
        details = [row["name"], status, row["package"], row["version"]]
        if row["expected"]:
            details.append(tr("В графе {0}", row["expected"]))
        details.extend(row["missing"])
        lines.append(" · ".join(html.escape(str(t)) for t in details if t))
    return "<br>".join(lines)


class NDescIndex:
    """Все описания из utils/*.ndesc, объединённые в один индекс."""

    def __init__(self):
        self.files = []
        self.copies = {}
        self.errors = []       # (файл, текст ошибки)
        self.build = {}        # блок "build" из первого файла, где он есть
        self.by_path = {}      # "flux/txt2img.json" -> entry
        self.by_name = {}      # "txt2img.json" -> entry (запасное совпадение по имени файла)
        self.base_dirs = {}    # id(entry) -> папка файла .ndesc (для относительных путей к превью)

    @property
    def loaded(self):
        return bool(self.files)

    @classmethod
    def load(cls, utils_dir: Path):
        idx = cls()
        utils_dir = Path(utils_dir)
        if not utils_dir.is_dir():
            return idx
        files = {f.resolve(): f for pat in ("*.ndesc", "*.ndesc.json") for f in utils_dir.glob(pat)}
        for f in sorted(files.values(), key=lambda x: x.name.lower()):
            try:
                data = json.loads(f.read_text("utf-8-sig"))
                if not isinstance(data, dict) or data.get("format") != "ndesc":
                    raise ValueError(tr('нет поля "format": "ndesc"'))
                ver = int(data.get("version", 1))
                if ver != 1:
                    idx.errors.append((f.name, tr("Неподдерживаемая версия NDESC {0}", ver)))
                    continue
                wfs = data.get("workflows", {})
                if isinstance(wfs, list):  # допускаем и список с полем "file"
                    entries = [(w.get("file", ""), w) for w in wfs if isinstance(w, dict)]
                elif isinstance(wfs, dict):
                    entries = wfs.items()
                else:
                    raise ValueError(tr('"workflows" должен быть объектом'))
                if not idx.build and isinstance(data.get("build"), dict):
                    idx.build = data["build"]
                for key, entry in entries:
                    if not key or not isinstance(entry, dict):
                        continue
                    k = norm_key(key)
                    entry = dict(entry)
                    entry["_key"] = key
                    idx.by_path.setdefault(k, []).append(entry)
                    idx.by_name.setdefault(k.rsplit("/", 1)[-1], []).append(entry)
                    idx.base_dirs[id(entry)] = f.parent
                idx.files.append(f)
            except Exception as e:
                idx.errors.append((f.name, str(e)))
        return idx

    def match(self, rel_path):
        k = norm_key(rel_path)
        return resolution.card_match(self.by_path, self.by_name, k, self.copies.get(k.rsplit("/", 1)[-1], 1))

    def find(self, rel_path: str):
        return self.match(rel_path)[1]

    def base_dir(self, entry):
        return self.base_dirs.get(id(entry))


def as_list(v):
    if v is None:
        return []
    return v if isinstance(v, list) else [v]


# ──────────────────────────────── перенос файлов ──────────────────────────────

class TransferJob:
    def __init__(self, label, src, dst, move=False, exclude=(), policy=None, hardlink=False):
        self.label = label
        self.src = Path(src)
        self.dst = Path(dst)
        self.move = move
        self.hardlink = hardlink  # на том же диске — жёсткая ссылка вместо копии
        self.exclude = tuple(e.strip("/").lower() for e in exclude)
        self.policy = policy  # None -> общая политика


def _make_writable(p: Path):
    try:
        os.chmod(p, stat.S_IWRITE | stat.S_IREAD)
    except Exception:
        pass


GENTLE_BPS = 250 * 1024 * 1024      # потолок скорости в бережном режиме
UNBUFFERED_FROM = 64 * 1024 * 1024  # файлы крупнее копируются без системного кэша


class _Throttle:
    """Ограничивает среднюю скорость копирования (бережный режим)."""

    def __init__(self, bps):
        self.bps = bps
        self.t0 = time.monotonic()
        self.bytes = 0

    def add(self, n):
        if not self.bps:
            return
        self.bytes += n
        ahead = self.bytes / self.bps - (time.monotonic() - self.t0)
        if ahead > 0.02:
            time.sleep(min(ahead, 2.0))


def _copy_windows(src, dst, on_bytes, is_cancelled):
    """CopyFileExW, как в Проводнике: большие файлы без буферизации — системный кэш
    не забивается гигабайтами «грязных» страниц, и компьютер не подвисает."""
    import ctypes
    from ctypes import wintypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    LI = ctypes.c_longlong
    Routine = ctypes.WINFUNCTYPE(wintypes.DWORD, LI, LI, LI, LI, wintypes.DWORD, wintypes.DWORD,
                                 wintypes.HANDLE, wintypes.HANDLE, wintypes.LPVOID)
    last = [0]

    def cb(total, done, _ss, _sd, _sn, _reason, _hs, _hd, _data):
        if done > last[0]:
            on_bytes(done - last[0])
            last[0] = done
        return 1 if is_cancelled() else 0  # PROGRESS_CANCEL / PROGRESS_CONTINUE

    routine = Routine(cb)
    cancel = wintypes.BOOL(False)
    flags = 0x00001000 if os.path.getsize(src) >= UNBUFFERED_FROM else 0  # COPY_FILE_NO_BUFFERING
    k32.CopyFileExW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, Routine, wintypes.LPVOID,
                                ctypes.POINTER(wintypes.BOOL), wintypes.DWORD]
    k32.CopyFileExW.restype = wintypes.BOOL
    if not k32.CopyFileExW(str(src), str(dst), routine, None, ctypes.byref(cancel), flags):
        err = ctypes.get_last_error()
        if err == 1235:  # ERROR_REQUEST_ABORTED — отмена из колбэка
            raise InterruptedError
        raise ctypes.WinError(err)


def _copy_portable(src, dst, on_bytes, is_cancelled):
    with open(src, "rb", buffering=0) as fi, open(dst, "wb", buffering=0) as fo:
        while True:
            if is_cancelled():
                raise InterruptedError
            buf = fi.read(16 * 1024 * 1024)
            if not buf:
                break
            fo.write(buf)
            on_bytes(len(buf))
    shutil.copystat(src, dst)


def copy_file(src, dst, on_bytes, is_cancelled):
    if sys.platform == "win32":
        try:
            return _copy_windows(src, dst, on_bytes, is_cancelled)
        except (InterruptedError, PermissionError, FileNotFoundError):
            raise
        except (AttributeError, OSError) as e:
            if getattr(e, "winerror", None) in (112,):  # ERROR_DISK_FULL — не маскируем
                raise
    _copy_portable(src, dst, on_bytes, is_cancelled)


def _same_file(a, b):
    try:
        return os.path.samefile(a, b)
    except OSError:
        return False


def background_io(on):
    """Фоновый приоритет ввода-вывода для текущего потока (Windows): копирование уступает
    диск остальным программам. THREAD_MODE_BACKGROUND_BEGIN / _END."""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        k32 = ctypes.windll.kernel32
        k32.SetThreadPriority(k32.GetCurrentThread(), 0x00010000 if on else 0x00020000)
    except Exception:
        pass


def run_transfer(jobs, policy, on_progress, on_log, is_cancelled, gentle=False):
    """Копирует/перемещает файлы по заданиям. policy: skip | newer | replace.
    gentle — фоновый приоритет диска и ограничение скорости.
    Возвращает статистику. Без Qt — можно вызывать откуда угодно."""
    st = dict(copied=0, skipped=0, errors=0, bytes=0, cancelled=False, linked=0)
    throttle = _Throttle(GENTLE_BPS if gentle else 0)
    link_failed_noted = False
    plan = []
    on_progress(0, tr('Подсчёт файлов…'))
    for job in jobs:
        if not job.src.exists():
            on_log(tr('Пропуск «{0}»: нет {1}', job.label, job.src))
            continue
        if job.src.is_file():
            plan.append((job, job.src, job.dst))
            continue
        for dp, dns, fns in os.walk(job.src):
            dns[:] = [d for d in dns if d != "__pycache__"]
            rel_dir = Path(dp).relative_to(job.src)
            for fn in fns:
                rel = (rel_dir / fn).as_posix()
                low = rel.lower()
                if any(low == e or low.startswith(e + "/") for e in job.exclude):
                    continue
                plan.append((job, Path(dp) / fn, job.dst / rel))
            if is_cancelled():
                break
    sizes = []
    for _, s, _ in plan:
        try:
            sizes.append(s.stat().st_size)
        except OSError:
            sizes.append(0)
    total = max(1, sum(sizes))
    done = 0
    last = [0.0]

    def report(cur_done, name):
        now = time.monotonic()
        if now - last[0] > 0.1:
            last[0] = now
            on_progress(min(100, int(cur_done * 100 / total)), f"{name} · {fmt_size(cur_done)} / {fmt_size(total)}")

    on_log(tr('Файлов к переносу: {0}, объём: {1}', len(plan), fmt_size(total if plan else 0)))
    for (job, s, d), size in zip(plan, sizes):
        if is_cancelled():
            st["cancelled"] = True
            break
        pol = job.policy or policy
        try:
            if d.exists() and _same_file(s, d):  # уже та же жёсткая ссылка — копировать нечего
                st["skipped"] += 1
                done += size
                report(done, s.name)
                continue
            if d.exists():
                if pol == "skip" or (pol == "newer" and s.stat().st_mtime <= d.stat().st_mtime + 1):
                    st["skipped"] += 1
                    done += size
                    report(done, s.name)
                    continue
                _make_writable(d)
            d.parent.mkdir(parents=True, exist_ok=True)
            moved = False
            if job.move:
                try:
                    os.replace(s, d)  # тот же диск — мгновенно
                    moved = True
                except OSError:
                    moved = False
            elif job.hardlink:
                tmp = d.with_name(d.name + ".ndlink")
                try:
                    if tmp.exists():
                        tmp.unlink()
                    os.link(s, tmp)
                    os.replace(tmp, d)
                    moved = True
                    st["linked"] += 1
                except OSError:
                    if not link_failed_noted:
                        link_failed_noted = True
                        on_log(tr("Жёсткие ссылки недоступны (другой диск или файловая система) — копирую файлы."))
            if not moved:
                base = done
                prog = [0]
                tmp = d.with_name(d.name + ".ndpart")

                def on_bytes(n, _base=base, _name=s.name):
                    prog[0] += n
                    report(_base + prog[0], _name)
                    throttle.add(n)
                try:
                    copy_file(s, tmp, on_bytes, is_cancelled)
                    os.replace(tmp, d)
                except BaseException:
                    try:
                        tmp.unlink()
                    except Exception:
                        pass
                    raise
                if job.move:
                    _make_writable(s)
                    s.unlink()
            st["copied"] += 1
            st["bytes"] += size
        except InterruptedError:
            st["cancelled"] = True
            break
        except Exception as e:
            st["errors"] += 1
            on_log(tr('Ошибка: {0} → {1}: {2}', s, d, e))
        done += size
        report(done, s.name)
    for job in jobs:  # после перемещения убираем пустые папки в источнике
        if job.move and job.src.is_dir():
            for dp, _dns, _fns in os.walk(job.src, topdown=False):
                try:
                    if not os.listdir(dp) and Path(dp) != job.src:
                        os.rmdir(dp)
                except OSError:
                    pass
    on_progress(100, tr('Готово'))
    return st


def _yaml_sections(text):
    """[(имя секции, текст секции)] — секции верхнего уровня extra_model_paths.yaml с их строками."""
    out, cur = [], None
    for line in (text or "").splitlines(keepends=True):
        bare = line.rstrip("\r\n")
        if bare and not bare[0].isspace() and not bare.lstrip().startswith("#") and bare.rstrip().endswith(":"):
            cur = [bare.rstrip()[:-1].strip().strip("\"'"), [line]]
            out.append(cur)
        elif cur is not None:
            cur[1].append(line)
    return [(n, "".join(ls)) for n, ls in out]


def merge_extra_model_paths(src_text, src_dir, dst_text, dst_comfy=None):
    """Перенос extra_model_paths.yaml в другую сборку. Относительные base_path пересчитываются от старой
    папки ComfyUI в абсолютные (иначе в новой сборке они указывали бы не туда). Секции, которые в новой
    сборке уже есть, и секции, указывающие на саму новую сборку, пропускаются.
    Возвращает (новый текст, добавленные имена, пропущенные имена)."""
    have = {n.lower() for n, _ in _yaml_sections(dst_text)}
    dst_real = os.path.normcase(os.path.normpath(str(dst_comfy))) if dst_comfy else None
    added, skipped, blocks = [], [], []
    for name, block in _yaml_sections(src_text):
        lines = block.splitlines(keepends=True)
        bp_idx, bp_val, indent = None, "", "    "
        for i, ln in enumerate(lines[1:], 1):
            m = re.match(r"^(\s+)([\"']?)base_path\2\s*:\s*(.*?)\s*$", ln.rstrip("\r\n"))
            if m:
                bp_idx, indent, bp_val = i, m.group(1), _yaml_unquote(re.sub(r"\s+#.*$", "", m.group(3)))
                break
            if ln.strip() and not ln.lstrip().startswith("#"):
                indent = re.match(r"^(\s*)", ln).group(1) or indent
        raw = os.path.expandvars(os.path.expanduser(bp_val))
        base = os.path.normpath(raw if _is_abs_path(raw) else os.path.join(src_dir, raw))
        if name.lower() in have or (dst_real and os.path.normcase(base) == dst_real):
            skipped.append(name)
            continue
        new_line = f'{indent}base_path: "{base.replace(os.sep, "/").rstrip("/")}/"\n'
        if bp_idx is None:
            lines.insert(1, new_line)
        else:
            lines[bp_idx] = new_line
        text = "".join(lines)
        blocks.append(text if text.endswith("\n") else text + "\n")
        added.append(name)
    if not blocks:
        return dst_text, added, skipped
    head = dst_text if not dst_text or dst_text.endswith("\n") else dst_text + "\n"
    note = "\n# Перенесено ND Launcher из другой сборки\n"
    return head + note + "".join(blocks), added, skipped


def build_extra_paths_block(src_comfy: Path, existing_text: str):
    """Блок для extra_model_paths.yaml, подключающий модели другой сборки. None — если уже подключено."""
    models = Path(src_comfy) / "models"
    subs = sorted(d.name for d in models.iterdir() if d.is_dir()) if models.is_dir() else []
    base = Path(src_comfy).resolve().as_posix().rstrip("/") + "/"
    if f'"{base}"' in existing_text or not subs:
        return None
    tag = re.sub(r"[^a-z0-9]+", "_", (Path(src_comfy).parent.name or "comfy").lower()).strip("_") or "comfy"
    key = f"nd_import_{tag}"
    n = 2
    while re.search(rf"^{re.escape(key)}:", existing_text, re.M):
        key = f"nd_import_{tag}_{n}"
        n += 1
    lines = [tr('\n# Подключено ND Launcher: модели из другой сборки'), f"{key}:", f'    base_path: "{base}"']
    lines += [f'    "{s}": "models/{s}/"' for s in subs]
    return "\n".join(lines) + "\n"


# ─────────────────────────────────── стиль ───────────────────────────────────

QSS = """
QWidget { background: @BG; color: @TEXT; font-family: "Segoe UI", "Microsoft YaHei UI", "Microsoft YaHei", "PingFang SC", "Noto Sans CJK SC", "Inter", sans-serif; font-size: 13px; }
QLabel { background: transparent; }
QToolTip { background: @SURFACE2; color: @TEXT; border: 1px solid @CYAN; padding: 6px; border-radius: @R_SM; }

#Header { background: @SURFACE; border-bottom: 1px solid @BORDER; }
#Sidebar { background: @SURFACE; border-right: 1px solid @BORDER; }
#Title { font-size: 20px; font-weight: 800; }
#Subtitle, #Muted { color: @MUTED; }
#PageTitle { font-size: 24px; font-weight: 800; }
#PanelTitle { font-size: 14px; font-weight: 700; color: @CYAN; }
#TaskServer { font-size: 14px; font-weight: 700; color: @MUTED; }
#TaskServer[phase="ready"] { color: @GREEN; }
#TaskServer[phase="pending"] { color: @YELLOW; }
#TaskServer[phase="warning"] { color: @RED; }
#Mono { font-family: "Cascadia Mono", "Consolas", monospace; color: @TEXT; }

#Panel { background: @SURFACE; border: 1px solid @BORDER; border-radius: @R_PANEL; }
#Pill { background: @SURFACE2; border: 1px solid @BORDER; border-radius: @R_PILL; }
#Pill QLabel { background: transparent; }

QPushButton { background: @SURFACE2; border: 1px solid @BORDER; border-radius: @R_BTN; padding: 9px 14px; font-weight: 600; }
QPushButton:hover { border-color: @CYAN; }
QPushButton:pressed { background: @BORDER; }
QPushButton:disabled { color: @DIS_TEXT; border-color: @DIS_BORDER; background: @DIS_BG; }

QPushButton#Nav { text-align: left; padding: 11px 14px; border: none; border-radius: @R_BTN;
                  background: transparent; color: @MUTED; font-size: 14px; }
QPushButton#Nav:hover { background: @SURFACE2; color: @TEXT; }
QPushButton#Nav:checked { color: @TEXT; border-left: 3px solid @CYAN;
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 @NAV1, stop:1 @NAV2); }

QPushButton#Primary { border: none; color: @ON_ACCENT; font-size: 15px; font-weight: 800; padding: 14px; border-radius: @R_LG;
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 @CYAN, stop:1 @PINK); }
QPushButton#Primary:hover { background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 @ACC_H1, stop:1 @ACC_H2); }
QPushButton#Primary:disabled { background: @SURFACE2; color: @DIS_TEXT; }
QPushButton#Danger:hover { border-color: @RED; color: @RED; }
QPushButton#Accent { border-color: @PINK; }
QPushButton#Accent:hover { background: @ACC2_SOFT; }

QPushButton#AccessMode { min-width: 100px; padding: 9px 10px; border-radius: @R_IN; }
QPushButton#AccessMode:checked { background: @CYAN; border-color: @CYAN; color: @ON_ACCENT; }
QPushButton#AccessMode:focus { border: 2px solid @TEXT; padding: 8px 9px; }
QPushButton#AccessMode:checked:disabled { background: @BORDER; border-color: @BORDER_STRONG; color: @MUTED; }
#NotificationBar { background: @SURFACE; border-top: 1px solid @BORDER_STRONG; }
#DiskNotice { background: transparent; border: none; }
#ApprovalPrompt { color: @TEXT; font-weight: 600; }
QPushButton#NoticeAction { background: transparent; padding: 6px; border: 1px solid transparent; border-radius: @R_SM; }
QPushButton#NoticeAction:hover, QPushButton#NoticeAction:focus { background: @SURFACE2; border-color: @BORDER_STRONG; }
QPushButton#ApprovalBanner { border: 1px solid @CYAN; border-radius: @R_IN;
    background: @NAV1; color: @CYAN; padding: 6px 14px; font-weight: 600; }
QPushButton#ApprovalBanner:hover, QPushButton#ApprovalBanner:focus { background: @CYAN; color: @ON_ACCENT; }

QPushButton#Link { text-align: left; padding: 11px 14px; border-radius: @R_LG; background: @SURFACE2; font-size: 13px; }
QPushButton#Link:hover { border-color: @PINK; background: @LINK_HOVER; }

QPushButton#Lang { padding: 3px 7px; border-radius: @R_SM; font-size: 11px; font-weight: 700; color: @MUTED;
                   background: transparent; border: 1px solid @BORDER; min-width: 22px; }
QPushButton#Lang:hover { color: @TEXT; border-color: @CYAN; }
QPushButton#Lang:checked { color: @ON_ACCENT; border: 1px solid transparent;
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 @CYAN, stop:1 @PINK); }

QPushButton#ThemeCard { text-align: left; padding: 0; border-radius: @R_LG; background: @SURFACE2; border: 1px solid @BORDER; }
QPushButton#ThemeCard:hover { border-color: @BORDER_STRONG; }
QPushButton#ThemeCard:checked { border: 2px solid @CYAN; background: @SURFACE; }
QPushButton#ThemeCard:focus { border: 2px solid @TEXT; }
QPushButton#ThemeCard:checked:focus { border: 2px solid @CYAN; }
QPushButton#ThemeCard QLabel { background: transparent; }

QPushButton#Card { text-align: left; padding: 0; border-radius: @R_PANEL; background: @SURFACE; }
QPushButton#Card:hover { border-color: @CYAN; background: @SURFACE2; }
QPushButton#Card QLabel { background: transparent; }
#CardTitle { font-size: 14px; font-weight: 700; }
#CardPath { color: @MUTED; font-size: 11px; }

QComboBox, QSpinBox, QDoubleSpinBox, QLineEdit {
    background: @SURFACE2; border: 1px solid @BORDER; border-radius: @R_IN; padding: 7px 10px; min-height: 20px;
    selection-background-color: @CYAN; selection-color: #000; }
QComboBox:hover, QSpinBox:hover, QDoubleSpinBox:hover, QLineEdit:hover { border-color: @BORDER_STRONG; }
QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus, QLineEdit:focus { border-color: @CYAN; }
QComboBox { combobox-popup: 0; }
QComboBox::drop-down { border: none; width: 26px; }
QLabel#PresetArrow { color: @CYAN; font-size: 17px; background: transparent; }
QComboBox#CellCombo { padding: 3px 8px; min-height: 0; border-radius: @R_IN; }
#CellHolder { background: transparent; }
QPushButton#Collapse { text-align: left; background: transparent; border: none; padding: 0;
    color: @CYAN; font-size: 14px; font-weight: 700; }
QPushButton#Collapse:hover, QPushButton#Collapse:focus { color: @TEXT; }
QWidget#WorkflowSection { background: transparent; }
QComboBox QAbstractItemView { background: @SURFACE2; border: 1px solid @BORDER; outline: 0; padding: 4px;
    selection-background-color: @SEL_MID; selection-color: @TEXT; }
QSpinBox::up-button, QSpinBox::down-button, QDoubleSpinBox::up-button, QDoubleSpinBox::down-button { width: 0; border: none; }

QCheckBox { spacing: 10px; padding-right: 10px; background: transparent; }
QCheckBox::indicator, QTreeWidget::indicator, QListWidget::indicator { width: 18px; height: 18px; border-radius: @R_SM; border: 1px solid @BORDER_STRONG; background: @SURFACE2; }
QCheckBox::indicator:hover, QTreeWidget::indicator:hover, QListWidget::indicator:hover { border-color: @CYAN; }
/* Qt caches the size hint across toggles. Keep the same outer indicator box. */
QCheckBox::indicator:checked, QTreeWidget::indicator:checked, QListWidget::indicator:checked { border: 1px solid transparent; background-clip: border; image: url(ndmarks:@MARK.svg);
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 @CYAN, stop:1 @PINK); }

QRadioButton { spacing: 10px; background: transparent; }
QRadioButton::indicator { width: 16px; height: 16px; border-radius: 9px; border: 2px solid @BORDER_STRONG; background: @SURFACE2; }
QRadioButton::indicator:hover { border-color: @GREEN; }
QRadioButton::indicator:checked { border: 2px solid @GREEN; background: qradialgradient(cx:0.5, cy:0.5, radius:0.5, fx:0.5, fy:0.5, stop:0 @GREEN, stop:0.55 @GREEN, stop:0.6 @SURFACE2, stop:1 @SURFACE2); }
QRadioButton::indicator:disabled { border-color: @BORDER; background: @SURFACE2; }

QPlainTextEdit#Console { background: @CONSOLE_BG; border: 1px solid @BORDER; border-radius: @R_LG; padding: 8px;
    selection-background-color: @SEL; }
QTextBrowser#WfView { background: @SURFACE; color: #d3d3e0; border: none; selection-background-color: @SEL; }

QProgressBar { background: @SURFACE2; border: none; border-radius: 4px; max-height: 8px; min-height: 8px; color: transparent; }
QProgressBar::chunk { border-radius: 4px; background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 @CYAN, stop:1 @PINK); }

QTreeWidget, QTableWidget { background: @SURFACE; border: 1px solid @BORDER; border-radius: @R_LG;
    alternate-background-color: @ALT_ROW; gridline-color: @BORDER; outline: 0; }
QTreeWidget::item, QTableWidget::item { padding: 6px 4px; }
QTreeWidget::item:selected, QTableWidget::item:selected { background: @SEL_SOFT; color: @TEXT; }
QHeaderView { background: transparent; border: none; }
QHeaderView::section { background: @SURFACE2; color: @MUTED; border: none; padding: 8px; font-weight: 700; }
QHeaderView::section:horizontal { border-right: 1px solid @BORDER_STRONG; }
QHeaderView::section:horizontal:first { border-top-left-radius: @R_LG; }
QHeaderView::section:horizontal:last { border-right: none; border-top-right-radius: @R_LG; }
QHeaderView::section:horizontal:only-one { border-right: none; border-top-left-radius: @R_LG; border-top-right-radius: @R_LG; }
QHeaderView[ndFilled="true"]::section:horizontal:last { border-top-right-radius: 0px; }
QHeaderView[ndFilled="true"]::section:horizontal:only-one { border-top-right-radius: 0px; }
#HeaderFiller { background: @SURFACE2; border-top-right-radius: @R_LG; }
#FocusLabel { color: @MUTED; font-weight: 600; }
#FocusLabel[on="true"] { color: @CYAN; }
QTreeWidget > QWidget, QTableWidget > QWidget { background: transparent; }

QScrollArea { border: none; background: transparent; }
QScrollBar:vertical { background: transparent; width: 10px; margin: 2px; }
QScrollBar::handle:vertical { background: @BORDER; border-radius: 4px; min-height: 30px; }
QScrollBar::handle:vertical:hover { background: @MUTED; }
QScrollBar:horizontal { background: transparent; height: 10px; margin: 2px; }
QScrollBar::handle:horizontal { background: @BORDER; border-radius: 4px; min-width: 30px; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: none; }
QTabWidget#PackageTabs::pane { border: none; }
QTabWidget#PackageTabs QTabBar::tab { color: @MUTED; background: transparent; font-weight: 600;
    padding: 9px 15px; border-bottom: 2px solid @BORDER; }
QTabWidget#PackageTabs QTabBar::tab:hover { color: @CYAN; background: @SURFACE2; }
QTabWidget#PackageTabs QTabBar::tab:selected { color: @CYAN; border-bottom-color: @CYAN; }
QSplitter::handle { background: @BG; }
QFrame#HeightGrip, QSplitter#ReportSplit::handle { background: transparent; border: none; }
#PostCommandsBody > QFrame#HeightGrip { background: @SURFACE; }
QFrame#ReportGrip { background: @MUTED; border: none; border-radius: 1px; }
QFrame#HeightGrip:hover > QFrame#ReportGrip, QSplitterHandle:hover > QFrame#ReportGrip { background: @CYAN; }
QMessageBox, QInputDialog { background: @SURFACE; }
QMenu { background: @SURFACE2; border: 1px solid @BORDER; padding: 6px; }
QMenu::item { padding: 8px 22px 8px 14px; border-radius: @R_SM; }
QMenu::item:selected { background: @SEL_SOFT; }
QMenu::item:disabled { color: @DIS_TEXT; }
QMenu::separator { height: 1px; background: @BORDER; margin: 6px 8px; }
"""


class LauncherStyle(QProxyStyle):
    """Keep page scrolling independent of closed combos and numeric fields."""

    def __init__(self):
        super().__init__("Fusion")

    def polish(self, target):
        result = super().polish(target)
        if isinstance(target, (QSpinBox, QDoubleSpinBox)):
            target.installEventFilter(self)
        return result

    def unpolish(self, target):
        if isinstance(target, (QSpinBox, QDoubleSpinBox)):
            target.removeEventFilter(self)
        return super().unpolish(target)

    def eventFilter(self, target, event):
        if event.type() == QEvent.Type.Wheel and isinstance(target, (QSpinBox, QDoubleSpinBox)):
            # Leave delivery to Qt so the nearest scroll area handles it once.
            event.ignore()
            return True
        return super().eventFilter(target, event)

    def styleHint(self, hint, option=None, widget=None, returnData=None):
        # Includes combos created internally by Qt (e.g. QInputDialog).
        # The open popup scrolls via its own item view.
        if hint == QStyle.StyleHint.SH_ComboBox_AllowWheelScrolling:
            return 0
        return super().styleHint(hint, option, widget, returnData)


def build_qss():
    from PySide6.QtCore import QDir
    QDir.setSearchPaths("ndmarks", [str(brand_dir() / "marks")])
    s = QSS.replace("@MARK",get_theme())
    for k in sorted(C, key=len, reverse=True):
        if isinstance(C[k], str):
            s = s.replace("@" + k, C[k])
    return s


def neon_gradient(s):
    g = QLinearGradient(0, 0, s, s)
    g.setColorAt(0, QColor(C["CYAN"]))
    g.setColorAt(1, QColor(C["PINK"]))
    return g


def paint_logo(p: QPainter, s: float):
    p.setRenderHint(QPainter.Antialiasing)
    p.setRenderHint(QPainter.TextAntialiasing)
    m = max(2.0, s * 0.05)
    r = QRectF(m, m, s - 2 * m, s - 2 * m)
    g = neon_gradient(s)
    p.setPen(QPen(QBrush(g), max(2.0, s / 20)))
    p.setBrush(QColor(C["BG"]))
    p.drawRoundedRect(r, s * 0.22, s * 0.22)
    f = QFont("Segoe UI")
    f.setPixelSize(max(8, int(s * 0.42)))
    f.setWeight(QFont.Weight.Black)
    p.setFont(f)
    p.setPen(QPen(QBrush(g), 1))
    p.drawText(r, Qt.AlignCenter, "ND")


def make_icon() -> QIcon:
    icon = QIcon()
    for size in (16, 24, 32, 48, 64, 128, 256):
        pm = QPixmap(size, size)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        paint_logo(p, size)
        p.end()
        icon.addPixmap(pm)
    return icon


def draw_icon(kind, size=20, color=None, gradient=False) -> QPixmap:
    """Векторные иконки в едином стиле (рисуются на сетке 20×20)."""
    pm = QPixmap(size * 2, size * 2)
    pm.setDevicePixelRatio(2)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    u = size / 20.0
    brush = QBrush(neon_gradient(size)) if gradient else QBrush(QColor(color or C["MUTED"]))
    pen = QPen(brush, 1.7 * u)
    pen.setCapStyle(Qt.RoundCap)
    pen.setJoinStyle(Qt.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)

    def P(x, y):
        return QPointF(x * u, y * u)

    def poly(*pts, close=True):
        path = QPainterPath(P(*pts[0]))
        for pt in pts[1:]:
            path.lineTo(P(*pt))
        if close:
            path.closeSubpath()
        p.drawPath(path)

    if kind == "launch":
        poly((6.5, 4), (16, 10), (6.5, 16))
    elif kind == "backup":  # «история»: стрелка против часовой и стрелки часов
        arc = QPainterPath()
        rect = QRectF(3 * u, 3 * u, 14 * u, 14 * u)
        arc.arcMoveTo(rect, 150)
        arc.arcTo(rect, 150, -300)
        p.drawPath(arc)
        poly((1.7, 4.4), (3.9, 6.5), (6.2, 4.6), close=False)
        p.drawLine(P(10, 6.6), P(10, 10.2))
        p.drawLine(P(10, 10.2), P(12.6, 11.8))
    elif kind == "pause":  # две закруглённые полоски
        p.setPen(Qt.NoPen)
        p.setBrush(brush)
        for x in (5, 11.6):
            p.drawRoundedRect(QRectF(x * u, 4 * u, 3.4 * u, 12 * u), 1.1 * u, 1.1 * u)
    elif kind == "play":  # залитый треугольник
        p.setBrush(brush)
        poly((6.5, 4.5), (15.5, 10), (6.5, 15.5))
    elif kind == "console":
        p.drawRoundedRect(QRectF(2.5 * u, 4 * u, 15 * u, 12 * u), 2.2 * u, 2.2 * u)
        poly((5.8, 8), (8.3, 10), (5.8, 12), close=False)
        p.drawLine(P(10, 12.2), P(14, 12.2))
    elif kind == "workflows":
        for cx, cy in ((5, 5.5), (15, 5.5), (10, 15)):
            p.drawEllipse(P(cx, cy), 2.3 * u, 2.3 * u)
        p.drawLine(P(7.4, 5.5), P(12.6, 5.5))
        p.drawLine(P(6.2, 7.6), P(8.9, 12.9))
        p.drawLine(P(13.8, 7.6), P(11.1, 12.9))
    elif kind == "updates":
        rect = QRectF(4 * u, 4 * u, 12 * u, 12 * u)
        path = QPainterPath()
        path.arcMoveTo(rect, 50)
        path.arcTo(rect, 50, 280)
        p.drawPath(path)
        tip = QPointF(10 * u + 6 * u * math.cos(math.radians(50)), 10 * u - 6 * u * math.sin(math.radians(50)))
        p.drawLine(tip, tip + QPointF(-3.2 * u, 0.2 * u))
        p.drawLine(tip, tip + QPointF(0.4 * u, -3.2 * u))
    elif kind == "transfer":
        p.drawLine(P(3, 7), P(16, 7))
        poly((13, 4), (16, 7), (13, 10), close=False)
        p.drawLine(P(17, 13), P(4, 13))
        poly((7, 10), (4, 13), (7, 16), close=False)
    elif kind == "folder":
        poly((2.5, 5), (7.8, 5), (9.6, 7), (17.5, 7), (17.5, 15.5), (2.5, 15.5))
        p.drawLine(P(2.5, 9.6), P(17.5, 9.6))
    elif kind == "file":
        poly((5, 2.5), (12, 2.5), (15.5, 6), (15.5, 17.5), (5, 17.5))
        poly((12, 2.5), (12, 6), (15.5, 6), close=False)
    elif kind == "cloud":  # облако со стрелкой вниз
        path = QPainterPath(P(6.3, 14.5))
        path.cubicTo(P(2.6, 14.5), P(2.4, 9.2), P(6.1, 9.0))
        path.cubicTo(P(6.6, 4.8), P(12.9, 4.2), P(14.0, 8.3))
        path.cubicTo(P(18.2, 8.2), P(18.6, 14.5), P(14.4, 14.5))
        p.drawPath(path)
        p.drawLine(P(10.2, 9.6), P(10.2, 17.4))
        poly((7.6, 15.0), (10.2, 17.6), (12.8, 15.0), close=False)
    elif kind == "install":  # стрелка вниз в лоток
        p.drawLine(P(10, 3), P(10, 12.5))
        poly((6, 9), (10, 13), (14, 9), close=False)
        poly((3.5, 12), (3.5, 16.5), (16.5, 16.5), (16.5, 12), close=False)
    elif kind == "link":  # «внешняя ссылка»: рамка и стрелка наружу
        poly((9, 4), (4, 4), (4, 16), (16, 16), (16, 11), close=False)
        p.drawLine(P(10, 10), P(16.5, 3.5))
        poly((12, 3.5), (16.5, 3.5), (16.5, 8), close=False)
    elif kind == "drive":
        p.drawRoundedRect(QRectF(2*u, 10*u, 16*u, 6*u), 1.6*u, 1.6*u)
        poly((2.3, 11), (5, 4.2), (15, 4.2), (17.7, 11), close=False)
        p.drawLine(P(5, 13), P(6.5, 13))
        p.drawPoint(P(14.5, 13))
    elif kind == "bell":
        path = QPainterPath(P(3, 14))
        path.cubicTo(P(6, 11), P(2, 3), P(10, 3))
        path.cubicTo(P(18, 3), P(14, 11), P(17, 14))
        path.closeSubpath()
        p.drawPath(path)
        p.drawLine(P(9, 17), P(11, 17))
    elif kind == "close":
        p.drawLine(P(5, 5), P(15, 15))
        p.drawLine(P(5, 15), P(15, 5))
    elif kind == "settings":
        c = P(10, 10)
        p.drawEllipse(c, 2.4 * u, 2.4 * u)
        p.drawEllipse(c, 5.4 * u, 5.4 * u)
        tooth = QPen(brush, 2.6 * u)
        tooth.setCapStyle(Qt.FlatCap)
        p.setPen(tooth)
        for i in range(8):
            a = i * math.pi / 4
            p.drawLine(c + QPointF(math.cos(a) * 5.6 * u, math.sin(a) * 5.6 * u),
                       c + QPointF(math.cos(a) * 8.3 * u, math.sin(a) * 8.3 * u))
    p.end()
    return pm


def nav_icon(kind) -> QIcon:
    ic = QIcon()
    ic.addPixmap(draw_icon(kind, 20, C["MUTED"]), QIcon.Normal, QIcon.Off)
    ic.addPixmap(draw_icon(kind, 20, gradient=True), QIcon.Normal, QIcon.On)
    ic.addPixmap(draw_icon(kind, 20, C["TEXT"]), QIcon.Active, QIcon.Off)
    ic.addPixmap(draw_icon(kind, 20, gradient=True), QIcon.Active, QIcon.On)
    return ic


class NDLogo(QWidget):
    def __init__(self, size=50, parent=None):
        super().__init__(parent)
        self._s = size
        self.setFixedSize(size, size)
        glow = glow_effect(self, C["GLOW1"], 30)
        if glow:
            self.setGraphicsEffect(glow)

    def paintEvent(self, _):
        p = QPainter(self)
        paint_logo(p, self._s)
        p.end()


def panel(title=None):
    frame = QFrame()
    frame.setObjectName("Panel")
    lay = QVBoxLayout(frame)
    lay.setContentsMargins(18, 16, 18, 18)
    lay.setSpacing(12)
    if title:
        t = QLabel(title)
        t.setObjectName("PanelTitle")
        lay.addWidget(t)
    return frame, lay


def muted(text, wrap=True):
    l = QLabel(text)
    l.setObjectName("Muted")
    l.setWordWrap(wrap)
    return l


def button(text, slot=None, name=None):
    b = QPushButton(text)
    if name:
        b.setObjectName(name)
    if slot:
        b.clicked.connect(slot)
    return b


def reveal_in_explorer(path: Path):
    path = Path(path)
    if sys.platform == "win32" and path.exists():
        subprocess.Popen(f'explorer /select,"{os.path.normpath(str(path))}"')
    else:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.parent if path.is_file() else path)))


def raise_window_windows(hwnd, ensure_visible=False):
    """Use pointer-sized HWNDs; a handoff may briefly lift the window above the browser.

    Do not attach input queues or modify Windows foreground-lock settings.
    Return a cleanup callback only if we temporarily enabled topmost ourselves.
    """
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    signatures = {
        "IsWindow": ([wintypes.HWND], wintypes.BOOL),
        "IsIconic": ([wintypes.HWND], wintypes.BOOL),
        "ShowWindow": ([wintypes.HWND, ctypes.c_int], wintypes.BOOL),
        "SetForegroundWindow": ([wintypes.HWND], wintypes.BOOL),
        "GetWindowLongW": ([wintypes.HWND, ctypes.c_int], wintypes.LONG),
        "SetWindowPos": ([wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                          ctypes.c_int, ctypes.c_int, wintypes.UINT], wintypes.BOOL),
    }
    for name, (args, result) in signatures.items():
        fn = getattr(user32, name)
        fn.argtypes, fn.restype = args, result
    if not user32.IsWindow(hwnd):
        return None
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, 9)  # SW_RESTORE only for minimized windows
    user32.SetForegroundWindow(hwnd)
    if not ensure_visible or user32.GetWindowLongW(hwnd, -20) & 0x00000008:
        return None  # respect a window that was already topmost
    flags = 0x0001 | 0x0002 | 0x0010 | 0x0200  # keep size, position, focus and owner order
    if not user32.SetWindowPos(hwnd, -1, 0, 0, 0, 0, flags):  # HWND_TOPMOST
        return None
    def release():
        # Also demote a hidden window, so restoring from the tray cannot leave it pinned.
        if user32.IsWindow(hwnd):
            user32.SetWindowPos(hwnd, -2, 0, 0, 0, 0, flags)  # HWND_NOTOPMOST
    try:
        user32.SetForegroundWindow(hwnd)
    except Exception:
        release()
        raise
    return release


# ─────────────────────────────────── консоль ──────────────────────────────────

ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
PROGRESS_RE = re.compile(r"(\d{1,3})%\|")


class Console(QPlainTextEdit):
    line_received = Signal(str, str)
    progress = Signal(int, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("Console")
        self.setReadOnly(True)
        self.setMaximumBlockCount(8000)
        self.setUndoRedoEnabled(False)
        f = QFont()
        f.setFamilies(["Cascadia Mono", "Consolas", "JetBrains Mono", "DejaVu Sans Mono", "monospace"])
        f.setStyleHint(QFont.Monospace)
        f.setPointSize(10)
        self.setFont(f)
        self._buf = {}
        self._empty = True

    @staticmethod
    def color_for(line: str) -> str:
        low = line.lower()
        if line.startswith("[ND]"):
            return C["PINK"]
        # Asset seeder summaries include successful counters such as hash_failed=0.
        if "[info]" in low:
            low = re.sub(r"\b(?:\w+_)?(?:failed|errors?|exceptions?|permission_denied)(?:_count)?\s*=\s*0+(?=$|[\s,;)])", "", low)
            if re.search(r"\bpermission_denied\s*=\s*[1-9]",low):
                return C["RED"]
        if "traceback" in low or "error" in low or "exception" in low or "failed" in low or "cannot import" in low:
            return C["RED"]
        if "warning" in low or "warn:" in low or "deprecat" in low:
            return C["YELLOW"]
        if "to see the gui go to" in low or "starting server" in low:
            return C["CYAN"]
        if "prompt executed" in low or "successfully" in low or "already up to date" in low:
            return C["GREEN"]
        return C["CONSOLE_TEXT"]

    def append_line(self, text: str, color: str = None):
        sb = self.verticalScrollBar()
        at_bottom = sb.value() >= sb.maximum() - 4
        cur = QTextCursor(self.document())
        cur.movePosition(QTextCursor.End)
        fmt = QTextCharFormat()
        fmt.setForeground(QColor(color or self.color_for(text)))
        if not self._empty:
            cur.insertBlock()
        cur.insertText(text, fmt)
        self._empty = False
        if at_bottom:
            sb.setValue(sb.maximum())

    def system(self, msg: str, error=False):
        self.append_line(f"[ND] {msg}", C["RED"] if error else C["PINK"])

    def feed(self, data: str, source: str):
        data = ANSI_RE.sub("", data).replace("\r\n", "\n")
        buf = self._buf.get(source, "") + data
        lines = buf.split("\n")
        rest = lines.pop()
        for ln in lines:
            if "\r" in ln:
                segs = [s for s in ln.split("\r") if s.strip()]
                ln = segs[-1] if segs else ""
            m = PROGRESS_RE.search(ln)
            if m and source == "comfy":
                self.progress.emit(int(m.group(1)), ln.strip())
            if source != "comfy" or not ln.startswith("ND_CONTROL "):
                self.append_line(ln)
            self.line_received.emit(ln, source)
        # QProcess may split a tqdm line after its carriage return. Inspect the
        # accumulated tail on every read, not only chunks containing a new CR.
        tail = rest
        if "\r" in rest:
            segments = [segment for segment in rest.split("\r") if segment.strip()]
            tail = segments[-1] if segments else ""
            rest = rest.rsplit("\r", 1)[-1]
        m = PROGRESS_RE.search(tail)
        if m and source == "comfy":
            self.progress.emit(int(m.group(1)), tail.strip())
        self._buf[source] = rest

    def reset_stream(self, source):
        """Discard an unfinished line when the process generating it changes."""
        self._buf.pop(source, None)

    def clear_all(self):
        self.clear()
        self._empty = True


# ──────────────────────────────── процессы ────────────────────────────────────

def make_env():
    env = QProcessEnvironment.systemEnvironment()
    env.insert("PYTHONUNBUFFERED", "1")
    env.insert("PYTHONIOENCODING", "utf-8")
    return env


class TaskRunner(QObject):
    """Последовательно выполняет шаги: (подпись, программа, аргументы, папка[, env]) или callable.
    Для pip и git разбирает прогресс загрузки (его показывает TaskActivityBar), умеет перезапустить и пропустить шаг."""
    output = Signal(str)
    started = Signal(str)
    finished = Signal(str, int)

    _PIP_PROGRESS = re.compile(r"^Progress (\d+) of (\d+)\s*$")
    _PIP_DOWNLOAD = re.compile(r"^\s*Downloading (\S+?)(?: \(([\d.]+ ?\w?B)\))?\s*$")
    _PIP_RETRY = re.compile(r"Retrying \(|Connection (?:broken|aborted)|ReadTimeoutError|ConnectTimeout|Max retries exceeded", re.I)
    _GIT_PROGRESS = re.compile(r"^(?:remote: )?(Receiving objects|Resolving deltas|Counting objects|Compressing objects|"
                               r"Enumerating objects|Updating files|Checking out files):\s+(\d+)%(?:[^,]*\([^)]*\))?(?:,\s*([\d.]+ \S+)\s*\|\s*([\d.]+ \S+?)/s)?")

    @staticmethod
    def _git_bytes(text):
        """«12.30 MiB» → байты (git пишет KiB/MiB/GiB/bytes)."""
        m = re.match(r"([\d.]+)\s*(bytes?|[KMGT]i?B)", text or "", re.I)
        if not m:
            return 0
        mul = {"b": 1, "k": 1024, "m": 1024 ** 2, "g": 1024 ** 3, "t": 1024 ** 4}[m.group(2)[0].lower()]
        return float(m.group(1)) * mul

    def __init__(self, parent=None):
        super().__init__(parent)
        self.steps = []
        self.title = ""
        self.errors = 0
        self.proc = None
        self.cur = None
        self.busy = False
        self.last_code = 0
        self._restart = self._skip = self._killed = False

    def run(self, title, steps):
        if self.busy:
            return False
        self.busy = True
        self.title = title
        self.steps = list(steps)
        self.errors = 0
        self.started.emit(title)
        QTimer.singleShot(0, self._next)
        return True

    @staticmethod
    def _is_pip(args):
        a = [str(x) for x in args]
        return "-m" in a and a[a.index("-m") + 1:a.index("-m") + 2] == ["pip"]

    def _checked(self, step, ok, error):
        if self._pending_step is not None:
            if ok and error is None:
                self.steps[:0] = step["commands"]
            else:
                self.errors += 1
                step["refused"]()
        self._pending_step = None
        QTimer.singleShot(0, self._next)

    def _next(self):
        self.cur = None
        if not self.steps:
            self.busy = False
            self.proc = None
            self.finished.emit(self.title, self.errors)
            return
        st = self.steps.pop(0)
        if isinstance(st, dict) and "preflight" in st:
            self._pending_step = st
            if not hasattr(self, "_checks"):
                self._checks = _Bridge()
                self._checks.done.connect(self._checked)
            run_in_thread(self._checks, st, st["preflight"])
            return
        if callable(st):
            try:
                more = st()
                if more:
                    self.steps[0:0] = list(more)
            except Exception as e:
                self.errors += 1
                self.output.emit(tr('[ND] Ошибка: {0}\n', e))
            QTimer.singleShot(0, self._next)
            return
        label, prog, args, cwd = st[:4]
        extra_env = st[4] if len(st) > 4 else None
        self.output.emit(f"[ND] ▶ {label}\n")
        dec = codecs.getincrementaldecoder("utf-8")("replace")
        p = QProcess(self)
        p.setProcessChannelMode(QProcess.MergedChannels)
        env = make_env()
        mode = "pip" if self._is_pip(args) else ("git" if Path(str(prog)).stem.lower() == "git" else None)
        if mode == "pip":
            env.insert("PIP_PROGRESS_BAR", "raw")   # строки «Progress N of M» вместо анимации, которой нет в канале
        for k, v in (extra_env or {}).items():
            env.insert(k, str(v))
        p.setProcessEnvironment(env)
        p.setWorkingDirectory(str(cwd))
        now = time.time()
        self.cur = dict(step=st, label=label, t0=now, last=now, mode=mode, buf="", done=0, total=0, file="", pct=None,
                        phase="", git_speed=0, git_size=0, samples=[], retries=0)
        p.readyReadStandardOutput.connect(lambda: self._read(p, dec))
        p.finished.connect(lambda code, _st=None: self._done(p, code, label))
        p.errorOccurred.connect(lambda err: self._failed(p, err, label))
        self.proc = p
        p.start(str(prog), [str(a) for a in args])

    def extend(self, steps):
        """Добавить шаги в конец уже идущей очереди."""
        self.steps.extend(steps)

    # ── разбор вывода ──
    def _read(self, p, dec):
        if p is not self.proc or self.cur is None:
            return
        text = dec.decode(bytes(p.readAllStandardOutput()))
        out = self._filter(text) if self.cur["mode"] else text
        if self.cur["mode"] is None:
            self.cur["last"] = time.time()
        if out:
            self.output.emit(out)

    def _filter(self, text, final=False):
        cur, now, keep = self.cur, time.time(), []
        parts = re.split(r"\r\n|\r|\n", cur["buf"] + text)
        cur["buf"] = "" if final else parts.pop()
        for line in parts:
            m = self._PIP_PROGRESS.match(line) if cur["mode"] == "pip" else None
            if m:
                done, total = int(m.group(1)), int(m.group(2))
                if done > cur["done"] or total != cur["total"]:
                    cur["last"] = now
                cur["done"], cur["total"] = done, total
                cur["samples"] = [x for x in cur["samples"] if now - x[0] < 5] + [(now, done)]
                continue
            g = self._GIT_PROGRESS.match(line) if cur["mode"] == "git" else None
            if g:
                pct = int(g.group(2))
                if pct != cur["pct"] or g.group(1) != cur["phase"]:
                    cur["last"] = now
                cur["phase"], cur["pct"] = g.group(1), pct
                if g.group(3):
                    cur["git_size"] = self._git_bytes(g.group(3))
                    cur["git_speed"] = self._git_bytes(g.group(4))
                continue
            if cur["mode"] == "pip":
                d = self._PIP_DOWNLOAD.match(line)
                if d and not d.group(1).endswith(".metadata"):
                    cur.update(file=d.group(1), done=0, total=0, samples=[])
            if self._PIP_RETRY.search(line):
                cur["retries"] += 1      # повтор — это не прогресс, таймер «нет данных» не сбрасываем
            else:
                cur["last"] = now
            keep.append(line)
        return "\n".join(keep) + "\n" if keep else ""

    def activity(self):
        """Снимок текущего шага для строки состояния или None, если сейчас идёт не процесс."""
        c = self.cur
        if not self.busy or c is None:
            return None
        now = time.time()
        speed = None
        if c["samples"]:
            t0, d0 = c["samples"][0]
            t1, d1 = c["samples"][-1]
            if t1 - t0 >= 0.5 and now - t1 < 4:
                speed = max(0.0, (d1 - d0) / (t1 - t0))
            elif now - t1 >= 4:
                speed = 0.0
        return dict(label=c["label"], elapsed=now - c["t0"], idle=now - c["last"], mode=c["mode"], done=c["done"],
                    total=c["total"], file=c["file"], pct=c["pct"], phase=c["phase"], git_speed=c["git_speed"],
                    git_size=c["git_size"],
                    speed=speed, retries=c["retries"])

    # ── управление шагом ──
    @staticmethod
    def _kill_tree(p):
        """git и pip запускают дочерние процессы; без /T они остаются жить и держат файлы."""
        if sys.platform == "win32" and p.processId():
            try:
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.processId())], capture_output=True, timeout=15,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            except Exception:
                pass
        if p.state() != QProcess.NotRunning:
            p.kill()

    @staticmethod
    def _cleanup(step):
        """Недоклонированная папка мешает новому клонированию и ставить в ней нечего."""
        try:
            prog, args = str(step[1]), [str(a) for a in step[2]]
        except Exception:
            return
        if Path(prog).stem.lower() != "git" or not args or "clone" not in args:
            return
        dest = Path(args[-1])
        if not dest.exists():
            return
        try:
            if dest.parent != Path(step[3]) or nodes.linked(dest.parent):
                return
            nodes.inspect_tree(dest)
        except (OSError, ValueError):
            return

        def unlock(func, path, _exc):
            os.chmod(path, stat.S_IWRITE)
            func(path)
        for _ in range(6):
            if not dest.exists():
                return
            shutil.rmtree(dest, onerror=unlock)
            if dest.exists():
                time.sleep(0.4)

    def restart_step(self):
        """Прервать текущий шаг и сразу начать его заново (новое соединение, например после включения VPN)."""
        if self.proc and self.cur and self.proc.state() != QProcess.NotRunning:
            self._restart = True
            self._kill_tree(self.proc)

    def skip_step(self):
        if self.proc and self.cur and self.proc.state() != QProcess.NotRunning:
            self._skip = True
            self._kill_tree(self.proc)

    def _done(self, p, code, label):
        if p is not self.proc:
            return
        cur = self.cur
        if cur is not None and cur["mode"]:
            tail = self._filter("", final=True)
            if tail:
                self.output.emit(tail)
        restart, skip, killed = self._restart, self._skip, self._killed
        self._restart = self._skip = self._killed = False
        if cur is not None and (restart or skip or killed):
            self._cleanup(cur["step"])
        if restart and cur is not None:
            self.output.emit(tr('\n[ND] ↻ Переподключение: {0}\n', label))
            self.steps.insert(0, cur["step"])
            QTimer.singleShot(0, self._next)
            return
        self.last_code = code
        if skip:
            self.errors += 1
            self.output.emit(tr('\n[ND] ⏭ Шаг пропущен: {0}\n', label))
        elif code != 0:
            self.errors += 1
            self.output.emit(tr('\n[ND] ✖ {0}: завершилось с кодом {1}\n', label, code))
        else:
            self.output.emit("\n")
        QTimer.singleShot(0, self._next)

    def _failed(self, p, err, label):
        if p is self.proc and err == QProcess.FailedToStart:
            self.last_code = -1
            self.errors += 1
            self.output.emit(tr('[ND] ✖ {0}: не удалось запустить процесс\n', label))
            QTimer.singleShot(0, self._next)

    def kill(self, wait_ms=0):
        self._pending_step = None
        self.steps = []
        if self.proc and self.proc.state() != QProcess.NotRunning:
            self._killed = True
            self._kill_tree(self.proc)
            if wait_ms:  # пока процесс жив, Windows не даёт удалить открытые им файлы
                self.proc.waitForFinished(wait_ms)


def acquire_build(build_id):
    """Keep the segment alive for the entire operation, including across launchers."""
    lease = QSharedMemory("ND_ComfyUI_" + build_id)
    if not lease.create(1):
        return None
    return lease.detach


class MaintenanceRunner(TaskRunner):
    """Reserve the build for the whole sequence, including pip and install.py."""
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.job = None
        self.finished.connect(self._release_job)

    def run(self, title, steps, *, operation=ops.INSTALL):
        service = self.window.operations
        job = service.begin_maintenance(service.owner, operation, ops.Request(service.target))
        if not job.job_id:
            self.window.console.system(tr('Дождись окончания текущей операции.'), error=True)
            return False
        self.job = job
        try:
            if super().run(title, steps):
                return True
        except Exception:
            self._release_job(title, 1)
            raise
        self._release_job(title, 1)
        return False

    def _release_job(self, _title, errors):
        self.window.operations.finish(self.job, failed=bool(errors))
        self.job = None


class TaskActivityBar(QFrame):
    """Строка состояния под консолью: что делает текущий шаг, прогресс, скорость и кнопки управления.
    Видна только пока идут установка или обновление."""

    def __init__(self, win):
        super().__init__()
        self.win = win
        self.setObjectName("Panel")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 10, 14, 10)
        lay.setSpacing(6)
        self.lbl_title = QLabel()
        self.lbl_title.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.lbl_title.setStyleSheet("font-weight:700; background:transparent;")
        lay.addWidget(self.lbl_title)
        self.pb = QProgressBar()
        self.pb.setTextVisible(False)
        self.pb.setFixedHeight(8)
        lay.addWidget(self.pb)
        self.lbl_info = QLabel()
        self.lbl_info.setObjectName("Mono")
        self.lbl_info.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        lay.addWidget(self.lbl_info)
        self.lbl_hint = QLabel()
        self.lbl_hint.setWordWrap(True)
        self.lbl_hint.setTextFormat(Qt.RichText)
        self.lbl_hint.hide()
        lay.addWidget(self.lbl_hint)
        row = QHBoxLayout()
        self.btn_retry = button(tr("↻  Переподключить"), win.tasks.restart_step)
        self.btn_retry.setToolTip(tr("Прервать текущую загрузку и начать этот шаг заново — например, после включения VPN."))
        self.btn_skip = button(tr("Пропустить шаг"), win.tasks.skip_step)
        self.btn_skip.setToolTip(tr("Отметить шаг ошибкой и перейти к следующему."))
        self.btn_cancel = button(tr("Отмена"), win.tasks.kill)
        self.btn_cancel.setToolTip(tr("Остановить всю установку."))
        row.addWidget(self.btn_retry)
        row.addWidget(self.btn_skip)
        row.addStretch()
        row.addWidget(self.btn_cancel)
        lay.addLayout(row)
        self._t = QTimer(self)
        self._t.setInterval(500)
        self._t.timeout.connect(self._tick)
        self._t.start()
        self._tick()

    @staticmethod
    def _mmss(sec):
        sec = int(sec)
        return f"{sec // 60}:{sec % 60:02d}"

    def _tick(self):
        tasks = self.win.tasks
        if not tasks.busy:
            self.setVisible(False)
            return
        self.setVisible(True)
        a = tasks.activity()
        self.btn_retry.setEnabled(a is not None)
        self.btn_skip.setEnabled(a is not None)
        if a is None:
            self.lbl_title.setText(html.escape(tasks.title))
            self.pb.setRange(0, 0)
            self.lbl_info.setText("")
            self.lbl_hint.hide()
            return
        self.lbl_title.setText(f"{tasks.title}  ·  {a['label']}")
        parts, size = [], ""
        if a["total"]:
            self.pb.setRange(0, 1000)
            self.pb.setValue(int(1000 * a["done"] / a["total"]))
            if a["file"]:
                parts.append(a["file"])
            size = f"{fmt_size(a['done'])} / {fmt_size(a['total'])}"
        elif a["pct"] is not None:
            self.pb.setRange(0, 100)
            self.pb.setValue(a["pct"])
            parts.append(f"{a['phase']}: {a['pct']}%")
            if a["git_size"]:
                size = tr("получено {0}", fmt_size(a["git_size"]))
        else:
            self.pb.setRange(0, 0)
        speed = a["speed"] if a["speed"] is not None else (a["git_speed"] or None)
        if speed is not None:
            parts.append(tr("{0}/с", fmt_size(speed)))
        parts.append(tr("шаг {0}", self._mmss(a["elapsed"])))
        if a["retries"]:
            parts.append(tr("повторных попыток: {0}", a["retries"]))
        if a["idle"] >= 10:
            parts.append(tr("нет данных {0} с", int(a["idle"])))
        if size:
            parts.append(size)
        self.lbl_info.setText("  ·  ".join(parts))
        stalled = a["idle"] >= 30 or (a["retries"] and a["idle"] >= 10)
        if stalled and a["mode"]:
            self.lbl_hint.setText(f'<span style="color:{C["YELLOW"]}">⚠ ' + html.escape(
                tr("Похоже, соединение зависло или очень медленное. Если включил VPN или сменил сеть — нажми «Переподключить»: загрузка начнётся заново.")) + "</span>")
            self.lbl_hint.show()
        else:
            self.lbl_hint.hide()


class RoundedDownloadHeader(QHeaderView):
    """Clip at the visible table edge, even when the last section is off-screen."""
    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._clip_corners()

    def showEvent(self, event):
        super().showEvent(event)
        self._clip_corners()

    def _clip_corners(self):
        radius = float(C["R_LG"].replace("px", ""))
        rect = QRectF(self.rect())
        path = QPainterPath()
        path.addRoundedRect(rect, radius, radius)
        bottom = QPainterPath()
        bottom.addRect(QRectF(0, radius, rect.width(), max(0, rect.height() - radius)))
        self.setMask(QRegion(path.united(bottom).toFillPolygon().toPolygon()))


class NeonSwitch(QAbstractButton):
    """Переключатель как в расширении браузера: тёмная дорожка; во включённом состоянии рамка и бегунок —
    градиент темы со свечением, бегунок плавно съезжает вправо."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedSize(46, 24)
        self._pos = 0.0
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(200)
        self._anim.setEasingCurve(QEasingCurve.InOutCubic)
        self._anim.valueChanged.connect(self._set_pos)
        self.toggled.connect(self._animate)

    def _set_pos(self, v):
        self._pos = float(v)
        self.update()

    def _animate(self, on):
        self._anim.stop()
        self._anim.setStartValue(self._pos)
        self._anim.setEndValue(1.0 if on else 0.0)
        self._anim.start()
        glow = glow_effect(self, C["GLOW1"], 16) if on else None
        self.setGraphicsEffect(glow)

    def setChecked(self, on):
        super().setChecked(on)
        self._anim.stop()
        self._set_pos(1.0 if on else 0.0)

    def _gradient(self, rect):
        g = QLinearGradient(rect.topLeft(), rect.bottomRight())
        cyan, pink = QColor(C["CYAN"]), QColor(C["PINK"])
        mid = QColor((cyan.red() + pink.red()) // 2, (cyan.green() + pink.green()) // 2, (cyan.blue() + pink.blue()) // 2)
        g.setColorAt(0, cyan)
        g.setColorAt(0.5, mid)
        g.setColorAt(1, pink)
        return g

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(1.5, 1.5, -1.5, -1.5)
        rad = r.height() / 2
        on = self._pos > 0.5
        p.setPen(QPen(QBrush(self._gradient(r)), 2) if on else QPen(QColor(C["BORDER_STRONG"]), 2))
        p.setBrush(QColor(C["BG"]))
        p.drawRoundedRect(r, rad, rad)
        d = r.height() - 6
        x = r.left() + 3 + (r.width() - 6 - d) * self._pos
        knob = QRectF(x, r.top() + 3, d, d)
        p.setPen(Qt.NoPen)
        p.setBrush(QBrush(self._gradient(knob)) if on else QColor(C["MUTED"]))
        p.drawEllipse(knob)
        if not self.isEnabled():
            p.fillRect(self.rect(), QColor(0, 0, 0, 90))


class NoWheelComboBox(QComboBox):
    """Значение меняется только через раскрытый список: колесо мыши над полем прокручивает страницу,
    а не переключает пункт. Сам раскрытый список прокручивается как обычно."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFocusPolicy(Qt.StrongFocus)

    def wheelEvent(self, e):
        e.ignore()

    def showPopup(self):
        # список раскрывается вниз от поля и начинается с первого пункта («Другая папка…»), а не с выбранного
        self.setMaxVisibleItems(14)
        super().showPopup()
        self.view().scrollToTop()


class _Bridge(QObject):
    """Доставляет результат фонового потока в GUI-поток."""
    done = Signal(object, object, object)  # (метка, результат, ошибка)


def run_in_thread(bridge, tag, fn):
    import threading

    def work():
        try:
            res, err = fn(), None
        except Exception as e:
            res, err = None, e
        bridge.done.emit(tag, res, err)
    threading.Thread(target=work, daemon=True).start()


class TransferWorker(QObject):
    progress = Signal(int, str)
    log = Signal(str)
    done = Signal(object)

    def __init__(self, jobs, policy, gentle=False):
        super().__init__()
        self.jobs = jobs
        self.policy = policy
        self.gentle = gentle
        self._cancel = False

    def cancel(self):
        self._cancel = True

    def run(self):
        if self.gentle:
            background_io(True)
        try:
            st = run_transfer(self.jobs, self.policy, self.progress.emit, self.log.emit, lambda: self._cancel,
                              gentle=self.gentle)
        except Exception as e:
            self.log.emit(tr('Перенос прерван: {0}', e))
            st = dict(copied=0, skipped=0, errors=1, bytes=0, cancelled=False, linked=0)
        finally:
            if self.gentle:
                background_io(False)
        self.done.emit(st)


class GpuMonitor(QFrame):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("Pill")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 6, 14, 6)
        lay.setSpacing(10)
        self.name = QLabel("GPU")
        self.name.setStyleSheet("font-weight:700;")
        self.bar = QProgressBar()
        self.bar.setRange(0, 100)
        self.bar.setFixedWidth(110)
        self.bar.setTextVisible(False)
        self.info = QLabel(tr('нет данных'))
        self.info.setObjectName("Muted")
        lay.addWidget(self.name)
        lay.addWidget(self.bar)
        lay.addWidget(self.info)
        self.smi = shutil.which("nvidia-smi")
        self.measurements = ()
        self.proc = QProcess(self)
        self.proc.finished.connect(self._done)
        if not self.smi:
            self.bar.hide()
            self.info.setText(tr('nvidia-smi не найден'))
            return
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.poll)
        self.timer.start(2000)
        QTimer.singleShot(200, self.poll)

    def poll(self):
        if self.proc.state() != QProcess.NotRunning:
            return
        self.proc.start(self.smi, ["--query-gpu=name,memory.used,memory.total,utilization.gpu,temperature.gpu",
                                   "--format=csv,noheader,nounits"])

    def _done(self, *_):
        out = bytes(self.proc.readAllStandardOutput()).decode("utf-8", "replace").strip().splitlines()
        rows = []
        for line in out:
            fields = [part.strip() for part in line.split(",")]
            if len(fields) == 5 and fields[1].isdigit() and fields[2].isdigit():
                rows.append((time.time(), fields[0], int(fields[1]), int(fields[2]),
                             *(int(v) if v.isdigit() else None for v in fields[3:])))
        self.measurements = tuple(rows)
        if not out:
            return
        try:
            name, used, total, util, temp = [x.strip() for x in out[0].split(",")][:5]
            used, total = float(used), float(total)
            self.name.setText(name.replace("NVIDIA ", "").replace("GeForce ", ""))
            self.bar.setValue(int(used / total * 100) if total else 0)
            self.info.setText(tr('{0:.1f}/{1:.1f} ГБ · {2}% · {3}°C', used/1024, total/1024, util, temp))
            self.setToolTip(tr('{0}\nVRAM: {1:.0f} / {2:.0f} МБ\nЗагрузка GPU: {3}%\nТемпература: {4}°C', name, used, total, util, temp))
        except Exception:
            pass


def theme_swatch(tokens, w=112, h=62):
    """Мини-превью темы: фон, боковое меню, строки текста и акцентная кнопка."""
    pm = QPixmap(w * 2, h * 2)
    pm.setDevicePixelRatio(2)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    r = float(str(tokens["R_LG"]).rstrip("px") or 6)
    p.setPen(QPen(QColor(tokens["BORDER"]), 1))
    p.setBrush(QColor(tokens["BG"]))
    p.drawRoundedRect(QRectF(0.5, 0.5, w - 1, h - 1), r, r)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(tokens["SURFACE"]))
    p.drawRoundedRect(QRectF(4, 4, 30, h - 8), r / 2, r / 2)
    for i, c in enumerate(("TEXT", "MUTED", "MUTED")):
        p.setBrush(QColor(tokens[c]))
        p.drawRoundedRect(QRectF(42, 9 + i * 9, 58 - i * 14, 4), 2, 2)
    g = QLinearGradient(42, 0, 100, 0)
    g.setColorAt(0, QColor(tokens["CYAN"]))
    g.setColorAt(1, QColor(tokens["PINK"]))
    p.setBrush(QBrush(g))
    p.drawRoundedRect(QRectF(42, h - 20, 50, 12), min(r, 6), min(r, 6))
    p.setBrush(QColor(tokens["CYAN"]))
    for i in range(3):
        p.drawRoundedRect(QRectF(8, 10 + i * 10, 22 if i == 0 else 16, 4), 2, 2)
    p.end()
    return pm


class ThemeCard(QPushButton):
    def __init__(self, tid, theme, parent=None):
        super().__init__(parent)
        self.setObjectName("ThemeCard")
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setAccessibleName(tr(theme["name"]))
        self.setAccessibleDescription(tr(theme["desc"]))
        self.setMinimumHeight(90)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 12, 12, 12)
        lay.setSpacing(12)
        sw = QLabel()
        sw.setPixmap(theme_swatch(theme["tokens"]))
        sw.setFixedSize(112, 62)
        col = QVBoxLayout()
        col.setSpacing(2)
        t = QLabel(tr(theme["name"]))
        t.setObjectName("CardTitle")
        self.title = t
        d = self.description = QLabel(tr(theme["desc"]))
        d.setObjectName("CardPath")
        d.setWordWrap(True)
        col.addStretch()
        col.addWidget(t)
        col.addWidget(d)
        col.addStretch()
        lay.addWidget(sw)
        lay.addLayout(col, 1)
        for w in (sw, t, d):
            w.setAttribute(Qt.WA_TransparentForMouseEvents)


class ThemeGrid(QWidget):
    """Keep translated captions readable without forcing a wider settings page."""
    gap = 10

    def __init__(self, cards):
        super().__init__()
        self.cards = list(cards)
        self.grid = QGridLayout(self)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setSpacing(self.gap)
        self.grid.setSizeConstraint(QGridLayout.SetNoConstraint)
        self.cols = 0
        self.reflow(600)

    def minimumSizeHint(self):
        return QSize(0, self.minimumHeight())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.reflow(event.size().width())

    def reflow(self, width):
        minimum = max(312, max(c.title.sizeHint().width() for c in self.cards) + 164)
        cols = max(1, min(3, (width + self.gap) // (minimum + self.gap)))
        if self.cols != cols:
            for card in self.cards:
                self.grid.removeWidget(card)
            for i, card in enumerate(self.cards):
                self.grid.addWidget(card, i // cols, i % cols)
            for i in range(3):
                self.grid.setColumnStretch(i, int(i < cols))
            self.cols = cols
        available = max(1, (width + self.gap) // cols - self.gap - 156)
        height = max(90, max(c.title.sizeHint().height() + c.description.heightForWidth(available) + 34
                             for c in self.cards))
        for card in self.cards:
            card.setFixedHeight(height)
        rows = (len(self.cards) + cols - 1) // cols
        self.setFixedHeight(rows * height + (rows - 1) * self.gap)


class Card(QPushButton):
    def __init__(self, icon_kind, title, sub, parent=None):
        super().__init__(parent)
        self.setObjectName("Card")
        self.setCursor(Qt.PointingHandCursor)
        self.setMinimumHeight(78)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(16, 12, 16, 12)
        lay.setSpacing(14)
        ic = QLabel()
        ic.setPixmap(draw_icon(icon_kind, 28, gradient=True))
        ic.setFixedSize(30, 30)
        col = QVBoxLayout()
        col.setSpacing(2)
        t = QLabel(title)
        t.setObjectName("CardTitle")
        s = QLabel(sub)
        s.setObjectName("CardPath")
        col.addWidget(t)
        col.addWidget(s)
        lay.addWidget(ic)
        lay.addLayout(col, 1)
        for w in (ic, t, s):
            w.setAttribute(Qt.WA_TransparentForMouseEvents)


# ─────────────────────────────── главное окно ─────────────────────────────────

class BrowserRequests(QObject):
    request = Signal(object)


# ───────────────────── платформа сборки: NVIDIA / AMD ─────────────────────

DL_PROGRESS_RE = re.compile(r"(\d{1,3})%\|[^|]*\|\s*([\d.]+\s*[KMGT]?B)\s*/\s*([\d.]+\s*[KMGT]?B|\?)\s*\[([\d.]+\s*[KMGT]?B)/s\]")
SEVENZIP_PAGE = "https://www.7-zip.org/download.html"


class WfDropZone(QFrame):
    """Область для перетаскивания воркфлоу (.json / .zip)."""
    dropped = Signal(list)
    clicked = Signal()

    def __init__(self):
        super().__init__()
        self.setObjectName("WfDrop")
        self.setAcceptDrops(True)
        self.setCursor(Qt.PointingHandCursor)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(4)
        t = QLabel("⤓  " + tr("Перетащи сюда воркфлоу для установки (или нажми, чтобы выбрать файл)"))
        t.setAlignment(Qt.AlignCenter)
        t.setStyleSheet("font-weight:700; background:transparent;")
        h = muted(tr("Файлы .json (можно несколько) или архив .zip. Лаунчер найдёт нужные ноды и модели и предложит их поставить."))
        h.setAlignment(Qt.AlignCenter)
        lay.addWidget(t)
        lay.addWidget(h)
        self.setStyleSheet(f"QFrame#WfDrop {{ border: 2px dashed {C['BORDER_STRONG']}; border-radius: 12px; background: transparent; }}"
                           f"QFrame#WfDrop[hot=\"true\"] {{ border-color: {C['CYAN']}; }}")

    def mouseReleaseEvent(self, ev):
        if ev.button() == Qt.LeftButton and self.rect().contains(ev.position().toPoint()):
            self.clicked.emit()
        super().mouseReleaseEvent(ev)

    def _hot(self, v):
        self.setProperty("hot", "true" if v else "false")
        self.style().unpolish(self)
        self.style().polish(self)

    @staticmethod
    def _paths(ev):
        out = []
        for u in ev.mimeData().urls():
            if u.isLocalFile() and u.toLocalFile().lower().endswith((".json", ".zip")):
                out.append(u.toLocalFile())
        return out

    def dragEnterEvent(self, ev):
        if self._paths(ev):
            ev.acceptProposedAction()
            self._hot(True)

    def dragLeaveEvent(self, ev):
        self._hot(False)

    def dropEvent(self, ev):
        self._hot(False)
        paths = self._paths(ev)
        if paths:
            ev.acceptProposedAction()
            self.dropped.emit(paths)


# ───────────────────── установка воркфлоу «под ключ» ─────────────────────

class WorkflowCard(QTextBrowser):
    """Keep the disclosure inline and leave ordinary link handling to Qt."""
    def __init__(self):
        super().__init__()
        self.setObjectName("WfView")
        self.setOpenExternalLinks(True)
        self._classes = ""

    def set_entry(self, header, classes="", details=""):
        self._header, self._classes, self._details = header, classes, details
        self._expanded = False
        self._render()

    def _render(self):
        section = ""
        if self._classes:
            label = workflow_heading(tr("Классы графа"), self._expanded)
            section = (f'<h3><a href="#nd-workflow-classes" style="color:{C["CYAN"]};'
                       f'text-decoration:none;">{html.escape(label)}</a></h3>')
            if self._expanded:
                section += self._classes
        self.setHtml(self._header + section + self._details)

    def doSetSource(self, url, resource_type=QTextDocument.UnknownResource):
        if url.toString() != "#nd-workflow-classes" or not self._classes:
            return super().doSetSource(url, resource_type)
        top = self.verticalScrollBar().value()
        keyboard = self.textCursor().hasSelection()
        self._expanded = not self._expanded
        self._render()
        if keyboard:
            self.focusNextPrevChild(True)
        self.verticalScrollBar().setValue(top)


class WorkflowInstallDialog(QDialog):
    """Показывает, что нужно воркфлоу (файлы, ноды, модели), даёт поправить решения и запускает установку.
    Разбор и поиск репозиториев — в nd_wfinstall.py; ноды ставятся через общий TaskRunner лаунчера."""

    def __init__(self, win, bundle):
        super().__init__(win)
        self.win, self.bundle = win, bundle
        self.setWindowTitle(tr("Установка воркфлоу"))
        geo = (win.screen() or QApplication.primaryScreen()).availableGeometry()
        self.setMinimumSize(min(760, int(geo.width() * 0.9)), min(560, int(geo.height() * 0.9)))
        self.resize(min(1180, int(geo.width() * 0.9)), min(900, int(geo.height() * 0.9)))
        self.analysis = None
        self.pkg_rows = []      # (item, pkg, widgets)
        self.file_rows = []
        self.model_rows = []
        lay = QVBoxLayout(self)
        lay.setSpacing(8)
        self.lbl_head = QLabel()
        self.lbl_head.setTextFormat(Qt.RichText)
        self.lbl_head.setWordWrap(True)
        lay.addWidget(self.lbl_head)
        self.lbl_spin = muted(tr("Анализирую воркфлоу…"))
        lay.addWidget(self.lbl_spin)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.body = QWidget()
        self.body_lay = QVBoxLayout(self.body)
        self.body_lay.setContentsMargins(0, 0, 8, 0)
        self.body_lay.setSpacing(10)
        self.scroll.setWidget(self.body)
        self.scroll.setVisible(False)
        lay.addWidget(self.scroll, 1)
        self.lbl_warn = QLabel()
        self.lbl_warn.setTextFormat(Qt.RichText)
        self.lbl_warn.setWordWrap(True)
        lay.addWidget(self.lbl_warn)
        buttons = QHBoxLayout()
        buttons.addStretch()
        self.btn_cancel = button(tr("Отмена"), self.reject)
        self.btn_go = button(tr("Установить"), self._install, "Primary")
        self.btn_go.setEnabled(False)
        buttons.addWidget(self.btn_cancel)
        buttons.addWidget(self.btn_go)
        lay.addLayout(buttons)
        self._spin_i = 0
        self._spin = QTimer(self)
        self._spin.setInterval(110)
        self._spin.timeout.connect(self._tick)
        self._spin.start()
        n = len(bundle.workflows)
        self.lbl_head.setText("<b>" + html.escape(tr("Воркфлоу для установки: {0}", n)) + "</b>")
        win._wf_dialog = self
        self._start_analysis()

    def _tick(self):
        frames = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"
        self._spin_i = (self._spin_i + 1) % len(frames)
        self.lbl_spin.setText(f'<span style="color:{C["CYAN"]}">{frames[self._spin_i]}</span>&nbsp; ' + html.escape(tr("Анализирую воркфлоу и ищу репозитории нод…")))

    def done(self, r):
        self._spin.stop()
        if getattr(self.win, "_wf_dialog", None) is self:
            self.win._wf_dialog = None
        super().done(r)

    # ── анализ в фоне ──
    def _start_analysis(self):
        cn = self.win.comfy / "custom_nodes"
        items = [w["data"] for w in self.bundle.workflows if not w["api"]]
        snap = self.win.api.snapshot()
        graphs = [w["data"] for w in self.bundle.workflows]
        state = {"fails": 0, "manager": None}

        def registry(cnr):
            if state["fails"] >= 3:
                return None
            url = wfi.fetch_registry_repo(cnr, timeout=6)
            state["fails"] = 0 if url else state["fails"] + 1
            return url

        def manager(t):
            if state["manager"] is None:
                state["manager"] = wfi.fetch_manager_index() or (lambda _t: [])
            return state["manager"](t)

        def work():
            installed = wfi.scan_installed(cn)
            analyses = [wfi.analyze_workflow(d, installed, registry, manager) for d in items]
            catalog, deps = nd_inspection.context(snap)
            models = resolution.installation_rows(graphs,objects=deps.objects if deps else None)
            for model in models:
                model["resolution"] = catalog.lookup(model)
            classes = [row for graph in graphs for row in deps.check(graph)] if deps else []
            return wfi.merge_analyses(analyses), models, classes
        run_in_thread(self.win._bridge, ("wf_analyze", id(self)), work)

    def _on_analyzed(self, result, error):
        self._spin.stop()
        self.lbl_spin.setVisible(False)
        if error is not None:
            self.lbl_warn.setText(f'<span style="color:{C["RED"]}">' + html.escape(tr("Не удалось разобрать воркфлоу: {0}", error)) + "</span>")
            return
        self.analysis, self.models, classes = result
        self.scroll.setVisible(True)
        self._build_files()
        self._build_nodes()
        if classes:
            panel_layout = self._section(tr("Классы графа"), expanded=False)
            detail = muted(render_classes(classes), True)
            detail.setTextFormat(Qt.RichText)
            panel_layout.addWidget(detail)
        self._build_models()
        self.body_lay.addStretch(1)
        self.btn_go.setEnabled(True)
        self._update_warning()

    # ── секции ──
    def _section(self, title, note=None, *, expanded=None):
        pnl, pl = panel(title if expanded is None else None)
        if expanded is not None:
            content = QWidget()
            content.setObjectName("WorkflowSection")
            pl.addWidget(WorkflowSectionButton(title, content, expanded))
            pl.addWidget(content)
            inner = QVBoxLayout(content)
            inner.setContentsMargins(0, 0, 0, 0)
            inner.setSpacing(pl.spacing())
            pl = inner
        if note:
            pl.addWidget(muted(note))
        self.body_lay.addWidget(pnl)
        return pl

    def _tree(self, headers, height):
        t = QTreeWidget()
        t.setHeaderLabels(headers)
        t.setRootIsDecorated(False)
        t.setAlternatingRowColors(True)
        t.setFixedHeight(height)
        t.setSelectionMode(QAbstractItemView.NoSelection)
        return t

    def _conflict_combo(self):
        cb = QComboBox()
        cb.addItem(tr("заменить"), "replace")
        cb.addItem(tr("пропустить"), "keep")
        cb.addItem(tr("сохранить оба"), "both")
        cb.setCurrentIndex(1)
        return cb

    def _build_files(self):
        win = self.win
        pl = self._section(tr("Что будет добавлено"))
        n_rows = len(self.bundle.workflows) + len(self.bundle.prompts)
        self.tree_files = self._tree([tr("Файл"), tr("Куда"), tr("Если файл уже есть")], min(56 + 44 * max(1, n_rows), 260))
        columns(self.win, self.tree_files, "workflow.files", [180, 235, 210])
        adjustable(self.win, pl, "workflow.files", self.tree_files)
        self.cb_prompts_root = None
        if self.bundle.prompts:
            row = QHBoxLayout()
            row.addWidget(QLabel(tr("Папка prompts (models\\LLM\\prompts):")))
            self.cb_prompts_root = QComboBox()
            for label, path in win._llm_roots():
                self.cb_prompts_root.addItem(f"{label}  ({path})", str(path))
            self.cb_prompts_root.currentIndexChanged.connect(self._refresh_files)
            row.addWidget(self.cb_prompts_root, 1)
            pl.addLayout(row)
        self._refresh_files()

    def _prompts_dir(self):
        if self.cb_prompts_root is not None and self.cb_prompts_root.currentData():
            return Path(self.cb_prompts_root.currentData()) / "prompts"
        return self.win.comfy / "models" / "LLM" / "prompts"

    def _refresh_files(self, *_):
        self.tree_files.clear()
        self.file_rows = []
        plan = wfi.plan_files(self.bundle, self.win.workflows_dir, self._prompts_dir())
        for it in plan:
            item = QTreeWidgetItem([it["rel"], tr("Воркфлоу") if it["kind"] == "workflow" else str(it["dest"].parent), ""])
            item.setSizeHint(0, QSize(0, 40))
            self.tree_files.addTopLevelItem(item)
            cb = None
            if it["exists"]:
                cb = self._conflict_combo()
                self.tree_files.setItemWidget(item, 2, cb)
            else:
                item.setText(2, tr("новый"))
                item.setForeground(2, QColor(C["GREEN"]))
            self.file_rows.append((it, cb))
        for it in self.bundle.workflows:
            if it["api"]:
                self.lbl_warn.setText(f'<span style="color:{C["YELLOW"]}">⚠ ' + html.escape(
                    tr("«{0}» сохранён в формате API: в нём нет сведений о нодах, поэтому ноды для него не определяются.", it["rel"])) + "</span>")

    def _build_nodes(self):
        pk = self.analysis["packages"]
        extra = self.analysis["extra_notes"]
        unknown = self.analysis["unknown_types"]
        pl = self._section(tr("Кастом-ноды"), tr("Ноды запускают чужой код при установке (requirements.txt, install.py). Проверь список репозиториев перед установкой."), expanded=True)
        rows = len(pk) + len(extra) + (1 if unknown else 0)
        self.tree_nodes = self._tree([tr("Репозиторий"), tr("Откуда узнали"), tr("Версия"), tr("Состояние")], min(60 + 34 * max(1, rows), 520))
        columns(self.win, self.tree_nodes, "workflow.nodes", [230, 160, 230, 190])
        adjustable(self.win, pl, "workflow.nodes", self.tree_nodes)
        vrow = QHBoxLayout()
        vrow.addWidget(muted(tr("Версия для отмеченных нод:"), False))
        vrow.addWidget(button(tr("Из воркфлоу"), lambda: self._set_versions("pinned")))
        vrow.addWidget(button(tr("Последняя ⚠"), lambda: self._set_versions("latest")))
        vrow.addStretch()
        pl.addLayout(vrow)
        self.pkg_rows = []
        for p in pk:
            self._add_pkg_row(p, optional=p.get("source")=="заметка")
        for e in extra:
            self._add_pkg_row(dict(name=e["name"], repo=e["repo"], clone=e["clone"], page=e["page"], source=tr("заметка"),
                                   ver=None, ver_kind=None, status="installed" if e["installed"] else "install",
                                   alternatives=[], installed=e["name"] if e["installed"] else None, installed_kind="same" if e["installed"] else None,
                                   types=[], nodes=0, vers_by_repo={}), optional=True)
        if unknown:
            self.lbl_unknown = muted(tr("Ноды без сведений об источнике: {0}. Если после установки ComfyUI покажет красные ноды, найди их репозитории вручную.", ", ".join(unknown[:12]) + ("…" if len(unknown) > 12 else "")))
            pl.addWidget(self.lbl_unknown)
        self.chk_deps = QCheckBox(tr("Ставить зависимости нод (requirements.txt и install.py)"))
        self.chk_deps.setChecked(bool(self.win.cfg.get("install_deps", True)))
        pl.addWidget(self.chk_deps)
        drow = QHBoxLayout()
        self.btn_deps = button(tr("Проверить зависимости установленных нод"), self._start_dep_check)
        self.lbl_deps = muted("", False)
        self.lbl_deps.setTextFormat(Qt.RichText)
        drow.addWidget(self.btn_deps)
        drow.addWidget(self.lbl_deps, 1)
        pl.addLayout(drow)
        self.lbl_ver_note = QLabel()
        self.lbl_ver_note.setTextFormat(Qt.RichText)
        self.lbl_ver_note.setWordWrap(True)
        pl.addWidget(self.lbl_ver_note)
        self._refresh_ver_note()
        self._start_dep_check()

    # ── проверка зависимостей уже установленных нод ──
    def _start_dep_check(self):
        cn = self.win.comfy / "custom_nodes"
        self._dep_rows = {}
        for item, p, w in self.pkg_rows:
            if p["status"] == "installed" and p.get("installed"):
                d = cn / p["installed"]
                if (d / "requirements.txt").is_file():
                    self._dep_rows[str(d)] = (item, p, w)
        if not self._dep_rows:
            self.lbl_deps.setText(f'<span style="color:{C["MUTED"]}">' + html.escape(tr("У установленных нод нет requirements.txt.")) + "</span>")
            return
        self.btn_deps.setEnabled(False)
        self.lbl_deps.setText(f'<span style="color:{C["MUTED"]}">' + html.escape(tr("Проверяю зависимости…")) + "</span>")
        py, paths = self.win.python_exe, list(self._dep_rows)

        def work():
            r = subprocess.run([str(py), "-s", "-c", DEPS_CHECK_SCRIPT, json.dumps(paths)], capture_output=True, text=True,
                               encoding="utf-8", errors="replace", timeout=180,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            if r.returncode != 0:
                raise RuntimeError((r.stderr or r.stdout or "").strip().splitlines()[-1] if (r.stderr or r.stdout).strip() else str(r.returncode))
            return json.loads(r.stdout.strip().splitlines()[-1])
        run_in_thread(self.win._bridge, ("wf_deps", id(self)), work)

    def _on_deps_checked(self, result, error):
        self.btn_deps.setEnabled(True)
        if error is not None:
            self.lbl_deps.setText(f'<span style="color:{C["RED"]}">' + html.escape(tr("Не удалось проверить зависимости: {0}", error)) + "</span>")
            return
        bad = 0
        for path, (item, p, w) in self._dep_rows.items():
            miss = result.get(path) or []
            if miss:
                bad += 1
                w["repair"] = True
                item.setCheckState(0, Qt.Checked)
                item.setText(3, tr("не хватает зависимостей: {0}", len(miss)))
                item.setForeground(3, QColor(C["YELLOW"]))
                item.setToolTip(3, tr("Не хватает: {0}", ", ".join(miss)) + "\n" + tr("Отмеченные ноды получат доустановку зависимостей."))
            else:
                w["repair"] = False
                item.setCheckState(0, Qt.Unchecked)
                item.setText(3, tr("установлено"))
                item.setForeground(3, QColor(C["GREEN"]))
                item.setToolTip(3, "")
        if bad:
            self.lbl_deps.setText(f'<span style="color:{C["YELLOW"]}">⚠ ' + html.escape(tr("Нод с недостающими зависимостями: {0}. Они отмечены — зависимости доустановятся.", bad)) + "</span>")
        else:
            self.lbl_deps.setText(f'<span style="color:{C["GREEN"]}">' + html.escape(tr("Зависимости установленных нод на месте.")) + "</span>")

    def _set_versions(self, mode):
        """Быстро переключает версию у всех отмеченных нод (ставить или нет — решает «Установить»)."""
        for item, _p, w in self.pkg_rows:
            cb = w.get("ver_cb")
            if cb is not None and item.checkState(0) == Qt.Checked:
                cb.setCurrentIndex(max(0, cb.findData(mode)))
        self._refresh_ver_note()

    def _add_pkg_row(self, p, optional):
        item = QTreeWidgetItem(["", "", "", ""])
        self.tree_nodes.addTopLevelItem(item)
        w = dict(optional=optional)
        status = p["status"]
        item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
        stat_text, color = "", C["MUTED"]
        w["repo_cb"], w["edit"], w["ver_cb"] = None, None, None
        if status == "notfound":
            item.setCheckState(0, Qt.Unchecked)
            w["edit"] = QLineEdit()
            w["edit"].setPlaceholderText(tr("{0}: вставь ссылку на репозиторий", p["name"]))
            w["edit"].textChanged.connect(lambda _t, it=item, pw=w: self._on_edit_repo(it, pw))
            self.tree_nodes.setItemWidget(item, 0, w["edit"])
            stat_text, color = tr("не найдено"), C["RED"]
        else:
            if p["alternatives"]:
                w["repo_cb"] = QComboBox()
                w["repo_cb"].addItem(p["repo"], p["repo"])
                for a in p["alternatives"]:
                    w["repo_cb"].addItem(a, a)
                w["repo_cb"].setToolTip(tr("В воркфлоу встречаются разные форки одного репозитория: выбери нужный."))
                w["repo_cb"].currentIndexChanged.connect(lambda _i, pw=w: self._refresh_ver_note())
                self.tree_nodes.setItemWidget(item, 0, w["repo_cb"])
                stat_text, color = tr("выбери форк"), C["YELLOW"]
            else:
                item.setText(0, p["repo"])
            item.setText(1, tr(p["source"]) if p["source"] else "")
            if status == "installed":
                item.setCheckState(0, Qt.Unchecked)
                stat_text, color = tr("установлено"), C["GREEN"]
            elif p.get("installed_kind") == "other":
                item.setCheckState(0, Qt.Unchecked)
                item.setFlags(item.flags() & ~Qt.ItemIsUserCheckable)
                stat_text, color = tr("папка {0} занята другим репозиторием", p["installed"]), C["YELLOW"]
            else:
                item.setCheckState(0, Qt.Unchecked if optional else Qt.Checked)
                stat_text, color = (tr("необязательно") if optional else (stat_text or tr("установить"))), (C["MUTED"] if optional else (color if stat_text else C["CYAN"]))
        if p["ver_kind"] and status != "installed":
            w["ver_cb"] = QComboBox()
            vs = list(p.get("vers") or [p["ver"]])
            w["ver_cb"].addItem(tr("из воркфлоу ({0})", str(p["ver"])[:7]) + (f" +{len(vs) - 1}" if len(vs) > 1 else ""), "pinned")
            w["ver_cb"].addItem(tr("последняя ⚠"), "latest")
            w["ver_cb"].setToolTip(tr("«Последняя» отличается от версии, записанной в воркфлоу: нода могла измениться, воркфлоу на ней не проверялся."))
            if len(vs) > 1:
                w["ver_cb"].setItemData(0, tr("В воркфлоу записано несколько версий этой ноды: {0}. Будет выбрана самая новая из них.", ", ".join(str(v)[:10] for v in vs)), Qt.ToolTipRole)
                w["ver_cb"].setToolTip(w["ver_cb"].itemData(0, Qt.ToolTipRole) + "\n\n" + w["ver_cb"].toolTip())
            w["ver_cb"].setCurrentIndex(1)   # по умолчанию ставим последнюю версию; «из воркфлоу» — по выбору
            w["ver_cb"].currentIndexChanged.connect(self._refresh_ver_note)
            self.tree_nodes.setItemWidget(item, 2, w["ver_cb"])
        elif status != "installed":
            item.setText(2, tr("последняя"))
        item.setText(3, stat_text)
        item.setForeground(3, QColor(color))
        if p.get("types"):
            item.setToolTip(0, ", ".join(p["types"][:30]))
        self.pkg_rows.append((item, p, w))

    def _on_edit_repo(self, item, w):
        info = wfi.parse_repo(w["edit"].text().strip() or "x") or (wfi.parse_repo("https://github.com/" + w["edit"].text().strip()) if re.fullmatch(r"[\w.-]+/[\w.-]+", w["edit"].text().strip()) else None)
        w["manual"] = info
        item.setCheckState(0, Qt.Checked if info else Qt.Unchecked)
        item.setText(3, tr("установить") if info else tr("не найдено"))
        item.setForeground(3, QColor(C["CYAN"] if info else C["RED"]))

    def _refresh_ver_note(self, *_):
        if not hasattr(self, "lbl_ver_note"):
            return
        latest = any(w["ver_cb"] is not None and w["ver_cb"].currentData() == "latest" for _i, _p, w in self.pkg_rows)
        self.lbl_ver_note.setText(f'<span style="color:{C["YELLOW"]}">⚠ ' + html.escape(tr("Для нод с пометкой «последняя» версия может отличаться от записанной в воркфлоу. Если воркфлоу не заработает, выбери для них «из воркфлоу».")) + "</span>" if latest else "")

    def _build_models(self):
        self.model_rows = []
        pl = self._section(tr("Модели"))
        if not self.models:
            pl.addWidget(muted(tr("Ссылок на модели в воркфлоу не нашлось.")))
            self.chk_models = None
            return
        pl.addWidget(muted(model_counts([(m,m["resolution"]) for m in self.models])))
        toolbar = QHBoxLayout()
        for title, mode in ((tr("Все отсутствующие"), "missing"), (tr("Только активные"), "active"),
                            (tr("Снять выделение"), "none")):
            toolbar.addWidget(button(title, lambda checked=False, k=mode: self._mark_models(k)))
        toolbar.addStretch()
        self.source_button = button(tr("Источник и папка…"), self._edit_source)
        toolbar.addWidget(self.source_button)
        pl.addLayout(toolbar)
        tree = self.tree_models = self._tree([tr("Модель"), tr("Папка"), tr("Роль"),
                        tr("Состояние"), tr("Источник и поле")], min(60 + 30 * len(self.models), 380))
        tree.setSelectionMode(QAbstractItemView.SingleSelection)
        columns(self.win, tree, "workflow.models.v2", [210, 110, 145, 140, 225])
        adjustable(self.win, pl, "workflow.models", tree)
        offered = set()
        for m in self.models:
            state = m["resolution"]
            item = QTreeWidgetItem()
            self.model_rows.append((item, m, state["status"] != "missing"))
            tree.addTopLevelItem(item)
            default = resolution.can_offer(m, state)
            if default:
                url = wf_downloads.selected(m)["url"]
                default = url not in offered
                offered.add(url)
            self._paint_model(item, m, default)
        self.source_hint = muted("")
        self.source_hint.setTextFormat(Qt.PlainText)
        self.source_hint.setWordWrap(True)
        pl.addWidget(self.source_hint)
        self.chk_models = QCheckBox(tr("При установке также отправить выбранные модели"))
        self.chk_models.setChecked(bool(self.win.cfg.get("wf_send_models", True)))
        self.send_button = button(tr("Отправить выбранные в загрузки"), self._send_selected, "Accent")
        self.send_button.setToolTip(tr("Без установки воркфлоу и нод"))
        bottom = QHBoxLayout()
        bottom.addWidget(self.chk_models)
        bottom.addStretch()
        bottom.addWidget(self.send_button)
        pl.addLayout(bottom)
        tree.currentItemChanged.connect(self._model_selection)
        tree.itemDoubleClicked.connect(lambda *_: self._edit_source())
        tree.itemChanged.connect(self._model_selection)
        tree.setCurrentItem(tree.topLevelItem(0))
        self._model_selection()

    def _model_hint(self, row):
        code = wf_downloads.reason(row, row["resolution"])
        return {
            "sent": tr("Уже отправлено"),
            "target": tr("Укажи папку и имя файла"),
            "pending": tr("Перезапусти ComfyUI для применения путей"),
            "destination": tr("Каталог недоступен. Выбери другую папку."),
            "existing": tr("Проверь найденный файл и выбери папку для повторной загрузки"),
            "url": tr("Указать ссылку…"),
            "page": tr("Открой страницу модели и укажи прямую ссылку"),
            "choose": tr("Выбери источник"),
            "rename": tr("Имена различаются. Проверь ссылку и имя файла."),
        }.get(code, tr("Можно выбрать вручную"))

    def _paint_model(self, item, row, checked):
        state = row["resolution"]
        why = model_origins(row)
        allowed = not wf_downloads.reason(row, state)
        status = tr("Страница модели") if row.get("manual") and not row.get("_chosen") else model_status(state)
        hint = self._model_hint(row)
        if row.get("_sent"):
            status = hint
        elif not allowed:
            status += " · " + hint
        texts = [row["name"], row["folder"] or "—", model_role(row), status, why[0]]
        for i, text in enumerate(texts):
            item.setText(i, text)
            item.setToolTip(i, "<qt>"+html.escape(text)+"</qt>")
        item.setToolTip(4, "\n".join(why))
        item.setForeground(3, QColor(C["GREEN" if state["status"]=="found" or row.get("_sent") else
                           "MUTED" if row["role"] not in wf_downloads.ACTIVE and not row["profile_required"]
                           else "RED" if state["status"]=="missing" else "YELLOW"]))
        if allowed:
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(0, Qt.Checked if checked else Qt.Unchecked)
        else:
            item.setData(0, Qt.CheckStateRole, None)
            item.setFlags(item.flags() & ~Qt.ItemIsUserCheckable)

    def _checked_models(self):
        return [(item,m) for item,m,_ in self.model_rows if item.checkState(0)==Qt.Checked
                and not wf_downloads.reason(m,m["resolution"])]

    def _model_selection(self, *_):
        current = self.tree_models.indexOfTopLevelItem(self.tree_models.currentItem())
        row = self.models[current] if current >= 0 else None
        self.source_button.setEnabled(bool(row and not row.get("_sent")))
        count = len(self._checked_models())
        self.send_button.setEnabled(count > 0)
        self.chk_models.setEnabled(any(not wf_downloads.reason(m,m["resolution"]) for m in self.models))
        text = tr("Выбрано файлов · {0}", count)
        if row:
            text += "    ·    " + self._model_hint(row)
            text += "    ·    " + tr("Источников · {0}", len(wf_downloads.options(row)))
        self.source_hint.setText(text)

    def _mark_models(self, mode):
        tree = self.tree_models
        previous = tree.blockSignals(True)
        try:
            # Bulk selection prefers the loader's relative path over a note
            # alias. A user can still deliberately select two destinations.
            seen = {m["_sent"] for m in self.models if m.get("_sent")}
            for item,m,_ in self.model_rows:
                if not wf_downloads.reason(m,m["resolution"]):
                    url = wf_downloads.selected(m)["url"]
                    on = (mode != "none" and url not in seen and m["resolution"]["status"]=="missing"
                          and (mode=="missing" or m["role"] in wf_downloads.ACTIVE))
                    if on:
                        seen.add(url)
                    item.setCheckState(0, Qt.Checked if on else Qt.Unchecked)
        finally:
            tree.blockSignals(previous)
        self._model_selection()

    def _send_selected(self):
        pairs = self._checked_models()
        if not pairs:
            return
        self.send_button.setEnabled(False)
        try:
            if self.win._queue_workflow_models([wf_downloads.prepare(m) for _,m in pairs]):
                for item, row in pairs:
                    row["_sent"] = wf_downloads.selected(row)["url"]
                    self._paint_model(item, row, False)
        finally:
            self._model_selection()

    def _edit_source(self):
        idx = self.tree_models.indexOfTopLevelItem(self.tree_models.currentItem())
        if idx < 0:
            return
        item, row, _ = self.model_rows[idx]
        if row.get("_sent"):
            return
        dlg = QDialog(self)
        dlg.setWindowTitle(tr("Источник и папка…"))
        dlg.resize(min(720, self.width()-40), 380)
        layout = QVBoxLayout(dlg)
        hint = muted(self._model_hint(row))
        hint.setWordWrap(True)
        layout.addWidget(hint)
        sources = QComboBox()
        sources.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        urls = wf_downloads.options(row)
        for s in urls:
            size = str(s["size"]) if "size" in s else "—"
            text = f'{s["node"]} · {s["field"]} · {size} · {s["url"]}'
            sources.addItem(text)
            sources.setItemData(sources.count()-1, text+"\nSHA-256 · "+s.get("sha256","—"), Qt.ToolTipRole)
        sources.addItem(tr("Указать ссылку…"))
        layout.addWidget(sources)
        link = QLineEdit()
        link.setPlaceholderText(tr("Прямая ссылка HTTPS на файл модели"))
        layout.addWidget(link)
        open_page = button(tr("Открыть источник"))
        layout.addWidget(open_page)
        details = muted("")
        details.setWordWrap(True)
        details.setTextFormat(Qt.PlainText)
        layout.addWidget(details)
        folder, destination = QComboBox(), QComboBox()
        folder.addItems(list(wf_downloads.FOLDERS))
        folder.setCurrentIndex(folder.findText(row["folder"] or ""))
        destination.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        name = QLineEdit(row["name"] if row["name"].lower().endswith(wfi.MODEL_EXT) else "")
        layout.addWidget(QLabel(tr("Имя файла")))
        layout.addWidget(name)
        layout.addWidget(QLabel(tr("Папка")))
        layout.addWidget(folder)
        layout.addWidget(destination)
        replace = QCheckBox(tr("Разрешить замену найденного файла после подтверждения"))
        replace.setChecked(bool(row.get("_replace")))
        layout.addWidget(replace)

        def fill_paths():
            destination.clear()
            destination.addItem(tr("Автоматически"), None)
            kind = folder.currentText()
            if not kind:
                return
            paths = [self.win.comfy/"models"/kind]
            for group in getattr(self.win,"dl_roots",[]):
                paths.extend(Path(p) for k,p in group["folders"] if modelpaths.canonical(k)==modelpaths.canonical(kind))
            paths.extend(Path(p) for p in self.win.cfg.get("dl_custom_folders",[]) if p)
            for path in dict.fromkeys(paths):
                destination.addItem(str(path), str(path))
            if row.get("_destination"):
                destination.setCurrentIndex(max(0,destination.findData(str(row["_destination"]))))

        def choose(index):
            s = urls[index] if 0 <= index < len(urls) else {}
            link.setText(s.get("url",""))
            details.setText("SHA-256 · "+s.get("sha256","—")+"  ·  "+(s.get("remote") or "—"))

        def update_link():
            result = wf_downloads.inspect_link(link.text())
            open_page.setEnabled(bool(result))
            if result and result[2] and not name.text():
                name.setText(result[2])

        def browse():
            result = wf_downloads.inspect_link(link.text())
            if result:
                QDesktopServices.openUrl(QUrl(result[0]))

        def apply():
            result = wf_downloads.inspect_link(link.text())
            value = name.text().strip()
            target = dict(row, name=value, folder=folder.currentText(), _destination=destination.currentData(),
                          _replace=replace.isChecked())
            if not result or result[1] != "file" or not wf_downloads.valid_target(target):
                QMessageBox.warning(dlg, APP_TITLE, tr("Проверь папку, имя файла и прямую ссылку Hugging Face, ModelScope или Civitai."))
                return
            selected = sources.currentIndex()
            src = urls[selected] if 0 <= selected < len(urls) else {}
            if src.get("url") != result[0]:
                src = dict(origin="manual", field="URL", node="—", url=result[0], kind="file", remote=result[2])
            if result[2] and Path(value).name.casefold() != result[2].casefold():
                question = tr("Сохранить под другим именем?")+"\n"+result[2]+"\n→ "+value
                if QMessageBox.question(dlg, APP_TITLE, question, QMessageBox.Yes|QMessageBox.No, QMessageBox.No)!=QMessageBox.Yes:
                    return
            target["_chosen"] = src
            if wf_downloads.reason(target, target["resolution"]):
                QMessageBox.warning(dlg, APP_TITLE, self._model_hint(target))
                return
            if src not in urls:
                target["sources"] = row["sources"] + [src]
            row.update(target)
            self._paint_model(item, row, True)
            self._model_selection()
            dlg.accept()

        folder.currentIndexChanged.connect(fill_paths)
        sources.currentIndexChanged.connect(choose)
        link.textChanged.connect(update_link)
        link.textEdited.connect(lambda: details.setText(""))
        open_page.clicked.connect(browse)
        fill_paths()
        sources.setCurrentIndex(urls.index(row["_chosen"]) if row.get("_chosen") in urls else 0)
        choose(sources.currentIndex())
        update_link()
        bottom = QDialogButtonBox(QDialogButtonBox.Ok|QDialogButtonBox.Cancel)
        bottom.button(QDialogButtonBox.Cancel).setText(tr("Отмена"))
        bottom.accepted.connect(apply)
        bottom.rejected.connect(dlg.reject)
        layout.addWidget(bottom)
        dlg.exec()

    def _update_warning(self):
        pass

    # ── установка ──
    def _install(self):
        win = self.win
        if win._platform_busy() or win.tasks.busy:
            QMessageBox.information(self, APP_TITLE, tr("Дождись окончания текущей операции."))
            return
        # 1. файлы воркфлоу и prompts
        plan = wfi.plan_files(self.bundle, win.workflows_dir, self._prompts_dir())
        choices = {}
        for (it, cb) in self.file_rows:
            if cb is not None:
                choices[str(it["dest"])] = cb.currentData()
        res = wfi.apply_plan(plan, choices)
        for d in res["written"]:
            win.console.system(tr("Добавлено: {0}", d))
        for d in res["kept"]:
            win.console.system(tr("Пропущен (файл уже есть): {0}", d))
        for e in res["errors"]:
            win.console.system(tr("Не удалось записать файл: {0}", e), error=True)
        # 2. ноды
        targets = []
        repair = []
        for item, p, w in self.pkg_rows:
            if item.checkState(0) != Qt.Checked:
                continue
            if p["status"] == "installed":
                if w.get("repair") and p.get("installed"):
                    repair.append(str(win.comfy / "custom_nodes" / p["installed"]))
                continue
            repo, ver, vers = p.get("repo"), p.get("ver"), list(p.get("vers") or [])
            if w.get("manual"):
                info = w["manual"]
                repo = f"{info['owner']}/{info['repo']}"
                ver, vers = None, []
            elif w.get("repo_cb") is not None:
                repo = w["repo_cb"].currentData()
                vers = list(p.get("vers_by_repo", {}).get(repo.lower()) or [])
                ver = vers[0] if vers else ver
            info = wfi.parse_repo(f"https://github.com/{repo}") if repo else None
            if not info:
                continue
            clone = p["clone"] if (repo == p.get("repo") and p.get("clone")) else info["clone"]
            if w.get("manual"):
                clone = w["manual"]["clone"]
            pinned = bool(w.get("ver_cb") is not None and w["ver_cb"].currentData() == "pinned" and wfi.ver_kind(ver))
            targets.append(dict(name=info["repo"], repo=repo, clone=clone, page=info["page"], branch=p.get("branch"),
                                ver=ver if pinned else None, vers=vers if pinned else [], host=info["host"], owner=info["owner"]))
        deps = self.chk_deps.isChecked()
        win._set_cfg("install_deps", deps)
        # 3. модели
        models = []
        if self.chk_models is not None:
            win._set_cfg("wf_send_models", self.chk_models.isChecked())
            if self.chk_models.isChecked():
                models = [wf_downloads.prepare(m) for _,m in self._checked_models()]
        self.accept()
        win._run_workflow_install(targets, deps, models, repair)


class PlatformDialog(QDialog):
    """Подготовка окружения другой платформы (скачивание, распаковка, зависимости) и переключение на него.
    Логика — в nd_backend.py и nd_backend_install.py; здесь интерфейс и фоновый поток."""

    ICONS = {"wait": ("○", "MUTED"), "work": ("◔", "CYAN"), "done": ("✔", "GREEN"), "error": ("✖", "RED")}

    def __init__(self, win, target):
        super().__init__(win)
        self.win, self.target, self.root = win, target, win.root
        self.meta = penv.BACKENDS[target]
        self.current = penv.current_backend(self.root)
        self.env = penv.env_dir(self.root, target)
        self.prepared = (self.env / "python.exe").exists()
        self.job = None
        self.step_labels = {}
        self.step_titles = {}
        self.setWindowTitle(tr("Переключение платформы"))
        self.setMinimumWidth(660)
        lay = QVBoxLayout(self)
        lay.setSpacing(10)
        head = QLabel("<b>" + html.escape(tr("Переключение на {0}", self.meta["label"])) + "</b>")
        lay.addWidget(head)
        lay.addWidget(muted(tr("Модели, ноды, workflow, input и output не изменятся. Меняется только окружение Python.")))

        self.lbl_warn = QLabel()
        self.lbl_warn.setWordWrap(True)
        self.lbl_warn.setTextFormat(Qt.RichText)
        lay.addWidget(self.lbl_warn)
        self.lbl_info = QLabel()
        self.lbl_info.setWordWrap(True)
        self.lbl_info.setTextFormat(Qt.RichText)
        lay.addWidget(self.lbl_info)

        self.box_extract = QWidget()
        el = QVBoxLayout(self.box_extract)
        el.setContentsMargins(0, 0, 0, 0)
        el.addWidget(QLabel("<b>" + html.escape(tr("Как распаковать архив")) + "</b>"))
        self.rb_7zip = QRadioButton()
        self.rb_py7zr = QRadioButton(tr("Установить py7zr в python_embeded · медленнее, но ничего ставить вручную не нужно"))
        el.addWidget(self.rb_7zip)
        row = QHBoxLayout()
        self.lbl_7zip_link = QLabel(f'<a href="{SEVENZIP_PAGE}" style="color:{C["CYAN"]};">{html.escape(tr("Скачать 7-Zip с официального сайта"))}</a>')
        self.lbl_7zip_link.setOpenExternalLinks(True)
        self.btn_rescan = button(tr("Проверить снова"), self._scan_7zip)
        row.addSpacing(24)
        row.addWidget(self.lbl_7zip_link)
        row.addWidget(self.btn_rescan)
        row.addStretch()
        el.addLayout(row)
        el.addWidget(self.rb_py7zr)
        self.chk_remember = QCheckBox(tr("Запомнить выбор (меняется в Настройках → Платформа)"))
        self.chk_remember.setChecked(True)
        el.addWidget(self.chk_remember)
        lay.addWidget(self.box_extract)
        self.box_extract.setVisible(not self.prepared)

        self.chk_backup = QCheckBox(tr("Создать точку восстановления перед переключением (занимает дополнительное место на диске)"))
        self.chk_backup.setChecked(True)
        lay.addWidget(self.chk_backup)

        lay.addWidget(QLabel("<b>" + html.escape(tr("Шаги")) + "</b>"))
        self.steps_box = QVBoxLayout()
        self.steps_box.setSpacing(3)
        lay.addLayout(self.steps_box)
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(8)
        lay.addWidget(self.bar)
        self.lbl_status = muted("", True)
        lay.addWidget(self.lbl_status)

        buttons = QHBoxLayout()
        buttons.addStretch()
        self.btn_cancel = button(tr("Отмена"), self.reject)
        self.btn_start = button(tr("Переключить") if self.prepared else tr("Подготовить и переключить"), self._start, "Accent")
        buttons.addWidget(self.btn_cancel)
        buttons.addWidget(self.btn_start)
        lay.addLayout(buttons)

        self.timer = QTimer(self)
        self.timer.setInterval(300)
        self.timer.timeout.connect(self._poll)
        self.chk_backup.toggled.connect(self._rebuild_steps)
        self.rb_7zip.toggled.connect(self._rebuild_steps)
        self._scan_7zip()
        self._fill_info()
        self._rebuild_steps()

    # ── сведения до запуска ──
    def _scan_7zip(self):
        self.sevenzip = penv_install.find_7zip()
        pref = self.win.cfg.get("backend_extract", "auto")
        if self.sevenzip:
            self.rb_7zip.setText(tr("Использовать 7-Zip · найден: {0}", self.sevenzip))
        else:
            self.rb_7zip.setText(tr("Использовать 7-Zip · не найден"))
        self.rb_7zip.setEnabled(bool(self.sevenzip))
        self.lbl_7zip_link.setVisible(not self.sevenzip)
        self.btn_rescan.setVisible(not self.sevenzip)
        use_7zip = bool(self.sevenzip) and pref in ("auto", "7zip")
        self.rb_7zip.setChecked(use_7zip)
        self.rb_py7zr.setChecked(not use_7zip)

    def _fill_info(self):
        warn, info = [], []
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            names = penv.detect_gpus()
        finally:
            QApplication.restoreOverrideCursor()
        a = penv.gpu_assessment(names, self.target)
        label = self.meta["label"].split(" ")[0]
        if names and not a["found"]:
            warn.append(tr("Видеокарта {0} не найдена в этом компьютере. Переключение возможно, но ComfyUI на этой платформе не запустится, пока такой карты нет.", label))
        elif a["found"] and a["support"] == "uncertain":
            warn.append(tr("{0}: официальная поддержка ROCm на Windows для этой карты не подтверждена. Попробовать можно, но возможны ошибки.", a["name"]))
        elif a["found"] and a["support"] == "unsupported":
            warn.append(tr("{0}: эта карта не входит в список поддерживаемых ROCm на Windows. Скорее всего, ComfyUI на AMD не заработает.", a["name"]))
        if self.meta.get("experimental"):
            warn.append(tr("Функция экспериментальная: проверена без реальной видеокарты этой платформы."))
        if not self.prepared:
            try:
                free = shutil.disk_usage(self.root).free
            except OSError:
                free = None
            if free is not None:
                low = free < 12 * 1024 ** 3
                text = tr("Нужно место под архив и распакованное окружение — несколько ГБ. Свободно на диске: {0}", fmt_size(free))
                info.append(f'<span style="color:{C["RED"] if low else C["MUTED"]}">{html.escape(text)}' +
                            (" · " + html.escape(tr("места может не хватить")) if low else "") + "</span>")
            info.append(html.escape(tr("Архив скачивается с GitHub (официальная сборка ComfyUI) и удаляется после распаковки.")))
        bad = penv.incompatible_packages(penv.active_dir(self.root), self.target)
        if bad:
            info.append(html.escape(tr("Не заработают на этой платформе: {0}", ", ".join(sorted(bad)))))
        self.lbl_warn.setText("".join(f'<p style="color:{C["YELLOW"]}">⚠ {html.escape(w)}</p>' for w in warn))
        self.lbl_warn.setVisible(bool(warn))
        self.lbl_info.setText("<br>".join(info))
        self.lbl_info.setVisible(bool(info))

    def _step_keys(self):
        keys = []
        if self.chk_backup.isChecked():
            keys.append(("backup", tr("Точка восстановления")))
        if not self.prepared:
            keys += [("download", tr("Скачивание архива")), ("extract", tr("Распаковка python_embeded"))]
            if not getattr(sys, "frozen", False):
                keys.append(("launcher", tr("Зависимости лаунчера")))
            keys.append(("deps", tr("Зависимости ComfyUI и custom-нод")))
        elif penv.needs_dependency_sync(self.root, self.target):
            keys.append(("deps", tr("Зависимости новых custom-нод")))
        keys.append(("switch", tr("Переключение, проверка torch и перезапуск лаунчера")))
        return keys

    def _rebuild_steps(self, *_):
        if self.job:
            return
        while self.steps_box.count():
            w = self.steps_box.takeAt(0).widget()
            if w:
                w.hide()          # deleteLater срабатывает не сразу: без hide/setParent старая подпись остаётся поверх новых
                w.setParent(None)
                w.deleteLater()
        self.step_labels.clear()
        self.step_titles.clear()
        for key, title in self._step_keys():
            lab = QLabel()
            lab.setTextFormat(Qt.RichText)
            self.steps_box.addWidget(lab)
            self.step_labels[key], self.step_titles[key] = lab, title
            self._set_step(key, "wait")

    def _set_step(self, key, state, extra=""):
        lab = self.step_labels.get(key)
        if not lab:
            return
        icon, color = self.ICONS[state]
        text = html.escape(self.step_titles[key]) + (f' <span style="color:{C["MUTED"]}">· {html.escape(extra)}</span>' if extra else "")
        lab.setText(f'<span style="color:{C[color]}">{icon}</span>&nbsp; {text}')

    # ── запуск ──
    def _start(self):
        win = self.win
        if win.running or win.tasks.busy or win.dl_tasks.busy or win.transferring or getattr(win, "_backup_job", None):
            QMessageBox.information(self, APP_TITLE, tr("Останови ComfyUI и дождись окончания обновлений, переноса, загрузок и работы с бэкапами."))
            return
        method = "7zip" if self.rb_7zip.isChecked() and self.sevenzip else "py7zr"
        if not self.prepared and self.chk_remember.isChecked():
            win._set_cfg("backend_extract", method)
        keys = [k for k, _ in self._step_keys()]
        if "backup" in keys:
            self._backup_args = win._confirm_backup_limit()
            if self._backup_args is None:
                return
        self._rebuild_steps()
        self.btn_start.setEnabled(False)
        self.btn_cancel.setText(tr("Отмена"))
        for w in (self.box_extract, self.chk_backup):
            w.setEnabled(False)
        run = [k for k in keys if k != "switch"]
        if not run:
            self._do_switch()
            return
        self.job = dict(step=None, done=[], frac=0.0, text="", cancel=False, lines=[], warnings=[])
        job, sevenzip = self.job, self.sevenzip
        conns = int(win.cfg.get("dl_connections", 8))
        run_in_thread(win._bridge, ("platform_job", id(job)), lambda: self._work(job, run, method, sevenzip, conns))
        self.timer.start()

    def _work(self, job, keys, method, sevenzip, conns):
        """Фоновый поток: только ввод-вывод и модули nd_backend*, без обращений к виджетам."""
        root, target, win = self.root, self.target, self.win
        py = win.python_exe
        env_py = self.env / "python.exe"
        say = job["lines"].append
        cancel = lambda: job["cancel"]   # noqa: E731

        def stage(key):
            if job["step"] and job["step"] not in job["done"]:
                job["done"].append(job["step"])
            job.update(step=key, frac=0.0, text="")
        archive = None
        for key in keys:
            stage(key)
            if key == "backup":
                store, keep, expected = self._backup_args
                try:
                    point = backup.create(root, store, label=tr("Перед переключением на {0}", self.meta["label"]),
                                          reason="platform", keep=keep, expected_prune=expected, cancel=cancel,
                                          progress=lambda f, t: job.update(frac=f, text=str(t)))
                except backup.BackupError as exc:
                    raise penv_install.InstallError(win._backup_error(exc)) from exc
                if not backup.complete(point):
                    raise penv_install.InstallError(tr("Копия неполная. Операция остановлена, старые точки сохранены."))
                if point.get("cleanup_deferred"):
                    job["warnings"].append(tr("Очистка отложена. Проверь список точек и доступ к хранилищу."))
            elif key == "download":
                def on_dl(line):
                    clean = ANSI_RE.sub("", line)
                    m = DL_PROGRESS_RE.search(clean)
                    if m:
                        job.update(frac=min(1.0, int(m.group(1)) / 100), text=f"{m.group(2)} / {m.group(3)} · {m.group(4)}" + tr("/с"))
                    elif clean.strip():
                        say(clean)
                archive = penv_install.download_archive(root, target, py, FAST_DL_SCRIPT, connections=conns, on_line=on_dl, cancel=cancel)
            elif key == "extract":
                if method == "py7zr" and not penv_install.py7zr_available(py):
                    say(tr("Ставлю py7zr в python_embeded…"))
                    code = penv_install.run_streaming(penv_install.py7zr_install_command(py), say, cancel)
                    if code != 0 or not penv_install.py7zr_available(py):
                        raise penv_install.InstallError(tr("Не удалось установить py7zr (код {0}). Проверь интернет или поставь 7-Zip.", code))
                archive = archive or penv_install.archive_path(root, target)
                penv_install.extract_environment(root, target, archive, method, sevenzip=sevenzip, python_exe=py,
                                                 progress=lambda p: job.update(frac=p / 100), log=say, cancel=cancel)
                try:
                    Path(archive).unlink()
                except OSError:
                    pass
            elif key == "launcher":
                code = penv_install.run_streaming(penv_install.pyside_command(env_py), say, cancel)
                if code != 0:
                    job["warnings"].append(tr("Не удалось поставить PySide6 в новое окружение (код {0}); при запуске лаунчер попробует ещё раз.", code))
            elif key == "deps":
                names = [n for n, _ in penv_install.sync_plan(root, env_py, "x")]
                total = max(1, len(names))
                seen = []

                def on_dep(line):
                    m = re.match(r"Зависимости: (.+)$", line)
                    if m:
                        seen.append(m.group(1))
                        job.update(frac=len(seen) / total, text=m.group(1))
                    else:
                        say(line)
                res = penv_install.sync_dependencies(root, target, self.env, env_py,
                                                     log=lambda m: on_dep(m) if m.startswith("Зависимости: ") else say(m), cancel=cancel)
                for name, code in res["failed"]:
                    job["warnings"].append(tr("Зависимости {0} не установились (код {1}) — часть функций может не работать на этой платформе.", name, code))
        stage(None)
        return True

    def _poll(self):
        job = self.job
        if not job:
            return
        while job["lines"]:
            self.win.console.feed(job["lines"].pop(0) + "\n", "platform")
        for key in job["done"]:
            self._set_step(key, "done")
        if job["step"]:
            pct = int(job["frac"] * 100)
            self._set_step(job["step"], "work", (f"{pct}%" + (f" · {job['text']}" if job["text"] else "")) if (pct or job["text"]) else "")
        self.bar.setValue(int(job["frac"] * 1000))

    def _on_job(self, job_id, result, error):
        job = self.job
        if not job or id(job) != job_id:
            return
        self.timer.stop()
        self._poll()
        self.job = None
        if error is not None:
            cancelled = isinstance(error, (penv_install.Cancelled, backup.Cancelled))
            if job["step"]:
                self._set_step(job["step"], "error")
            self.lbl_status.setText(tr("Отменено. Уже скачанное сохранено — можно продолжить позже.") if cancelled else tr("Ошибка: {0}", error))
            if not cancelled:
                self.win.console.system(tr("Подготовка платформы: {0}", error), error=True)
            self.btn_start.setText(tr("Повторить"))
            self.btn_start.setEnabled(True)
            self.btn_cancel.setText(tr("Закрыть"))
            for w in (self.box_extract, self.chk_backup):
                w.setEnabled(True)
            return
        for w in job["warnings"]:
            self.win.console.system(w, error=True)
        for key in self.step_labels:
            if key != "switch":
                self._set_step(key, "done")
        self.bar.setValue(1000)
        self.prepared = True
        self._do_switch()

    def _do_switch(self):
        self._set_step("switch", "work")
        self.lbl_status.setText(tr("Переключаю и перезапускаю лаунчер…"))
        QApplication.processEvents()
        if not self.win._perform_platform_switch(self.target):
            self._set_step("switch", "error")
            self.lbl_status.setText(tr("Переключение не удалось — сборка не изменена."))
            self.btn_start.setText(tr("Повторить"))
            self.btn_start.setEnabled(True)
            self.btn_cancel.setText(tr("Закрыть"))
            return
        self.accept()

    def reject(self):
        if self.job:
            self.job["cancel"] = True
            self.btn_cancel.setEnabled(False)
            self.lbl_status.setText(tr("Останавливаю…"))
            QTimer.singleShot(4000, lambda: self.btn_cancel.setEnabled(True))
            return
        super().reject()


class MainWindow(QMainWindow):
    def __init__(self, cli=None):
        super().__init__()
        cli = cli or parse_cli([])
        self.setAcceptDrops(True)
        self.cfg = load_config()
        set_lang(self.cfg.get("lang", "ru"))
        apply_theme(self.cfg.get("theme", DEFAULT_THEME))
        install_qt_translator(get_lang())
        saved = self.cfg.get("root")
        self.root = Path(saved) if saved and is_root(saved) else detect_root()
        if self.root:
            self.cfg["root"] = str(self.root)
        self.proc = None
        self.server_url = None
        self._restart_pending = False
        self._applying = False
        self._dark_applied = False
        self.ndesc = NDescIndex()
        self.src_comfy = None
        self._xfer_thread = None
        self._xfer_worker = None
        self._xfer_nodes = []
        self._tray_hint_shown = False
        self.tray = None

        self.operations = ops.Operations(self.root, launch=self._launch_comfy,
                                         busy=self._operation_busy, acquire=acquire_build)
        self._runtime_job = None
        self.tasks = MaintenanceRunner(self)
        self.dl_tasks = TaskRunner(self)   # загрузки моделей идут отдельно и не мешают запуску ComfyUI
        self.model_info = None
        self.dl_queue = []
        self.dl_current = None
        self.dl_paused = False
        self._dl_poll = QTimer(self)   # запасной прогресс для Hugging Face: размер файлов во временной папке
        self._dl_poll.setInterval(1000)
        self._dl_poll.timeout.connect(self._poll_hf_progress)
        self._fetch_seq = 0
        self._browser_server = None
        self._browser_reservations = {}
        self._browser_committed = {}
        self._browser_requests = BrowserRequests(self)
        self._browser_requests.request.connect(self._on_browser_request)
        self._generation_progress = None
        self._launcher_update = None
        self._launcher_update_pending = False
        self._bridge = _Bridge()
        self._bridge.done.connect(self._on_bridge)
        self.setWindowTitle(APP_TITLE)
        self.setWindowIcon(make_icon())
        self.resize(1240, 940)  # точная высота подгоняется под вкладку «Запуск» при первом показе
        self.setMinimumSize(1000, 660)

        self.api = ApiControl(self, CONFIG_PATH, VERSION, tr, panel, button, muted)
        self.api.pending_changed.connect(self._tray_approvals)
        self.disk_monitor = DiskMonitor(self)
        self._build_ui()
        self.tasks.output.connect(lambda s: self.console.feed(s, "task"))
        self.dl_tasks.output.connect(self._on_dl_output)
        self.dl_tasks.started.connect(lambda t: self.console.system(f"━━ {t} ━━"))
        self.dl_tasks.finished.connect(self._on_dl_finished)
        self.tasks.started.connect(self._on_task_started)
        self.tasks.finished.connect(self._on_task_finished)

        self.apply_options(self.cfg["options"])
        self._select_preset(self.cfg.get("preset", "Стандарт"))
        self.set_status("stopped")
        self.console.system(f"{APP_TITLE} v{VERSION}")
        self.refresh_root_state()
        if self.root:
            self.console.system(tr('Сборка: {0}', self.root))
        else:
            self.console.system(tr('Сборка ComfyUI не найдена — укажи папку в «Настройках».'), error=True)
            self.go("settings")
        self._setup_tray()
        if cli["profile"]:
            self.apply_profile(cli["profile"])
        self.api.restore_listener()
        QTimer.singleShot(1000, self._check_launcher_update)
        QTimer.singleShot(500, self._start_browser_bridge)
        QTimer.singleShot(1200, self._platform_startup)
        QApplication.instance().aboutToQuit.connect(self._stop_browser_bridge)
        QApplication.instance().aboutToQuit.connect(self.api.close)

    # ── paths ──
    @property
    def python_exe(self):
        return (self.root or Path(".")) / "python_embeded" / "python.exe"

    @property
    def comfy(self):
        return (self.root or Path(".")) / "ComfyUI"

    @property
    def workflows_dir(self):
        return self.comfy / "user" / "default" / "workflows"

    @property
    def utils_dir(self):
        return (self.root or Path(".")) / "utils"

    @property
    def running(self):
        return self.proc is not None and self.proc.state() != QProcess.NotRunning

    @property
    def transferring(self):
        return self._xfer_thread is not None

    # ── UI ──
    def _build_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        outer = QVBoxLayout(central)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addWidget(self._build_header())
        self.notices = NotificationBar(self, tr, draw_icon, C, get_lang())

        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        body.addWidget(self._build_sidebar())

        self.stack = QStackedWidget()
        self.page_index = {}
        builders = dict(launch=self._page_launch, console=self._page_console, workflows=self._page_workflows,
                        updates=self._page_updates, backups=self._page_backups, install=self._page_install, models=self._page_models, modelpaths=self._page_modelpaths, transfer=self._page_transfer, folders=self._page_folders,
                        settings=self._page_settings)
        self._page_contents = []
        for key, _title, _icon, scroll in PAGES:
            page = builders[key]()
            self._page_contents.append(page)
            if scroll:
                sa = QScrollArea()
                sa.setWidgetResizable(True)
                sa.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
                sa.setWidget(page)
                page = sa
            self.page_index[key] = self.stack.addWidget(page)
        body.addWidget(self.stack, 1)
        outer.addLayout(body, 1)
        outer.addWidget(self.notices)
        self._apply_focus_mode()

    def _fit_min_width(self):
        """Минимальная ширина окна = самая широкая вкладка + меню + полоса прокрутки,
        чтобы содержимое никогда не обрезалось справа."""
        need = max(p.minimumSizeHint().width() for p in self._page_contents)
        need = max(need, self._header.minimumSizeHint().width() - 230)
        self.setMinimumWidth(max(1000, 230 + need + 16))
        self.setMinimumHeight(max(660, (self._header.height() or 78) + self._sidebar.minimumSizeHint().height()))
        self._fit_default_height()

    def _fit_default_height(self):
        """Высота по умолчанию: вкладка «Запуск» видна целиком, без прокрутки.
        Считается по реальному содержимому (учитывает масштаб Windows) и не выходит за пределы экрана."""
        if self.isMaximized() or self.isFullScreen():
            return
        launch = self._page_contents[0]
        header = self._header.height() or 78
        frame = self.frameGeometry().height() - self.geometry().height()  # заголовок окна Windows
        need = header + launch.sizeHint().height() + 8
        scr = self.screen().availableGeometry() if self.screen() else None
        limit = (scr.height() - frame - 8) if scr else need
        h = min(max(self.height(), need), limit)
        if h != self.height():
            self.resize(self.width(), h)
            if scr:  # после увеличения держим окно на экране
                g = self.frameGeometry()
                g.moveCenter(scr.center())
                g.moveTop(max(scr.top(), min(g.top(), scr.bottom() - g.height())))
                self.move(g.topLeft())

    FOCUS_PAGES = ("console", "workflows", "models")   # по умолчанию
    FOCUS_ALWAYS = ("settings",)                        # в фокус-режиме видны всегда, в списке не выбираются

    def _focus_pages(self):
        keys = [k for k, *_ in PAGES]
        saved = self.cfg.get("focus_pages")
        chosen = [k for k in (self.FOCUS_PAGES if saved is None else saved) if k in keys and k not in self.FOCUS_ALWAYS]
        return chosen + [k for k in keys if k in self.FOCUS_ALWAYS]

    def _on_focus_pages_changed(self, *_):
        self._set_cfg("focus_pages", [k for k, c in self.focus_checks.items() if c.isChecked()])
        self._apply_focus_mode(redirect=False)   # не уводим со страницы «Настройки», пока выбираешь

    def set_focus_mode(self, on):
        self._set_cfg("focus_mode", bool(on))
        self._apply_focus_mode()

    def _apply_focus_mode(self, redirect=True):
        """Фокус-режим прячет в меню всё, кроме основных вкладок; сами страницы остаются и работают."""
        on = bool(self.cfg.get("focus_mode", False))
        pages = self._focus_pages()
        for key, b in self.nav_buttons.items():
            b.setVisible(not on or key in pages)
        if hasattr(self, "lbl_focus"):
            self.lbl_focus.setProperty("on", on)
            self.lbl_focus.style().unpolish(self.lbl_focus)
            self.lbl_focus.style().polish(self.lbl_focus)
        current = next((k for k, i in self.page_index.items() if i == self.stack.currentIndex()), None)
        if on and redirect and current not in pages:
            self.go(pages[0])

    def go(self, key):
        i = self.page_index[key]
        self.nav_buttons[key].setChecked(True)
        self.stack.setCurrentIndex(i)
        if key == "install":
            self.packages.refresh()
        if key == "backups":
            self._refresh_backups()
        elif key == "modelpaths":
            self._mp_refresh()

    def _build_header(self):
        h = QFrame()
        h.setObjectName("Header")
        self._header = h
        h.setFixedHeight(78)
        lay = QHBoxLayout(h)
        lay.setContentsMargins(22, 12, 22, 12)
        lay.setSpacing(16)
        lay.addWidget(NDLogo(50))
        col = QVBoxLayout()
        col.setSpacing(0)
        t = QLabel("ComfyUI Launcher")
        t.setObjectName("Title")
        s = QLabel(BRAND_NAME)
        s.setObjectName("Subtitle")
        col.addStretch()
        col.addWidget(t)
        col.addWidget(s)
        col.addStretch()
        lay.addLayout(col)
        lay.addStretch()
        focus = QHBoxLayout()
        focus.setSpacing(8)
        self.lbl_focus = QLabel(tr("Фокус-режим"))
        self.lbl_focus.setObjectName("FocusLabel")
        self.sw_focus = NeonSwitch()
        tip = tr("Фокус-режим: в меню остаются только выбранные вкладки (их можно выбрать в «Настройках»). Запуск — кнопкой слева внизу.")
        self.sw_focus.setToolTip(tip)
        self.lbl_focus.setToolTip(tip)
        self.sw_focus.setChecked(bool(self.cfg.get("focus_mode", False)))
        self.sw_focus.toggled.connect(self.set_focus_mode)
        focus.addWidget(self.lbl_focus)
        focus.addWidget(self.sw_focus)
        lay.addLayout(focus)
        lay.addSpacing(10)
        self.gpu = GpuMonitor()
        lay.addWidget(self.gpu)
        pill = QFrame()
        pill.setObjectName("Pill")
        pl = QHBoxLayout(pill)
        pl.setContentsMargins(14, 6, 16, 6)
        self.status_label = QLabel()
        self.status_label.setTextFormat(Qt.RichText)
        pl.addWidget(self.status_label)
        lay.addWidget(pill)
        return h

    def _build_sidebar(self):
        sb = QFrame()
        sb.setObjectName("Sidebar")
        self._sidebar = sb
        sb.setFixedWidth(230)
        lay = QVBoxLayout(sb)
        lay.setContentsMargins(14, 18, 14, 18)
        lay.setSpacing(4)
        self.nav_group = QButtonGroup(self)
        self.nav_group.setExclusive(True)
        self.nav_buttons = {}
        for key, title, icon, _ in PAGES:
            b = QPushButton("  " + tr(title).replace("&", "&&"))
            b.setObjectName("Nav")
            b.setCheckable(True)
            b.setIcon(nav_icon(icon))
            b.setIconSize(QSize(20, 20))
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda _=False, k=key: self.go(k))
            self.nav_group.addButton(b)
            self.nav_buttons[key] = b
            lay.addWidget(b)
        self.nav_buttons["launch"].setChecked(True)
        lay.addStretch()

        self.lbl_launcher_update = QLabel()
        self.lbl_launcher_update.setWordWrap(True)
        self.lbl_launcher_update.setTextFormat(Qt.RichText)
        self.lbl_launcher_update.setTextInteractionFlags(Qt.TextBrowserInteraction)
        self.lbl_launcher_update.setOpenExternalLinks(True)
        self.lbl_launcher_update.setCursor(Qt.PointingHandCursor)
        lay.addWidget(self.lbl_launcher_update)
        self._render_launcher_update()

        self.btn_start = button(tr('▶   ЗАПУСТИТЬ'), self.start_comfy, "Primary")
        self.btn_start.setCursor(Qt.PointingHandCursor)
        glow = glow_effect(self.btn_start, C["GLOW2"], 28)
        if glow:
            self.btn_start.setGraphicsEffect(glow)
        lay.addWidget(self.btn_start)
        lay.addSpacing(4)
        row = QHBoxLayout()
        row.setSpacing(6)
        self.btn_stop = button(tr('■  Стоп'), self.stop_comfy, "Danger")
        self.btn_restart = button(tr('↻  Рестарт'), self.restart_comfy)
        row.addWidget(self.btn_stop)
        row.addWidget(self.btn_restart)
        lay.addLayout(row)
        lay.addSpacing(2)
        self.btn_open = button(tr('Открыть в браузере'), self.open_browser)
        lay.addWidget(self.btn_open)
        lrow = QHBoxLayout()
        lrow.setSpacing(4)
        self.lang_buttons = {}
        lang_group = QButtonGroup(sb)
        lang_group.setExclusive(True)
        for code, label, full in LANGS:
            lb = QPushButton(label)
            lb.setObjectName("Lang")
            lb.setCheckable(True)
            lb.setChecked(code == get_lang())
            lb.setCursor(Qt.PointingHandCursor)
            lb.setToolTip(full)
            lb.clicked.connect(lambda _=False, c=code: self.set_language(c))
            lang_group.addButton(lb)
            self.lang_buttons[code] = lb
            lrow.addWidget(lb)
        lrow.addStretch()
        ver = muted(f"v{VERSION}", False)
        ver.setAlignment(Qt.AlignCenter)
        lay.addSpacing(6)
        lrow.addWidget(ver)
        lay.addLayout(lrow)
        return sb

    def _new_page(self, title, sub, margins=(26, 22, 26, 22)):
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(*margins)
        lay.setSpacing(14)
        t = QLabel(title)
        t.setObjectName("PageTitle")
        lay.addWidget(t)
        lay.addWidget(muted(sub))
        lay.addSpacing(4)
        return page, lay

    # ── страница: запуск ──
    def _page_launch(self):
        page, lay = self._new_page(tr('Запуск'), tr('Выбери пресет или настрой параметры вручную — лаунчер соберёт команду сам.'))

        pr, prl = panel(tr('Пресет'))
        row = QHBoxLayout()
        self.cb_preset = QComboBox()
        self.cb_preset.setMinimumWidth(220)
        self.cb_preset.currentIndexChanged.connect(self._on_preset_changed)
        self.btn_del_preset = button(tr('Удалить'), self.delete_preset, "Danger")
        row.addWidget(self.cb_preset, 1)
        row.addWidget(button(tr('Сохранить как пресет'), self.save_preset))
        row.addWidget(self.btn_del_preset)
        prl.addLayout(row)
        lay.addWidget(pr)
        self._build_platform_panel(lay)
        self._fill_presets()

        grid = QGridLayout()
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(14)

        mem, ml = panel(tr('Память и скорость'))
        g = QGridLayout()
        g.setHorizontalSpacing(12)
        g.setVerticalSpacing(10)
        self.cb_vram = self._combo(VRAM_MODES, tr('Как ComfyUI распоряжается видеопамятью.\nLow VRAM — если не хватает памяти и ловишь OOM.'))
        self.cb_attn = self._combo(ATTENTION_MODES, tr('Механизм внимания.\nSageAttention быстрее, но должен быть установлен в python_embeded.'))
        self.cb_preview = self._combo(PREVIEW_MODES, tr('Превью картинки в процессе генерации в KSampler.'))
        self.cb_reserve = QComboBox()
        for v in RESERVE_VRAM_STEPS:
            self.cb_reserve.addItem(self._reserve_text(v), v)
        self.cb_reserve.setToolTip(tr('Сколько VRAM оставить свободной для системы и других программ (--reserve-vram).'))
        self._compact_combo(self.cb_reserve)
        self.cb_reserve.currentIndexChanged.connect(self._on_option_changed)
        for r, (lbl, w) in enumerate([(tr('Видеопамять'), self.cb_vram), ("Attention", self.cb_attn),
                                      (tr('Превью'), self.cb_preview), (tr('Резерв VRAM'), self.cb_reserve)]):
            g.addWidget(muted(lbl, False), r, 0)
            g.addWidget(w, r, 1)
        g.setColumnStretch(1, 1)
        ml.addLayout(g)
        grid.addWidget(mem, 0, 0)

        fl, fll = panel(tr('Оптимизации'))
        self.chk_fast = self._check(tr('Fast-режим  (--fast)'), tr('Экспериментальные ускорения: fp16 accumulation, fp8 matmul и т.п.'))
        self.chk_fp8 = self._check(tr('FP8 для UNet  (--fp8_e4m3fn-unet)'), tr('Хранить веса диффузионной модели в fp8 — экономит VRAM.'))
        self.chk_fp16vae = self._check("FP16 VAE  (--fp16-vae)", tr('VAE в половинной точности — быстрее и меньше памяти.'))
        self.chk_nosmart = self._check(tr('Без smart memory  (--disable-smart-memory)'), tr('Агрессивно выгружать модели из VRAM в RAM.'))
        for w in (self.chk_fast, self.chk_fp8, self.chk_fp16vae, self.chk_nosmart):
            fll.addWidget(w)
        fll.addStretch()
        grid.addWidget(fl, 0, 1)

        net, nl = panel(tr('Сеть и браузер'))
        self.chk_listen = self._check(tr('Доступ из локальной сети  (--listen)'), tr('Открыть ComfyUI для других устройств в сети (телефон, второй ПК).'), option=False)
        self.chk_listen.setChecked(bool(self.cfg.get("listen")))
        self.chk_listen.toggled.connect(self._on_misc_changed)
        prow = QHBoxLayout()
        prow.addWidget(muted(tr('Порт'), False))
        self.spin_port = QSpinBox()
        self.spin_port.setRange(1024, 65535)
        self.spin_port.setValue(int(self.cfg.get("port", DEFAULT_PORT)))
        self.spin_port.setFixedWidth(110)
        self.spin_port.valueChanged.connect(self._on_misc_changed)
        prow.addWidget(self.spin_port)
        prow.addStretch()
        self.chk_browser = self._check(tr('Открывать браузер после запуска'), tr('Как только сервер поднимется, лаунчер откроет вкладку с ComfyUI.'), option=False)
        self.chk_browser.setChecked(bool(self.cfg.get("auto_browser", True)))
        self.chk_browser.toggled.connect(self._on_misc_changed)
        nl.addWidget(self.chk_listen)
        nl.addLayout(prow)
        nl.addWidget(self.chk_browser)
        nl.addStretch()
        grid.addWidget(net, 1, 0)

        ex, exl = panel(tr('Дополнительные аргументы'))
        self.chk_arg_manager = self._check(tr("ComfyUI-Manager  (--enable-manager)"),
                                           tr("Включает встроенный ComfyUI-Manager. Нужен свежий ComfyUI с pip-версией Manager — "
                                              "в старых сборках с этим флагом ComfyUI может не запуститься."), option=False)
        self.chk_arg_legacy = self._check(tr("Классический интерфейс Manager  (--enable-manager-legacy-ui)"),
                                          tr("Привычное окно Manager вместо нового интерфейса."), option=False)
        self.chk_arg_upload = self._check(tr("Лимит загрузки, МБ"),
            tr("Выключите для лимита ComfyUI по умолчанию. Изменения действуют после перезапуска."), option=False)
        self.spin_upload=QSpinBox()
        self.spin_upload.setRange(1,1048576)
        self.spin_upload.setValue(int(self.cfg.get("upload_mib",999)))
        self.spin_upload.setMinimumWidth(self.spin_upload.fontMetrics().horizontalAdvance("8888888")+52)
        self.spin_upload.setEnabled(bool(self.cfg.get("arg_upload",True)))
        self.spin_upload.valueChanged.connect(self._on_misc_changed)
        self.chk_arg_upload.toggled.connect(self.spin_upload.setEnabled)
        self.upload_state=muted("")
        for chk, key in ((self.chk_arg_manager, "arg_manager"), (self.chk_arg_legacy, "arg_manager_legacy"),
                         (self.chk_arg_upload, "arg_upload")):
            chk.setChecked(bool(self.cfg.get(key, key != "arg_manager_legacy")))
            chk.toggled.connect(self._on_misc_changed)
            if chk is self.chk_arg_manager:
                mrow = QHBoxLayout()
                mrow.addWidget(chk, 1)
                self.btn_manager_install = button(tr("Установить"), self.install_manager)
                self.btn_manager_install.setToolTip(tr("Ставит встроенный ComfyUI-Manager (Extensions) и его зависимости из ComfyUI\\manager_requirements.txt."))
                mrow.addWidget(self.btn_manager_install)
                exl.addLayout(mrow)
            elif chk is self.chk_arg_upload:
                upload_row=QHBoxLayout()
                upload_row.addWidget(chk)
                upload_row.addWidget(self.spin_upload)
                upload_row.addStretch()
                exl.addLayout(upload_row)
                self.upload_state.setWordWrap(True)
                exl.addWidget(self.upload_state)
            else:
                exl.addWidget(chk)
        self.chk_arg_legacy.setEnabled(self.chk_arg_manager.isChecked())
        self._refresh_manager_button()
        self.edit_extra = QLineEdit(self.cfg.get("extra_args", ""))
        self.edit_extra.setPlaceholderText(tr('например:  --cuda-device 0  --output-directory D:\\renders'))
        self.edit_extra.textChanged.connect(self._on_misc_changed)
        exl.addWidget(self.edit_extra)
        exl.addWidget(muted(tr('Любые флаги ComfyUI, которых нет в интерфейсе. Добавляются в конец команды.')))
        exl.addStretch()
        grid.addWidget(ex, 1, 1)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        lay.addLayout(grid)

        cmd, cl = panel(tr('Команда запуска'))
        crow = QHBoxLayout()
        self.lbl_cmd = QLabel()
        self.lbl_cmd.setObjectName("Mono")
        self.lbl_cmd.setWordWrap(True)
        self.lbl_cmd.setTextInteractionFlags(Qt.TextSelectableByMouse)
        crow.addWidget(self.lbl_cmd, 1)
        crow.addWidget(button(tr('Копировать'), lambda: QGuiApplication.clipboard().setText(self.command_text())), 0, Qt.AlignTop)
        cl.addLayout(crow)
        srow = QHBoxLayout()
        srow.addWidget(button(tr('Создать ярлык на рабочий стол'), self.open_shortcut_dialog, "Accent"))
        srow.addWidget(muted(tr('Ярлык откроет лаунчер и сразу запустит ComfyUI с этими настройками.')), 1)
        cl.addLayout(srow)
        lay.addWidget(cmd)
        lay.addStretch()
        return page

    # ── страница: консоль ──
    def _page_console(self):
        page, lay = self._new_page(tr('Консоль'), tr('Вывод ComfyUI, обновлений и переноса. Ошибки подсвечиваются красным.'))
        row = QHBoxLayout()
        self.pbar = QProgressBar()
        self.pbar.setRange(0, 100)
        self.pbar.setFixedWidth(260)
        self.pbar.setTextVisible(False)
        self.lbl_progress = QLabel("")
        self.lbl_progress.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.lbl_progress.setObjectName("Mono")
        self.pbar.hide()
        row.addWidget(self.pbar)
        row.addWidget(self.lbl_progress, 1)
        row.addWidget(button(tr('Копировать всё'), lambda: QGuiApplication.clipboard().setText(self.console.toPlainText())))
        row.addWidget(button(tr('Очистить'), lambda: self.console.clear_all()))
        lay.addLayout(row)
        if getattr(self, "console", None) is None:
            self.console = Console()
            self.console.line_received.connect(self._on_line)
            self.console.progress.connect(self._on_progress)
            self._progress_hide = QTimer(self)
            self._progress_hide.setSingleShot(True)
            self._progress_hide.timeout.connect(self._clear_generation_progress)
        if self._generation_progress is not None:
            pct, text = self._generation_progress
            self.pbar.setValue(pct)
            self.lbl_progress.setText(text[-80:])
            self.pbar.show()
        lay.addWidget(self.console, 1)
        self.task_bar = TaskActivityBar(self)
        lay.addWidget(self.task_bar)
        return page

    # ── страница: воркфлоу ──
    def _page_workflows(self):
        page, lay = self._new_page(tr('Воркфлоу'), tr('Все воркфлоу сборки. Выбери воркфлоу — справа появится описание.'))
        top = QHBoxLayout()
        self.edit_wf_search = QLineEdit()
        self.edit_wf_search.setPlaceholderText(tr('Поиск по названию, категории и тегам…'))
        self.edit_wf_search.textChanged.connect(self.filter_workflows)
        top.addWidget(self.edit_wf_search, 1)
        top.addWidget(button(tr('↻  Обновить'), self.refresh_workflows))
        top.addWidget(button(tr('Открыть папку'), lambda: self._open_dir(self.workflows_dir)))
        top.addWidget(button(tr('Установить воркфлоу…'), self._pick_workflows, "Accent"))
        lay.addLayout(top)
        self.wf_drop = WfDropZone()
        self.wf_drop.dropped.connect(self._install_workflows_from_paths)
        self.wf_drop.clicked.connect(self._pick_workflows)
        lay.addWidget(self.wf_drop)
        self.lbl_wf = muted("")
        lay.addWidget(self.lbl_wf)

        self.tree_wf = QTreeWidget()
        self.tree_wf.setHeaderLabels([tr('Воркфлоу')])
        self.tree_wf.setAlternatingRowColors(True)
        self.tree_wf.currentItemChanged.connect(lambda cur, _prev: self.show_workflow(cur))
        self.tree_wf.itemDoubleClicked.connect(lambda it, _c: it.data(0, Qt.UserRole) and reveal_in_explorer(Path(it.data(0, Qt.UserRole))))
        columns(self, self.tree_wf, "workflows", [170])

        right, rl = panel()
        self.wf_desc_panel = right
        rl.setContentsMargins(20, 16, 20, 16)
        self.wf_view = WorkflowCard()
        pal = self.wf_view.palette()
        pal.setColor(QPalette.Link, QColor(DESC["LINK"]))
        pal.setColor(QPalette.LinkVisited, QColor(DESC["LINK"]))
        pal.setColor(QPalette.Text, QColor(DESC["TEXT"]))
        self.wf_view.setPalette(pal)
        rl.addWidget(self.wf_view, 1)
        brow = QHBoxLayout()
        self.btn_wf_reveal = button(tr('Показать в папке'), lambda: self._current_wf_path() and reveal_in_explorer(self._current_wf_path()))
        self.btn_wf_copy = button(tr('Копировать путь'), lambda: self._current_wf_path() and QGuiApplication.clipboard().setText(str(self._current_wf_path())))
        brow.addWidget(self.btn_wf_reveal)
        brow.addWidget(self.btn_wf_copy)
        from nd_access_qt import select_clients
        self.btn_wf_api=button(tr("Разрешить для API"),lambda:select_clients(self.api,self._current_wf_path()),"Accent")
        brow.addWidget(self.btn_wf_api)
        brow.addStretch()
        rl.addLayout(brow)
        split = panes(self, "workflows", self.tree_wf, right, [380, 620], Qt.Horizontal)
        lay.addWidget(split, 1)
        return page

    # ── страница: обновления ──
    def _page_updates(self):
        page, lay = self._new_page(tr('Обновления'), tr('Обновляй ComfyUI и кастом-ноды в один клик. Перед обновлением останови ComfyUI.'))

        cp, cpl = panel("ComfyUI")
        cpl.addWidget(muted(tr('«Обновить ComfyUI» запускает update_comfyui_stable.bat. «ComfyUI + зависимости» запускает update_comfyui_and_python_dependencies.bat вашей сборки, включая обновление PyTorch. Канал ComfyUI и источники пакетов определяются соответствующим батником.')))
        row = QHBoxLayout()
        row.addWidget(button(tr('⟳  Обновить ComfyUI'), lambda: self.update_comfy(False)))
        row.addWidget(button(tr('⟳  ComfyUI + зависимости'), lambda: self.update_comfy(True)))
        row.addStretch()
        cpl.addLayout(row)
        chk_backup = QCheckBox(tr("Создавать точку восстановления перед обновлением"))
        chk_backup.setToolTip(tr("Перед обновлением ComfyUI лаунчер сохранит точку на вкладке «Бэкапы», чтобы можно было откатиться."))
        chk_backup.setChecked(bool(self.cfg.get("backup_before_update", False)))
        chk_backup.toggled.connect(lambda value: self._set_cfg("backup_before_update", value))
        cpl.addWidget(chk_backup)
        chk_torch = QCheckBox(tr("Следить, чтобы PyTorch не потерял CUDA при обновлении зависимостей"))
        chk_torch.setToolTip(tr("Штатный батник ставит PyTorch с PyPI вместе с индексом CUDA, и pip может выбрать версию без CUDA (только для процессора). "
                                "После «ComfyUI + зависимости» лаунчер проверит PyTorch и, если CUDA пропала, вернёт сборку с тем же CUDA из индекса pytorch.org."))
        chk_torch.setChecked(bool(self.cfg.get("keep_cuda_torch", True)))
        chk_torch.toggled.connect(lambda value: self._set_cfg("keep_cuda_torch", value))
        cpl.addWidget(chk_torch)
        lay.addWidget(cp)

        pp, ppl = panel()
        self.btn_post_commands = button("▸  " + tr("Команды после обновления"))
        self.btn_post_commands.setObjectName("Collapse")
        self.btn_post_commands.setCheckable(True)
        ppl.addWidget(self.btn_post_commands)
        self.post_commands_body = QWidget()
        self.post_commands_body.setObjectName("PostCommandsBody")
        post_layout = QVBoxLayout(self.post_commands_body)
        post_layout.setContentsMargins(0, 0, 0, 0)
        self.chk_post_commands = QCheckBox(tr("Выполнять команды после успешного обновления"))
        self.chk_post_commands.setChecked(bool(self.cfg.get("post_update_enabled", False)))
        self.chk_post_commands.toggled.connect(lambda value: self._set_cfg("post_update_enabled", value))
        post_layout.addWidget(self.chk_post_commands)
        scopes = QHBoxLayout()
        for key, label, default in (("post_update_comfy", "После обновления ComfyUI", True),
                                    ("post_update_nodes", "После обновления кастом-нод", False)):
            check = QCheckBox(tr(label))
            check.setChecked(bool(self.cfg.get(key, default)))
            check.toggled.connect(lambda value, key=key: self._set_cfg(key, value))
            scopes.addWidget(check)
        scopes.addStretch()
        post_layout.addLayout(scopes)
        post_layout.addWidget(muted(tr("Одна команда на строку. Используется portable Python выбранной сборки; рабочая папка — корень сборки. Можно писать аргументы Python, python.exe или pip. Для путей с пробелами используй двойные кавычки. Команды оболочки (&&, перенаправления, .bat) не выполняются."), True))
        self.edit_post_commands = QPlainTextEdit()
        self.edit_post_commands.setMinimumHeight(130)
        self.edit_post_commands.setPlaceholderText('-m pip install --upgrade package_name\n-m pip install -r "ComfyUI/requirements.txt"\n# Комментарий')
        self.edit_post_commands.setPlainText(self.cfg.get("post_update_commands", ""))
        self.edit_post_commands.textChanged.connect(lambda: self._set_cfg("post_update_commands", self.edit_post_commands.toPlainText()))
        commands_note = muted(tr("При ошибке обновления команды пропускаются. При ошибке команды оставшиеся не выполняются. Вывод отображается в консоли."), True)
        command_grip = adjustable(self, post_layout, "updates.commands", self.edit_post_commands, footer=commands_note)
        ppl.addWidget(self.post_commands_body)
        self.post_commands_body.hide()
        bottom = ppl.contentsMargins().bottom()

        def toggle_commands(on):
            margins = ppl.contentsMargins()
            margins.setBottom(max(0, bottom - command_grip.height()) if on else bottom)
            ppl.setContentsMargins(margins)
            self.post_commands_body.setVisible(on)
            self.btn_post_commands.setText(("▾  " if on else "▸  ") + tr("Команды после обновления"))
        self.btn_post_commands.toggled.connect(toggle_commands)
        lay.addWidget(pp)

        np_, npl = panel(tr('Кастом-ноды'))
        top = QHBoxLayout()
        self.lbl_nodes = muted("", False)
        self.lbl_git = QLabel()
        top.addWidget(self.lbl_nodes)
        top.addStretch()
        top.addWidget(self.lbl_git)
        npl.addLayout(top)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels([tr('Нода'), tr('Статус'), "Git", "requirements"])
        self.tree.setRootIsDecorated(False)
        self.tree.setAlternatingRowColors(True)
        self.tree.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.tree.setMinimumHeight(200)
        columns(self, self.tree, "updates", [185, 105, 100, 145], (0,))
        self.tree.itemDoubleClicked.connect(lambda it, _c: self._open_dir(Path(it.data(0, Qt.UserRole))))
        adjustable(self, npl, "updates", self.tree, 1)
        row2 = QHBoxLayout()
        row2.setSpacing(8)
        for text, fn in [(tr('↻  Список'), self.refresh_nodes),
                         (tr('⟳  Обновить все'), lambda: self.update_nodes(all_nodes=True)),
                         (tr('⟳  Выбранные'), lambda: self.update_nodes(all_nodes=False)),
                         (tr('Вкл / Выкл'), self.toggle_nodes),
                         (tr('Зависимости'), self.install_node_deps)]:
            row2.addWidget(button(text, fn))
        row2.addStretch()
        npl.addLayout(row2)
        self.chk_deps = QCheckBox(tr('После обновления нод ставить их зависимости (pip install -r requirements.txt)'))
        self.chk_deps.setChecked(bool(self.cfg.get("deps_after_nodes_update", True)))
        self.chk_deps.toggled.connect(lambda v: self._set_cfg("deps_after_nodes_update", v))
        npl.addWidget(self.chk_deps)
        npl.addWidget(muted(tr('Отключение ноды переименовывает её папку в «имя.disabled» — ComfyUI такие папки пропускает. Двойной клик по ноде открывает её папку.')))
        lay.addWidget(np_, 1)
        lay.addStretch()
        return page

    # ── страница: установка нод ──
    def _page_install(self):
        page, outer = self._new_page(tr('Кастомные ноды'), tr('Управление пакетами внутри ComfyUI/custom_nodes'))
        install = QWidget()
        lay = QVBoxLayout(install)
        ip, il = panel(tr('Ссылка на репозиторий'))
        self.edit_install = QPlainTextEdit()
        self.edit_install.setPlaceholderText(tr('https://github.com/автор/ComfyUI-Название\nМожно вставить несколько ссылок — каждую с новой строки'))
        self.edit_install.setFixedHeight(92)
        self.edit_install.setTabChangesFocus(True)
        self.edit_install.textChanged.connect(self._update_install_preview)
        adjustable(self, il, "nodes.urls", self.edit_install, 0)
        self.lbl_install_preview = QLabel()
        self.lbl_install_preview.setWordWrap(True)
        self.lbl_install_preview.setTextFormat(Qt.RichText)
        il.addWidget(self.lbl_install_preview)
        row = QHBoxLayout()
        self.chk_install_deps = QCheckBox(tr('Установить зависимости (requirements.txt и install.py)'))
        self.chk_install_deps.setChecked(bool(self.cfg.get("install_deps", True)))
        self.chk_install_deps.toggled.connect(lambda v: self._set_cfg("install_deps", v))
        row.addWidget(self.chk_install_deps)
        row.addStretch()
        self.btn_install = button(tr('⇩   Установить ноду'), self.install_nodes, "Accent")
        row.addWidget(self.btn_install)
        il.addLayout(row)
        self.lbl_install_git = QLabel()
        il.addWidget(self.lbl_install_git)
        il.addWidget(muted(tr('Поддерживаются ссылки GitHub (в том числе на ветку: …/tree/dev), GitLab и других git-хостингов, а также короткая запись «автор/репозиторий». После установки перезапусти ComfyUI.')))
        lay.addWidget(ip)
        lay.addStretch(1)

        hp, hl = panel(tr('История установки'))
        self.tree_install = QTreeWidget()
        self.tree_install.setHeaderLabels([tr('Нода'), tr('Результат'), tr('Когда'), tr('Ссылка')])
        self.tree_install.setRootIsDecorated(False)
        self.tree_install.setAlternatingRowColors(True)
        self.tree_install.setMinimumHeight(180)
        columns(self, self.tree_install, "nodes.history", [185, 160, 150, 190], (3,))
        self.tree_install.itemDoubleClicked.connect(lambda it, _c: self._open_install_item(it, folder=True))
        hl.addWidget(self.tree_install, 1)
        hrow = QHBoxLayout()
        hrow.addWidget(button(tr('Открыть папку ноды'), lambda: self._open_install_item(self.tree_install.currentItem(), folder=True)))
        hrow.addWidget(button(tr('Открыть страницу'), lambda: self._open_install_item(self.tree_install.currentItem(), folder=False)))
        hrow.addStretch()
        hrow.addWidget(button(tr('Очистить историю'), self._clear_install_history, "Danger"))
        hl.addLayout(hrow)
        self.packages = Packages(self, install, hp, tr, button, C, fmt_size, find_git, _Bridge, run_in_thread)
        outer.addWidget(self.packages, 1)
        self._update_install_preview()
        self._fill_install_history()
        return page

    # ── страница: загрузка моделей ──
    def _page_models(self):
        page, lay = self._new_page(tr("Загрузка моделей"), tr("Вставь ссылку на модель с Hugging Face или Civitai — "
                                                               "выбери файлы и папку, лаунчер скачает их в сборку."))
        tp, tl = panel()
        self.btn_tokens = QPushButton()
        self.btn_tokens.setObjectName("Collapse")
        self.btn_tokens.setCheckable(True)
        self.btn_tokens.setCursor(Qt.PointingHandCursor)
        tl.addWidget(self.btn_tokens)
        self.tokens_body = QWidget()
        tbl = QVBoxLayout(self.tokens_body)
        tbl.setContentsMargins(0, 4, 0, 0)
        tbl.setSpacing(10)
        g = QGridLayout()
        g.setHorizontalSpacing(10)
        g.setVerticalSpacing(8)
        self.edit_hf_token = self._token_edit("hf_token", "hf_…")
        self.edit_civ_token = self._token_edit("civitai_token", tr("ключ API из настроек аккаунта Civitai"))
        for r, (label, edit, url) in enumerate([("Hugging Face", self.edit_hf_token, "https://huggingface.co/settings/tokens"),
                                                ("Civitai", self.edit_civ_token, "https://civitai.com/user/account")]):
            g.addWidget(QLabel(label), r, 0)
            g.addWidget(edit, r, 1)
            show = button(tr("Показать"))
            show.setCheckable(True)
            show.toggled.connect(lambda on, e=edit: e.setEchoMode(QLineEdit.Normal if on else QLineEdit.Password))
            g.addWidget(show, r, 2)
            g.addWidget(button(tr("Получить токен"), lambda _=False, u=url: self.open_url(u)), r, 3)
        g.setColumnStretch(1, 1)
        tbl.addLayout(g)
        tbl.addWidget(muted(tr("Токены хранятся только на этом компьютере в зашифрованном виде. Hugging Face: нужен для "
                               "закрытых (gated) моделей. Civitai: нужен для большинства загрузок.")))
        tl.addWidget(self.tokens_body)
        self.btn_tokens.toggled.connect(self._toggle_tokens)
        for e in (self.edit_hf_token, self.edit_civ_token):
            e.editingFinished.connect(self._update_tokens_header)
        self._toggle_tokens(False)  # по умолчанию свёрнуто
        lay.addWidget(tp)

        sp, sl = panel(tr("Ссылка на модель"))
        row = QHBoxLayout()
        self.edit_model_url = QLineEdit()
        self.edit_model_url.setPlaceholderText(tr("https://huggingface.co/… или https://civitai.com/models/…"))
        self.edit_model_url.returnPressed.connect(self.fetch_model_info)
        self.btn_fetch = button(tr("Найти файлы"), self.fetch_model_info, "Accent")
        row.addWidget(self.edit_model_url, 1)
        row.addWidget(self.btn_fetch)
        sl.addLayout(row)
        self.lbl_model_info = QLabel()
        self.lbl_model_info.setWordWrap(True)
        self.lbl_model_info.setTextFormat(Qt.RichText)
        sl.addWidget(self.lbl_model_info)
        self.ver_row = QWidget()
        vr = QHBoxLayout(self.ver_row)
        vr.setContentsMargins(0, 0, 0, 0)
        vr.addWidget(muted(tr("Версия"), False))
        self.cb_version = QComboBox()
        self._compact_combo(self.cb_version, 24)
        self.cb_version.currentIndexChanged.connect(self._on_version_changed)
        vr.addWidget(self.cb_version, 1)
        sl.addWidget(self.ver_row)
        lay.addWidget(sp)

        fp, fl = panel(tr("Файлы"))
        frow = QHBoxLayout()
        self.edit_file_filter = QLineEdit()
        self.edit_file_filter.setPlaceholderText(tr("Фильтр: например safetensors или fp8"))
        self.edit_file_filter.textChanged.connect(self._filter_files)
        frow.addWidget(self.edit_file_filter, 1)
        frow.addWidget(button(tr("Отметить видимые"), lambda: self._check_files(True)))
        frow.addWidget(button(tr('Снять'), lambda: self._check_files(False)))
        fl.addLayout(frow)
        self.dl_roots = self._load_model_roots()
        rrow = QHBoxLayout()
        rrow.addWidget(muted(tr("Корень моделей:"), False))
        self.cb_dl_root = NoWheelComboBox()
        self._compact_combo(self.cb_dl_root, 20)
        self.cb_dl_root.setToolTip(tr("Папка ComfyUI, в которую складываются модели. Кроме этой сборки сюда "
                                      "подтягиваются пути из extra_model_paths.yaml."))
        self._fill_root_combo()
        self.cb_dl_root.currentIndexChanged.connect(self._on_root_changed)
        rrow.addWidget(self.cb_dl_root, 1)
        rrow.addWidget(button(tr("↻  Обновить"), self._reload_roots))
        fl.addLayout(rrow)
        self.tree_files = QTreeWidget()
        self.tree_files.setHeaderLabels([tr("Файл"), tr("Размер"), tr("Состояние")])
        self.tree_files.setRootIsDecorated(False)
        self.tree_files.setAlternatingRowColors(True)
        self.tree_files.setMinimumHeight(200)
        columns(self, self.tree_files, "models.files", [200, 120, 165], (0,))
        self.tree_files.itemChanged.connect(lambda *_: self._update_dl_summary())
        adjustable(self, fl, "models.files", self.tree_files, 1)
        drow = QHBoxLayout()
        drow.addWidget(muted(tr("Папка для всех отмеченных файлов:"), False))
        last = self.cfg.get("dl_last_folder") or "checkpoints"
        self.cb_dl_folder = self._folder_combo(key=None if os.path.isabs(last) else last,
                                               path=last if os.path.isabs(last) else None)
        self.cb_dl_folder.currentIndexChanged.connect(self._on_common_folder_changed)
        drow.addWidget(self.cb_dl_folder, 1)
        fl.addLayout(drow)
        self.lbl_space = QLabel()
        self.lbl_space.setWordWrap(True)
        self.lbl_space.setTextFormat(Qt.RichText)
        fl.addWidget(self.lbl_space)
        orow = QHBoxLayout()
        orow.addWidget(muted(tr("Потоков загрузки:"), False))
        self.spin_conn = QSpinBox()
        self.spin_conn.setRange(1, 16)
        self.spin_conn.setValue(int(self.cfg.get("dl_connections") or 8))
        self.spin_conn.setFixedWidth(70)
        self.spin_conn.setToolTip(tr("Сколько соединений одновременно качают один файл с Civitai. 8 — оптимально для большинства каналов."))
        self.spin_conn.valueChanged.connect(lambda v: self._set_cfg("dl_connections", v))
        orow.addWidget(self.spin_conn)
        orow.addSpacing(12)
        self.chk_hf_cli = QCheckBox(tr("Hugging Face через hf CLI (Xet)"))
        self.chk_hf_cli.setToolTip(tr("По умолчанию файлы с Hugging Face качаются напрямую в несколько потоков с проверкой SHA-256.\nЭта опция включает загрузку официальной командой hf download (Xet) из python_embeded."))
        self.chk_hf_cli.setChecked(bool(self.cfg.get("dl_hf_cli")))
        self.chk_hf_cli.toggled.connect(lambda v: self._set_cfg("dl_hf_cli", v))
        orow.addWidget(self.chk_hf_cli)
        orow.addStretch()
        self.btn_download = button(tr("⇩   Скачать отмеченные"), self.start_downloads, "Accent")
        orow.addWidget(self.btn_download)
        fl.addLayout(orow)
        lay.addWidget(fp, 1)

        qp, ql = panel(tr("Загрузки"))
        prow = QHBoxLayout()
        self.dl_bar = QProgressBar()
        self.dl_bar.setRange(0, 100)
        self.dl_bar.setTextVisible(False)
        self.dl_bar.setFixedWidth(260)
        self.lbl_dl = QLabel("")
        self.lbl_dl.setObjectName("Mono")
        self.lbl_dl.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.btn_dl_cancel = button(tr("Отмена"), self.cancel_downloads, "Danger")
        self.btn_dl_pause = button(tr("Пауза"), self.toggle_pause_downloads)
        self.btn_dl_pause.setIconSize(QSize(14, 14))
        self.btn_dl_pause.setToolTip(tr("Пауза сохраняет скачанное, «Продолжить» докачивает с того же места."))
        self.btn_dl_pause.setEnabled(False)
        prow.addWidget(self.dl_bar)
        prow.addWidget(self.lbl_dl, 1)
        prow.addWidget(button(tr("Очистить список"), self._clear_dl_queue))
        prow.addWidget(self.btn_dl_pause)
        prow.addWidget(self.btn_dl_cancel)
        ql.addLayout(prow)
        self.tree_dl = QTreeWidget()
        self.tree_dl.setHeader(RoundedDownloadHeader(Qt.Horizontal, self.tree_dl))
        self.tree_dl.setHeaderLabels([tr("Файл"), tr("Куда"), tr("Статус"), tr("Прогресс"), tr("Скорость")])
        self.tree_dl.setRootIsDecorated(False)
        self.tree_dl.setAlternatingRowColors(True)
        self.tree_dl.setMinimumHeight(130)
        columns(self, self.tree_dl, "models.queue", [215, 160, 120, 190, 110], (0,))
        self.tree_dl.itemDoubleClicked.connect(lambda it, _c: it.data(0, Qt.UserRole) and reveal_in_explorer(Path(it.data(0, Qt.UserRole))))
        adjustable(self, ql, "models.queue", self.tree_dl, 0)
        lay.addWidget(qp)
        lay.addStretch()
        self._render_model_info()
        self._dl_pause_icon = None
        self._render_dl_queue()
        return page

    # ── загрузка моделей: виджеты ──
    def _token_edit(self, key, placeholder):
        e = QLineEdit(unprotect_secret(self.cfg.get(key) or ""))
        e.setEchoMode(QLineEdit.Password)
        e.setPlaceholderText(placeholder)
        e.editingFinished.connect(lambda: self._set_cfg(key, protect_secret(e.text().strip())))
        return e

    def _toggle_tokens(self, on):
        self.tokens_body.setVisible(on)
        self._update_tokens_header()

    def _update_tokens_header(self):
        mark = lambda e: "✓" if e.text().strip() else "—"
        arrow = "▾" if self.btn_tokens.isChecked() else "▸"
        self.btn_tokens.setText(f"{arrow}  {tr('API-токены')}    Hugging Face {mark(self.edit_hf_token)}  ·  "
                                f"Civitai {mark(self.edit_civ_token)}")

    # корни моделей: эта сборка + секции extra_model_paths.yaml
    def _load_model_roots(self):
        roots = []
        yaml = self.comfy / "extra_model_paths.yaml"
        if self.root and yaml.is_file():
            try:
                roots = parse_extra_model_paths(yaml.read_text("utf-8", errors="replace"), str(yaml.parent))
            except Exception as e:
                self.console.system(tr("Не удалось прочитать extra_model_paths.yaml: {0}", e), error=True)
        return roots

    def _fill_root_combo(self):
        cb = self.cb_dl_root
        cb.blockSignals(True)
        cb.clear()
        cb.addItem(tr("Авто · по приоритету и свободному месту"), "@auto")
        cb.addItem(tr("Эта сборка") + f"  ({self.comfy / 'models'})", "")
        for r in self.dl_roots:
            cb.addItem(f"{r['name']}  ({r['base']})", r["name"])
            cb.setItemData(cb.count() - 1, "\n".join(f"{k}: {pth}" for k, pth in r["folders"]), Qt.ToolTipRole)
        want = self.cfg.get("dl_root")
        if want is not None and cb.findData(want) < 0:
            cb.addItem(tr("Каталог недоступен") + " · " + str(want), want)
        cb.setCurrentIndex(max(0, cb.findData(want)))
        cb.blockSignals(False)

    def _reload_roots(self):
        self.dl_roots = self._load_model_roots()
        self._fill_root_combo()
        self._on_root_changed()
        self.console.system(tr("Корни моделей: эта сборка + {0} из extra_model_paths.yaml", len(self.dl_roots)))

    def _on_root_changed(self, *_):
        selected = self.cb_dl_root.currentData() or ""
        if getattr(self, "cfg", {}).get("dl_root") != selected:
            self._set_cfg("dl_pin", None)
        self._set_cfg("dl_root", selected)
        self._fill_folder_combo(self.cb_dl_folder, key=self._last_folder_key())
        self._on_common_folder_changed()

    def _current_root_folders(self):
        """[(ключ, абсолютный путь)] для выбранного корня."""
        name = self.cfg.get("dl_root") or ""
        root = next((r for r in getattr(self, "dl_roots", []) if r["name"] == name), None)
        if root:
            return list(root["folders"]), True
        names = list(MODEL_FOLDERS)
        base = self.comfy / "models"
        if self.root and base.is_dir():
            for d in sorted(base.iterdir(), key=lambda x: x.name.lower()):
                if (modelpaths.is_link(d) or d.is_dir()) and not d.name.startswith(".") and d.name not in names:
                    names.append(d.name)
        return [(n, str(base / n)) for n in names], False

    def _last_folder_key(self):
        v = self.cfg.get("dl_last_folder") or "checkpoints"
        return None if os.path.isabs(v) else v

    def _folder_combo(self, key=None, path=None):
        cb = NoWheelComboBox()
        self._compact_combo(cb, 14)
        cb.activated.connect(lambda i, c=cb: self._on_folder_activated(c, i))
        self._fill_folder_combo(cb, key=key or (None if path else self._last_folder_key()), path=path)
        return cb

    def _fill_folder_combo(self, cb, key=None, path=None):
        folders, external = self._current_root_folders()
        models = self.comfy / "models"
        cb.blockSignals(True)
        cb.clear()
        cb.addItem(tr("Другая папка…"), "__browse__")
        cb.insertSeparator(1)
        for pth in self.cfg.get("dl_custom_folders") or []:
            if cb.findData(pth) < 0:
                cb.addItem(pth, pth)
                cb.setItemData(cb.count() - 1, pth, Qt.ToolTipRole)
        if cb.count() > 2:
            cb.insertSeparator(cb.count())
        for k, pth in folders:
            existing = cb.findData(pth)
            if existing >= 0:
                cb.setItemData(existing, k, Qt.UserRole + 1)
                continue
            if external:
                label = k if sum(1 for x, _ in folders if x == k) == 1 else f"{k} · {Path(pth).name}"
            else:
                label = "models\\" + k
            cb.addItem(label, pth)
            cb.setItemData(cb.count() - 1, k, Qt.UserRole + 1)
            cb.setItemData(cb.count() - 1, pth, Qt.ToolTipRole)
        pin = self.cfg.get("dl_pin")
        if not path and pin and pin.get("root") == self.cfg.get("dl_root") and pin.get("kind") == key:
            path = pin.get("path")
        self._select_folder(cb, key=key, path=path)
        cb.blockSignals(False)

    def _select_folder(self, cb, key=None, path=None):
        i = -1
        if path:
            i = cb.findData(path)
            if i < 0:
                cb.addItem(path, path)
                cb.setItemData(cb.count() - 1, path, Qt.ToolTipRole)
                i = cb.count() - 1
        elif key:
            for k in (key,) + FOLDER_ALIASES.get(key, ()):
                i = next((j for j in range(cb.count()) if cb.itemData(j, Qt.UserRole + 1) == k), -1)
                if i >= 0:
                    break
        if i < 0:  # нет такой папки у корня — первая обычная папка
            i = next((j for j in range(2, cb.count()) if cb.itemData(j) not in (None, "__browse__")), 0)
        cb.setCurrentIndex(i)
        cb.setProperty("prev", i)

    def _on_folder_activated(self, cb, i):
        if cb.itemData(i) != "__browse__":
            kind = cb.itemData(i, Qt.UserRole + 1)
            if kind and self.cfg.get("dl_root") != "@auto":
                self._set_cfg("dl_pin", dict(kind=kind, root=self.cfg.get("dl_root"), path=cb.itemData(i)))
            cb.setProperty("prev", i)
            return
        start = cb.itemData(int(cb.property("prev") or 2)) or str(self.comfy / "models")
        d = QFileDialog.getExistingDirectory(self, tr("Папка для модели"), str(start))
        if not d:
            cb.setCurrentIndex(int(cb.property("prev") or 2))
            return
        d = os.path.normpath(d)
        known = next((j for j in range(2, cb.count()) if os.path.normcase(str(cb.itemData(j) or "")) == os.path.normcase(d)), -1)
        if known < 0:
            lst = [x for x in (self.cfg.get("dl_custom_folders") or []) if x != d]
            self._set_cfg("dl_custom_folders", ([d] + lst)[:6])
        self._fill_folder_combo(cb, path=d)
        self._on_common_folder_changed()
        self._update_dl_summary()

    # ── загрузка моделей: поиск файлов ──
    def fetch_model_info(self):
        text = self.edit_model_url.text().strip()
        info = parse_model_url(text)
        if not info:
            self.lbl_model_info.setText(f'<span style="color:{C["RED"]}">' + html.escape(
                tr("Не похоже на ссылку Hugging Face или Civitai.")) + "</span>")
            return
        self._fetch_seq += 1
        seq = self._fetch_seq
        self.btn_fetch.setEnabled(False)
        self.lbl_model_info.setText(f'<span style="color:{C["MUTED"]}">' + html.escape(tr("Ищу файлы…")) + "</span>")
        if info["kind"] == "hf":
            tok = self.edit_hf_token.text().strip()
            run_in_thread(self._bridge, ("fetch", seq, "hf"), lambda: hf_fetch(info, tok))
        else:
            tok = self.edit_civ_token.text().strip()
            run_in_thread(self._bridge, ("fetch", seq, "civitai"), lambda: civitai_fetch(info, tok))

    def _browser_key(self):
        key = self.cfg.get("browser_pairing_key") or ""
        if len(key) < 32:
            key = secrets.token_urlsafe(32)
            self._set_cfg("browser_pairing_key", key)
        return key

    def _install_chrome_extension(self):
        base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
        source = base / "chrome_extension"
        try:
            catalog = load_catalog(source)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, APP_TITLE, str(exc))
            return
        dlg = QDialog(self)
        dlg.setWindowTitle(tr("Расширение для браузера"))
        dlg.setMinimumWidth(620)
        layout = QVBoxLayout(dlg)
        layout.addWidget(muted(tr("Выбери браузер, в котором откроется страница расширения. Браузер ComfyUI не изменится."), True))
        combo = QComboBox()
        combo.setMinimumContentsLength(28)
        preferred = self.cfg.get("extension_browser") or self.cfg.get("browser") or ""
        rows = extension_browsers(detect_browsers(), preferred, catalog)
        def add_browser(label, exe, url):
            combo.addItem(label, (exe, url))
            combo.setItemData(combo.count() - 1, exe, Qt.ToolTipRole)
        for label, exe, url in rows:
            add_browser(label, exe, url)
        for index in range(combo.count()):
            if os.path.normcase(combo.itemData(index)[0]) == os.path.normcase(preferred):
                combo.setCurrentIndex(index)
                break
        row = QHBoxLayout()
        row.addWidget(combo, 1)
        def browse():
            exe, _ = QFileDialog.getOpenFileName(dlg, tr("Выбрать браузер"), "", "*.exe")
            if not exe:
                return
            spec = browser_spec(exe, "", catalog)
            if not spec:
                QMessageBox.information(dlg, APP_TITLE, tr("Выбери поддерживаемый Chromium-браузер: Chrome, Edge, Яндекс, Brave, Opera, Vivaldi, Chromium или Thorium."))
                return
            index = next((i for i in range(combo.count()) if os.path.normcase(combo.itemData(i)[0]) == os.path.normcase(exe)), -1)
            if index < 0:
                add_browser(spec['name'], exe, spec['url'])
                index = combo.count() - 1
            combo.setCurrentIndex(index)
        row.addWidget(button(tr("Обзор…"), browse))
        layout.addLayout(row)
        if not rows:
            layout.addWidget(muted(tr("Поддерживаемые браузеры не найдены. Укажи установленный или portable-браузер через «Обзор…»."), True))
        instructions = QLabel(tr("Официальное расширение опубликовано в Chrome Web Store. Лаунчер откроет его страницу в выбранном браузере, останется нажать «Установить». После установки вставь ключ подключения."))
        instructions.setWordWrap(True)
        instructions.setMinimumHeight(70)
        instructions.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(instructions)
        opera_note = muted(tr("Opera не ставит расширения из Chrome Web Store сама: сначала добавь в неё дополнение «Install Chrome Extensions», затем открой страницу расширения."), True)
        opera_note.hide()
        layout.addWidget(opera_note)
        target_edit = QLineEdit()
        target_edit.setReadOnly(True)
        target_edit.hide()
        layout.addWidget(target_edit)
        def update_opera_note(*_):
            selected = combo.currentData()
            opera_note.setVisible(bool(selected) and needs_store_addon(browser_spec(selected[0], combo.currentText(), catalog)))
        def open_store():
            selected = combo.currentData()
            if not selected:
                return
            exe = selected[0]
            try:
                open_store_page(exe)
                self._set_cfg("extension_browser", exe)
                instructions.setText(tr("Страница расширения открыта в браузере. Нажми «Установить», затем скопируй ключ подключения и вставь его в расширение."))
            except OSError as exc:
                instructions.setText(tr("Не удалось открыть браузер: {0}", exc))
        def copy_store_link():
            QGuiApplication.clipboard().setText(STORE_URL)
            instructions.setText(tr("Ссылка на расширение скопирована: {0}", STORE_URL))
        def copy_path():
            QGuiApplication.clipboard().setText(target_edit.text())
        def install_manual():
            selected = combo.currentData()
            if not selected:
                return
            exe, url = selected
            try:
                if not Path(exe).is_file():
                    raise FileNotFoundError(exe)
                target = prepare_extension(source, os.environ.get("LOCALAPPDATA"))
                target_edit.setText(str(target))
                target_edit.show()
                copy_path()
                # Select the folder itself so it can be dragged into the browser.
                reveal_in_explorer(target)
                self._set_cfg("extension_browser", exe)
                instructions.setText(tr("Папка расширения выделена в Проводнике, путь скопирован. Открой {0} в выбранном браузере. Перетащи туда папку или включи режим разработчика и выбери «Загрузить распакованное расширение». Затем вставь ключ подключения.", url))
            except (OSError, ValueError) as exc:
                instructions.setText(tr("Не удалось подготовить расширение: {0}", exc))
        store_btn = button(tr("Открыть страницу в Chrome Web Store"), open_store, "Accent")
        store_btn.setEnabled(combo.count() > 0)
        def on_browser_changed(*_):
            store_btn.setEnabled(combo.currentData() is not None)
            update_opera_note()
        combo.currentIndexChanged.connect(on_browser_changed)
        update_opera_note()
        layout.addWidget(store_btn)
        buttons = QHBoxLayout()
        buttons.addWidget(button(tr("Скопировать ссылку"), copy_store_link))
        buttons.addWidget(button(tr("Скопировать ключ подключения"), self._copy_browser_key))
        layout.addLayout(buttons)
        layout.addWidget(muted(tr("Если магазин недоступен, расширение можно поставить вручную из папки лаунчера."), True))
        manual_btn = button(tr("Установить вручную из папки"), install_manual)
        manual_btn.setEnabled(combo.count() > 0)
        combo.currentIndexChanged.connect(lambda _: manual_btn.setEnabled(combo.currentData() is not None))
        layout.addWidget(manual_btn)
        dlg.exec()

    def _copy_browser_key(self):
        QGuiApplication.clipboard().setText(self._browser_key())
        self.console.system(tr('Ключ подключения к браузеру скопирован.'))

    def _render_browser_bridge_status(self):
        if not hasattr(self, "lbl_browser_capture"):
            return
        if self._browser_server:
            text = tr('Подключение активно: 127.0.0.1:{0}', BROWSER_PORT)
        elif self.cfg.get("browser_capture"):
            text = tr('Подключение не запущено — подробности в консоли.')
        else:
            text = tr('Приём загрузок из браузера выключен.')
        self.lbl_browser_capture.setText(text)

    def _start_browser_bridge(self):
        if self.cfg.get("browser_capture") and self._browser_server is None:
            try:
                self._browser_server = BrowserServer(self._browser_key(), self._browser_requests.request.emit)
            except Exception as exc:
                self.console.system(tr('Не удалось включить приём загрузок браузера: {0}', exc), error=True)
        self._render_browser_bridge_status()

    def _stop_browser_bridge(self):
        if self._browser_server:
            self._browser_server.close()
            self._browser_server = None
        self._browser_reservations.clear()
        self._render_browser_bridge_status()

    def _on_browser_capture_toggled(self, enabled):
        self._set_cfg("browser_capture", bool(enabled))
        if enabled:
            self._start_browser_bridge()
        else:
            self._stop_browser_bridge()

    def _check_browser_destination(self, data):
        if self._downloads_stopping():
            raise ValueError(tr("Завершается остановка загрузки. Повтори через несколько секунд."))
        dest = Path(data["filename"])
        if resolution.bounded(dest.exists, default=True):
            raise ValueError(tr('Файл назначения уже существует; загрузка остаётся в браузере.'))
        if not resolution.bounded(dest.parent.is_dir):
            raise ValueError(tr('Папка назначения недоступна.'))
        target = os.path.normcase(str(dest))
        if any(os.path.normcase(str(q["dest"])) == target and q["status"] not in ("done", "error", "cancelled")
               for q in self.dl_queue):
            raise ValueError(tr('Этот файл уже есть в очереди загрузок.'))
        def plan_browser():
            queued = list(self.dl_queue) + [dict(dest=Path(v["filename"]), size=v.get("total_bytes"))
                for key, (_, v) in self._browser_reservations.items() if key != data.get("request_id")]
            plan = resolution.Planner(resolution.Catalog(self.comfy, sections=[]), queued, [dest.parent])
            return plan.choose(dict(name=dest.name, folder="browser", size=data.get("total_bytes")), once=dest.parent)
        decision = resolution.bounded(plan_browser, 1.5)
        if not decision:
            raise ValueError(tr("Проверь папку, права записи, свободное место и очередь."))
        return decision

    def _on_browser_request(self, envelope):
        try:
            if time.monotonic() > envelope["deadline"]:
                raise ValueError("Request timed out; retry")
            if not self.cfg.get("browser_capture") or not self._browser_server:
                raise ValueError(tr('Приём загрузок из браузера выключен.'))
            if sys.platform != "win32" or not self.root or not self.python_exe.is_file():
                raise ValueError(tr('Для приёма загрузки выбери портативную сборку ComfyUI на Windows.'))
            action, data = envelope["action"], envelope["data"]
            if action != "ping" and self._service_busy():
                raise ValueError(tr("Дождись окончания обслуживания через API."))
            if action == "ping":
                result = {"ok": True, "version": VERSION}
            else:
                request_id = data.get("request_id")
                if not isinstance(request_id, str):
                    raise ValueError("Invalid request ID")
                now = time.monotonic()
                self._browser_reservations = {k: v for k, v in self._browser_reservations.items() if v[0] > now}
                accepted = self._browser_committed.get(request_id)
                if accepted is not None:
                    if action == "prepare" and data != accepted:
                        raise ValueError("Request ID already used")
                    result = {"ok": True, "accepted": True}
                elif action == "prepare":
                    dest = self._check_browser_destination(data)["dest"]
                    target = os.path.normcase(str(dest))
                    if any(k != request_id and os.path.normcase(v[1]["filename"]) == target
                           for k, v in self._browser_reservations.items()):
                        raise ValueError(tr('Этот файл уже есть в очереди загрузок.'))
                    old = self._browser_reservations.get(request_id)
                    if old and old[1] != data:
                        raise ValueError("Request ID already used")
                    if len(self._browser_reservations) >= 256 and not old:
                        raise ValueError("Too many pending transfers")
                    self._browser_reservations[request_id] = (now + 120, data)
                    result = {"ok": True, "prepared": True}
                elif action == "commit":
                    reservation = self._browser_reservations.get(request_id)
                    if not reservation:
                        raise ValueError("Reservation expired; prepare again")
                    payload = reservation[1]
                    plan = self._check_browser_destination(payload)
                    dest = plan["dest"]
                    q = dict(plan, name=dest.name, size=payload["total_bytes"],
                             status="queued", source="browser", info={"source": "browser"},
                             f={"url": payload["final_url"], "original_url": payload["url"]})
                    steps = self._dl_steps(q)
                    q["build_id"] = self.operations.target.build_id
                    self.dl_queue.append(q)
                    self._browser_committed[request_id] = payload
                    del self._browser_reservations[request_id]
                    if self.dl_paused:
                        pass  # resume_downloads will construct the steps later
                    elif self.dl_tasks.busy:
                        self.dl_tasks.extend(steps)
                    else:
                        self.dl_tasks.run(tr("Загрузка из браузера"), steps)
                    self._render_dl_queue()
                    self.update_controls()
                    self.console.system(tr('Загрузка из браузера принята: {0}', dest.name))
                    if self.cfg.get("browser_show_downloads", True):
                        self.go("models")
                        self.bring_to_front(browser_handoff=True)
                    result = {"ok": True, "accepted": True}
                else:
                    raise ValueError("Unknown action")
            envelope["result"] = result
        except Exception as exc:
            envelope["result"] = {"ok": False, "error": str(exc)}
        finally:
            envelope["done"].set()

    def _on_launcher_updates_toggled(self, enabled):
        self._set_cfg("check_launcher_updates", bool(enabled))
        if not enabled:
            self._launcher_update = None
        self._render_launcher_update()
        if enabled:
            self._check_launcher_update()

    def _check_launcher_update(self):
        if not self.cfg.get("check_launcher_updates", True) or self._launcher_update_pending:
            return
        self._launcher_update_pending = True
        run_in_thread(self._bridge, "launcher_update", check_launcher_update)

    def check_launcher_update_now(self):
        """Кнопка «Проверить обновления»: работает и при выключенной автопроверке, результат — в окне."""
        if getattr(self, "_manual_update_pending", False):
            return
        self._manual_update_pending = True
        if hasattr(self, "btn_check_updates"):
            self.btn_check_updates.setEnabled(False)
            self.btn_check_updates.setText(tr("Проверяю…"))
        run_in_thread(self._bridge, ("launcher_update_manual",), check_launcher_update)

    def _on_manual_update(self, result, error):
        self._manual_update_pending = False
        if hasattr(self, "btn_check_updates"):
            self.btn_check_updates.setEnabled(True)
            self.btn_check_updates.setText(tr("Проверить обновления"))
        if error is not None:
            QMessageBox.warning(self, APP_TITLE, tr('Не удалось проверить обновление лаунчера: {0}', error))
            return
        if not result:
            QMessageBox.information(self, APP_TITLE, tr("Установлена последняя версия лаунчера: v{0}.", VERSION))
            return
        if self.cfg.get("check_launcher_updates", True):
            self._launcher_update = result
            self._render_launcher_update()
        if QMessageBox.question(self, APP_TITLE, tr("Доступна новая версия лаунчера: {0} (установлена v{1}). Открыть страницу обновления?",
                                                    result["version"], VERSION)) == QMessageBox.Yes:
            QDesktopServices.openUrl(QUrl(result["url"]))

    def _render_launcher_update(self):
        info = self._launcher_update if self.cfg.get("check_launcher_updates", True) else None
        self.lbl_launcher_update.setVisible(bool(info))
        if info:
            text = html.escape(tr('Доступна новая версия лаунчера: {0}', info["version"]))
            self.lbl_launcher_update.setText(
                f'<a href="{html.escape(info["url"], quote=True)}" '
                f'style="color:{C["CYAN"]}; text-decoration:underline;">{text}</a>')
            self.lbl_launcher_update.setToolTip(tr('Открыть страницу обновления лаунчера'))

    def _on_bridge(self, tag, result, error):
        if isinstance(tag, tuple) and tag[0] == "model_summary":
            if tag[1] == getattr(self, "_model_seq", None) and tag[2] == self.operations.target:
                self._apply_model_summary(result, error)
            return
        if isinstance(tag, tuple) and tag[0] == "wf_card":
            if tag[1] == getattr(self, "_wf_seq", None) and tag[2] == self.operations.target:
                if error:
                    self._empty_view(tr("Требуется проверка"))
                else:
                    self.wf_view.set_entry(*self.render_entry(*result))
            return
        if isinstance(tag, tuple) and tag[0] == "backup_job":
            return self._on_backup_job(tag[1], result, error)
        if isinstance(tag, tuple) and tag[0] == "platform_job":
            dlg = getattr(self, "_platform_dialog", None)
            return dlg._on_job(tag[1], result, error) if dlg else None
        if isinstance(tag, tuple) and tag[0] == "wf_analyze":
            dlg = getattr(self, "_wf_dialog", None)
            return dlg._on_analyzed(result, error) if dlg is not None and id(dlg) == tag[1] else None
        if isinstance(tag, tuple) and tag[0] == "wf_deps":
            dlg = getattr(self, "_wf_dialog", None)
            return dlg._on_deps_checked(result, error) if dlg is not None and id(dlg) == tag[1] else None
        if isinstance(tag, tuple) and tag[0] == "platform_delete":
            return self._on_platform_deleted(tag[1], error)
        if isinstance(tag, tuple) and tag[0] == "backup_list":
            return self._on_backup_list(tag[1], result, error)
        if isinstance(tag, tuple) and tag[0] == "backup_refresh":
            return self._on_backup_refresh(tag[1], result, error)
        if isinstance(tag, tuple) and tag[0] == "mp_status":
            return self._on_mp_status(tag[1], result, error)
        if isinstance(tag, tuple) and tag[0] == "launcher_update_manual":
            return self._on_manual_update(result, error)
        if tag == "launcher_update":
            self._launcher_update_pending = False
            # A request already in flight may finish after the checkbox is cleared.
            if not self.cfg.get("check_launcher_updates", True):
                return
            if error is not None:
                self.console.system(tr('Не удалось проверить обновление лаунчера: {0}', error))
            else:
                self._launcher_update = result
                self._render_launcher_update()
            return
        if not (isinstance(tag, tuple) and tag[0] == "fetch") or tag[1] != self._fetch_seq:
            return
        self.btn_fetch.setEnabled(True)
        if error is not None:
            self.model_info = None
            self._render_model_info()
            self.lbl_model_info.setText(f'<span style="color:{C["RED"]}">' + html.escape(self._fetch_error(tag[2], error)) + "</span>")
            return
        self.model_info = result
        self._render_model_info()

    def _fetch_error(self, kind, e):
        code = getattr(e, "code", None)
        if code == 401:
            return tr("Нужен токен Hugging Face: модель закрытая (gated) или приватная.") if kind == "hf" \
                else tr("Нужен API-токен Civitai.")
        if code == 403:
            return tr("Нет доступа: открой страницу модели и прими условия использования тем же аккаунтом, что и токен.") \
                if kind == "hf" else tr("Нет доступа: модель требует входа в аккаунт Civitai или раннего доступа.")
        if code == 404:
            return tr("Не найдено. Проверь ссылку.")
        if code == 0:
            return tr("Нет соединения: {0}", e)
        return tr("Ошибка сервера: HTTP {0}", code) if code else tr("Ошибка: {0}", e)

    def _render_model_info(self):
        if not hasattr(self, "tree_files"):
            return
        info = self.model_info
        self.cb_version.blockSignals(True)
        self.cb_version.clear()
        if not info:
            self.lbl_model_info.setText(f'<span style="color:{C["MUTED"]}">' + html.escape(
                tr("Поддерживаются ссылки на репозиторий, папку или файл Hugging Face и страницы моделей Civitai (civitai.com и civitai.red).")) + "</span>")
            self.ver_row.hide()
            self.cb_version.blockSignals(False)
            self.tree_files.clear()
            self._update_dl_summary()
            return
        nfiles = sum(len(v["files"]) for v in info["versions"])
        self.lbl_model_info.setText(f'<b>{html.escape(info["title"])}</b> &nbsp;<span style="color:{C["MUTED"]}">'
                                    f'{html.escape(info["subtitle"])} · ' + html.escape(tr("файлов: {0}", nfiles)) + "</span>")
        for v in info["versions"]:
            self.cb_version.addItem(v["name"], v["id"])
        self.cb_version.setCurrentIndex(info.get("selected", 0))
        self.cb_version.blockSignals(False)
        self.ver_row.setVisible(info["source"] == "civitai" and len(info["versions"]) > 1)
        self._show_version_files()

    def _on_version_changed(self, i):
        if self.model_info and 0 <= i < len(self.model_info["versions"]):
            self.model_info["selected"] = i
            self._show_version_files()

    def _current_files(self):
        if not self.model_info or not self.model_info["versions"]:
            return []
        return self.model_info["versions"][self.model_info.get("selected", 0)]["files"]

    def _show_version_files(self):
        self.tree_files.blockSignals(True)
        self.tree_files.clear()
        for i, f in enumerate(self._current_files()):
            label = f["name"] + (f"   ({f['note']})" if f.get("note") else "")
            it = QTreeWidgetItem([label, fmt_size(f["size"]) if f["size"] else "—"])
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
            it.setCheckState(0, Qt.Checked if f.get("checked") else Qt.Unchecked)
            it.setData(0, Qt.UserRole, i)
            it.setToolTip(0, f["name"])
            self.tree_files.addTopLevelItem(it)
        self.tree_files.blockSignals(False)
        self._filter_files(self.edit_file_filter.text())

    def _filter_files(self, text):
        q = (text or "").strip().lower()
        for i in range(self.tree_files.topLevelItemCount()):
            it = self.tree_files.topLevelItem(i)
            it.setHidden(bool(q) and q not in it.text(0).lower())
        self._update_dl_summary()

    def _check_files(self, on):
        self.tree_files.blockSignals(True)
        for i in range(self.tree_files.topLevelItemCount()):
            it = self.tree_files.topLevelItem(i)
            if not it.isHidden():
                it.setCheckState(0, Qt.Checked if on else Qt.Unchecked)
        self.tree_files.blockSignals(False)
        self._update_dl_summary()

    def _on_common_folder_changed(self, *_):
        path = self.cb_dl_folder.currentData()
        if path and path != "__browse__":
            kind = self.cb_dl_folder.currentData(Qt.UserRole + 1)
            self._set_cfg("dl_last_folder", kind or path)
            self.cb_dl_folder.setToolTip(str(path))
        self._update_dl_summary()

    def _checked_rows(self):
        files = self._current_files()
        out = []
        value = self.cb_dl_folder.currentData()
        for i in range(self.tree_files.topLevelItemCount()):
            it = self.tree_files.topLevelItem(i)
            f = files[it.data(0, Qt.UserRole)]
            f["checked"] = it.checkState(0) == Qt.Checked
            if f["checked"] and value and value != "__browse__":
                out.append((f, Path(value)))
        return out

    def _download_kind(self):
        return self.cb_dl_folder.currentData(Qt.UserRole + 1) or self._last_folder_key() or "checkpoints"

    def _update_dl_summary(self):
        if not hasattr(self, "lbl_space") or not hasattr(self, "btn_download"):
            return
        self._model_seq = getattr(self, "_model_seq", 0) + 1
        seq = self._model_seq
        self.btn_download.setEnabled(False)
        self.lbl_space.setText(tr("Проверяю…"))
        QTimer.singleShot(120, lambda: self._probe_downloads(seq))

    def _probe_downloads(self, seq):
        if seq != self._model_seq or not self.root:
            return
        files = list(self._current_files())
        kind = self._download_kind()
        folder = self.cb_dl_folder.currentData()
        snap = self.api.snapshot()
        auto = self.cb_dl_root.currentData() == "@auto" and self.cb_dl_folder.currentData(Qt.UserRole + 1)

        def work():
            catalog, _ = nd_inspection.context(snap, classes=False) if files else (None, None)
            states = []
            for f in files:
                states.append(catalog.lookup(dict(f, folder=kind)))
            free = resolution.bounded(lambda: disk_free(Path(folder))) if folder and not auto else None
            return states, free, auto
        run_in_thread(self._bridge, ("model_summary", seq, snap.target), work)

    def _apply_model_summary(self, result, error):
        if error:
            self.lbl_space.setText(tr("Требуется проверка"))
            return
        states, free, auto = result
        self.tree_files.blockSignals(True)
        for i, state in enumerate(states):
            item = self.tree_files.topLevelItem(i)
            if item:
                item.setText(2, model_status(state))
                item.setToolTip(2, model_details(state))
                if state["status"] != "missing" and item.data(2, Qt.UserRole) != state["status"]:
                    item.setCheckState(0, Qt.Unchecked)
                item.setData(2, Qt.UserRole, state["status"])
        self.tree_files.blockSignals(False)
        rows = self._checked_rows() if self.model_info else []
        self.btn_download.setEnabled(bool(rows))
        parts = []
        if rows:
            parts.append(tr("Отмечено файлов: {0}, объём: {1}", len(rows), fmt_size(sum(f["size"] for f, _ in rows))))
        if auto:
            parts.append(tr("Авто · по приоритету и свободному месту"))
        elif free and free[0] is not None:
            parts.append(tr("Диск {0}: свободно {1}", free[1], fmt_size(free[0])))
        else:
            parts.append(tr("Свободное место неизвестно"))
        self.lbl_space.setText("<br>".join(map(html.escape, parts)))

    def _plan_models(self, models, manual=False, cli=False):
        if not models:
            return []
        snap = self.api.snapshot()
        queue = [dict(q) for q in self.dl_queue]
        queue.extend(dict(dest=Path(v["filename"]), size=v.get("total_bytes"))
                     for deadline, v in self._browser_reservations.values() if deadline > time.monotonic())
        custom = tuple(self.cfg.get("dl_custom_folders") or [])
        selected = self.cb_dl_root.currentData()
        value = self.cb_dl_folder.currentData()
        automatic = selected == "@auto"
        pin = self.cfg.get("dl_pin") or {}
        manager = self.cfg.get("model_manager_rules") or {}
        roots = list(self.dl_roots)
        target = next((r for r in roots if r["name"] == selected), None)
        once = manual and value and not self.cb_dl_folder.currentData(Qt.UserRole + 1)
        result, problems = [], []

        def work():
            catalog, _ = nd_inspection.context(snap, classes=False)
            planner = resolution.Planner(catalog, queue, custom)
            for m in models:
                state = catalog.lookup(m)
                name, kind = m["name"], m["folder"]
                explicit = m.get("destination") if not manual else None
                if (not manual and (state["pending"] or
                        ((state["status"] != "missing" or state.get("unavailable")) and not explicit))) or not resolution.safe_name(name):
                    problems.append(name)
                    continue
                saved = None
                if explicit:
                    saved = explicit
                elif not automatic:
                    if selected and not target:
                        problems.append(name)
                        continue
                    if manual:
                        saved = value
                    elif pin.get("kind") == kind and pin.get("root") == selected:
                        saved = pin.get("path")
                    elif target:
                        saved = next((p for k, p in target["folders"] if modelpaths.canonical(k) == modelpaths.canonical(kind)), None)
                        if saved is None:
                            problems.append(name)
                            continue
                    else:
                        saved = snap.root / "ComfyUI/models" / kind
                try:
                    rules = manager.get(modelpaths.canonical(kind), []) if isinstance(manager, dict) else []
                    job = planner.choose(m, once=value if once else None, saved=saved, cli=cli,
                                         manager=rules if isinstance(rules, list) else (), overwrite=manual or bool(explicit and m.get("replace")))
                except ValueError:
                    problems.append(name)
                    continue
                job.update(name=Path(name).name, f=m.get("_original", m), size=m["size"] if isinstance(m.get("size"), int) else 0,
                           state=state, exists=catalog.call(job["dest"].exists))
                result.append(job)
        wait = QDialog(self)
        wait.setWindowTitle(tr("Проверяю…"))
        layout = QVBoxLayout(wait)
        layout.addWidget(muted(tr("Проверяю пути и свободное место…")))
        layout.addWidget(button(tr("Отмена"), wait.reject))
        bridge = _Bridge()
        bridge.done.connect(wait.accept)
        success = []

        def plan():
            work()
            success.append(True)
        run_in_thread(bridge, None, plan)
        if wait.exec() != QDialog.Accepted or snap.target != self.operations.target:
            return []
        if not success or problems:
            QMessageBox.warning(self, APP_TITLE, tr("Проверь папку, права записи, свободное место и очередь.") +
                                "\n" + "\n".join(problems[:8]))
            return []
        if any(job["exists"] is None for job in result):
            QMessageBox.warning(self, APP_TITLE, tr("Требуется проверка"))
            return []
        if result:
            box = QMessageBox(self)
            box.setTextFormat(Qt.PlainText)
            box.setWindowTitle(tr("Загрузка моделей"))
            lines = [model_status(j["state"]) + (" · " + tr("Перезаписать") if j["exists"] else "") +
                     "\n" + str(j["dest"]) + ("" if manual else "\n" + j["f"]["url"]) for j in result]
            box.setText("\n".join(lines[:5]))
            if len(lines) > 5:
                box.setDetailedText("\n".join(lines))
            box.setInformativeText(tr("Подтвердить загрузку в указанные папки?"))
            yes = box.addButton(tr("Загрузить"), QMessageBox.YesRole)
            skip = box.addButton(tr("Пропустить"), QMessageBox.NoRole) if manual and any(j["exists"] for j in result) else None
            cancel = box.addButton(tr("Отмена"), QMessageBox.RejectRole)
            box.setDefaultButton(cancel)
            box.exec()
            if skip and box.clickedButton() is skip:
                result = [j for j in result if not j["exists"]]
            elif box.clickedButton() is not yes:
                return []
        for job in result:
            job["overwrite"] = job.pop("exists")
            job.pop("state")
        return result if snap.target == self.operations.target else []

    # ── загрузка моделей: очередь ──
    def start_downloads(self):
        if self._service_busy():
            QMessageBox.information(self, APP_TITLE, tr("Дождись окончания обслуживания через API."))
            return False
        if self._downloads_stopping():
            self.console.system(tr("Завершается остановка загрузки. Повтори через несколько секунд."))
            return
        if not self.root:
            QMessageBox.warning(self, APP_TITLE, tr('Сначала укажи папку сборки ComfyUI в настройках.'))
            return
        rows = self._checked_rows()
        if not rows or not self.model_info:
            QMessageBox.information(self, APP_TITLE, tr("Отметь файлы для загрузки."))
            return
        info = self.model_info
        models = [dict(f, _original=f, folder=self._download_kind()) for f, _ in rows]
        jobs = self._plan_models(models, manual=True, cli=info["source"] == "hf" and self.chk_hf_cli.isChecked())
        if not jobs:
            return
        steps = []
        if info["source"] == "hf" and self.chk_hf_cli.isChecked():   # пакеты нужны только для режима hf CLI
            if not self.has_package("huggingface_hub"):
                steps.append((tr("Установка huggingface_hub"), self.python_exe,
                              ["-s", "-m", "pip", "install", "huggingface_hub"], self.root))
            elif not self.has_package("hf_xet"):
                steps.append((tr("Установка hf_xet (быстрая загрузка с Hugging Face)"), self.python_exe,
                              ["-s", "-m", "pip", "install", "hf_xet"], self.root))
        for j in jobs:
            q = dict(j, status="queued", source=info["source"], info=info)
            q["build_id"] = self.operations.target.build_id
            self.dl_queue.append(q)
            steps += self._dl_steps(q)
        self._render_dl_queue()
        if self.dl_paused:
            self.console.system(tr("В очередь загрузок добавлено файлов: {0}", len(jobs)) + " · " + tr("загрузка на паузе"))
        elif self.dl_tasks.busy:
            self.dl_tasks.extend(steps)
            self.console.system(tr("В очередь загрузок добавлено файлов: {0}", len(jobs)))
        else:
            self.dl_tasks.run(tr("Загрузка моделей ({0})", len(jobs)), steps)
        self.update_controls()

    def _dl_steps(self, q):
        def check():
            if not resolution.bounded(lambda: resolution.still_valid(q)):
                return False
            q["folder"].mkdir(parents=True, exist_ok=True)
            return resolution.bounded(lambda: resolution.still_valid(q))

        def refused():
            q.update(status="error", error=tr("Проверь папку, права записи, свободное место и очередь."))
            self.console.system(q["error"], error=True)
            self._render_dl_queue()

        commands = [lambda: self._dl_begin(q), self._dl_step(q, q["f"], q["info"]), lambda: self._dl_finish(q)]
        return [dict(preflight=check, refused=refused, commands=commands)]

    def _dl_step(self, q, f, info):
        # All direct downloads share one command, script, chunk size and connection count.
        # Only source URL, credentials, optional hash and overwrite policy differ.
        source = info["source"]
        sha = str(f.get("sha256") or "")
        if source in ("browser", "workflow"):
            from urllib.parse import urlsplit
            civ_hosts = {"civitai.red", "www.civitai.red", "civitai.com", "www.civitai.com"}
            hf_hosts = {"huggingface.co", "www.huggingface.co"}
            ms_hosts = {"modelscope.cn", "www.modelscope.cn"}
            def host_token(host):
                if host in civ_hosts:
                    return self.edit_civ_token.text().strip()
                if host in hf_hosts:
                    return self.edit_hf_token.text().strip()
                return ""
            original = f.get("original_url", "")
            parsed = urlsplit(original)
            original_host = parsed.hostname
            # Prefer the actual download endpoint used by manual downloads, not a cached CDN URL.
            is_endpoint = ((original_host in civ_hosts and parsed.path.startswith("/api/download/models/")) or
                           (original_host in hf_hosts and "/resolve/" in parsed.path) or
                           (original_host in ms_hosts and ("/resolve/" in parsed.path or
                            (parsed.path.startswith("/api/v1/models/") and parsed.path.endswith("/repo")))))
            url = original if is_endpoint else f["url"]
            env = {"ND_DL_TOKEN": host_token(urlsplit(url).hostname)}
            if source == "browser" or not q.get("overwrite"):
                env["ND_DL_NO_OVERWRITE"] = "1"
            if original_host in civ_hosts | hf_hosts | ms_hosts and original != url:
                env.update(ND_DL_REFRESH_URL=original, ND_DL_REFRESH_TOKEN=host_token(original_host))
            if is_endpoint and f["url"] != original:
                env["ND_DL_FALLBACK_URL"] = f["url"]
            label = "Browser" if source == "browser" else tr("Воркфлоу")
        elif source == "hf" and self.chk_hf_cli.isChecked():
            return self._dl_step_hf_cli(q, f, info)
        elif source == "hf":
            env = {"ND_DL_TOKEN": self.edit_hf_token.text().strip()}
            url = hf_resolve_url(info["repo"], f["hf_path"], info["revision"], info["repo_type"])
            label = "Hugging Face"
        else:
            env = {"ND_DL_TOKEN": self.edit_civ_token.text().strip()}
            url, label = f["url"], "Civitai"
        q["via"] = "direct"
        if not q.get("overwrite"):
            env["ND_DL_NO_OVERWRITE"] = "1"
        return (f"{label} · {q['name']}", self.python_exe,
                ["-s", "-c", FAST_DL_SCRIPT, url, str(q["dest"]), str(self.spin_conn.value()), sha],
                q["folder"], env)

    def _dl_step_hf_cli(self, q, f, info):
        """Загрузка через официальный hf CLI (Xet). Временная папка в папке назначения, в конце файл переносится."""
        stage = q.get("stage") or q["folder"] / f".nd_hf_{abs(hash((str(q['dest']), time.time()))) % 10 ** 8}"
        q["via"], q["stage"], q["hf_path"] = "cli", stage, f["hf_path"]
        args = ["-s", "-c", HF_CLI_SHIM, "download", info["repo"], f["hf_path"], "--local-dir", str(stage)]
        if info["revision"] and info["revision"] != "main":
            args += ["--revision", info["revision"]]
        if info["repo_type"] == "dataset":
            args += ["--repo-type", "dataset"]
        # Вывод hf идёт в канал, а не в терминал, поэтому без этих переменных он прячет прогресс:
        # TQDM_POSITION=-1 и HF_HUB_DISABLE_PROGRESS_BARS=0 включают полосы принудительно.
        # HF_XET_CHUNK_CACHE_SIZE_BYTES=0 — без кэша кусков Xet (иначе до 10 ГБ данных в .hf_home).
        env = {"HF_HUB_DISABLE_TELEMETRY": "1", "HF_HUB_DISABLE_SYMLINKS_WARNING": "1",
               "HF_HUB_DOWNLOAD_TIMEOUT": "60", "HF_HOME": str(self.root / ".hf_home"),
               "HF_HUB_DISABLE_PROGRESS_BARS": "0", "TQDM_POSITION": "-1", "TQDM_MININTERVAL": "1",
               "HF_XET_CHUNK_CACHE_SIZE_BYTES": "0", "PYTHONUNBUFFERED": "1", "COLUMNS": "160"}
        tok = self.edit_hf_token.text().strip()
        if tok:
            env["HF_TOKEN"] = tok
        return (f"hf download · {q['name']}", self.python_exe, args, q["folder"], env)

    def _dl_begin(self, q):
        self._dl_cancelled = False
        q["status"] = "work"
        q["speed_text"] = "—"
        self._dl_output_buf = ""
        self.dl_current = q
        if hasattr(self, "dl_bar"):
            self.dl_bar.setValue(0)
            self.lbl_dl.setText(q["name"])
        q["t0"], q["poll_hist"] = time.time(), []
        if q.get("via") == "cli" and q["status"] == "work":
            self._dl_poll.start()
        self._render_dl_queue()
        return None

    def _poll_hf_progress(self):
        """Если hf не печатает прогресс, считаем его сами по размеру файлов во временной папке загрузки."""
        q = self.dl_current
        if not q or q.get("via") != "cli" or q.get("status") != "work" or not q.get("stage"):
            self._dl_poll.stop()
            return
        now = time.time()
        got = 0
        try:
            for f in Path(q["stage"]).rglob("*"):
                if f.is_file() and f.suffix != ".lock":
                    got += f.stat().st_size
        except OSError:
            return
        hist = [h for h in (q.get("poll_hist") or []) if now - h[0] <= 8] + [(now, got)]
        q["poll_hist"] = hist
        speed = (got - hist[0][1]) / max(1e-3, now - hist[0][0]) if len(hist) > 1 else 0
        if q.get("size"):
            self.dl_bar.setValue(min(100, int(got * 100 / q["size"])))
        q["progress_text"] = f"{fmt_size(got)} / {fmt_size(q['size']) if q.get('size') else '?'}"
        q["speed_text"] = fmt_size(max(0, speed)) + tr("/с")
        self._update_dl_metrics(q)
        self.lbl_dl.setText(q["name"])

    DL_ERRORS = {10: "Файл назначения уже существует; перезапись отменена.", 3: "Нет доступа: нужен API-токен Civitai или модель требует входа в аккаунт.",
                 4: "Файл не найден на сервере.", 5: "Ошибка сервера.", 6: "Ошибка сети — загрузка прервана.",
                 7: "Файл скачался не полностью.", 11: "Сервер временно ограничил загрузки (слишком много запросов). Подожди несколько минут и запусти загрузку снова.", 8: "Контрольная сумма не совпала: файл повреждён и удалён, попробуй скачать ещё раз.", 9: "Не установлен huggingface_hub.", -1: "Не удалось запустить загрузку."}

    def _dl_finish(self, q):
        self._dl_poll.stop()
        code = self.dl_tasks.last_code
        ok = False
        if q["status"] == "error":
            pass
        elif q.get("via") == "cli":
            staged = q["stage"] / q["hf_path"]
            if code == 0 and staged.is_file() and q.get("size") and staged.stat().st_size != q["size"]:
                q["error"] = tr("Файл скачался не полностью.") + f" ({fmt_size(staged.stat().st_size)} / {fmt_size(q['size'])})"
            elif code == 0 and staged.is_file():
                try:
                    os.replace(staged, q["dest"])
                    ok = True
                except OSError as e:
                    q["error"] = str(e)
            shutil.rmtree(q["stage"], ignore_errors=True)
        else:
            ok = code == 0 and q["dest"].is_file()
        if ok:
            q["status"] = "done"
            try:
                got = q["dest"].stat().st_size
            except OSError:
                got = 0
            q["progress_text"] = f"{fmt_size(got)} / {fmt_size(got)}"
            self.console.system(tr("Скачано: {0}", f"{q['dest']} ({fmt_size(got)})"))
        else:
            q["status"] = "error"
            q.setdefault("error", tr(self.DL_ERRORS.get(code, "Ошибка загрузки (код {0})."), code))
            if q["source"] == "hf" and code == 3:
                q["error"] = tr("Нет доступа к файлу на Hugging Face: укажи токен, а для закрытых (gated) моделей прими условия на странице модели.")
            if q.get("via") == "cli" and code == 1:
                q["error"] = tr("Hugging Face вернул ошибку — проверь токен и доступ к модели (подробности в консоли).")
            if code == 3 and q["source"] == "browser":
                q["error"] = tr("Нет доступа: ссылка из браузера устарела, а API-токен Civitai не указан или не подошёл. Укажи токен на вкладке «Загрузка моделей» или запусти загрузку в браузере заново.")
            # Скачанное оставляем при любой ошибке связи или доступа: после повтора (или с токеном) загрузка продолжится.
            if code in (3, 5, 6, 11) and Path(str(q["dest"]) + ".ndpart.json").exists():
                q["error"] += " " + tr("Скачанное сохранено: нажми «Скачать отмеченные» ещё раз, и загрузка продолжится с того же места.")
                self.console.system(f"{q['name']}: {q['error']}", error=True)
            else:
                self.console.system(f"{q['name']}: {q['error']}", error=True)
                self._cleanup_partial(q)
        self.dl_current = None
        self._render_dl_queue()
        return None

    def _downloads_stopping(self):
        jobs = getattr(self, "_dl_cleanup_jobs", [])
        self._dl_cleanup_jobs = [event for event in jobs if not event.is_set()]
        return bool(self._dl_cleanup_jobs) or bool(getattr(self, "_dl_stopping", False))

    def _cleanup_partial(self, q, attempt=0):
        import threading
        completed = threading.Event()
        if not hasattr(self, "_dl_cleanup_jobs"):
            self._dl_cleanup_jobs = []
        self._dl_cleanup_jobs.append(completed)
        dest, stage = str(q["dest"]), q.get("stage")
        def cleanup():
            try:
                for _ in range(11):
                    left = False
                    for suffix in (".ndpart", ".ndpart.json", ".ndpart.json.tmp"):
                        try:
                            Path(dest + suffix).unlink(missing_ok=True)
                        except OSError:
                            left = True
                    if stage:
                        shutil.rmtree(stage, ignore_errors=True)
                        left = left or Path(stage).exists()
                    if not left:
                        return
                    time.sleep(0.5)
            finally:
                completed.set()
        threading.Thread(target=cleanup, daemon=True).start()

    def cancel_downloads(self):
        if not self.dl_tasks.busy and not self.dl_paused:
            return
        self._dl_poll.stop()
        self.dl_paused = False
        self._dl_cancelled = True
        self._dl_stopping = self.dl_tasks.busy
        self.dl_tasks.kill()
        for q in self.dl_queue:
            if q["status"] in ("queued", "work", "paused"):
                if q["status"] in ("work", "paused"):
                    proc = self.dl_tasks.proc
                    if proc and proc.state() != QProcess.NotRunning:
                        proc.finished.connect(lambda _code, _status, q=q: self._cleanup_partial(q))
                    else:
                        self._cleanup_partial(q)
                q["status"] = "cancelled"
        self.dl_current = None
        self.dl_bar.reset()
        self.dl_bar.hide()
        self.lbl_dl.clear()
        self.console.system(tr("Загрузка отменена."))
        self._render_dl_queue()
        self.update_controls()

    def toggle_pause_downloads(self):
        if self.dl_paused:
            self.resume_downloads()
        else:
            self.pause_downloads()

    def pause_downloads(self, quiet=False):
        """Останавливает загрузку, но оставляет скачанное (.ndpart + .ndpart.json) для докачки."""
        if not self.dl_tasks.busy:
            return
        self.dl_paused = True
        self._dl_poll.stop()
        self._dl_stopping = self.dl_tasks.busy
        self.dl_tasks.kill()
        for q in self.dl_queue:
            if q["status"] == "work":
                q["status"] = "paused"
        self.dl_current = None
        if not quiet:
            self.console.system(tr("Загрузка на паузе. Скачанное сохранено."))
            self.lbl_dl.setText(tr("На паузе"))
        self._render_dl_queue()
        self.update_controls()

    def resume_downloads(self):
        if self._service_busy():
            QMessageBox.information(self, APP_TITLE, tr("Дождись окончания обслуживания через API."))
            return False
        if self._downloads_stopping() or self.dl_tasks.busy:
            return
        steps = []
        for q in self.dl_queue:
            if q["status"] in ("paused", "queued"):
                q["status"] = "queued"
                steps += self._dl_steps(q)
        self.dl_paused = False
        if steps:
            self.dl_tasks.run(tr("Загрузка моделей ({0})", len(steps) // 3), steps)
        self._render_dl_queue()
        self.update_controls()

    def _clear_dl_queue(self):
        self.dl_queue = [q for q in self.dl_queue if q["status"] in ("queued", "work", "paused")]
        self._render_dl_queue()

    def _on_dl_output(self, text):
        self.console.feed(text, "dl")
        if not hasattr(self, "dl_bar") or not self.dl_current:
            return
        if self.dl_current.get("via") == "cli":   # прогресс считает _poll_hf_progress, иначе строка мигает
            return
        # Keep incomplete output across QProcess reads (a chunk can end in the
        # middle of the byte count or speed). Only consume complete progress records.
        buf = getattr(self, "_dl_output_buf", "") + ANSI_RE.sub("", text)
        pattern = r"(\d{1,3})%\|[^|]*\|\s*([\d.]+\s*[KMGT]?B)\s*/\s*([\d.]+\s*[KMGT]?B|\?)\s*\[([\d.]+\s*[KMGT]?B)/s\]"
        matches = list(re.finditer(pattern, buf))
        if matches:
            last = matches[-1]
            pct, got, total, speed = last.groups()
            self.dl_bar.setValue(min(100, int(pct)))
            q = self.dl_current
            q["progress_text"] = f"{got} / {total}"
            q["speed_text"] = speed + tr("/с")
            self._update_dl_metrics(q)
            self.lbl_dl.setText(q["name"])
            buf = buf[last.end():]
        self._dl_output_buf = buf[-16384:]

    def _on_dl_finished(self, title, errors):
        self._dl_stopping = False
        if self.dl_paused:   # процесс остановлен кнопкой «Пауза», итог не подводим
            self._render_dl_queue()
            self.update_controls()
            return
        if getattr(self, "_dl_cancelled", False):
            self.dl_bar.reset()
            self.dl_bar.hide()
            self.lbl_dl.clear()
            self._render_dl_queue()
            self.update_controls()
            return
        done = sum(1 for q in self.dl_queue if q["status"] == "done")
        failed = sum(1 for q in self.dl_queue if q["status"] == "error")
        self.console.system(tr("{0}: скачано {1}, с ошибкой {2}", title, done, failed), error=bool(failed))
        if hasattr(self, "lbl_dl"):
            self.lbl_dl.setText(tr("Готово") if not failed else tr("Есть ошибки — подробности в консоли"))
            self.dl_bar.setValue(100 if not failed else self.dl_bar.value())
        self._render_dl_queue()
        self._update_dl_summary()
        self.update_controls()

    def _update_dl_metrics(self, q):
        item = q.get("_item")
        if item is None:
            return
        progress = q.get("progress_text") or f"{fmt_size(0)} / {fmt_size(q['size']) if q.get('size') else '?'}"
        speed = q.get("speed_text", "—") if q["status"] == "work" else "—"
        item.setText(3, progress)
        item.setText(4, speed)
        item.setToolTip(3, progress)
        item.setToolTip(4, speed)

    def _render_dl_queue(self):
        if not hasattr(self, "tree_dl"):
            return
        names = {"queued": (tr("в очереди"), C["MUTED"]), "work": (tr("скачивается…"), C["CYAN"]),
                 "done": (tr("✓ готово"), C["GREEN"]), "error": (tr("✗ ошибка"), C["RED"]),
                 "cancelled": (tr("отменено"), C["YELLOW"]), "paused": (tr("на паузе"), C["YELLOW"])}
        self.tree_dl.clear()
        for q in self.dl_queue:
            label, color = names[q["status"]]
            folder = q["folder"]
            try:
                where = "models\\" + folder.resolve().relative_to((self.comfy / "models").resolve()).as_posix().replace("/", "\\")
            except Exception:
                where = str(folder)
            it = QTreeWidgetItem([q["name"], where, label, "", ""])
            q["_item"] = it
            self._update_dl_metrics(q)
            it.setForeground(2, QColor(color))
            it.setData(0, Qt.UserRole, str(q["dest"]) if q["status"] == "done" else str(folder))
            if q.get("error"):
                it.setToolTip(2, q["error"])
            self.tree_dl.addTopLevelItem(it)
        busy = self.dl_tasks.busy
        self.btn_dl_cancel.setEnabled(busy or self.dl_paused)
        self.btn_dl_pause.setEnabled(busy or self.dl_paused)
        kind = "play" if self.dl_paused else "pause"
        if getattr(self, "_dl_pause_icon", None) != kind:   # иконку перерисовываем только при смене состояния
            ic = QIcon()
            ic.addPixmap(draw_icon(kind, 14, C["TEXT"]), QIcon.Normal)
            ic.addPixmap(draw_icon(kind, 14, C["DIS_TEXT"]), QIcon.Disabled)
            self.btn_dl_pause.setIcon(ic)
            self._dl_pause_icon = kind
        self.btn_dl_pause.setText(tr("Продолжить") if self.dl_paused else tr("Пауза"))
        show_progress = self.dl_paused or any(q["status"] in ("work", "paused", "done", "error") for q in self.dl_queue)
        self.dl_bar.setVisible(show_progress and not getattr(self, "_dl_cancelled", False))

    # ── страница: перенос ──
    def _page_transfer(self):
        page, lay = self._new_page(tr('Перенос'), tr('Перенеси настройки, модели, кастом-ноды и папки Input / Output из другой сборки ComfyUI.'))

        sp, spl = panel(tr('Откуда переносим'))
        row = QHBoxLayout()
        self.edit_src = QLineEdit(self.cfg.get("transfer_source", ""))
        self.edit_src.setPlaceholderText(tr('Корень другой портативной сборки или её папка ComfyUI'))
        self.edit_src.returnPressed.connect(self.scan_source)
        row.addWidget(self.edit_src, 1)
        row.addWidget(button(tr('Обзор…'), self.browse_source))
        row.addWidget(button(tr('Сканировать'), self.scan_source))
        spl.addLayout(row)
        self.lbl_src = muted(tr('Укажи папку другой сборки и нажми «Сканировать».'))
        spl.addWidget(self.lbl_src)
        lay.addWidget(sp)

        wp, wpl = panel(tr('Что перенести'))
        wp.setMinimumWidth(300)
        wp.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)
        self.chk_t_settings = QCheckBox(tr('Настройки и Manager (папка user)').replace("&", "&&"))
        self.chk_t_settings.setToolTip(tr('Всё из ComfyUI/user, кроме воркфлоу: настройки интерфейса, горячие клавиши, конфиг Manager.'))
        self.chk_t_workflows = QCheckBox(tr('Воркфлоу пользователя'))
        self.chk_t_workflows.setToolTip("ComfyUI/user/default/workflows")
        self.chk_t_models = QCheckBox(tr('Модели (папка models)'))
        self.cb_models_mode = QComboBox()
        for text, data in [(tr('Копировать'), "copy"), (tr("Жёсткие ссылки (мгновенно)"), "hardlink"),
                           (tr('Переместить'), "move"), (tr('Подключить без копирования'), "link")]:
            self.cb_models_mode.addItem(text, data)
        self.cb_models_mode.setToolTip(tr("«Жёсткие ссылки» — если обе сборки на одном диске: перенос мгновенный и не занимает места,\n"
                                          "старую сборку потом можно удалить. На другом диске лаунчер просто скопирует файлы.") + "\n\n" +
                                       tr('«Подключить» добавляет папку моделей другой сборки в extra_model_paths.yaml —\nComfyUI будет видеть модели, а место на диске не тратится.'))
        self._compact_combo(self.cb_models_mode, 12)
        self.cb_models_mode.setCurrentIndex(max(0, self.cb_models_mode.findData(self.cfg.get("transfer_models_mode", "copy"))))
        self.cb_models_mode.currentIndexChanged.connect(lambda _: self._set_cfg("transfer_models_mode", self.cb_models_mode.currentData()))
        self.chk_t_input = QCheckBox(tr('Папка Input'))
        self.chk_t_output = QCheckBox(tr('Папка Output'))
        self.chk_t_yaml = QCheckBox(tr("Файл extra_model_paths.yaml"))
        self.chk_t_yaml.setToolTip(tr("Дополнительные папки моделей из старой сборки. Относительные пути пересчитываются, "
                                      "а если файл в новой сборке уже есть — недостающие секции дописываются в него."))
        self.cb_input_mode = self._file_mode_combo("transfer_input_mode")
        self.cb_output_mode = self._file_mode_combo("transfer_output_mode")
        for w in (self.chk_t_settings, self.chk_t_workflows, self.chk_t_models):
            wpl.addWidget(w)
        mrow = QHBoxLayout()
        mrow.addSpacing(28)
        mrow.addWidget(self.cb_models_mode, 1)
        wpl.addLayout(mrow)
        for chk, cb in ((self.chk_t_input, self.cb_input_mode), (self.chk_t_output, self.cb_output_mode)):
            wpl.addWidget(chk)
            r = QHBoxLayout()
            r.addSpacing(28)
            r.addWidget(cb, 1)
            wpl.addLayout(r)
        wpl.addWidget(self.chk_t_yaml)
        wpl.addSpacing(6)
        wpl.addWidget(muted(tr('Если файл уже есть в текущей сборке:'), False))
        self.cb_policy = QComboBox()
        for text, data in [(tr('Пропускать'), "skip"), (tr('Заменять, если новее'), "newer"), (tr('Заменять всегда'), "replace")]:
            self.cb_policy.addItem(text, data)
        self._compact_combo(self.cb_policy, 12)
        self.cb_policy.setCurrentIndex(max(0, self.cb_policy.findData(self.cfg.get("transfer_policy", "skip"))))
        self.cb_policy.currentIndexChanged.connect(lambda _: self._set_cfg("transfer_policy", self.cb_policy.currentData()))
        wpl.addWidget(self.cb_policy)
        self.chk_gentle = QCheckBox(tr("Бережный режим"))
        self.chk_gentle.setToolTip(tr("Копирование с фоновым приоритетом диска и скоростью до 250 МБ/с:\n"
                                      "компьютер не подвисает, но перенос идёт дольше."))
        self.chk_gentle.setChecked(bool(self.cfg.get("transfer_gentle", True)))
        self.chk_gentle.toggled.connect(lambda v: self._set_cfg("transfer_gentle", v))
        wpl.addWidget(self.chk_gentle)
        wpl.addStretch()
        wpl.addWidget(button(tr('⇄  Перенести выбранное'), self.transfer_selected_items))

        npnl, npl = panel(tr('Кастом-ноды'))
        self.lbl_src_nodes = muted(tr('Ноды появятся после сканирования. Недостающие подсвечиваются и отмечаются автоматически.'))
        npl.addWidget(self.lbl_src_nodes)
        self.tree_src = QTreeWidget()
        self.tree_src.setHeaderLabels([tr('Нода'), tr('В текущей сборке'), "requirements"])
        self.tree_src.setRootIsDecorated(False)
        self.tree_src.setAlternatingRowColors(True)
        self.tree_src.setMinimumHeight(220)
        columns(self, self.tree_src, "transfer", [152, 172, 133], (0,))
        self.tree_src.itemChanged.connect(lambda *_: self._update_src_nodes_label())
        adjustable(self, npl, "transfer", self.tree_src, 1)
        r1 = QHBoxLayout()
        r1.setSpacing(8)
        r1.addWidget(muted(tr('Отметить:'), False))
        r1.addWidget(button(tr('Недостающие'), lambda: self._mark_src_nodes("missing")))
        r1.addWidget(button(tr('Все'), lambda: self._mark_src_nodes("all")))
        r1.addWidget(button(tr('Снять'), lambda: self._mark_src_nodes("none")))
        r1.addStretch()
        npl.addLayout(r1)
        r2 = QHBoxLayout()
        r2.setSpacing(8)
        r2.addWidget(button(tr('⇄  Перенести недостающие'), lambda: self.transfer_nodes(only_missing=True)))
        r2.addWidget(button(tr('⇄  Перенести отмеченные'), lambda: self.transfer_nodes(only_missing=False)))
        r2.addStretch()
        npl.addLayout(r2)
        self.chk_t_deps = QCheckBox(tr('После переноса поставить зависимости нод'))
        self.chk_t_deps.setToolTip(tr('pip install -r requirements.txt для каждой перенесённой ноды'))
        self.chk_t_deps.setChecked(bool(self.cfg.get("transfer_node_deps", True)))
        self.chk_t_deps.toggled.connect(lambda v: self._set_cfg("transfer_node_deps", v))
        npl.addWidget(self.chk_t_deps)
        npl.addStretch()
        lay.addWidget(panes(self, "transfer", wp, npnl, [338, 650], Qt.Horizontal, form=True), 1)

        self.xfer_panel, xl = panel()
        xrow = QHBoxLayout()
        self.xfer_bar = QProgressBar()
        self.xfer_bar.setRange(0, 100)
        self.xfer_bar.setTextVisible(False)
        self.xfer_bar.setFixedWidth(260)
        self.lbl_xfer = QLabel("")
        self.lbl_xfer.setObjectName("Mono")
        self.lbl_xfer.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)  # длинный текст не раздвигает окно
        xrow.addWidget(self.xfer_bar)
        xrow.addWidget(self.lbl_xfer, 1)
        xrow.addWidget(button(tr('Отмена'), self.cancel_transfer, "Danger"))
        xl.addLayout(xrow)
        self.xfer_panel.hide()
        lay.addWidget(self.xfer_panel)
        lay.addStretch()
        return page

    # ── страница: папки ──
    def _page_folders(self):
        page, lay = self._new_page(tr('Папки и ссылки'), tr('Быстрый доступ к моделям, нодам и результатам генераций.'))
        grid = QGridLayout()
        grid.setSpacing(12)
        self.folder_cards = []
        cols = 3
        items = [("folder", t, r) for t, r in FOLDERS] + [("file", "extra_model_paths.yaml", "ComfyUI/extra_model_paths.yaml")]
        for i, (kind, title, rel) in enumerate(items):
            c = Card(kind, tr(title), rel.replace("/", "\\"))
            c.clicked.connect(lambda _=False, r=rel: self.open_rel(r))
            grid.addWidget(c, i // cols, i % cols)
            self.folder_cards.append(c)
        for c in range(cols):
            grid.setColumnStretch(c, 1)
        lay.addLayout(grid)

        lp, self.links_layout = panel(tr('{0} · ресурсы', BRAND_NAME))
        self.links_grid = QGridLayout()
        self.links_grid.setSpacing(10)
        self.links_layout.addLayout(self.links_grid)
        lay.addWidget(lp)
        self.rebuild_links()
        lay.addStretch()
        return page

    # ── страница: пути к моделям ──
    # Логика — в nd_modelpaths.py; здесь только интерфейс. Файл — ComfyUI/extra_model_paths.yaml.
    def _page_modelpaths(self):
        page, lay = self._new_page(tr("Пути к моделям"), tr("Подключи модели из других сборок и папок без копирования. Лаунчер ведёт ComfyUI/extra_model_paths.yaml и при необходимости создаёт ссылки на папки. ComfyUI увидит изменения после перезапуска."))
        if not hasattr(self, "_mp_sections"):
            self._mp_sections, self._mp_status, self._mp_seq = [], {}, 0
        self._mp_edit = None

        sp, spl = panel(tr("Подключённые источники — записи в extra_model_paths.yaml"))
        self.tree_mp = QTreeWidget()
        self.tree_mp.setHeaderLabels([tr("Название"), tr("Папка"), tr("Что подключено"), tr("Статус")])
        self.tree_mp.setRootIsDecorated(False)
        self.tree_mp.setAlternatingRowColors(True)
        self.tree_mp.setMinimumHeight(150)
        columns(self, self.tree_mp, "paths.sources", [165, 190, 165, 148], (1, 2))
        self.tree_mp.itemSelectionChanged.connect(self._mp_update_buttons)
        self.tree_mp.itemDoubleClicked.connect(lambda *_: self._mp_edit_selected())
        adjustable(self, spl, "paths.sources", self.tree_mp, 1)
        row = QHBoxLayout()
        row.addWidget(button(tr("＋ Другая сборка ComfyUI…"), lambda: self._mp_add(True), "Accent"))
        row.addWidget(button(tr("＋ Папка с моделями…"), lambda: self._mp_add(False)))
        self.btn_mp_edit = button(tr("Изменить"), self._mp_edit_selected)
        self.btn_mp_toggle = button(tr("Выключить"), self._mp_toggle)
        self.btn_mp_delete = button(tr("Удалить"), self._mp_delete, "Danger")
        for b in (self.btn_mp_edit, self.btn_mp_toggle, self.btn_mp_delete):
            row.addWidget(b)
        row.addStretch()
        row.addWidget(button(tr("↻  Проверить"), self._mp_refresh))
        row.addWidget(button(tr("Открыть yaml"), self._mp_open_yaml))
        spl.addLayout(row)
        lay.addWidget(sp, 3)

        self.mp_editor, el = panel()
        self.lbl_mp_editor = QLabel()
        self.lbl_mp_editor.setObjectName("PanelTitle")
        el.addWidget(self.lbl_mp_editor)
        g = QGridLayout()
        g.setHorizontalSpacing(12)
        g.addWidget(muted(tr("Название"), False), 0, 0)
        self.edit_mp_title = QLineEdit()
        self.edit_mp_title.textChanged.connect(self._mp_preview)
        g.addWidget(self.edit_mp_title, 0, 1, 1, 2)
        g.addWidget(muted(tr("Папка"), False), 1, 0)
        self.edit_mp_base = QLineEdit()
        self.edit_mp_base.setReadOnly(True)
        g.addWidget(self.edit_mp_base, 1, 1)
        g.addWidget(button(tr("Обзор…"), self._mp_browse_base), 1, 2)
        g.setColumnStretch(1, 1)
        el.addLayout(g)
        self.lbl_mp_detect = muted("", True)
        el.addWidget(self.lbl_mp_detect)
        self.tree_mp_types = QTreeWidget()
        self.tree_mp_types.setHeaderLabels([tr("Тип моделей"), tr("Подпапка"), tr("Файлов"), tr("Как подключить")])
        self.tree_mp_types.setRootIsDecorated(False)
        self.tree_mp_types.setMinimumHeight(220)
        columns(self, self.tree_mp_types, "paths.types", [125, 115, 80, 145], (0, 1))
        self.tree_mp_types.itemChanged.connect(lambda *_: self._mp_preview())
        adjustable(self, el, "paths.types", self.tree_mp_types, 1)
        el.addWidget(muted(tr("Тип — имя папки моделей в ComfyUI (loras, LLM, TTS, sam3…); дважды щёлкни, чтобы переименовать. «Ссылка» нужна нодам, которые ищут модели только в ComfyUI\\models и не читают yaml."), True))
        trow = QHBoxLayout()
        trow.addWidget(button(tr("＋ Тип вручную…"), self._mp_add_type))
        trow.addStretch()
        el.addLayout(trow)
        self.chk_mp_default = QCheckBox(tr("Основная папка для загрузок (is_default) — сюда сохраняются новые модели"))
        self.chk_mp_default.toggled.connect(lambda *_: self._mp_preview())
        el.addWidget(self.chk_mp_default)
        srow = QHBoxLayout()
        srow.addWidget(button(tr("Сохранить"), self._mp_save, "Accent"))
        srow.addWidget(button(tr("Отмена"), self._mp_close_editor))
        srow.addStretch()
        el.addLayout(srow)
        el.addStretch()
        self.mp_editor.setVisible(False)
        right_panel = QWidget()
        right = QVBoxLayout(right_panel)
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(14)
        op, opl = panel(tr("Где ComfyUI будет искать модели"))
        self.tree_mp_order = QTreeWidget()
        self.tree_mp_order.setHeaderLabels([tr("Тип / папка"), tr("Откуда")])
        self.tree_mp_order.setMinimumHeight(220)
        columns(self, self.tree_mp_order, "paths.order", [160, 155], (0,))
        adjustable(self, opl, "paths.order", self.tree_mp_order, 1)
        opl.addWidget(muted(tr("Если одинаковый файл есть в нескольких папках, ComfyUI берёт первый по списку."), True))
        right.addWidget(op, 1)
        yp, ypl = panel()
        self.btn_mp_yaml = button("▸  " + tr("Предпросмотр extra_model_paths.yaml"))
        self.btn_mp_yaml.setObjectName("Collapse")
        self.btn_mp_yaml.setCheckable(True)
        ypl.addWidget(self.btn_mp_yaml)
        self.edit_mp_yaml = QPlainTextEdit()
        self.edit_mp_yaml.setReadOnly(True)
        self.edit_mp_yaml.setObjectName("Mono")
        self.edit_mp_yaml.setMinimumHeight(220)
        self.edit_mp_yaml.setVisible(False)
        yaml_grip = adjustable(self, ypl, "paths.yaml", self.edit_mp_yaml)
        yaml_grip.hide()
        self.btn_mp_yaml.toggled.connect(yaml_grip.setVisible)
        self.btn_mp_yaml.toggled.connect(lambda on: (self.edit_mp_yaml.setVisible(on),
                                                     self.btn_mp_yaml.setText(("▾  " if on else "▸  ") + tr("Предпросмотр extra_model_paths.yaml"))))
        ypl.addWidget(muted(tr("Перед записью сохраняется копия extra_model_paths.yaml.bak. Секции, написанные вручную, не меняются, пока ты их не изменишь здесь."), True))
        right.addWidget(yp)
        right.addStretch()
        lay.addWidget(panes(self, "paths", self.mp_editor, right_panel, [530, 430], Qt.Horizontal, form=True), 4)

        lp, lpl = panel(tr("Ссылки на папки — для нод, которые ищут модели только в ComfyUI\\models"))
        self.tree_mp_links = QTreeWidget()
        self.tree_mp_links.setHeaderLabels([tr("Ссылка в сборке"), tr("Куда ведёт"), tr("Статус")])
        self.tree_mp_links.setRootIsDecorated(False)
        self.tree_mp_links.setAlternatingRowColors(True)
        self.tree_mp_links.setMinimumHeight(110)
        columns(self, self.tree_mp_links, "paths.links", [198, 192, 150], (0, 1))
        adjustable(self, lpl, "paths.links", self.tree_mp_links, 1)
        lrow = QHBoxLayout()
        lrow.addWidget(button(tr("＋ Создать ссылку…"), self._mp_new_link))
        lrow.addWidget(button(tr("Удалить ссылку"), self._mp_delete_link, "Danger"))
        lrow.addWidget(muted(tr("Удаляется только ссылка — файлы в исходной папке остаются. Ссылки работают без прав администратора на локальных дисках."), True), 1)
        lpl.addLayout(lrow)
        lpl.addStretch()
        lay.addWidget(lp, 2)

        nrow = QHBoxLayout()
        self.lbl_mp_restart = QLabel(tr("● ComfyUI запущен — изменения вступят в силу после перезапуска"))
        self.lbl_mp_restart.setStyleSheet(f"color: {C['PINK']};")
        self.btn_mp_restart = button(tr("Перезапустить ComfyUI"), self.restart_comfy)
        nrow.addWidget(self.lbl_mp_restart)
        nrow.addWidget(self.btn_mp_restart)
        nrow.addStretch()
        lay.addLayout(nrow)
        lay.addStretch(1)
        self._mp_render()
        return page

    @property
    def _mp_yaml(self):
        return self.comfy / "extra_model_paths.yaml"

    def _mp_text(self):
        try:
            return self._mp_yaml.read_text(encoding="utf-8", errors="replace") if self._mp_yaml.is_file() else ""
        except OSError:
            return ""

    def _mp_refresh(self):
        """Перечитать yaml и ссылки; наличие папок и число файлов — в фоне."""
        if not self.root:
            return
        sections = modelpaths.parse(self._mp_text(), str(self.comfy))
        self._mp_sections = sections
        self._mp_status = {}
        self._mp_live = {}
        self._mp_links = []
        self._mp_pending_restart = False
        self._mp_seq += 1
        seq = self._mp_seq
        self._mp_render()
        snap = self.api.snapshot()

        def work():
            catalog, _ = nd_inspection.context(snap, classes=False)
            checks = {}
            for s in sections:
                if s["enabled"]:
                    checks[s["key"]] = catalog.call(lambda item=s: modelpaths.section_status(item)) or (
                        [(k, p, False, 0) for k, p in modelpaths.entry_paths(s)], False)
            links = catalog.call(lambda: modelpaths.list_links(snap.root / "ComfyUI")) or []
            return checks, dict(catalog.live), catalog.pending, links
        run_in_thread(self._bridge, ("mp_status", seq), work)

    def _on_mp_status(self, seq, result, error):
        if seq != self._mp_seq or error is not None:
            return
        self._mp_status, self._mp_live, self._mp_pending_restart, self._mp_links = result
        self._mp_render()

    def _mp_render(self):
        if not hasattr(self, "tree_mp"):
            return
        keep = self._mp_selected_key()
        self.tree_mp.clear()
        for s in self._mp_sections:
            rows, base_ok = self._mp_status.get(s["key"], (None, None))
            if rows is None:
                what = " · ".join(t for t, _ in s["entries"])
                status, color = tr("проверяю…"), C["MUTED"]
            else:
                counts = {}
                for t, _p, ok, n in rows:
                    counts[t] = counts.get(t, 0) + n
                parts = [f"{t} {counts[t]}" for t in counts]
                what = " · ".join(parts[:6]) + (f" · +{len(parts) - 6}" if len(parts) > 6 else "")
                missing = [t for t, _p, ok, _n in rows if not ok]
                total = sum(counts.values())
                if not base_ok:
                    status, color = tr("✗ папка недоступна"), C["RED"]
                elif missing:
                    status, color = tr("⚠ нет папок: {0}", ", ".join(missing[:3])), C["YELLOW"]
                else:
                    status, color = tr("✓ файлов: {0}", total), C["GREEN"]
            if not s["enabled"]:
                status, color = tr("выключено"), C["MUTED"]
            elif getattr(self, "_mp_pending_restart", False):
                status, color = tr("Требуется перезапуск"), C["YELLOW"]
            title = s["title"] + ("  ★" if s["is_default"] else "") + ("" if s["managed"] else "  " + tr("(вручную)"))
            it = QTreeWidgetItem([title, s["base"], what or "—", status])
            it.setForeground(3, QColor(color))
            if s["is_default"]:
                it.setToolTip(0, tr("Основная папка для загрузок (is_default)"))
            it.setData(0, Qt.UserRole, s["key"])
            self.tree_mp.addTopLevelItem(it)
            if s["key"] == keep:
                it.setSelected(True)
        self._mp_update_buttons()
        self._mp_render_order()
        self._mp_render_links()
        if not self._mp_edit:
            self.edit_mp_yaml.setPlainText(self._mp_text())
        running = bool(self.running)
        self.lbl_mp_restart.setVisible(running)
        self.btn_mp_restart.setVisible(running)

    def _mp_render_order(self):
        self.tree_mp_order.clear()
        if not self.root:
            return
        names = {"build": tr("сборка"), "link": tr("ссылка")}
        for t, rows in modelpaths.search_order(self.comfy, self._mp_sections).items():
            top = QTreeWidgetItem([t, ""])
            for i, (p, src) in enumerate(rows, 1):
                ch = QTreeWidgetItem([f"{i}. {p}", names.get(src, src)])
                live = getattr(self, "_mp_live", {}).get(modelpaths.canonical(t))
                if live is not None:
                    actual = [Path(x) for x in live]
                    current = "№" + str(actual.index(Path(p))+1) if Path(p) in actual else "—"
                    ch.setText(1, ch.text(1) + " · ComfyUI " + current)
                if any(Path(path) == Path(p) and not ok for rows, _ in self._mp_status.values()
                       for _, path, ok, _ in rows):
                    ch.setForeground(0, QColor(C["RED"]))
                    ch.setToolTip(0, tr("Папка недоступна"))
                top.addChild(ch)
            self.tree_mp_order.addTopLevelItem(top)
        if getattr(self, "_mp_pending_restart", False):
            self.tree_mp_order.insertTopLevelItem(0, QTreeWidgetItem(["extra_model_paths.yaml", tr("Требуется перезапуск")]))
        self.tree_mp_order.expandAll()

    def _mp_render_links(self):
        self.tree_mp_links.clear()
        if not self.root:
            return
        for link, target, ok in getattr(self, "_mp_links", []):
            rel = os.path.relpath(link, str(self.root))
            it = QTreeWidgetItem([rel, target, tr("✓ работает") if ok else tr("✗ цель недоступна")])
            it.setForeground(2, QColor(C["GREEN"] if ok else C["RED"]))
            it.setData(0, Qt.UserRole, link)
            self.tree_mp_links.addTopLevelItem(it)

    def _mp_selected_key(self):
        if not hasattr(self, "tree_mp"):
            return None
        items = self.tree_mp.selectedItems()
        return items[0].data(0, Qt.UserRole) if items else None

    def _mp_section(self, key):
        return next((s for s in self._mp_sections if s["key"] == key), None)

    def _mp_update_buttons(self):
        s = self._mp_section(self._mp_selected_key())
        for b in (self.btn_mp_edit, self.btn_mp_toggle, self.btn_mp_delete):
            b.setEnabled(s is not None)
        self.btn_mp_toggle.setText(tr("Включить") if s and not s["enabled"] else tr("Выключить"))

    def _mp_write(self, text, what):
        try:
            modelpaths.write(self._mp_yaml, text)
        except OSError as e:
            QMessageBox.warning(self, APP_TITLE, tr("Не удалось записать extra_model_paths.yaml: {0}", e))
            return False
        self.console.system(tr("extra_model_paths.yaml: {0}", what))
        if hasattr(self, "cb_dl_root"):   # вкладка «Загрузка моделей» сразу видит новые папки
            self.dl_roots = self._load_model_roots()
            self._fill_root_combo()
            self._fill_folder_combo(self.cb_dl_folder, key=self._last_folder_key())
            self._update_dl_summary()
        self._mp_refresh()
        return True

    def _mp_toggle(self):
        s = self._mp_section(self._mp_selected_key())
        if s:
            self._mp_write(modelpaths.set_enabled(self._mp_text(), str(self.comfy), s["key"], not s["enabled"]),
                           (tr("включено: {0}") if not s["enabled"] else tr("выключено: {0}")).format(s["title"]))

    def _mp_delete(self):
        s = self._mp_section(self._mp_selected_key())
        if not s:
            return
        base = os.path.normcase(os.path.realpath(s["base"]))
        links = [l for l, t, _ok in modelpaths.list_links(self.comfy)
                 if t and os.path.normcase(os.path.realpath(t)).startswith(base)]
        box = QMessageBox(self)
        box.setWindowTitle(APP_TITLE)
        box.setText(tr("Удалить источник «{0}» из extra_model_paths.yaml? Сами модели не удаляются.", s["title"]))
        chk = None
        if links:
            chk = QCheckBox(tr("Удалить и ссылки на эту папку ({0})", len(links)))
            chk.setChecked(True)
            box.setCheckBox(chk)
        yes = box.addButton(tr("Удалить"), QMessageBox.YesRole)
        box.addButton(tr("Отмена"), QMessageBox.RejectRole)
        box.exec()
        if box.clickedButton() is not yes:
            return
        if chk is not None and chk.isChecked():
            for l in links:
                try:
                    modelpaths.remove_link(l)
                except (OSError, ValueError) as e:
                    self.console.system(str(e), error=True)
        if self._mp_edit and self._mp_edit.get("key") == s["key"]:
            self._mp_close_editor()
        self._mp_write(modelpaths.remove(self._mp_text(), str(self.comfy), s["key"]), tr("удалено: {0}", s["title"]))

    def _mp_open_yaml(self):
        if self._mp_yaml.is_file():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self._mp_yaml)))
        else:
            QMessageBox.information(self, APP_TITLE, tr("Файла extra_model_paths.yaml пока нет — он появится после первого сохранения."))

    # редактор источника
    def _mp_add(self, build):
        if not self.root:
            return
        d = QFileDialog.getExistingDirectory(self, tr("Другая сборка ComfyUI") if build else tr("Папка с моделями"), str(self.root.parent))
        if not d:
            return
        info = modelpaths.detect(d)
        if build and info["kind"] != "build":
            if QMessageBox.question(self, APP_TITLE, tr("В этой папке не найдена сборка ComfyUI. Подключить её как обычную папку с моделями?")) != QMessageBox.Yes:
                return
        name = Path(info["base"]).parent.name if info["kind"] == "build" and Path(info["base"]).name.lower() == "comfyui" else Path(info["base"]).name
        self._mp_open_editor(dict(key=None, title=name or "models", base=info["base"], kind=info["kind"],
                                  rows=[dict(r, checked=bool(r["files"]) and bool(r["type"]), method=modelpaths.default_method(r["type"]))
                                        for r in info["items"]], is_default=False, manual=False))

    def _mp_edit_selected(self):
        s = self._mp_section(self._mp_selected_key())
        if not s:
            return
        info = modelpaths.detect(s["base"])
        rows, seen = [], set()
        for t, paths in s["entries"]:
            for p in paths:
                full = os.path.normpath(p if modelpaths._is_abs(p) else os.path.join(s["base"], p))
                rows.append(dict(type=t, sub=p, path=full, files=modelpaths.count_files(full) if os.path.isdir(full) else 0,
                                 checked=True, method=modelpaths.YAML))
                seen.add(os.path.normcase(full))
        for r in info["items"]:   # подпапки источника, которые ещё не подключены
            if os.path.normcase(os.path.normpath(r["path"])) not in seen and r["type"]:
                rows.append(dict(r, checked=False, method=modelpaths.default_method(r["type"])))
        self._mp_open_editor(dict(key=s["key"], title=s["title"], base=s["base"], kind=info["kind"], rows=rows,
                                  is_default=s["is_default"], manual=not s["managed"]))

    def _mp_open_editor(self, ed):
        self._mp_edit = ed
        self.lbl_mp_editor.setText(tr("Источник: «{0}»", ed["title"]) if ed["key"] else tr("Новый источник"))
        self.edit_mp_title.blockSignals(True)
        self.edit_mp_title.setText(ed["title"])
        self.edit_mp_title.blockSignals(False)
        self.edit_mp_base.setText(ed["base"])
        note = (tr("Определено: сборка ComfyUI — подпапки models\\… сопоставлены по именам.") if ed["kind"] == "build"
                else tr("Обычная папка: каждая подпапка — отдельный тип моделей. Тип можно переименовать."))
        if ed["manual"]:
            note += " " + tr("Эта секция написана вручную: после сохранения лаунчер перепишет её в своём формате, комментарии внутри неё пропадут (копия — в .bak).")
        self.lbl_mp_detect.setText(note)
        self.chk_mp_default.blockSignals(True)
        self.chk_mp_default.setChecked(ed["is_default"])
        self.chk_mp_default.blockSignals(False)
        self.tree_mp_types.blockSignals(True)
        self.tree_mp_types.clear()
        for r in ed["rows"]:
            self._mp_add_row(r)
        self.tree_mp_types.blockSignals(False)
        self.mp_editor.setVisible(True)
        self._mp_preview()

    def _mp_add_row(self, r):
        it = QTreeWidgetItem([r["type"], r["sub"], str(r["files"]), ""])
        it.setFlags(it.flags() | Qt.ItemIsUserCheckable | Qt.ItemIsEditable)
        it.setCheckState(0, Qt.Checked if r["checked"] else Qt.Unchecked)
        it.setData(0, Qt.UserRole, r["path"])
        it.setData(1, Qt.UserRole, r["sub"])
        if not r["type"]:
            it.setToolTip(0, tr("Укажи тип: дважды щёлкни и впиши имя папки моделей (например loras или TTS)."))
            it.setForeground(0, QColor(C["YELLOW"]))
        self.tree_mp_types.addTopLevelItem(it)
        cb = NoWheelComboBox()
        for label, data in ((tr("yaml"), modelpaths.YAML), (tr("ссылка"), modelpaths.LINK), (tr("yaml + ссылка"), modelpaths.BOTH)):
            cb.addItem(label, data)
        cb.setCurrentIndex(max(0, cb.findData(r["method"])))
        cb.currentIndexChanged.connect(lambda *_: self._mp_preview())
        self.tree_mp_types.setItemWidget(it, 3, cb)

    def _mp_rows(self):
        out = []
        for i in range(self.tree_mp_types.topLevelItemCount()):
            it = self.tree_mp_types.topLevelItem(i)
            cb = self.tree_mp_types.itemWidget(it, 3)
            out.append(dict(type=it.text(0).strip(), sub=it.data(1, Qt.UserRole), path=it.data(0, Qt.UserRole),
                            checked=it.checkState(0) == Qt.Checked, method=cb.currentData() if cb else modelpaths.YAML))
        return out

    def _mp_pending(self):
        """(новый текст yaml, строки для ссылок) по данным редактора."""
        ed = self._mp_edit
        text = self._mp_text()
        rows = [r for r in self._mp_rows() if r["checked"] and r["type"]]
        entries = {}
        for r in rows:
            if r["method"] in (modelpaths.YAML, modelpaths.BOTH):
                entries.setdefault(r["type"], []).append(r["sub"])
        title = self.edit_mp_title.text().strip() or Path(ed["base"]).name
        key = ed["key"] or modelpaths.new_key(title, self._mp_sections)
        if entries:
            text = modelpaths.upsert(text, str(self.comfy), key, title, ed["base"], list(entries.items()),
                                     self.chk_mp_default.isChecked())
        elif ed["key"]:
            text = modelpaths.remove(text, str(self.comfy), ed["key"])
        links = [r for r in rows if r["method"] in (modelpaths.LINK, modelpaths.BOTH)]
        return text, links, title

    def _mp_preview(self):
        if not self._mp_edit or not hasattr(self, "edit_mp_yaml"):
            return
        try:
            self.edit_mp_yaml.setPlainText(self._mp_pending()[0])
        except Exception as e:
            self.edit_mp_yaml.setPlainText(str(e))

    def _mp_browse_base(self):
        if not self._mp_edit:
            return
        d = QFileDialog.getExistingDirectory(self, tr("Папка"), self._mp_edit["base"])
        if d:
            key = self._mp_edit["key"]
            info = modelpaths.detect(d)
            self._mp_open_editor(dict(self._mp_edit, base=info["base"], kind=info["kind"], key=key,
                                      title=self.edit_mp_title.text().strip(),
                                      rows=[dict(r, checked=bool(r["files"]) and bool(r["type"]),
                                                 method=modelpaths.default_method(r["type"])) for r in info["items"]]))

    def _mp_add_type(self):
        if not self._mp_edit:
            return
        name, ok = QInputDialog.getText(self, APP_TITLE, tr("Тип моделей (имя папки в ComfyUI\\models), например TTS, LLM, sam3:"))
        name = name.strip()
        if not ok or not name:
            return
        d = QFileDialog.getExistingDirectory(self, tr("Папка с моделями этого типа"), self._mp_edit["base"])
        if not d:
            return
        try:
            sub = Path(d).resolve().relative_to(Path(self._mp_edit["base"]).resolve()).as_posix() + "/"
        except ValueError:
            sub = Path(d).as_posix() + "/"   # папка вне базовой — в yaml пишется абсолютный путь
        self._mp_add_row(dict(type=name, sub=sub, path=d, files=modelpaths.count_files(d), checked=True,
                              method=modelpaths.default_method(name)))
        self._mp_preview()

    def _mp_close_editor(self):
        self._mp_edit = None
        if hasattr(self, "mp_editor"):
            self.mp_editor.setVisible(False)
        self._mp_render()

    def _mp_save(self):
        ed = self._mp_edit
        if not ed:
            return
        unnamed = [r for r in self._mp_rows() if r["checked"] and not r["type"]]
        if unnamed:
            QMessageBox.information(self, APP_TITLE, tr("Укажи тип для отмеченных строк без названия (дважды щёлкни по ячейке «Тип моделей»)."))
            return
        text, links, title = self._mp_pending()
        made, problems = 0, []
        for r in links:
            link, mode = modelpaths.plan_link(self.comfy, r["type"], r["path"], title)
            if mode == "exists":
                continue
            if mode == "subfolder":
                problems.append(tr("{0}: папка ComfyUI\\models\\{0} уже не пустая — ссылка создана подпапкой {1}. Ноды с жёстко прописанным путём могут её не увидеть.", r["type"], Path(link).name))
            try:
                modelpaths.create_link(link, r["path"])
                made += 1
                self.console.system(tr("Ссылка создана: {0} → {1}", link, r["path"]))
            except (OSError, ValueError) as e:
                problems.append(tr("Не удалось создать ссылку {0}: {1}", link, e))
        if text != self._mp_text():
            if not self._mp_write(text, tr("сохранено: {0}", title)):
                return
        self._mp_close_editor()
        self._mp_refresh()
        msg = tr("Сохранено. Ссылок создано: {0}.", made)
        if problems:
            msg += "\n\n" + "\n".join(problems)
        if self.running:
            msg += "\n\n" + tr("ComfyUI запущен — изменения вступят в силу после перезапуска.")
        QMessageBox.information(self, APP_TITLE, msg)

    # ссылки вручную
    def _mp_new_link(self):
        if not self.root:
            return
        name, ok = QInputDialog.getText(self, APP_TITLE, tr("Тип моделей (имя папки в ComfyUI\\models), например TTS, LLM, sam3:"))
        name = name.strip()
        if not ok or not name:
            return
        d = QFileDialog.getExistingDirectory(self, tr("Папка, на которую будет вести ссылка"), str(self.root.parent))
        if not d:
            return
        link, mode = modelpaths.plan_link(self.comfy, name, d, Path(d).parent.name or Path(d).name)
        if mode == "exists":
            QMessageBox.information(self, APP_TITLE, tr("Такая ссылка уже есть."))
            return
        try:
            modelpaths.create_link(link, d)
        except (OSError, ValueError) as e:
            QMessageBox.warning(self, APP_TITLE, tr("Не удалось создать ссылку {0}: {1}", link, e))
            return
        self.console.system(tr("Ссылка создана: {0} → {1}", link, d))
        if mode == "subfolder":
            QMessageBox.information(self, APP_TITLE, tr("{0}: папка ComfyUI\\models\\{0} уже не пустая — ссылка создана подпапкой {1}. Ноды с жёстко прописанным путём могут её не увидеть.", name, Path(link).name))
        self._mp_refresh()

    def _mp_delete_link(self):
        items = self.tree_mp_links.selectedItems()
        if not items:
            return
        link = items[0].data(0, Qt.UserRole)
        if QMessageBox.question(self, APP_TITLE, tr("Удалить ссылку {0}? Файлы в папке, на которую она ведёт, останутся.", link)) != QMessageBox.Yes:
            return
        try:
            modelpaths.remove_link(link)
            self.console.system(tr("Ссылка удалена: {0}", link))
        except (OSError, ValueError) as e:
            QMessageBox.warning(self, APP_TITLE, str(e))
        self._mp_refresh()

    # ── страница: бэкапы ──
    # Логика — в nd_backup.py; здесь только интерфейс. Создание и восстановление идут в фоновом потоке,
    # прогресс передаётся через словарь self._backup_job и опрашивается таймером.
    def _page_backups(self):
        page, lay = self._new_page(tr("Бэкапы"), tr("Точки восстановления сборки: код ComfyUI, кастом-ноды, Python-пакеты и настройки. Модели, input и output не сохраняются."))

        sp, spl = panel(tr("Хранилище"))
        row = QHBoxLayout()
        self.edit_backup_dir = QLineEdit()
        self.edit_backup_dir.setReadOnly(True)
        row.addWidget(self.edit_backup_dir, 1)
        row.addWidget(button(tr("Выбрать…"), self._choose_backup_dir))
        row.addWidget(button(tr("По умолчанию"), self._reset_backup_dir))
        row.addWidget(button(tr("Открыть"), self._open_backup_dir))
        spl.addLayout(row)
        krow = QHBoxLayout()
        krow.addWidget(muted(tr("Хранить точек:"), False))
        self.spin_backup_keep = QSpinBox()
        self.spin_backup_keep.setRange(0, 999)
        self.spin_backup_keep.setFixedWidth(80)
        self.spin_backup_keep.setValue(int(self.cfg.get("backup_keep", 10)))
        self.spin_backup_keep.setToolTip(tr("Лимит учитывает только полные точки этой сборки. 0 отключает очистку."))
        self.spin_backup_keep.valueChanged.connect(lambda v: self._set_cfg("backup_keep", v))
        self.spin_backup_keep.valueChanged.connect(self._preview_retention)
        krow.addWidget(self.spin_backup_keep)
        krow.addWidget(muted(tr("0 — без ограничения. Очистка после новой полной точки."), False))
        krow.addStretch()
        spl.addLayout(krow)
        self.lbl_retention = muted("", True)
        self.lbl_retention.setTextFormat(Qt.PlainText)
        spl.addWidget(self.lbl_retention)
        self.lbl_backup_store = muted("", True)
        spl.addWidget(self.lbl_backup_store)
        lay.addWidget(sp)

        np_, npl = panel(tr("Новая точка восстановления"))
        nrow = QHBoxLayout()
        self.edit_backup_label = QLineEdit()
        self.edit_backup_label.setPlaceholderText(tr("Название (необязательно), например «перед обновлением нод»"))
        nrow.addWidget(self.edit_backup_label, 1)
        self.btn_backup_create = button(tr("Создать точку"), self._create_backup, "Accent")
        nrow.addWidget(self.btn_backup_create)
        npl.addLayout(nrow)
        self.lbl_backup_estimate = QLabel(tr("Оценка размера появится после подсчёта файлов…"))
        self.lbl_backup_estimate.setWordWrap(True)
        self.lbl_backup_estimate.setTextFormat(Qt.RichText)
        npl.addWidget(self.lbl_backup_estimate)
        prow = QHBoxLayout()
        self.backup_bar = QProgressBar()
        self.backup_bar.setRange(0, 1000)
        self.backup_bar.setTextVisible(False)
        self.backup_bar.setFixedWidth(260)
        self.lbl_backup_progress = QLabel("")
        self.lbl_backup_progress.setObjectName("Mono")
        self.lbl_backup_progress.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.btn_backup_cancel = button(tr("Отмена"), self._cancel_backup, "Danger")
        prow.addWidget(self.backup_bar)
        prow.addWidget(self.lbl_backup_progress, 1)
        prow.addWidget(self.btn_backup_cancel)
        npl.addLayout(prow)
        lay.addWidget(np_)

        lp, lpl = panel(tr("Точки восстановления"))
        self.tree_backups = QTreeWidget()
        self.tree_backups.setHeaderLabels([tr("Дата"), tr("Название"), "ComfyUI", tr("Ноды"), tr("Размер")])
        self.tree_backups.setRootIsDecorated(False)
        self.tree_backups.setAlternatingRowColors(True)
        self.tree_backups.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.tree_backups.setMinimumHeight(220)
        columns(self, self.tree_backups, "backups", [160, 158, 190, 95, 110], (1,))
        self.tree_backups.header().setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.tree_backups.itemSelectionChanged.connect(self._update_backup_controls)
        self.lbl_backup_loading = muted("")
        self.lbl_backup_loading.setVisible(False)
        lpl.addWidget(self.lbl_backup_loading)
        self._spin_i = 0
        self._spin_timer = QTimer(self.lbl_backup_loading)
        self._spin_timer.setInterval(110)
        self._spin_timer.timeout.connect(self._spin_backup_loading)
        adjustable(self, lpl, "backups", self.tree_backups, 1)
        brow = QHBoxLayout()
        self.btn_backup_restore = button(tr("Восстановить…"), self._restore_backup, "Accent")
        self.btn_backup_compare = button(tr("Сравнить"), self._compare_backups)
        self.btn_backup_compare.setToolTip(tr("Одна выбранная точка сравнивается с текущим состоянием сборки, две — между собой."))
        self.btn_backup_delete = button(tr("Удалить"), self._delete_backups, "Danger")
        brow.addWidget(self.btn_backup_restore)
        brow.addWidget(self.btn_backup_compare)
        brow.addStretch()
        brow.addWidget(button(tr("↻  Обновить"), self._refresh_backups))
        brow.addWidget(self.btn_backup_delete)
        lpl.addLayout(brow)
        lay.addWidget(lp, 1)
        lay.addStretch()

        if not hasattr(self, "_backup_timer"):
            self._backup_job = None
            self._backup_points = []
            self._backup_estimate_seq = 0
            self._backup_bypass = False
            self._backup_timer = QTimer(self)
            self._backup_timer.setInterval(250)
            self._backup_timer.timeout.connect(self._poll_backup_job)
        self._render_backups()
        return page

    def _backup_store(self):
        if not self.root:
            return None
        custom = self.cfg.get("backup_dir") or ""
        return Path(custom) if custom else backup.default_store(self.root)

    def _open_backup_dir(self):
        store = self._backup_store()
        if store:
            store.mkdir(parents=True, exist_ok=True)
            reveal_in_explorer(store)

    def _choose_backup_dir(self):
        start = str(self._backup_store() or app_dir())
        d = QFileDialog.getExistingDirectory(self, tr("Папка для бэкапов"), start)
        if d:
            self._set_cfg("backup_dir", d)
            self._refresh_backups()

    def _reset_backup_dir(self):
        self._set_cfg("backup_dir", "")
        self._refresh_backups()

    @staticmethod
    def _backup_error(error):
        if not isinstance(error, backup.BackupError):
            return str(error)
        msg = {
            "lock": tr("Хранилище занято или блокировка недоступна. Проверь доступ и повтори позже."),
            "partial": tr("Копия неполная. Операция остановлена, старые точки сохранены."),
            "invalid": tr("Не удалось проверить состав точки или путь сборки."),
            "changed": tr("Данные изменились. Обнови список и повтори операцию."),
            "missing": tr("В хранилище отсутствует файл точки."),
            "damaged": tr("Проверка целостности не пройдена. Файлы сборки не изменены."),
            "pending": tr("Предыдущее восстановление прервано. Сохрани папку с исходными файлами для ручной проверки."),
        }
        return msg.get(error.reason, error.reason) + ("\n" + error.detail if error.detail else "")

    def _preview_retention(self):
        stale = backup.retention_plan(self._backup_points, self.spin_backup_keep.value())
        names = [p["id"] + "  " + self._backup_label(p) for p in stale]
        self.lbl_retention.setVisible(bool(names))
        self.lbl_retention.setText(tr("При следующей полной копии будут удалены ({0}) — {1}",
                                     len(names), ", ".join(p["id"] for p in stale[:2]) + ("…" if len(names) > 2 else "")))
        self.lbl_retention.setToolTip("<pre>" + html.escape("\n".join(names)) + "</pre>")

    def _confirm_backup_limit(self):
        store, keep = self._backup_store(), int(self.cfg.get("backup_keep", 10))
        root = self.root
        if keep and getattr(self, "_backup_list_for", None) != (root, store):
            # Updates and platform changes can originate outside the backups page.
            wait = QDialog(self)
            wait.setWindowTitle(tr("Бэкапы"))
            layout = QVBoxLayout(wait)
            layout.addWidget(muted(tr("Обновление списка точек восстановления…")))
            layout.addWidget(button(tr("Отмена"), wait.reject))
            bridge = _Bridge()
            bridge.done.connect(wait.accept)
            points = []
            run_in_thread(bridge, None, lambda: points.extend(backup.list_points(store, root)))
            if wait.exec() != QDialog.Accepted:
                return None
        else:
            points = self._backup_points
        expired = backup.retention_plan(points, keep)
        if expired:
            box = QMessageBox(self)
            box.setWindowTitle(tr("Очистка хранилища"))
            box.setTextFormat(Qt.PlainText)
            names = [p["id"] + "  " + self._backup_label(p) for p in expired]
            box.setText(tr("При следующей полной копии будут удалены ({0}) — {1}",
                           len(names), "\n" + "\n".join(names[:4]) + ("\n…" if len(names) > 4 else "")))
            if len(names) > 4:
                box.setDetailedText("\n".join(names))
            box.setInformativeText(tr("Продолжить создание точки?"))
            box.setStandardButtons(QMessageBox.Yes | QMessageBox.No)
            box.setDefaultButton(QMessageBox.No)
            if box.exec() != QMessageBox.Yes:
                return None
        if root != self.root or store != self._backup_store():
            return None
        return store, keep, tuple(p["id"] for p in expired)

    def _backup_label(self, p):
        reasons = {"manual": "", "before-update": tr("перед обновлением"), "before-restore": tr("перед восстановлением")}
        label = p.get("label") or ""
        if not backup.complete(p):
            label = tr("Неполная копия") + " · " + label
        why = reasons.get(p.get("reason", ""), "")
        return " · ".join(x for x in (label, why) if x) or "—"

    @staticmethod
    def _backup_own_size(st):
        """Сколько данных записала именно эта точка (сжатые новые файлы). Для старых точек без этого поля — несжатый размер новых данных."""
        return st.get("stored_bytes", st.get("new_bytes", st.get("disk_bytes", st.get("bytes", 0))))

    def _render_backups(self):
        if not hasattr(self, "tree_backups"):
            return
        store = self._backup_store()
        self.edit_backup_dir.setText(str(store) if store else "")
        self.tree_backups.clear()
        for p in self._backup_points:
            created = (p.get("created") or "").replace("T", "  ")
            comfy = (p.get("summary") or {}).get("comfy") or {}
            nodes = (p.get("summary") or {}).get("nodes") or {}
            ver = " ".join(x for x in (comfy.get("version", ""), (comfy.get("commit") or "")[:7]) if x)
            st = p.get("stats") or {}
            it = QTreeWidgetItem([created, self._backup_label(p), ver or "—", str(len(nodes)),
                                  fmt_size(self._backup_own_size(st))])
            it.setData(0, Qt.UserRole, p["id"])
            if not backup.complete(p):
                it.setForeground(1, QColor(C["RED"]))
                it.setToolTip(1, tr("Копия неполная. Восстановление заблокировано. Ошибок — {0}", st.get("errors", 0)))
            it.setToolTip(4, tr("Записано новых данных — {0}. У точки свой список файлов. Общие данные хранятся один раз, поэтому при удалении освободится другой объём.", fmt_size(self._backup_own_size(st)))
                          + "\n" + tr("Полный размер сборки в точке: {0} (на диске {1}, без сжатия {2})", fmt_size(st.get("bytes", 0)), fmt_size(st.get("disk_bytes", 0)), fmt_size(st.get("bytes", 0))))
            self.tree_backups.addTopLevelItem(it)
        self._preview_retention()
        self._update_backup_controls()

    def _update_backup_controls(self):
        if not hasattr(self, "tree_backups"):
            return
        busy = self._backup_job is not None
        n = len(self.tree_backups.selectedItems())
        self.btn_backup_create.setEnabled(not busy and bool(self.root))
        selection = self._selected_backups()
        self.btn_backup_restore.setEnabled(not busy and len(selection) == 1 and backup.complete(selection[0]))
        self.spin_backup_keep.setEnabled(not busy)
        self.btn_backup_compare.setEnabled(not busy and n in (1, 2))
        self.btn_backup_delete.setEnabled(not busy and n >= 1)
        self.btn_backup_cancel.setEnabled(busy and self._backup_job.get("kind") in ("create", "restore"))
        self.backup_bar.setVisible(busy)
        if not busy:
            self.lbl_backup_progress.setText("")

    def _spin_backup_loading(self):
        frames = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"
        self._spin_i = (self._spin_i + 1) % len(frames)
        self.lbl_backup_loading.setText(f'<span style="color:{C["CYAN"]}">{frames[self._spin_i]}</span>&nbsp; ' + html.escape(tr("Обновление списка точек восстановления…")))

    def _set_backup_loading(self, on):
        if not hasattr(self, "lbl_backup_loading"):
            return
        self.lbl_backup_loading.setVisible(on)
        if on:
            self._spin_backup_loading()
            self._spin_timer.start()
        else:
            self._spin_timer.stop()

    def _update_backup_store_label(self):
        used = getattr(self, "_backup_used", None)
        if used is not None:
            self.lbl_backup_store.setText(tr("Точек этой сборки: {0} · хранилище занимает {1}", len(self._backup_points), fmt_size(used)))

    def _on_backup_list(self, seq, result, error):
        if seq != self._backup_estimate_seq or not hasattr(self, "lbl_backup_estimate"):
            return
        self._set_backup_loading(False)
        if error is None:
            self._backup_list_for = (self.root, self._backup_store())
            self._backup_points = result
            self._render_backups()
            self._update_backup_store_label()

    def _refresh_backups(self):
        """Список точек (быстро) и оценка размера новой точки (подсчёт файлов — медленнее): два фоновых потока."""
        store = self._backup_store()
        if not store:
            self._backup_points = []
            self._set_backup_loading(False)
            self._render_backups()
            return
        root = self.root
        self._backup_estimate_seq += 1
        seq = self._backup_estimate_seq
        if getattr(self, "_backup_list_for", None) != (root, store):
            self._backup_points = []
            self._render_backups()
        if hasattr(self, "lbl_backup_estimate"):
            self.lbl_backup_estimate.setText(tr("Считаю размер новой точки…"))

        def work_list():
            return backup.fill_disk_sizes(store, backup.list_points(store, root))

        def work():
            est = backup.estimate(root, store)
            free, anchor = disk_free(store)
            return est, free, anchor, backup.store_size(store)
        self._set_backup_loading(True)
        run_in_thread(self._bridge, ("backup_list", seq), work_list)
        run_in_thread(self._bridge, ("backup_refresh", seq), work)

    def _on_backup_refresh(self, seq, result, error):
        if seq != self._backup_estimate_seq or not hasattr(self, "lbl_backup_estimate"):
            return
        if error is not None:
            self._set_backup_loading(False)
            self.lbl_backup_estimate.setText(html.escape(tr("Не удалось оценить размер: {0}", error)))
            return
        est, free, anchor, used = result
        self._backup_used = used
        self._update_backup_store_label()
        need = est["new_bytes"]
        ok = free is None or free > need * 1.05 + 200 * 1024 * 1024
        color = C["GREEN"] if ok else C["RED"]
        disk = (tr("Диск {0}: свободно {1}", anchor, fmt_size(free)) if free is not None else tr("Свободное место неизвестно"))
        self.lbl_backup_estimate.setText(
            html.escape(tr("В сборке {0} файлов, {1}. Новых данных до сжатия примерно {2} ({3} файлов). Неизменённые файлы уже есть в общем хранилище.",
                           est["files"], fmt_size(est["bytes"]), fmt_size(need), est["new_files"]))
            + f'<br><span style="color:{color}">● ' + html.escape(disk)
            + (" · " + html.escape(tr("места может не хватить")) if not ok else "") + "</span>")
        self._backup_last_estimate = (need, free)

    # запуск фоновой работы
    def _start_backup_job(self, kind, fn, on_done):
        job = dict(kind=kind, frac=0.0, text="", cancel=False, on_done=on_done)
        self._backup_job = job

        def work():
            return fn(lambda frac, text: job.update(frac=frac, text=text), lambda: job["cancel"])
        run_in_thread(self._bridge, ("backup_job", id(job)), work)
        self._backup_timer.start()
        self._update_backup_controls()
        self._poll_backup_job()

    def _poll_backup_job(self):
        job = self._backup_job
        if not job or not hasattr(self, "backup_bar"):
            return
        self.backup_bar.setValue(int(job["frac"] * 1000))
        what = {"create": tr("Создаю точку"), "restore": tr("Восстанавливаю")}.get(job["kind"], "")
        text = job["text"]
        if text == "scan":
            text = tr("подсчёт файлов…")
        elif text == "verify":
            text = tr("проверка целостности…")
        elif text == "safety":
            text = tr("страховочная копия…")
        elif text == "summary":
            text = tr("сохраняю список файлов…")
        self.lbl_backup_progress.setText(f"{what} · {int(job['frac'] * 100)}% · {text}")

    def _on_backup_job(self, job_id, result, error):
        job = self._backup_job
        if not job or id(job) != job_id:
            return
        self._backup_job = None
        self._backup_timer.stop()
        self._update_backup_controls()
        job["on_done"](result, error)
        self._refresh_backups()

    def _cancel_backup(self):
        if self._backup_job:
            self._backup_job["cancel"] = True

    def _backup_ready(self, what):
        if self._service_busy():
            QMessageBox.information(self, APP_TITLE, tr("Дождись окончания обслуживания через API."))
            return False
        if not self.root:
            QMessageBox.warning(self, APP_TITLE, tr('Сборка ComfyUI не найдена.'))
            return False
        if self._backup_job:
            QMessageBox.information(self, APP_TITLE, tr("Дождись окончания работы с бэкапом."))
            return False
        if what == "restore" and (self.running or self.tasks.busy or self.transferring or self.dl_tasks.busy):
            QMessageBox.information(self, APP_TITLE, tr("Для восстановления останови ComfyUI и дождись окончания обновлений, переноса и загрузок: их файлы будут заменены."))
            return False
        return True

    def _make_backup(self, label, reason, on_done):
        root = self.root
        args = self._confirm_backup_limit()
        if args is None:
            return False
        store, keep, expected = args
        self.console.system(tr("Создаю точку восстановления: {0}", store))
        self._start_backup_job("create", lambda say, cancel: backup.create(
            root, store, label=label, reason=reason, keep=keep,
            expected_prune=expected, progress=say, cancel=cancel), on_done)
        return True

    def _report_backup(self, result, error):
        if error is not None:
            msg = tr("Создание точки отменено.") if isinstance(error, backup.Cancelled) else tr("Не удалось создать точку: {0}", self._backup_error(error))
            self.console.system(msg, error=not isinstance(error, backup.Cancelled))
            if not isinstance(error, backup.Cancelled):
                QMessageBox.warning(self, APP_TITLE, msg)
            return False
        st = result["stats"]
        if not backup.complete(result):
            msg = tr("Копия неполная. Операция остановлена, старые точки сохранены.")
            self.console.system(msg, error=True)
            for detail in result.get("errors", [])[:20]:
                self.console.system(detail, error=True)
            QMessageBox.warning(self, APP_TITLE, msg)
            return False
        if result.get("cleanup_deferred"):
            msg = tr("Очистка отложена. Проверь список точек и доступ к хранилищу.")
            self.console.system(msg + " " + result["cleanup_deferred"], error=True)
            QMessageBox.warning(self, APP_TITLE, msg)
        self.console.system(tr("Точка восстановления создана: {0} файлов, {1}; новых данных {2} (на диске {3}).",
                               st["files"], fmt_size(st["bytes"]), fmt_size(st["new_bytes"]),
                               fmt_size(st.get("stored_bytes", st["new_bytes"]))))
        return True

    def _create_backup(self):
        if not self._backup_ready("create"):
            return
        need, free = getattr(self, "_backup_last_estimate", (0, None))
        if free is not None and need > free and QMessageBox.question(
                self, APP_TITLE, tr("Места на диске может не хватить. Всё равно создать точку?")) != QMessageBox.Yes:
            return
        if self._make_backup(self.edit_backup_label.text().strip(), "manual", self._report_backup):
            self.edit_backup_label.clear()

    def _backup_before_update(self, cont):
        """Галочка на вкладке «Обновления»: сначала точка, потом cont(). True — обновление отложено до конца бэкапа."""
        if self._backup_bypass or not self.cfg.get("backup_before_update", False):
            return False
        if not self._backup_ready("create"):
            return True

        target = self.operations.target

        def done(result, error):
            ok = self._report_backup(result, error)
            if not ok:
                return
            if self.operations.target != target:
                return
            self._backup_bypass = True
            try:
                cont()
            finally:
                self._backup_bypass = False
        self.go("backups")
        self._make_backup("", "before-update", done)
        return True

    def _selected_backups(self):
        ids = [it.data(0, Qt.UserRole) for it in self.tree_backups.selectedItems()]
        by_id = {p["id"]: p for p in self._backup_points}
        return sorted((by_id[i] for i in ids if i in by_id), key=lambda p: (p.get("created", ""), p.get("created_ns", 0)))

    def _restore_backup(self):
        pts = self._selected_backups()
        if len(pts) != 1 or not self._backup_ready("restore"):
            return
        request = ops.Request(self.operations.target)
        p = pts[0]
        if not backup.complete(p):
            return
        root, store, pid = self.root, self._backup_store(), p["id"]
        keep = int(self.cfg.get("backup_keep", 10))
        dlg = QDialog(self)
        dlg.setWindowTitle(tr("Восстановление"))
        dlg.setMinimumWidth(560)
        v = QVBoxLayout(dlg)
        v.addWidget(muted(tr("Сборка вернётся к состоянию точки «{0}» от {1}. Отметь, что восстановить:",
                             self._backup_label(p), (p.get("created") or "").replace("T", " ")), True))
        names = {"comfy": tr("Код ComfyUI (вместе с папкой update)"), "nodes": tr("Кастом-ноды"),
                 "python": tr("Python-пакеты (python_embeded)"), "user": tr("Настройки и воркфлоу (ComfyUI/user)")}
        checks = {}
        for area in backup.AREAS:
            if area in p.get("areas", backup.AREAS):
                c = QCheckBox(names[area])
                c.setChecked(area != "user")
                checks[area] = c
                v.addWidget(c)
        save_first = QCheckBox(tr("Сначала сохранить текущее состояние как точку"))
        save_first.setChecked(True)
        v.addWidget(save_first)
        if backup.retention_plan(self._backup_points, keep):
            note = muted(tr("Страховочная копия временно превысит лимит. При откате старые точки сохранятся."), True)
            save_first.toggled.connect(note.setVisible)
            v.addWidget(note)
        v.addWidget(muted(tr("Файлы, которых не было в точке (например, новые ноды), не удаляются, а переносятся в папку trash хранилища. Модели, input и output не затрагиваются."), True))
        row = QHBoxLayout()
        row.addStretch()
        ok = button(tr("Восстановить"), dlg.accept, "Accent")
        row.addWidget(ok)
        row.addWidget(button(tr("Отмена"), dlg.reject))
        v.addLayout(row)
        if dlg.exec() != QDialog.Accepted:
            return
        if request.target != self.operations.target or not self._backup_ready("restore"):
            return
        areas = tuple(a for a, c in checks.items() if c.isChecked())
        if not areas:
            return
        if root != self.root or store != self._backup_store():
            return
        insure = save_first.isChecked()

        def restore_done(result, error):
            if isinstance(error, backup.Cancelled):
                self.console.system(tr("Отмена"))
                return
            if error is not None or result.get("damaged"):
                msg = (tr("Восстановление не удалось: {0}", self._backup_error(error)) if error is not None
                       else tr("Проверка целостности не пройдена. Файлы сборки не изменены."))
                self.console.system(msg, error=True)
                QMessageBox.warning(self, APP_TITLE, msg)
                return
            self.console.system(tr("Восстановлено: заменено файлов {0}, перенесено в trash {1}.", result["written"], result["moved"]))
            if result["trash"]:
                self.console.system(tr("Лишние файлы: {0}", result["trash"]))
            for e in result["errors"][:20]:
                self.console.system(e, error=True)
            if result["errors"]:
                QMessageBox.warning(self, APP_TITLE, tr("Не удалось заменить файлов: {0}. Список — в консоли. Закрой программы, которые могут их держать, и повтори восстановление.", len(result["errors"])))
            else:
                msg = tr("Сборка восстановлена.")
                if result.get("safety"):
                    msg += "\n" + tr("Страховочная точка — {0}", result["safety"]["id"])
                if result.get("deferred"):
                    msg += "\n" + tr("Лимит временно превышен. Очистка отложена до следующей полной копии.")
                QMessageBox.information(self, APP_TITLE, msg)
            self.refresh_nodes()

        job = self.operations.begin_maintenance(self.operations.owner, ops.RESTORE, request)
        if not job.job_id:
            self.console.system(tr('Дождись окончания текущей операции.'), error=True)
            return

        def finished(result, error):
            self.operations.finish(job, failed=error is not None or bool(result["errors"]))
            restore_done(result, error)

        self.console.system(tr("Восстанавливаю сборку из точки {0}…", pid))
        try:
            self._start_backup_job("restore", lambda say, cancel: backup.restore(
                root, store, pid, areas, progress=say, cancel=cancel, save_first=insure,
                keep=keep, own_build=True), finished)
        except Exception:
            self.operations.finish(job, failed=True)
            raise

    def _compare_backups(self):
        pts = self._selected_backups()
        if len(pts) not in (1, 2):
            return
        old = pts[0]
        if len(pts) == 2:
            new, title_new = pts[1].get("summary") or {}, (pts[1].get("created") or "").replace("T", " ")
        else:
            new, title_new = backup.summary(self.root), tr("сейчас")
        d = backup.diff(old.get("summary") or {}, new)
        esc = html.escape
        parts = [f'<h3>{esc((old.get("created") or "").replace("T", " "))} → {esc(title_new)}</h3>']
        if d["comfy"]:
            parts.append(f'<p><b>ComfyUI:</b> {esc(d["comfy"]["old"])} → {esc(d["comfy"]["new"])}</p>')
        n = d["nodes"]
        rows = ([f'<span style="color:{C["GREEN"]}">+ {esc(x)}</span>' for x in n["added"]]
                + [f'<span style="color:{C["RED"]}">− {esc(x)}</span>' for x in n["removed"]]
                + [f'{esc(a)}: {esc(b or "—")} → {esc(c or "—")}' for a, b, c in n["changed"]]
                + [f'{esc(a)}: ' + (tr("включена") if on else tr("отключена")) for a, on in n["toggled"]])
        if rows:
            parts.append(f'<p><b>{esc(tr("Кастом-ноды"))}:</b><br>' + "<br>".join(rows) + "</p>")
        k = d["packages"]
        rows = ([f'<span style="color:{C["GREEN"]}">+ {esc(a)} {esc(b)}</span>' for a, b in k["added"]]
                + [f'<span style="color:{C["RED"]}">− {esc(a)} {esc(b)}</span>' for a, b in k["removed"]]
                + [f'{esc(a)}: {esc(b)} → {esc(c)}' for a, b, c in k["changed"]])
        if rows:
            parts.append(f'<p><b>{esc(tr("Python-пакеты"))}:</b><br>' + "<br>".join(rows) + "</p>")
        if len(parts) == 1:
            parts.append(f"<p>{esc(tr('Версии ComfyUI, нод и пакетов не отличаются.'))}</p>")
        dlg = QDialog(self)
        dlg.setWindowTitle(tr("Сравнение точек"))
        dlg.resize(720, 560)
        v = QVBoxLayout(dlg)
        tb = QTextBrowser()
        tb.setHtml("".join(parts))
        v.addWidget(tb)
        v.addWidget(button(tr("Закрыть"), dlg.accept), 0, Qt.AlignRight)
        dlg.exec()

    def _delete_backups(self):
        pts = self._selected_backups()
        if not pts or not self._backup_ready("delete"):
            return
        if QMessageBox.question(self, APP_TITLE, tr("Удалить выбранные точки ({0})? Файлы, которые нужны другим точкам, останутся.", len(pts))) != QMessageBox.Yes:
            return
        store = self._backup_store()

        def work(say, cancel):
            return backup.delete_points(store, [p["id"] for p in pts])
        self._start_backup_job("delete", work, lambda freed, e: self.console.system(
            tr("Удалено точек: {0}, освобождено {1}.", len(pts), fmt_size(freed or 0)) if e is None else tr("Ошибка удаления: {0}", self._backup_error(e)), error=e is not None))

    # ── страница: настройки ──
    def _page_settings(self):
        page, lay = self._new_page(tr('Настройки'), tr('Путь к сборке ComfyUI. Настройки сохраняются в nd_launcher.json рядом с лаунчером.'))

        rp, rl = panel(tr('Сборка ComfyUI'))
        row = QHBoxLayout()
        self.edit_root = QLineEdit(str(self.root or ""))
        self.edit_root.setPlaceholderText(tr('Папка, где лежат python_embeded и ComfyUI'))
        self.edit_root.editingFinished.connect(lambda: self.set_root(self.edit_root.text().strip(), quiet=True))
        row.addWidget(self.edit_root, 1)
        row.addWidget(button(tr('Обзор…'), self.browse_root))
        row.addWidget(button(tr('Найти автоматически'), self.auto_root))
        rl.addLayout(row)
        self.lbl_root = QLabel()
        rl.addWidget(self.lbl_root)
        lay.addWidget(rp)
        self.disk_settings = DiskSettings(self, tr)
        lay.addWidget(self.disk_settings)
        lay.addWidget(self.api.settings())

        brp, brl = panel(tr("Браузер для ComfyUI"))
        brow = QHBoxLayout()
        self.cb_browser = QComboBox()
        self._compact_combo(self.cb_browser, 20)
        self.cb_browser.activated.connect(self._on_browser_chosen)
        brow.addWidget(self.cb_browser, 1)
        brow.addWidget(button(tr('Обзор…'), self.browse_browser))
        brl.addLayout(brow)
        self.chk_app_mode = QCheckBox(tr("Открывать как отдельное приложение (окно без вкладок и адресной строки)"))
        self.chk_app_mode.setToolTip(tr("Только для браузеров на Chromium: Chrome, Edge, Brave, Opera, Vivaldi, Яндекс."))
        self.chk_app_mode.setChecked(bool(self.cfg.get("browser_app_mode")))
        self.chk_app_mode.toggled.connect(lambda v: self._set_cfg("browser_app_mode", v))
        brl.addWidget(self.chk_app_mode)
        lay.addWidget(brp)
        self._fill_browsers()

        xp, xl = panel(tr("Картинка example.png"))
        self.chk_example = QCheckBox(tr("Заменять ComfyUI\\input\\example.png после обновлений ComfyUI"))
        self.chk_example.setToolTip(tr("При каждом обновлении ComfyUI возвращает свою example.png — лаунчер заменит её выбранной картинкой."))
        self.chk_example.setChecked(bool(self.cfg.get("example_replace", True)))
        self.chk_example.toggled.connect(self._on_example_toggled)
        xl.addWidget(self.chk_example)
        xrow = QHBoxLayout()
        xrow.setSpacing(12)
        self.lbl_example_thumb = QLabel()
        self.lbl_example_thumb.setFixedSize(56, 56)
        self.lbl_example_thumb.setAlignment(Qt.AlignCenter)
        self.lbl_example_name = muted("", True)
        xrow.addWidget(self.lbl_example_thumb)
        xrow.addWidget(self.lbl_example_name, 1)
        self.btn_example_pick = button(tr("Выбрать картинку…"), self.pick_example_image)
        self.btn_example_reset = button(tr("Встроенный логотип"), self.reset_example_image)
        xrow.addWidget(self.btn_example_pick)
        xrow.addWidget(self.btn_example_reset)
        xl.addLayout(xrow)
        lay.addWidget(xp)
        self._update_example_ui()

        cp, cpl = panel(tr('Загрузки из браузера'))
        self.chk_browser_capture = QCheckBox(tr('Принимать модели с Hugging Face, Civitai и ModelScope через браузер'))
        self.chk_browser_capture.setChecked(bool(self.cfg.get("browser_capture", False)))
        self.chk_browser_capture.toggled.connect(self._on_browser_capture_toggled)
        cpl.addWidget(self.chk_browser_capture)
        self.chk_browser_show = QCheckBox(tr("Показывать вкладку загрузок при получении модели из браузера"))
        self.chk_browser_show.setChecked(bool(self.cfg.get("browser_show_downloads", True)))
        self.chk_browser_show.toggled.connect(lambda v: self._set_cfg("browser_show_downloads", v))
        cpl.addWidget(self.chk_browser_show)
        cpl.addWidget(muted(tr('Установи официальное расширение из Chrome Web Store в Chromium-браузер и вставь ключ подключения. Путь сохранения выбирается в браузере.')))
        browser_buttons = QVBoxLayout()
        browser_buttons.addWidget(button(tr("Установить расширение браузера"), self._install_chrome_extension))
        browser_buttons.addWidget(button(tr('Скопировать ключ подключения'), self._copy_browser_key))
        browser_buttons_row = QHBoxLayout()
        browser_buttons_row.addStretch(2)
        browser_buttons_row.addLayout(browser_buttons, 6)
        browser_buttons_row.addStretch(2)
        cpl.addLayout(browser_buttons_row)
        self.lbl_browser_capture = muted("", True)
        cpl.addWidget(self.lbl_browser_capture)
        self._render_browser_bridge_status()
        lay.addWidget(cp)

        bp, bl = panel(tr('Поведение лаунчера'))
        self.chk_launcher_updates = QCheckBox(tr('Проверять обновления лаунчера при запуске'))
        self.chk_launcher_updates.setChecked(bool(self.cfg.get("check_launcher_updates", True)))
        self.chk_launcher_updates.toggled.connect(self._on_launcher_updates_toggled)
        urow = QHBoxLayout()
        urow.addWidget(self.chk_launcher_updates)
        urow.addStretch()
        self.btn_check_updates = button(tr("Проверить обновления"), self.check_launcher_update_now)
        self.btn_check_updates.setToolTip(tr("Проверить сейчас, есть ли новая версия на GitHub (работает и при выключенной автопроверке)."))
        urow.addWidget(self.btn_check_updates)
        bl.addLayout(urow)
        bl.addWidget(muted(tr('Проверка выполняется в фоне. Ссылка на новую версию появляется над кнопкой «Запустить».')))
        self.chk_tray = QCheckBox(tr('Сворачивать в трей'))
        self.chk_tray.setChecked(bool(self.cfg.get("minimize_to_tray")))
        self.chk_tray.toggled.connect(self._on_tray_toggled)
        bl.addWidget(self.chk_tray)
        bl.addWidget(muted(tr('При сворачивании окно прячется в значок у часов, ComfyUI продолжает работать. Клик по значку открывает лаунчер, правый клик — меню. Ярлык с «Запускать в свёрнутом виде» при этой настройке стартует сразу в трее.')))
        lay.addWidget(bp)

        fp, fl = panel(tr("Фокус-режим"))
        fl.addWidget(muted(tr("Отметь вкладки, которые остаются в меню, когда в шапке включён «Фокус-режим». «Настройки» остаются всегда.")))
        fgrid = QGridLayout()
        fgrid.setHorizontalSpacing(18)
        fgrid.setVerticalSpacing(8)
        self.focus_checks = {}
        chosen = self._focus_pages()
        for n, (key, title, _icon, _scroll) in enumerate([p for p in PAGES if p[0] not in self.FOCUS_ALWAYS]):
            c = QCheckBox(tr(title).replace("&", "&&"))
            c.setChecked(key in chosen)
            c.toggled.connect(self._on_focus_pages_changed)
            self.focus_checks[key] = c
            fgrid.addWidget(c, n // 3, n % 3)
        fl.addLayout(fgrid)
        lay.addWidget(fp)

        tp, tl = panel(tr("Оформление"))
        self.theme_buttons = {}
        tg = QButtonGroup(page)
        tg.setExclusive(True)
        for tid, th in THEMES.items():
            card = ThemeCard(tid, th)
            card.setChecked(tid == get_theme())
            card.clicked.connect(lambda _=False, t=tid: self.set_theme(t))
            tg.addButton(card)
            self.theme_buttons[tid] = card
        self.theme_grid = ThemeGrid(self.theme_buttons.values())
        tl.addWidget(self.theme_grid)
        tl.addWidget(muted(tr("Тема применяется сразу и запоминается.")))
        lay.addWidget(tp)

        self._build_platform_settings(lay)

        ap, al = panel(tr('О лаунчере'))
        al.addWidget(QLabel(f"<b>{APP_TITLE}</b> &nbsp;v{VERSION}"))
        al.addWidget(muted(tr('Сделано для сборок {0}.', BRAND_NAME)))
        lic = QLabel(f'<a href="{REPO_URL}" style="color:{C["CYAN"]}">{REPO_URL.replace("https://", "")}</a>'
                     f' &nbsp;·&nbsp; ' + html.escape(tr("Свободное ПО под лицензией GPL-3.0, без каких-либо гарантий.")))
        lic.setOpenExternalLinks(False)
        lic.linkActivated.connect(self.open_url)
        lic.setWordWrap(True)
        al.addWidget(lic)
        al.addWidget(muted(tr('Конфиг: {0}', CONFIG_PATH)))
        lay.addWidget(ap)
        lay.addStretch()
        return page


    # ── платформа сборки: NVIDIA / AMD ──
    # Логика — в nd_backend.py и nd_backend_install.py; здесь панели, запуск диалога и обработка результата после перезапуска.
    def _platform_supported(self):
        return sys.platform == "win32" and bool(self.root) and self.python_exe.is_file()

    def _build_platform_panel(self, lay):
        self.platform_panel, pl = panel(tr("Платформа"))
        self.lbl_platform = QLabel()
        self.lbl_platform.setTextFormat(Qt.RichText)
        self.lbl_platform.setWordWrap(True)
        pl.addWidget(self.lbl_platform)
        row = QHBoxLayout()
        self.cb_platform = QComboBox()
        self.cb_platform.setMinimumWidth(260)
        self.btn_platform = button(tr("Переключить…"), self._open_platform_dialog)
        row.addWidget(self.cb_platform, 1)
        row.addWidget(self.btn_platform)
        pl.addLayout(row)
        pl.addWidget(muted(tr("Модели, ноды, workflow, input и output не затрагиваются: меняется только окружение Python.")))
        lay.addWidget(self.platform_panel)
        self._refresh_platform()

    def _refresh_platform(self):
        if not hasattr(self, "platform_panel"):
            return
        ok = self._platform_supported()
        self.platform_panel.setVisible(ok)
        if not ok:
            return
        cur = penv.current_backend(self.root)
        info = penv.describe(penv.active_dir(self.root))
        meta = penv.BACKENDS.get(cur)
        name = meta["label"] if meta else tr("не определена")
        bits = [name]
        if info.get("cuda"):
            bits.append("CUDA " + str(info["cuda"]))
        if info.get("hip"):
            bits.append("ROCm " + str(info["hip"]))
        if info.get("python"):
            bits.append("Python " + str(info["python"]))
        self.lbl_platform.setText(tr("Сейчас: {0}", " · ".join(bits)))
        prepared = penv.list_envs(self.root)
        self.cb_platform.clear()
        for key, m in penv.BACKENDS.items():
            if key == cur:
                continue
            label = m["label"] + (" · " + tr("экспериментально") if m["experimental"] else "")
            label += " · " + (tr("подготовлена") if key in prepared else tr("не подготовлена"))
            self.cb_platform.addItem(label, key)
        self.btn_platform.setEnabled(self.cb_platform.count() > 0)

    def _service_busy(self):
        return bool(getattr(getattr(getattr(self,"api",None),"maintenance",None),"writer",None))

    def _platform_busy(self):
        return bool(self._service_busy() or self.running or self.tasks.busy or self.dl_tasks.busy or self.transferring or getattr(self, "_backup_job", None))

    def _open_platform_dialog(self):
        target = self.cb_platform.currentData()
        if not target or not self._platform_supported():
            return
        if self._platform_busy():
            QMessageBox.information(self, APP_TITLE, tr("Останови ComfyUI и дождись окончания обновлений, переноса, загрузок и работы с бэкапами."))
            return
        self._platform_dialog = PlatformDialog(self, target)
        try:
            self._platform_dialog.exec()
        finally:
            self._platform_dialog = None
            self._refresh_platform()
            if hasattr(self, "lbl_platform_envs"):
                self._refresh_platform_settings()

    def _restart_command(self):
        if getattr(sys, "frozen", False):
            return f'"{sys.executable}"'
        bat = app_dir() / "ND_Launcher.bat"
        if bat.is_file():
            return f'"{bat}"'
        pyw = self.root / "python_embeded" / "pythonw.exe"
        return f'"{pyw}" -s "{Path(__file__).resolve()}"'

    def _perform_platform_switch(self, target):
        """Готовит журнал и скрипт, запускает его отдельным процессом и закрывает лаунчер. False — ничего не изменилось."""
        try:
            plan = penv.begin_switch(self.root, target)
            helper = penv.write_helper(self.root, plan, os.getpid(), self._restart_command())
            flags = 0x08000000 | 0x00000200   # CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP
            env = {k: v for k, v in os.environ.items() if not k.startswith("_PYI") and k != "_MEIPASS2"}
            env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"   # exe из PyInstaller: новый запуск не должен брать распаковку старого
            subprocess.Popen(["cmd", "/c", str(helper)], cwd=str(self.root), creationflags=flags, close_fds=True, env=env)
        except Exception as e:
            self.console.system(tr("Переключение платформы не удалось: {0}", e), error=True)
            try:
                penv.recover(self.root)
            except Exception:
                pass
            return False
        self._platform_quitting = True
        QTimer.singleShot(300, self.close)
        return True

    def _platform_startup(self):
        if not self._platform_supported():
            return
        try:
            res = penv.finish_pending(self.root)
        except Exception as e:
            self.console.system(tr("Проверка переключения платформы: {0}", e), error=True)
            return
        self._refresh_platform()
        if not res or res["status"] == "busy":
            return
        label = lambda k: penv.BACKENDS.get(k, {}).get("label", k or "?")   # noqa: E731
        if res["status"] == "done":
            saved = self.cfg.setdefault("backend_options", {})
            old = self.current_options()
            if res.get("from"):
                saved[res["from"]] = old
            new, changes = penv.adapt_options(old, res["to"], saved.get(res["to"]))
            if new != old:
                self.apply_options(new)
                self._select_preset(CUSTOM)
            save_config(self.cfg)
            lines = [tr("Платформа переключена: {0}.", label(res["to"]))]
            for key, was, now in changes:
                if key == "attention":
                    lines.append(tr("Attention заменён на {0}: Sage/Flash Attention на AMD не работают. При возврате на NVIDIA прежние настройки вернутся.", now))
                elif key == "fp8_unet":
                    lines.append(tr("Включён fp8 для UNet: на AMD он работает не со всеми моделями."))
            self.console.system(lines[0])
            QMessageBox.information(self, APP_TITLE, "\n\n".join(lines))
        else:
            text = tr("Переключение на {0} не удалось, сборка осталась прежней.", label(res.get("to")))
            if res.get("message"):
                text += "\n\n" + res["message"]
            self.console.system(text, error=True)
            QMessageBox.warning(self, APP_TITLE, text)

    def _build_platform_settings(self, lay):
        pp, pl = panel(tr("Платформа (NVIDIA / AMD)"))
        row = QHBoxLayout()
        row.addWidget(QLabel(tr("Распаковка архива:")))
        self.cb_extract = QComboBox()
        for data, text in (("auto", tr("Авто")), ("7zip", "7-Zip"), ("py7zr", "py7zr")):
            self.cb_extract.addItem(text, data)
        self.cb_extract.setCurrentIndex(max(0, self.cb_extract.findData(self.cfg.get("backend_extract", "auto"))))
        self.cb_extract.currentIndexChanged.connect(lambda _: self._set_cfg("backend_extract", self.cb_extract.currentData()))
        row.addWidget(self.cb_extract)
        row.addStretch()
        pl.addLayout(row)
        self.lbl_platform_envs = muted("")
        pl.addWidget(self.lbl_platform_envs)
        row = QHBoxLayout()
        row.addWidget(button(tr("Открыть папку окружений"), lambda: self._open_dir(penv.store_dir(self.root)) if self.root else None))
        self.btn_platform_delete = button(tr("Удалить неактивное окружение…"), self._delete_platform_env, "Danger")
        row.addWidget(self.btn_platform_delete)
        row.addStretch()
        pl.addLayout(row)
        lay.addWidget(pp)
        self._platform_settings_panel = pp
        self._refresh_platform_settings()

    def _refresh_platform_settings(self):
        if not hasattr(self, "lbl_platform_envs"):
            return
        ok = self._platform_supported()
        self._platform_settings_panel.setVisible(ok)
        if not ok:
            return
        envs = penv.list_envs(self.root)
        if envs:
            text = tr("Подготовлено: {0}", ", ".join(f"{penv.BACKENDS.get(k, {}).get('label', k)} ({fmt_size(penv.dir_size(v))})" for k, v in envs.items()))
        else:
            text = tr("Неактивных окружений нет.")
        self.lbl_platform_envs.setText(text)
        self.btn_platform_delete.setEnabled(bool(envs))

    def _delete_platform_env(self):
        envs = penv.list_envs(self.root)
        if not envs or self._platform_busy():
            return
        key = next(iter(envs))
        if len(envs) > 1:
            items = [penv.BACKENDS.get(k, {}).get("label", k) for k in envs]
            item, ok = QInputDialog.getItem(self, APP_TITLE, tr("Какое окружение удалить?"), items, 0, False)
            if not ok:
                return
            key = list(envs)[items.index(item)]
        label = penv.BACKENDS.get(key, {}).get("label", key)
        if QMessageBox.question(self, APP_TITLE, tr("Удалить подготовленное окружение {0}? Его можно скачать заново при следующем переключении.", label)) != QMessageBox.Yes:
            return
        target = envs[key].parent
        self.btn_platform_delete.setEnabled(False)
        run_in_thread(self._bridge, ("platform_delete", key), lambda: shutil.rmtree(target))

    def _on_platform_deleted(self, key, error):
        if error is not None:
            self.console.system(tr("Не удалось удалить окружение: {0}", error), error=True)
        else:
            self.console.system(tr("Окружение удалено."))
        self._refresh_platform_settings()
        self._refresh_platform()

    # ── helpers ──
    @staticmethod
    def _reserve_text(v):
        return tr('выкл') if not v else f"{v:g}" + tr(' ГБ')

    def _set_reserve(self, v):
        try:
            v = round(max(0.0, float(v or 0)), 1)
        except (TypeError, ValueError):
            v = 0.0
        i = self.cb_reserve.findData(v)
        if i < 0:  # значение из старого конфига, которого нет в списке
            pos = sum(1 for x in RESERVE_VRAM_STEPS if x < v)
            self.cb_reserve.insertItem(pos, self._reserve_text(v), v)
            i = pos
        self.cb_reserve.setCurrentIndex(i)

    def _combo(self, items, tip):
        cb = QComboBox()
        for text, data in items:
            cb.addItem(tr(text), data)
        cb.setToolTip(tip)
        self._compact_combo(cb)
        cb.currentIndexChanged.connect(self._on_option_changed)
        return cb

    @staticmethod
    def _compact_combo(cb, chars=16):
        # не даём длинным пунктам раздувать минимальную ширину страницы
        cb.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        cb.setMinimumContentsLength(chars)
        cb.view().setMinimumWidth(cb.view().sizeHintForColumn(0) + 30)

    def _check(self, text, tip, option=True):
        c = QCheckBox(text)
        c.setToolTip(tip)
        if option:
            c.toggled.connect(self._on_option_changed)
        return c

    def _file_mode_combo(self, cfg_key):
        """Выбор способа переноса для папок Input / Output: копия, жёсткие ссылки или перемещение."""
        cb = QComboBox()
        for text, data in [(tr('Копировать'), "copy"), (tr("Жёсткие ссылки (мгновенно)"), "hardlink"),
                           (tr('Переместить'), "move")]:
            cb.addItem(text, data)
        cb.setToolTip(tr("«Жёсткие ссылки» — если обе сборки на одном диске: перенос мгновенный и не занимает места,\n"
                         "старую сборку потом можно удалить. На другом диске лаунчер просто скопирует файлы."))
        self._compact_combo(cb, 12)
        cb.setCurrentIndex(max(0, cb.findData(self.cfg.get(cfg_key, "copy"))))
        cb.currentIndexChanged.connect(lambda _: self._set_cfg(cfg_key, cb.currentData()))
        return cb

    def _set_cfg(self, key, value):
        self.cfg[key] = value
        save_config(self.cfg)
        if key == "backup_dir":
            self.disk_monitor.configure()
            self.disk_settings.sync()

    def _open_dir(self, path: Path):
        path = Path(path)
        if not path.exists() and self.root:
            path.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    # ── options / presets ──
    def current_options(self):
        return dict(vram=self.cb_vram.currentData(), attention=self.cb_attn.currentData(),
                    preview=self.cb_preview.currentData(), fast=self.chk_fast.isChecked(),
                    fp8_unet=self.chk_fp8.isChecked(), fp16_vae=self.chk_fp16vae.isChecked(),
                    no_smart_mem=self.chk_nosmart.isChecked(), reserve_vram=float(self.cb_reserve.currentData() or 0))

    def apply_options(self, opts):
        o = dict(DEFAULT_OPTIONS)
        o.update(opts or {})
        self._applying = True
        for cb, key in ((self.cb_vram, "vram"), (self.cb_attn, "attention"), (self.cb_preview, "preview")):
            cb.setCurrentIndex(max(0, cb.findData(o[key])))
        self.chk_fast.setChecked(bool(o["fast"]))
        self.chk_fp8.setChecked(bool(o["fp8_unet"]))
        self.chk_fp16vae.setChecked(bool(o["fp16_vae"]))
        self.chk_nosmart.setChecked(bool(o["no_smart_mem"]))
        self._set_reserve(o["reserve_vram"])
        self._applying = False
        self.cfg["options"] = self.current_options()
        save_config(self.cfg)
        self.update_command()

    def _fill_presets(self):
        self.cb_preset.blockSignals(True)
        self.cb_preset.clear()
        for name in BUILTIN_PRESETS:
            self.cb_preset.addItem(tr(name), name)
        for name in self.cfg.get("user_presets", {}):
            self.cb_preset.addItem(f"★  {name}", name)
        self.cb_preset.addItem(tr('— свои настройки —'), CUSTOM)
        self.cb_preset.blockSignals(False)

    def _select_preset(self, name):
        i = self.cb_preset.findData(name)
        if i < 0:
            i = self.cb_preset.findData(CUSTOM)
        self.cb_preset.blockSignals(True)
        self.cb_preset.setCurrentIndex(i)
        self.cb_preset.blockSignals(False)
        self.btn_del_preset.setEnabled(name in self.cfg.get("user_presets", {}))

    def _on_preset_changed(self, _):
        name = self.cb_preset.currentData()
        self.btn_del_preset.setEnabled(name in self.cfg.get("user_presets", {}))
        if name == CUSTOM:
            self._set_cfg("preset", CUSTOM)
            return
        opts = BUILTIN_PRESETS.get(name)
        if opts is None:
            opts = self.cfg.get("user_presets", {}).get(name, {})
        self.cfg["preset"] = name
        self.apply_options(opts)

    def _on_option_changed(self, *_):
        if self._applying:
            return
        if self.cb_preset.currentData() != CUSTOM:
            self._select_preset(CUSTOM)
            self.cfg["preset"] = CUSTOM
        self.cfg["options"] = self.current_options()
        save_config(self.cfg)
        self.update_command()

    def _on_misc_changed(self, *_):
        self.cfg["listen"] = self.chk_listen.isChecked()
        self.cfg["port"] = self.spin_port.value()
        self.cfg["auto_browser"] = self.chk_browser.isChecked()
        self.cfg["extra_args"] = self.edit_extra.text()
        self.cfg["upload_mib"] = self.spin_upload.value()
        for key, chk in self._flag_checks():
            self.cfg[key] = chk.isChecked()
        self.chk_arg_legacy.setEnabled(self.chk_arg_manager.isChecked())
        save_config(self.cfg)
        self.update_command()

    def _flag_checks(self):
        return [("arg_manager", self.chk_arg_manager), ("arg_manager_legacy", self.chk_arg_legacy),
                ("arg_upload", self.chk_arg_upload)]

    def save_preset(self):
        name, ok = QInputDialog.getText(self, tr('Новый пресет'), tr('Название пресета:'))
        name = (name or "").strip()
        if not ok or not name:
            return
        if name in BUILTIN_PRESETS or name == CUSTOM:
            QMessageBox.warning(self, APP_TITLE, tr('Такое имя занято встроенным пресетом.'))
            return
        self.cfg.setdefault("user_presets", {})[name] = self.current_options()
        self.cfg["preset"] = name
        save_config(self.cfg)
        self._fill_presets()
        self._select_preset(name)
        self.console.system(tr('Пресет «{0}» сохранён', name))

    def delete_preset(self):
        name = self.cb_preset.currentData()
        if name not in self.cfg.get("user_presets", {}):
            return
        if QMessageBox.question(self, APP_TITLE, tr('Удалить пресет «{0}»?', name)) != QMessageBox.Yes:
            return
        del self.cfg["user_presets"][name]
        self.cfg["preset"] = CUSTOM
        save_config(self.cfg)
        self._fill_presets()
        self._select_preset(CUSTOM)

    # ── команда ──
    def build_args(self, options=None):
        o = self.current_options() if options is None else options
        args = ["-s", os.path.join("ComfyUI", "main.py"), "--windows-standalone-build", "--disable-auto-launch"]
        flags = dict(self._flag_checks())
        if "arg_upload" in flags and flags["arg_upload"].isChecked():
            args.extend(["--max-upload-size",str(self.spin_upload.value())])
        for key, fl in LAUNCH_FLAGS:
            if flags[key].isChecked() and (key != "arg_manager_legacy" or flags["arg_manager"].isChecked()):
                args += fl
        if o["vram"]:
            args.append(o["vram"])
        if o["attention"]:
            args.append(o["attention"])
        if o["preview"]:
            args += ["--preview-method", o["preview"]]
        if o["fast"]:
            args.append("--fast")
        if o["fp8_unet"]:
            args.append("--fp8_e4m3fn-unet")
        if o["fp16_vae"]:
            args.append("--fp16-vae")
        if o["no_smart_mem"]:
            args.append("--disable-smart-memory")
        if o["reserve_vram"] and o["reserve_vram"] > 0:
            args += ["--reserve-vram", f"{o['reserve_vram']:g}"]
        if self.chk_listen.isChecked():
            args.append("--listen")
        if self.spin_port.value() != DEFAULT_PORT:
            args += ["--port", str(self.spin_port.value())]
        extra = self.edit_extra.text().strip()
        if extra:
            try:
                args += [t.strip('"') for t in shlex.split(extra, posix=False)]
            except ValueError:
                args += extra.split()
        return args

    def public_preset(self, index):
        name = self.cb_preset.itemData(index)
        if index == self.cb_preset.count()-1:
            return "custom", "custom"
        if name in BUILTIN_PRESETS:
            return name, "builtin"
        # Opaque, stable even if another saved profile is deleted or reordered.
        data = json.dumps([name, self.cfg.get("user_presets", {}).get(name)], sort_keys=True)
        return "profile-" + hashlib.sha256(data.encode()).hexdigest()[:16], "user"

    def requested_launch(self, params):
        from nd_runtime import Launch
        index = self.cb_preset.currentIndex()
        if "profile" in params:
            index = next((i for i in range(self.cb_preset.count())
                          if self.public_preset(i)[0] == params["profile"]), -1)
        if index < 0 or (index == self.cb_preset.count()-1 and index != self.cb_preset.currentIndex()):
            raise ValueError("unknown_profile")
        name = self.cb_preset.itemData(index)
        if index == self.cb_preset.currentIndex():
            options = self.current_options()
        else:
            saved = BUILTIN_PRESETS.get(name, self.cfg.get("user_presets", {}).get(name))
            if not isinstance(saved, dict) or set(saved) - DEFAULT_OPTIONS.keys():
                raise ValueError("invalid_profile")
            options = {**DEFAULT_OPTIONS, **saved}
        if "preview" in params:
            options["preview"] = params["preview"]
        if "reserve_vram_mib" in params:
            options["reserve_vram"] = params["reserve_vram_mib"]/1024
        for key, modes in (("vram", VRAM_MODES), ("attention", ATTENTION_MODES), ("preview", PREVIEW_MODES)):
            if options[key] not in [v for _,v in modes]:
                raise ValueError("invalid_profile")
        if (type(options["reserve_vram"]) not in (int,float) or options["reserve_vram"] not in RESERVE_VRAM_STEPS
                or any(type(options[k]) is not bool for k,v in DEFAULT_OPTIONS.items() if type(v) is bool)):
            raise ValueError("invalid_profile")
        if not is_root(self.root) or not self.python_exe.is_file() or not (self.root/"ComfyUI/main.py").is_file():
            raise ValueError("build_unavailable")
        port = self.spin_port.value()
        if port in (17863, self.api.port) or not 1024 <= port <= 65535:
            raise ValueError("invalid_port")
        argv = tuple(self.build_args(options))
        if not self.safe_control_args(argv, port):
            raise ValueError("conflicting_arguments")
        return Launch(self.public_preset(index)[0], port, argv, options)

    @staticmethod
    def safe_control_args(argv, port):
        # Keep locally configured extra options, but never let them redirect control or auto-open a browser.
        if not valid_upload(argv):
            return False
        ports = [i for i,a in enumerate(argv) if a.split("=",1)[0] == "--port"]
        if ports and (len(ports) != 1 or list(argv[ports[0]:ports[0]+2]) != ["--port",str(port)]):
            return False
        return not any(a.split("=",1)[0] in ("--auto-launch","--enable-agent",
                                             "--tls-keyfile","--tls-certfile") for a in argv)

    def command_text(self):
        parts = [os.path.join("python_embeded", "python.exe")] + self.build_args()
        return " ".join(f'"{p}"' if " " in p else p for p in parts)

    def update_command(self):
        if hasattr(self,"upload_state") and hasattr(self,"edit_extra"):
            argv=self.build_args()
            current=getattr(self,"_active_launch",None) if self.running else None
            self.upload_state.setText(upload_caption(argv,current.argv if current else None))
        if hasattr(self, "lbl_cmd"):
            self.lbl_cmd.setText(self.command_text())

    # ── статус ──
    def set_status(self, state):
        port = self.spin_port.value()
        m = {
            "stopped": (C["MUTED"], tr('Остановлен')),
            "starting": (C["YELLOW"], tr('Запускается…')),
            "running": (C["GREEN"], tr('Работает · {0}', self._short_url() or f'127.0.0.1:{port}')),
            "updating": (C["PINK"], tr('Обновление…')),
            "transfer": (C["PINK"], tr('Перенос…')),
        }
        color, text = m[state]
        self.state = state
        self.status_label.setText(f'<span style="color:{color}; font-size:16px;">●</span>&nbsp; <b>{text}</b>')
        if getattr(self, "tray", None):
            self.tray.setToolTip(f"{APP_TITLE}\nComfyUI: {text}")
        self.update_controls()

    def _idle_status(self):
        self.set_status("running" if self.running and self.server_url else ("starting" if self.running else "stopped"))

    def _short_url(self):
        return (self.server_url or "").replace("http://", "").rstrip("/")

    def update_controls(self):
        if not hasattr(self, "btn_start"):
            return
        busy = self.tasks.busy or self.transferring
        self.btn_start.setEnabled(bool(self.root) and not self.running and not busy)
        self.btn_stop.setEnabled(self.running)
        self.btn_restart.setEnabled(self.running)
        self.btn_open.setEnabled(self.running and bool(self.server_url))
        self.btn_start.setText(tr('●   РАБОТАЕТ') if self.running else tr('▶   ЗАПУСТИТЬ'))
        if getattr(self, "tray", None):
            self.act_start.setEnabled(self.btn_start.isEnabled())
            self.act_stop.setEnabled(self.running)
            self.act_browser.setEnabled(self.running and bool(self.server_url))

    # ── ComfyUI ──
    def has_package(self, name):
        site = self.root / "python_embeded" / "Lib" / "site-packages"
        try:
            return any(site.glob(name + "*"))
        except Exception:
            return False

    def _operation_busy(self, operation):
        if self._service_busy() or self.running or self.tasks.busy or self.transferring:
            return True
        if operation == ops.RESTORE and self.dl_tasks.busy:
            return True
        backup_job = getattr(self, "_backup_job", None)
        return bool(backup_job and (operation != ops.START or backup_job["kind"] == "restore"))

    def start_comfy(self):
        if not valid_upload(self.build_args()):
            QMessageBox.warning(self,APP_TITLE,tr("Проверьте --max-upload-size. Укажите один положительный лимит в МБ."))
            return
        result = self.operations.start(self.operations.owner, ops.Request(self.operations.target))
        if result.state in ("no_build", "wrong_target"):
            QMessageBox.warning(self, APP_TITLE, tr('Сначала укажи папку сборки ComfyUI в настройках.'))
            self.go("settings")
        elif result.state == "busy":
            self.console.system(tr('Дождись окончания текущей операции.'), error=True)
        return result

    def _schedule_start(self, delay):
        target = self.operations.target

        def start_if_current():
            if self.operations.target == target:
                self.start_comfy()

        QTimer.singleShot(delay, start_if_current)

    def _launch_comfy(self, job):
        from nd_runtime import Launch
        from nd_runtime_boot import controlled_args
        self._quiet_run = job.launch is not None
        self._run_identity = self._verified_owner = self._shutdown_ack = None
        self._cooperative = bool(getattr(getattr(self, "api", None), "listener", None))
        self._shutdown_ticket = None
        self._shutdown_channel = "pending" if self._cooperative else None
        self._run_findings = {}
        self._run_events, self._run_imports = [], {}
        run_event(self._run_events, "launch")
        o = job.launch.options if self._quiet_run else self.current_options()
        if o["attention"] == "--use-sage-attention" and not self.has_package("sageattention"):
            self.console.system(tr('SageAttention не найден в python_embeded — ComfyUI может не запуститься. Поставь его или выбери другой Attention.'), error=True)
        if o["attention"] == "--use-flash-attention" and not self.has_package("flash_attn"):
            self.console.system(tr('flash_attn не найден в python_embeded — ComfyUI может не запуститься.'), error=True)
        self._clear_generation_progress()
        if not self._quiet_run:
            self._ensure_example_image()
        self.console.system(tr('Запуск: ') + (" ".join(job.launch.argv) if self._quiet_run else self.command_text()))
        dec = codecs.getincrementaldecoder("utf-8")("replace")
        p = QProcess(self)
        p.setProgram(str(self.python_exe))
        args = list(job.launch.argv) if self._quiet_run else self.build_args()
        self._active_launch = job.launch
        if not self._quiet_run and hasattr(self, "cb_preset"):
            self._active_launch = Launch(self.public_preset(self.cb_preset.currentIndex())[0],
                                         self.spin_port.value(), tuple(args), o)
        self._launch_yaml = resolution.signature(Path(self.root) / "ComfyUI")
        self._run_flags = safe_flags(args)
        self.upload_state.setText(upload_caption(args,args))
        p.setArguments(controlled_args(args) if self._cooperative else args)
        p.setWorkingDirectory(str(self.root))
        import nd_editor
        env=make_env()
        if getattr(self, "api", None) and self.api.listener:
            self.api.prepare_editor(launching=True)
        self._editor_key=nd_editor.session(Path(self.root),env)
        p.setProcessEnvironment(env)
        p.setProcessChannelMode(QProcess.MergedChannels)

        def read_output():
            if self.proc is p:
                self.console.feed(dec.decode(bytes(p.readAllStandardOutput())), "comfy")

        p.readyReadStandardOutput.connect(read_output)
        if self._active_launch:
            def capture_identity():
                import psutil
                from nd_runtime_io import identity
                if self.proc is p:
                    try:
                        self._run_identity = identity(int(p.processId()))
                    except psutil.Error:
                        pass
            p.started.connect(capture_identity)
        p.finished.connect(read_output)  # Drain the final acknowledgement before dropping this process.
        p.finished.connect(lambda code, status: self._on_comfy_finished(p, code, status))
        p.errorOccurred.connect(lambda err: self._on_comfy_error(p, err))
        self.console.reset_stream("comfy")
        self._runtime_job = job
        self._stop_requested = False
        self.proc = p
        self.server_url = None
        p.start()
        # On Windows FailedToStart can arrive before start() returns.
        if self.proc is p and self.server_url is None:
            self.set_status("starting")
        if not self._quiet_run:
            self.go("console")

    def stop_comfy(self):
        if self.running:
            self.console.system(tr('Останавливаю ComfyUI…'))
            self._stop_requested = True
            self.proc.kill()

    def restart_comfy(self):
        if self.running:
            self._restart_pending = True
            self.stop_comfy()
        else:
            self.start_comfy()

    def open_browser(self):
        if self.server_url:
            self.open_url(self.server_url)

    def open_url(self, url):
        """Открывает ComfyUI в выбранном браузере; если он пропал — в системном."""
        exe = self.cfg.get("browser") or ""
        if exe and os.path.isfile(exe):
            try:
                flags = 0x00000008 | 0x00000200 if sys.platform == "win32" else 0  # DETACHED_PROCESS | NEW_PROCESS_GROUP
                subprocess.Popen([exe] + browser_args(exe, url, bool(self.cfg.get("browser_app_mode"))),
                                 close_fds=True, creationflags=flags)
                return
            except Exception as e:
                self.console.system(tr("Не удалось открыть браузер {0}: {1}", exe, e), error=True)
        elif exe:
            self.console.system(tr("Браузер не найден: {0} — открываю системный.", exe), error=True)
        QDesktopServices.openUrl(QUrl(url))

    def _fill_browsers(self):
        if not hasattr(self, "cb_browser"):
            return
        cur = self.cfg.get("browser") or ""
        items = [(tr("Системный браузер по умолчанию"), "")] + detect_browsers()
        if cur and not any(e.lower() == cur.lower() for _, e in items):
            items.append((re.split(r"[\\/]", cur)[-1], cur))
        self.cb_browser.blockSignals(True)
        self.cb_browser.clear()
        for name, exe in items:
            self.cb_browser.addItem(name, exe)
            if exe:
                self.cb_browser.setItemData(self.cb_browser.count() - 1, exe, Qt.ToolTipRole)
        idx = next((i for i, (_, e) in enumerate(items) if e.lower() == cur.lower()), 0)
        self.cb_browser.setCurrentIndex(idx)
        self.cb_browser.blockSignals(False)
        self._update_app_mode()

    def _update_app_mode(self):
        exe = self.cb_browser.currentData() or ""
        ok = bool(exe) and re.split(r"[\\/]", exe)[-1].lower() in CHROMIUM_EXES
        self.chk_app_mode.setEnabled(ok)

    # ── example.png ──
    CUSTOM_EXAMPLE = "nd_example_custom.png"

    def _update_example_ui(self):
        custom = self.cfg.get("example_custom") or ""
        src = Path(custom) if custom and Path(custom).is_file() else brand_dir() / "example.png"
        pm = QPixmap(str(src))
        self.lbl_example_thumb.setPixmap(pm.scaled(56, 56, Qt.KeepAspectRatio, Qt.SmoothTransformation) if not pm.isNull() else QPixmap())
        self.lbl_example_name.setText(tr("Своя картинка") if custom else tr("Встроенный логотип {0}", BRAND_NAME))
        on = self.chk_example.isChecked()
        for w in (self.lbl_example_thumb, self.lbl_example_name, self.btn_example_pick):
            w.setEnabled(on)
        self.btn_example_reset.setEnabled(on and bool(custom))

    def _on_example_toggled(self, on):
        self._set_cfg("example_replace", bool(on))
        self._update_example_ui()

    def pick_example_image(self):
        f, _ = QFileDialog.getOpenFileName(self, tr("Картинка для example.png"), "",
                                           tr("Картинки") + " (*.png *.jpg *.jpeg *.webp *.bmp)")
        if not f:
            return
        img = QImage(f)
        if img.isNull():
            QMessageBox.warning(self, APP_TITLE, tr("Не удалось открыть картинку."))
            return
        dst = app_dir() / self.CUSTOM_EXAMPLE  # копия в PNG рядом с лаунчером: исходник можно двигать и удалять
        if not img.save(str(dst), "PNG"):
            QMessageBox.warning(self, APP_TITLE, tr("Не удалось сохранить картинку: {0}", dst))
            return
        self._set_cfg("example_custom", str(dst))
        self._update_example_ui()
        if self.root:
            self.replace_example_image()

    def reset_example_image(self):
        self._set_cfg("example_custom", "")
        try:
            (app_dir() / self.CUSTOM_EXAMPLE).unlink()
        except OSError:
            pass
        self._update_example_ui()
        if self.root:
            self.replace_example_image()

    def _on_browser_chosen(self, _i):
        self._set_cfg("browser", self.cb_browser.currentData() or "")
        self._update_app_mode()

    def browse_browser(self):
        f, _ = QFileDialog.getOpenFileName(self, tr("Браузер для ComfyUI"), "", tr("Программы (*.exe)") + ";;* (*)")
        if f:
            self._set_cfg("browser", os.path.normpath(f))
            self._fill_browsers()

    def _on_comfy_finished(self, process, code, _status=None):
        if process is not self.proc:
            return
        self._last_exit_code = code
        run_event(self._run_events, "stopped")
        if code and not self._stop_requested and not self.server_url:
            observe_line(self._run_findings, self._run_events, self._run_imports, "failed to start")
        self.operations.finish(self._runtime_job, failed=bool(code) and not self._stop_requested)
        self._runtime_job = None
        self._clear_generation_progress()
        self.console.system(tr('ComfyUI остановлен (код {0})', code))
        self.proc = None
        self.server_url = None
        self.set_status("stopped")
        if self._restart_pending:
            self._restart_pending = False
            self._schedule_start(500)
        elif hasattr(self, "packages"):
            self.packages.stopped()

    def _on_comfy_error(self, process, err):
        if process is self.proc and err == QProcess.FailedToStart:
            observe_line(self._run_findings, self._run_events, self._run_imports, "failed to start")
            self.operations.finish(self._runtime_job, failed=True)
            self._runtime_job = None
            self._clear_generation_progress()
            self.console.system(tr('Не удалось запустить {0}', self.python_exe), error=True)
            self.proc = None
            self.server_url = None
            self._restart_pending = False
            self.set_status("stopped")

    def _on_line(self, line, source):
        if source != "comfy":
            return
        if line.startswith("ND_CONTROL "):
            self.api.runtime.message(line.strip())
            return
        if getattr(self, "_run_findings", None) is not None:
            observe_line(self._run_findings, self._run_events, self._run_imports, line)
        low = line.lower()
        if "got prompt" in low:
            self._clear_generation_progress()
        elif any(marker in low for marker in ("prompt executed", "processing interrupted", "exception during processing")):
            self._progress_hide.start(1500)
        m = re.search(r"To see the GUI go to:\s*(\S+)", line)
        # --listen reports one URL per interface. Only the first marks this run ready.
        quiet = getattr(self, "_quiet_run", False)
        if (m and self.server_url is None and self.running and not self._stop_requested
                and (not quiet or not self.api.listener)):
            url = m.group(1).replace("0.0.0.0", "127.0.0.1").replace("[::]", "[::1]")
            if not url.startswith("http"):
                url = "http://" + url
            self.server_url = url
            self.operations.ready(self._runtime_job)
            self.set_status("running")
            if not quiet and self.chk_browser.isChecked():
                self.open_browser()

    def _clear_generation_progress(self):
        self._progress_hide.stop()
        self._generation_progress = None
        self.pbar.hide()
        self.lbl_progress.setText("")

    def _on_progress(self, pct, text):
        # A single inference step can take minutes. Silence (even at 100% of an
        # intermediate node) is not completion of the workflow.
        self._progress_hide.stop()
        self._generation_progress = (pct, text)
        self.pbar.show()
        self.pbar.setValue(pct)
        self.lbl_progress.setText(text[-80:])

    # ── обновления ──
    def _ensure_idle(self, what=None):
        if self._service_busy():
            QMessageBox.information(self, APP_TITLE, tr("Дождись окончания обслуживания через API."))
            return False
        what = what or tr("обновлять файлы")
        if not self.root:
            QMessageBox.warning(self, APP_TITLE, tr('Сборка ComfyUI не найдена.'))
            return False
        if self.running:
            QMessageBox.information(self, APP_TITLE, tr('Сначала останови ComfyUI — {0} на ходу нельзя.', what))
            return False
        if self.tasks.busy or self.transferring or getattr(self, "_backup_job", None):
            QMessageBox.information(self, APP_TITLE, tr('Дождись окончания текущей операции.'))
            return False
        return True

    def _post_update_steps(self, kind):
        if not self.cfg.get("post_update_enabled", False) or not self.cfg.get("post_update_" + kind, kind == "comfy"):
            return []
        commands = parse_post_update_commands(self.cfg.get("post_update_commands", ""))
        if not commands:
            return []
        python_exe, cwd = self.python_exe, self.root
        def start_commands():
            if self.tasks.errors:
                self.console.system(tr("Команды после обновления пропущены: обновление завершилось с ошибкой."))
                return None
            def next_command(number, args):
                if self.tasks.errors:
                    return None
                return [(tr("Команда после обновления · строка {0}", number), python_exe, args, cwd)]
            return [lambda number=number, args=args: next_command(number, args) for number, args in commands]
        return [start_commands]

    def _torch_version(self):
        """Установленная версия torch (например 2.9.1+cu130) без его импорта; None, если не удалось узнать."""
        try:
            r = subprocess.run([str(self.python_exe), "-s", "-c", "import importlib.metadata as m; print(m.version('torch'))"],
                               capture_output=True, text=True, timeout=60, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            out = (r.stdout or "").strip().splitlines()
            return out[-1].strip() if r.returncode == 0 and out else None
        except Exception:
            return None

    def _torch_guard(self, before, tag):
        """После обновления зависимостей: если PyTorch остался без CUDA (pip взял сборку с PyPI), возвращает версию с тем же CUDA."""
        after = self._torch_version()
        if after is None or re.search(r"\+cu\d+$", after):
            if after:
                self.console.system(tr("PyTorch: {0} → {1}", before, after))
            return None
        self.console.system(tr("PyTorch после обновления: {0} — без поддержки CUDA. Возвращаю сборку {1} из индекса pytorch.org.", after, tag), error=True)
        return [(tr("Возврат PyTorch с CUDA ({0})", tag), self.python_exe,
                 ["-s", "-m", "pip", "install", "--force-reinstall", "--no-deps", "torch", "torchvision", "torchaudio",
                  "--index-url", f"https://download.pytorch.org/whl/{tag}"], self.root),
                lambda: self._torch_after_repair(before, tag)]

    def _torch_after_repair(self, before, tag):
        now = self._torch_version()
        if now and re.search(r"\+cu\d+$", now):
            self.console.system(tr("PyTorch: {0} → {1}", before, now))
        else:
            self.console.system(tr("PyTorch так и остался без CUDA ({0}). Запусти вручную: python_embeded\\python.exe -s -m pip install --force-reinstall torch torchvision torchaudio --index-url https://download.pytorch.org/whl/{1}", now or "?", tag), error=True)
            self.tasks.errors += 1
        return None

    def update_comfy(self, with_deps):
        if not self._ensure_idle():
            return
        if self._backup_before_update(lambda: self.update_comfy(with_deps)):
            return
        upd = self.root / "update"
        scripts = (["update_comfyui_and_python_dependencies.bat"] if with_deps else [])
        scripts.append("update_comfyui_stable.bat")
        for script in scripts:
            if not (upd / script).is_file():
                QMessageBox.warning(self, APP_TITLE, tr('Не найден штатный батник: {0}', upd / script))
                return
        # Keep the build's dependency/CUDA commands, then select stable last:
        # the dependencies batch can switch ComfyUI back to master.
        cmd = os.environ.get("COMSPEC", "cmd.exe")
        steps = [(tr('Обновление ComfyUI'), cmd,
                  ["/d", "/c", f"call {script} nopause <nul"], upd) for script in scripts]
        steps.append(self.replace_example_image)
        if with_deps and self.cfg.get("keep_cuda_torch", True):
            before = self._torch_version()
            m = re.search(r"\+(cu\d+)$", before or "")
            if m:
                steps.append(lambda b=before, t=m.group(1): self._torch_guard(b, t))
        try:
            steps += self._post_update_steps("comfy")
        except ValueError as exc:
            QMessageBox.warning(self, APP_TITLE, str(exc))
            return
        self.tasks.run(tr('Обновление ComfyUI'), steps, operation=ops.UPDATE)

    def example_source(self):
        """Картинка для подмены: своя (если выбрана и на месте) или встроенный логотип."""
        custom = self.cfg.get("example_custom") or ""
        if custom:
            if Path(custom).is_file():
                return Path(custom)
            self.console.system(tr("Своя картинка для example.png не найдена: {0} — использую встроенную.", custom), error=True)
        return brand_dir() / "example.png"

    def _ensure_example_image(self):
        # тихая проверка при запуске: если ComfyUI обновили мимо лаунчера (например, через Manager)
        if not self.cfg.get("example_replace", True):
            return
        try:
            src, dst = self.example_source(), self.comfy / "input" / "example.png"
            if src.exists() and dst.exists() and dst.read_bytes() != src.read_bytes():
                self.replace_example_image()
        except Exception:
            pass

    def replace_example_image(self):
        """После обновления ComfyUI кладёт в ComfyUI/input/example.png выбранную картинку (по умолчанию — встроенный логотип)."""
        if not self.cfg.get("example_replace", True):
            return None
        src = self.example_source()
        if not src.exists():
            self.console.system(tr('Логотип для example.png не найден в brand — пропускаю замену.'), error=True)
            return None
        dst = self.comfy / "input" / "example.png"
        try:
            dst.parent.mkdir(parents=True, exist_ok=True)
            if dst.exists():
                _make_writable(dst)
            shutil.copyfile(src, dst)
            self.console.system(tr("input/example.png заменён: {0}", src.name if self.cfg.get("example_custom") else BRAND_NAME))
        except Exception as e:
            self.console.system(tr('Не удалось заменить input/example.png: {0}', e), error=True)
        return None

    def refresh_nodes(self):
        if hasattr(self, "packages") and self.packages.isVisible():
            self.packages.refresh()
        self.tree.clear()
        git = find_git(self.root)
        self.lbl_git.setText(tr('<span style="color:{0}">● Git найден</span>', C["GREEN"]) if git
                             else tr('<span style="color:{0}">● Git не найден — обновление нод недоступно</span>', C["YELLOW"]))
        if hasattr(self, "lbl_install_git"):
            self.lbl_install_git.setText(
                tr('<span style="color:{0}">● Git найден — нода ставится через git clone и потом обновляется на вкладке «Обновления»</span>', C["GREEN"]) if git
                else tr('<span style="color:{0}">● Git не найден — ноды с GitHub скачаются архивом, но обновлять их через лаунчер не получится. Установи Git for Windows (git-scm.com).</span>', C["YELLOW"]))
            self._update_install_preview()
        if not self.root:
            self.lbl_nodes.setText(tr('Сборка не выбрана'))
            return
        dirs = list_node_dirs(self.comfy)
        off = 0
        for d in dirs:
            enabled = not d.name.endswith(".disabled")
            off += 0 if enabled else 1
            it = QTreeWidgetItem([node_base_name(d.name), tr('● вкл') if enabled else tr('○ выкл'),
                                  "git" if (d / ".git").exists() else "—",
                                  tr('есть') if (d / "requirements.txt").exists() else "—"])
            it.setData(0, Qt.UserRole, str(d))
            it.setForeground(1, QColor(C["GREEN"] if enabled else C["MUTED"]))
            if not enabled:
                it.setForeground(0, QColor(C["MUTED"]))
            self.tree.addTopLevelItem(it)
        self.lbl_nodes.setText(tr('{0} нод · отключено: {1}', len(dirs), off))

    def _selected_nodes(self):
        return [Path(it.data(0, Qt.UserRole)) for it in self.tree.selectedItems()]

    def update_nodes(self, all_nodes):
        dirs = list_node_dirs(self.comfy) if all_nodes and self.root else self._selected_nodes()
        self.packages.batch("update", [p for p in dirs if (p / ".git").exists() and not p.name.endswith(".disabled")])

    def _deps_steps(self, dirs):
        return [(f"pip · {d.name}", self.python_exe, ["-s", "-m", "pip", "install", "-r", "requirements.txt"], d)
                for d in dirs if (d / "requirements.txt").is_file()]

    def install_node_deps(self):
        if self.root:
            dirs = self._selected_nodes() or list_node_dirs(self.comfy)
            self.packages.batch("deps", [p for p in dirs if (p / "requirements.txt").is_file() and not p.name.endswith(".disabled")])

    def toggle_nodes(self):
        self.packages.batch("toggle", self._selected_nodes())

    def _on_task_started(self, title):
        self.console.system(f"━━ {title} ━━")
        self.set_status("updating")
        self.go("console")

    # ── установка нод ──
    def _update_install_preview(self):
        if not hasattr(self, "lbl_install_preview"):
            return
        urls = split_urls(self.edit_install.toPlainText())
        if not urls:
            self.lbl_install_preview.setText(tr('<span style="color:{0}">Нода установится в ComfyUI\\custom_nodes</span>', C["MUTED"]))
            return
        have = self._current_node_names()
        lines = []
        for u in urls[:12]:
            info = parse_repo_url(u)
            if not info:
                lines.append(tr('<span style="color:{0}">✗ {1} — не похоже на ссылку на репозиторий</span>', C["RED"], html.escape(u)))
            elif info["name"].lower() in have:
                lines.append(tr('<span style="color:{0}">● {1} — уже установлена (обновить можно на вкладке «Обновления»)</span>', C["YELLOW"], html.escape(info["name"])))
            else:
                br = tr(' · ветка {0}', html.escape(info["branch"])) if info["branch"] else ""
                lines.append(f'<span style="color:{C["GREEN"]}">✓ {html.escape(info["name"])}</span>'
                             f'<span style="color:{C["MUTED"]}"> → custom_nodes\\{html.escape(info["name"])}{br}</span>')
        if len(urls) > 12:
            lines.append(tr('<span style="color:{0}">…и ещё {1}</span>', C["MUTED"], len(urls) - 12))
        self.lbl_install_preview.setText("<br>".join(lines))

    def install_nodes(self):
        urls = split_urls(self.edit_install.toPlainText())
        if not urls:
            QMessageBox.information(self, APP_TITLE, tr('Вставь ссылку на репозиторий ноды.'))
            return
        if self.packages.defer(self.install_nodes) or not self._ensure_idle(tr('устанавливать ноды')):
            return
        bad = [u for u in urls if not parse_repo_url(u)]
        if bad:
            QMessageBox.warning(self, APP_TITLE, tr('Эти строки не похожи на ссылки на репозиторий:\n\n') + "\n".join(bad))
            return
        git = find_git(self.root)
        try:
            nodes.ensure_stopped(self.root)
            cn = nodes.folder(self.root, create=True)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, APP_TITLE, tr(str(exc)))
            return
        have = self._current_node_names()
        steps, targets, skipped, seen = [], [], [], set()
        for u in urls:
            info = parse_repo_url(u)
            key = info["name"].lower()
            if key in seen:
                continue
            seen.add(key)
            dest = cn / info["name"]
            if key in have or os.path.lexists(dest):
                skipped.append(info["name"])
                continue
            if not git and not info["zip"]:
                skipped.append(tr('{0} (нужен Git — это не GitHub)', info['name']))
                continue
            info["published"] = False
            steps.append(lambda package=info, path=dest: self._stage_node(package, path, git, install_deps))
            targets.append((info, dest))
        install_deps = self.chk_install_deps.isChecked()
        if skipped:
            self.console.system(tr('Пропущено (уже установлено или нужен Git): ') + ", ".join(skipped))
        if not targets:
            QMessageBox.information(self, APP_TITLE, tr('Нечего устанавливать:\n') + "\n".join(skipped))
            return
        if not git:
            self.console.system(tr('Git не найден — ноды скачиваются архивом. Обновлять их через лаунчер не получится.'), error=True)
        steps.append(lambda t=targets: self._finish_install(t))
        self.tasks.run(tr('Установка нод ({0})', len(targets)), steps)

    def _stage_node(self, info, dest, git, deps):
        root = self.root
        cn = nodes.folder(root)
        if dest.parent != cn:
            raise ValueError(tr("Папка или сборка изменилась. Обнови список."))
        nodes.unused(cn, dest.name)
        store = nodes.local(root, nodes.BIN)
        store.mkdir(exist_ok=True)
        nodes.directory(store)
        fresh = store / ("new-" + nodes.uuid4().hex)
        if git:
            args = ["clone", "--progress", "--recursive"] + (["-b", info["branch"]] if info["branch"] else [])
            command = ("git clone · " + dest.name, git, args + ["--", info["clone"], str(fresh)], store)
        else:
            command = (tr("Скачивание архива · {0}", dest.name), self.python_exe,
                       ["-s", "-c", ZIP_INSTALL_SCRIPT, info["zip"], str(fresh)], store)
        before = self.tasks.errors
        def publish():
            if self.tasks.errors != before:
                return
            nodes.directory(nodes.local(root, nodes.BIN))
            nodes.inspect_tree(fresh)
            nodes.unused(nodes.folder(root), dest.name)
            fresh.rename(dest)
            info["published"] = True
            if deps:
                return self._post_install_steps(dest)
        info["published"] = False
        return [command, publish]

    # ── установка воркфлоу «под ключ» ──
    def _pick_workflows(self):
        paths, _ = QFileDialog.getOpenFileNames(self, tr("Выбери воркфлоу (.json) или архив (.zip)"), "",
                                                tr("Воркфлоу (*.json *.zip)"))
        if paths:
            self._install_workflows_from_paths(paths)

    def dragEnterEvent(self, ev):
        if WfDropZone._paths(ev):
            ev.acceptProposedAction()

    def dropEvent(self, ev):
        paths = WfDropZone._paths(ev)
        if paths:
            ev.acceptProposedAction()
            self._install_workflows_from_paths(paths)

    def _install_workflows_from_paths(self, paths):
        if getattr(self, "_wf_dialog", None) is not None:
            return
        if not self._ensure_idle(tr("устанавливать воркфлоу")):
            return
        bundle = wfi.read_inputs(paths)
        for name, why in bundle.ignored:
            self.console.system(tr("Пропущено: {0} — {1}", name, why))
        for e in bundle.errors:
            self.console.system(tr("Ошибка чтения: {0}", e), error=True)
        if not bundle.workflows:
            QMessageBox.information(self, APP_TITLE, tr("Воркфлоу не найдены: поддерживаются файлы .json и архивы .zip с воркфлоу ComfyUI."))
            return
        self.go("workflows")
        WorkflowInstallDialog(self, bundle).exec()

    def _llm_roots(self):
        return [(tr("Эта сборка"), self.comfy / "models" / "LLM")] + [
            (r["name"], Path(p)) for r in getattr(self, "dl_roots", [])
            for k, p in r["folders"] if k.lower() == "llm"]

    def _checkout_steps(self, git, dest, ver, vers=()):
        """Версия из воркфлоу. Если разные узлы одной ноды записали разные версии, ставим самую новую из найденных:
        для коммитов — ту, от которой «происходят» остальные; для тегов — наибольший номер."""
        def git_ok(*args):
            try:
                return subprocess.run([git, *args], cwd=str(dest), capture_output=True, timeout=30,
                                      creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).returncode == 0
            except Exception:
                return True   # не смогли проверить — пробуем как есть

        def has(ref):
            return git_ok("rev-parse", "-q", "--verify", ref + "^{commit}")

        def resolve(v):
            cands = [v] if wfi.ver_kind(v) == "commit" else [v, "v" + v, v.lstrip("v")]
            return next((c for c in cands if has(c)), None)

        def num(ref):
            return tuple(int(x) for x in re.findall(r"\d+", ref)[:4])

        def run():
            if not dest.is_dir():
                return None
            order = list(dict.fromkeys([ver] + [v for v in vers if v]))
            found = [(v, r) for v in order for r in [resolve(v)] if r]
            missing = [v for v in order if v not in [f[0] for f in found]]
            for v in missing:
                self.console.system(tr("{0}: версия {1} из воркфлоу не найдена в репозитории.", dest.name, str(v)[:10]))
            if not found:
                self.console.system(tr("{0}: оставлена последняя версия.", dest.name))
                return []
            best = found[0]
            if len(found) > 1:
                if all(wfi.ver_kind(v) == "commit" for v, _ in found):
                    for v, r in found:
                        if all(r == o or git_ok("merge-base", "--is-ancestor", o, r) for _, o in found):
                            best = (v, r)
                            break
                    else:
                        self.console.system(tr("{0}: версии из воркфлоу идут разными ветками — взята самая частая.", dest.name))
                elif all(wfi.ver_kind(v) == "tag" for v, _ in found):
                    best = max(found, key=lambda f: num(f[1]))
                if best[0] != found[0][0] or len(found) > 1:
                    self.console.system(tr("{0}: в воркфлоу записано версий: {1}; выбрана самая новая — {2}.", dest.name, len(found), str(best[1])[:10]))
            return [(tr("Версия из воркфлоу · {0} @ {1}", dest.name, str(best[1])[:10]), git, ["checkout", "-q", best[1]], dest)]
        return run

    def _run_workflow_install(self, targets, deps, models, repair=()):
        if self._service_busy():
            QMessageBox.information(self, APP_TITLE, tr("Дождись окончания обслуживания через API."))
            return False
        git = find_git(self.root)
        try:
            nodes.ensure_stopped(self.root)
            cn = nodes.folder(self.root, create=True)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, APP_TITLE, tr(str(exc)))
            return
        have = self._current_node_names()
        steps, done, skipped = [], [], []
        for t in targets:
            dest = cn / t["name"]
            if not nodes.valid(t["name"]) or t["name"].lower() in have or os.path.lexists(dest):
                skipped.append(t["name"])
                continue
            if git:
                args = ["clone", "--progress", "--recursive"] + (["-b", t["branch"]] if t.get("branch") and not t.get("ver") else []) + [t["clone"], str(dest)]
                steps.append((f"git clone · {t['name']}", git, args, cn))
                if t.get("ver"):
                    steps.append(self._checkout_steps(git, dest, t["ver"], t.get("vers") or ()))
            elif t["host"] == "github.com":
                ref = t.get("ver") or t.get("branch") or "HEAD"
                steps.append((tr("Скачивание архива · {0}", t["name"]), self.python_exe,
                              ["-s", "-c", ZIP_INSTALL_SCRIPT, f"{t['page']}/archive/{ref}.zip", str(dest)], cn))
            else:
                skipped.append(tr("{0} (нужен Git — это не GitHub)", t["name"]))
                continue
            if deps:
                steps.append(lambda d=dest: self._post_install_steps(d))
            done.append((dict(name=t["name"], page=t["page"]), dest))
        if skipped:
            self.console.system(tr("Пропущено (уже установлено или нужен Git): ") + ", ".join(skipped))
        if done and not git:
            self.console.system(tr("Git не найден — ноды скачиваются архивом. Обновлять их через лаунчер не получится."), error=True)
        for path in repair:
            steps.append(lambda d=Path(path): self._post_install_steps(d))
        if done:
            steps.append(lambda t=done: self._finish_install(t))
            self.tasks.run(tr("Установка нод ({0})", len(done)), steps)
        elif repair:
            self.tasks.run(tr("Установка зависимостей нод"), steps)
        self.refresh_workflows()
        if models:
            self._queue_workflow_models(models)
        self.update_controls()

    def _queue_workflow_models(self, models):
        if not models:
            return False
        if self._service_busy():
            QMessageBox.information(self, APP_TITLE, tr("Дождись окончания обслуживания через API."))
            return False
        for m in models:
            checked = wf_downloads.inspect_link(m.get("url"))
            if not checked or checked[:2] != (m["url"], "file") or not wf_downloads.valid_target(m):
                return False
        jobs = self._plan_models(models)
        if jobs:
            info = {"source": "workflow"}
            msteps = []
            for j in jobs:
                q = dict(j, status="queued", source="workflow", info=info)
                q["f"] = dict(j["f"], original_url=j["f"]["url"])
                q["build_id"] = self.operations.target.build_id
                self.dl_queue.append(q)
                msteps += self._dl_steps(q)
            self._render_dl_queue()
            if self.dl_paused:
                self.console.system(tr("В очередь загрузок добавлено файлов: {0}", len(jobs)) + " · " + tr("загрузка на паузе"))
            elif self.dl_tasks.busy:
                self.dl_tasks.extend(msteps)
                self.console.system(tr("В очередь загрузок добавлено файлов: {0}", len(jobs)))
            else:
                self.dl_tasks.run(tr("Загрузка моделей ({0})", len(jobs)), msteps)
        self.update_controls()
        return bool(jobs)

    def _post_install_steps(self, dest: Path):
        if not dest.is_dir():
            return None  # клонирование не удалось — ставить нечего
        if dest.parent != nodes.folder(self.root) or not nodes.valid(dest.name):
            raise ValueError(tr("Недопустимое имя пакета."))
        nodes.inspect_tree(dest)
        steps = []
        if (dest / "requirements.txt").exists():
            steps.append((f"pip · {dest.name}", self.python_exe,
                          ["-s", "-m", "pip", "install", "-r", "requirements.txt"], dest))
        if (dest / "install.py").exists():
            steps.append((f"install.py · {dest.name}", self.python_exe, ["-s", "install.py"], dest))
        if not steps:
            self.console.system(tr('{0}: зависимостей нет', dest.name))
        return steps

    def _finish_install(self, targets):
        hist = self.cfg.get("install_history") or []
        ok_names = []
        for info, dest in targets:
            ok = info.get("published", True) and dest.is_dir() and not nodes.linked(dest) and any(dest.iterdir())
            if ok:
                ok_names.append(info["name"])
            hist.insert(0, dict(name=info["name"], url=info["page"], path=str(dest), ok=ok,
                                when=time.strftime("%d.%m.%Y %H:%M")))
        self._set_cfg("install_history", hist[:100])
        self._fill_install_history()
        if ok_names:
            self.edit_install.clear()
            self.console.system(tr('Установлено: ') + ", ".join(ok_names) + tr('. Перезапусти ComfyUI, чтобы ноды подхватились.'))
        return None

    def _fill_install_history(self):
        self.tree_install.clear()
        for h in self.cfg.get("install_history") or []:
            title = dict(remove="В корзину", toggle="Вкл / Выкл", update="Обновить", reinstall="Переустановка",
                         restore="Восстановить", purge="Удалить навсегда", deps="Зависимости", script="Выполнение install.py").get(h.get("action"))
            result = (("✓ " if h.get("ok") else "✗ ") + tr(title)) if title else (tr('✓ установлена') if h.get("ok") else tr('✗ ошибка'))
            it = QTreeWidgetItem([h.get("name", ""), result,
                                  h.get("when", ""), h.get("url", "")])
            it.setForeground(1, QColor(C["GREEN"] if h.get("ok") else C["RED"]))
            it.setForeground(3, QColor(C["MUTED"]))
            it.setData(0, Qt.UserRole, h.get("path", ""))
            it.setData(3, Qt.UserRole, h.get("url", ""))
            self.tree_install.addTopLevelItem(it)

    def _open_install_item(self, it, folder):
        if not it:
            QMessageBox.information(self, APP_TITLE, tr('Выбери ноду в истории.'))
            return
        if folder:
            p = Path(it.data(0, Qt.UserRole) or "")
            if it.data(0, Qt.UserRole) and p.is_dir():
                QDesktopServices.openUrl(QUrl.fromLocalFile(str(p)))
            else:
                QMessageBox.information(self, APP_TITLE, tr('Папки этой ноды уже нет.'))
        elif it.data(3, Qt.UserRole):
            QDesktopServices.openUrl(QUrl(it.data(3, Qt.UserRole)))

    def _clear_install_history(self):
        self._set_cfg("install_history", [])
        self._fill_install_history()

    def _manager_installed(self):
        """Встроенный Manager — pip-пакет comfyui_manager в python_embeded (флаг --enable-manager без него не заработает)."""
        try:
            sp = self.python_exe.parent / "Lib" / "site-packages"
            return (sp / "comfyui_manager").is_dir() or any(sp.glob("comfyui_manager-*.dist-info"))
        except Exception:
            return True

    def _refresh_manager_button(self):
        btn = getattr(self, "btn_manager_install", None)
        if btn is None or not self.root:
            return
        try:
            btn.setVisible(not self._manager_installed())
        except RuntimeError:
            pass

    def install_manager(self):
        if not self._ensure_idle(tr("устанавливать Manager")):
            return
        req = self.comfy / "manager_requirements.txt"
        if not req.is_file():
            QMessageBox.information(self, APP_TITLE, tr("В этой сборке ComfyUI нет файла manager_requirements.txt — встроенного Manager ещё нет. Обнови ComfyUI на вкладке «Обновления»."))
            return
        self.tasks.run(tr("Установка ComfyUI-Manager"), [
            ("pip · ComfyUI-Manager", self.python_exe, ["-s", "-m", "pip", "install", "-r", str(req)], self.comfy),
            lambda: self._refresh_manager_button()])

    def _on_task_finished(self, title, errors):
        self._refresh_manager_button()
        if errors:
            self.console.system(tr('{0}: завершено с ошибками ({1}). Пролистай консоль выше.', title, errors), error=True)
        else:
            self.console.system(tr('{0}: готово ✓', title))
        self.refresh_nodes()
        self.refresh_workflows()
        self._refresh_src_status()
        self._update_install_preview()
        self._idle_status()

    # ── перенос ──
    def browse_source(self):
        d = QFileDialog.getExistingDirectory(self, tr('Другая сборка ComfyUI'), self.edit_src.text() or str(app_dir()))
        if d:
            self.edit_src.setText(d)
            self.scan_source()

    def scan_source(self):
        path = self.edit_src.text().strip()
        src = resolve_comfy(path) if path else None
        self.tree_src.clear()
        self.src_comfy = None
        if not src:
            self.lbl_src.setText(tr('<span style="color:{0}">✗ ComfyUI не найден — нужна папка с ComfyUI/main.py или сама папка ComfyUI.</span>', C["RED"]))
            self.lbl_src_nodes.setText(tr('Ноды появятся после сканирования.'))
            return
        if self.root and src.resolve() == self.comfy.resolve():
            self.lbl_src.setText(tr('<span style="color:{0}">✗ Это текущая сборка — выбери другую.</span>', C["RED"]))
            return
        self.src_comfy = src
        self._set_cfg("transfer_source", path)
        self._show_source(src)

    def _show_source(self, src):
        parts = []
        models = src / "models"
        if models.is_dir():
            parts.append(tr('папок моделей: {0}', sum(1 for d in models.iterdir() if d.is_dir())))
        for name in ("input", "output"):
            if (src / name).is_dir():
                parts.append(tr('{0}: есть', name))
        if (src / "user").is_dir():
            parts.append(tr('настройки: есть'))
        self.lbl_src.setText(f'<span style="color:{C["GREEN"]}">✓ {html.escape(str(src))}</span>'
                             f'<br><span style="color:{C["MUTED"]}">{" · ".join(parts)}</span>')
        self.tree_src.blockSignals(True)
        for d in list_node_dirs(src):
            it = QTreeWidgetItem([node_base_name(d.name) + (tr(' (выкл)') if d.name.endswith(".disabled") else ""), "", tr('есть') if (d / "requirements.txt").exists() else "—"])
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
            it.setData(0, Qt.UserRole, str(d))
            self.tree_src.addTopLevelItem(it)
        self.tree_src.blockSignals(False)
        self._refresh_src_status(auto_mark=True)

    def _current_node_names(self):
        return {node_base_name(d.name).lower() for d in list_node_dirs(self.comfy)} if self.root else set()

    def _refresh_src_status(self, auto_mark=False):
        if not hasattr(self, "tree_src") or not self.src_comfy:
            return
        have = self._current_node_names()
        self.tree_src.blockSignals(True)
        for i in range(self.tree_src.topLevelItemCount()):
            it = self.tree_src.topLevelItem(i)
            name = node_base_name(Path(it.data(0, Qt.UserRole)).name).lower()
            exists = name in have
            it.setData(1, Qt.UserRole, exists)
            it.setText(1, tr('✓ есть') if exists else tr('✗ нет'))
            it.setForeground(1, QColor(C["GREEN"] if exists else C["PINK"]))
            it.setForeground(0, QColor(C["MUTED"] if exists else C["PINK"]))
            if auto_mark:
                it.setCheckState(0, Qt.Unchecked if exists else Qt.Checked)
        self.tree_src.blockSignals(False)
        self._update_src_nodes_label()

    def _update_src_nodes_label(self):
        n = self.tree_src.topLevelItemCount()
        miss = sum(1 for i in range(n) if not self.tree_src.topLevelItem(i).data(1, Qt.UserRole))
        checked = sum(1 for i in range(n) if self.tree_src.topLevelItem(i).checkState(0) == Qt.Checked)
        self.lbl_src_nodes.setText(tr('В источнике нод: {0} · недостающих: {1} · отмечено: {2}', n, miss, checked))

    def _mark_src_nodes(self, mode):
        self.tree_src.blockSignals(True)
        for i in range(self.tree_src.topLevelItemCount()):
            it = self.tree_src.topLevelItem(i)
            on = mode == "all" or (mode == "missing" and not it.data(1, Qt.UserRole))
            it.setCheckState(0, Qt.Checked if on else Qt.Unchecked)
        self.tree_src.blockSignals(False)
        self._update_src_nodes_label()

    def _need_source(self):
        if not self.src_comfy:
            QMessageBox.information(self, APP_TITLE, tr('Сначала укажи другую сборку и нажми «Сканировать».'))
            return False
        return True

    def transfer_selected_items(self):
        if not self._need_source() or not self._ensure_idle(tr('переносить файлы')):
            return
        src, dst = self.src_comfy, self.comfy
        jobs = []
        if self.chk_t_settings.isChecked():
            jobs.append(TransferJob(tr('настройки'), src / "user", dst / "user", exclude=("default/workflows",)))
        if self.chk_t_workflows.isChecked():
            jobs.append(TransferJob(tr('воркфлоу'), src / "user/default/workflows", dst / "user/default/workflows"))
        mode = self.cb_models_mode.currentData()
        data_jobs = []  # (режим, подпись, папка)
        if self.chk_t_models.isChecked() and mode != "link":
            data_jobs.append((mode, tr('модели'), "models"))
        if self.chk_t_input.isChecked():
            data_jobs.append((self.cb_input_mode.currentData(), "input", "input"))
        if self.chk_t_output.isChecked():
            data_jobs.append((self.cb_output_mode.currentData(), "output", "output"))
        moved = [label for m, label, _ in data_jobs if m == "move"]
        if moved and QMessageBox.question(
                self, APP_TITLE, tr("Будут ПЕРЕМЕЩЕНЫ: {0}. В исходной сборке их не останется. Продолжить?",
                                    ", ".join(moved))) != QMessageBox.Yes:
            return
        if self.chk_t_models.isChecked() and mode == "link":
            self.link_models(src)
        for m, label, folder in data_jobs:
            jobs.append(TransferJob(label, src / folder, dst / folder, move=(m == "move"), hardlink=(m == "hardlink")))
        if self.chk_t_yaml.isChecked():
            self.transfer_extra_yaml(src, alone=not jobs and not (self.chk_t_models.isChecked() and mode == "link"))
        if not jobs:
            if not (self.chk_t_models.isChecked() and mode == "link") and not self.chk_t_yaml.isChecked():
                QMessageBox.information(self, APP_TITLE, tr('Отметь, что переносить.'))
            return
        self.start_transfer(jobs, tr('Перенос: {0}', ', '.join(j.label for j in jobs)))

    def transfer_extra_yaml(self, src, alone=False):
        src_yaml = src / "extra_model_paths.yaml"
        if not src_yaml.is_file():
            self.console.system(tr("В исходной сборке нет extra_model_paths.yaml — переносить нечего."))
            if alone:
                QMessageBox.information(self, APP_TITLE, tr("В исходной сборке нет extra_model_paths.yaml — переносить нечего."))
            return False
        dst_yaml = self.comfy / "extra_model_paths.yaml"
        try:
            dst_text = dst_yaml.read_text("utf-8", errors="replace") if dst_yaml.exists() else ""
            text, added, skipped = merge_extra_model_paths(src_yaml.read_text("utf-8", errors="replace"),
                                                           str(src_yaml.parent), dst_text, self.comfy)
            if added:
                if dst_yaml.exists():
                    shutil.copy2(dst_yaml, dst_yaml.with_name("extra_model_paths.yaml.bak"))
                dst_yaml.write_text(text, "utf-8")
        except Exception as e:
            self.console.system(tr("Не удалось перенести extra_model_paths.yaml: {0}", e), error=True)
            return False
        msg = tr("extra_model_paths.yaml: добавлено секций {0}", len(added)) + (f" ({', '.join(added)})" if added else "")
        if skipped:
            msg += " · " + tr("пропущено (уже есть или указывают на эту сборку): {0}", ", ".join(skipped))
        self.console.system(msg)
        if alone:
            QMessageBox.information(self, APP_TITLE, msg)
        if added and hasattr(self, "cb_dl_root"):
            self.dl_roots = self._load_model_roots()
            self._fill_root_combo()
        return True

    def link_models(self, src):
        yaml = self.comfy / "extra_model_paths.yaml"
        text = yaml.read_text("utf-8") if yaml.exists() else ""
        block = build_extra_paths_block(src, text)
        if block is None:
            self.console.system(tr('Модели этой сборки уже подключены (или папка models пуста).'))
            QMessageBox.information(self, APP_TITLE, tr('Модели этой сборки уже подключены или папка models пуста.'))
            return
        try:
            with open(yaml, "a", encoding="utf-8") as f:
                f.write(block)
            self.console.system(tr('Модели подключены через extra_model_paths.yaml: {0}', src / 'models'))
            QMessageBox.information(self, APP_TITLE, tr('Модели подключены через extra_model_paths.yaml.\nComfyUI увидит их после перезапуска.'))
        except Exception as e:
            self.console.system(tr('Не удалось записать extra_model_paths.yaml: {0}', e), error=True)

    def transfer_nodes(self, only_missing):
        if not self._need_source() or not self._ensure_idle(tr('переносить ноды')):
            return
        items = [self.tree_src.topLevelItem(i) for i in range(self.tree_src.topLevelItemCount())]
        if only_missing:
            items = [it for it in items if not it.data(1, Qt.UserRole)]
        else:
            items = [it for it in items if it.checkState(0) == Qt.Checked]
        if not items:
            QMessageBox.information(self, APP_TITLE, tr('Недостающих нод нет — всё уже на месте.') if only_missing
                                    else tr('Отметь ноды в списке.'))
            return
        existing = [it for it in items if it.data(1, Qt.UserRole)]
        if existing and QMessageBox.question(
                self, APP_TITLE, tr('{0} из отмеченных нод уже есть в текущей сборке — их файлы будут заменены версией из источника. Продолжить?', len(existing))) != QMessageBox.Yes:
            return
        have = {node_base_name(d.name).lower(): d for d in list_node_dirs(self.comfy)}
        jobs, dsts = [], []
        for it in items:
            s = Path(it.data(0, Qt.UserRole))
            d = have.get(node_base_name(s.name).lower(), self.comfy / "custom_nodes" / s.name)
            jobs.append(TransferJob(tr('нода {0}', s.name), s, d, policy="replace"))
            dsts.append(d)
        self._xfer_nodes = dsts
        self.start_transfer(jobs, tr('Перенос кастом-нод ({0})', len(jobs)))

    def start_transfer(self, jobs, title):
        if self._service_busy():
            QMessageBox.information(self, APP_TITLE, tr("Дождись окончания обслуживания через API."))
            return False
        self.console.system(f"━━ {title} ━━")
        self.xfer_panel.show()
        self.xfer_bar.setValue(0)
        self.lbl_xfer.setText(tr('Подготовка…'))
        th = QThread(self)
        w = TransferWorker(jobs, self.cb_policy.currentData(), gentle=self.chk_gentle.isChecked())
        w.moveToThread(th)
        th.started.connect(w.run)
        w.progress.connect(self._on_xfer_progress)
        w.log.connect(self._on_xfer_log)  # метод окна → вызов в GUI-потоке (лямбда выполнилась бы в рабочем)
        w.done.connect(self._on_xfer_done)
        w.done.connect(th.quit)
        th.finished.connect(w.deleteLater)
        th.finished.connect(th.deleteLater)
        self._xfer_thread, self._xfer_worker = th, w
        self._xfer_title = title
        self.set_status("transfer")
        th.start()

    def _on_xfer_log(self, msg):
        self.console.system(msg, error=msg.startswith(tr('Ошибка')))

    def _on_xfer_progress(self, pct, text):
        self.xfer_bar.setValue(pct)
        self.lbl_xfer.setText(text[-90:])

    def cancel_transfer(self):
        if self._xfer_worker:
            self._xfer_worker.cancel()
            self.lbl_xfer.setText(tr('Отмена…'))

    def _on_xfer_done(self, st):
        self._xfer_thread = None
        self._xfer_worker = None
        msg = (tr('{0}: перенесено файлов {1} ({2}), пропущено {3}, ошибок {4}', self._xfer_title, st['copied'], fmt_size(st['bytes']), st['skipped'], st['errors']) + (tr(", из них жёсткими ссылками: {0}", st["linked"]) if st.get("linked") else "")
               + (tr(' — ОТМЕНЕНО') if st["cancelled"] else ""))
        self.console.system(msg, error=bool(st["errors"]))
        self.lbl_xfer.setText(msg)
        QTimer.singleShot(6000, lambda: None if self.transferring else self.xfer_panel.hide())
        nodes, self._xfer_nodes = self._xfer_nodes, []
        self.refresh_nodes()
        self._refresh_src_status()
        self.refresh_workflows()
        self._idle_status()
        if nodes and not st["cancelled"] and self.chk_t_deps.isChecked():
            steps = self._deps_steps(nodes)
            if steps:
                self.tasks.run(tr('Зависимости перенесённых нод'), steps)

    # ── воркфлоу ──
    def refresh_workflows(self):
        if not hasattr(self, "tree_wf"):
            return
        self.ndesc = NDescIndex.load(self.utils_dir) if self.root else NDescIndex()
        for fname, err in self.ndesc.errors:
            self.console.system(tr('Файл описаний {0}: {1}', fname, err), error=True)
        self.tree_wf.clear()
        wdir = self.workflows_dir
        files = sorted(wdir.rglob("*.json"), key=lambda p: [s.lower() for s in p.relative_to(wdir).parts]) \
            if self.root and wdir.is_dir() else []
        folders = {}
        described = 0
        for f in files:
            key = f.name.casefold()
            self.ndesc.copies[key] = self.ndesc.copies.get(key, 0) + 1
        for f in files:
            rel = f.relative_to(wdir)
            parent = self.tree_wf.invisibleRootItem()
            acc = []
            for part in rel.parts[:-1]:
                acc.append(part)
                key = "/".join(acc)
                if key not in folders:
                    fi = QTreeWidgetItem([part])
                    fi.setIcon(0, QIcon(draw_icon("folder", 16, C["CYAN"])))
                    fi.setData(0, Qt.UserRole + 1, "folder")
                    parent.addChild(fi)
                    fi.setExpanded(True)
                    folders[key] = fi
                parent = folders[key]
            entry = self.ndesc.find(rel.as_posix())
            title = f.stem  # в списке всегда имя файла; title из .ndesc участвует только в поиске
            it = QTreeWidgetItem([title])
            it.setData(0, Qt.UserRole, str(f))
            it.setData(0, Qt.UserRole + 1, rel.as_posix())
            it.setToolTip(0, rel.as_posix())
            if entry:
                described += 1
                tags = " ".join(as_list(entry.get("tags")))
                it.setData(0, Qt.UserRole + 2, f"{title} {f.name} {entry.get('title', '')} {entry.get('category', '')} {tags} {entry.get('short', '')}".lower())
            else:
                it.setData(0, Qt.UserRole + 2, f"{title} {f.name}".lower())
                if self.ndesc.loaded:
                    it.setForeground(0, QColor(C["MUTED"]))
            parent.addChild(it)
        has_desc = self.ndesc.loaded and bool(self.ndesc.by_path)
        if has_desc:
            names = ", ".join(f.name for f in self.ndesc.files)
            self.lbl_wf.setText(tr('Воркфлоу: {0} · с описанием: {1} · файлы описаний: {2}', len(files), described, names))
        elif self.ndesc.loaded or self.ndesc.errors:
            self.lbl_wf.setText(tr("Воркфлоу: {0} · файл описаний пустой или повреждён", len(files)))
        else:
            self.lbl_wf.setText(tr('Воркфлоу: {0} · файл описаний в utils\\*.ndesc не найден', len(files)))
        # Даже без NDESC доступны сведения из графа и управление доступом.
        self.wf_desc_panel.setVisible(bool(files))
        self.filter_workflows(self.edit_wf_search.text())
        self.show_workflow(None)

    def filter_workflows(self, text):
        q = (text or "").strip().lower()

        def walk(item):
            visible_any = False
            for i in range(item.childCount()):
                ch = item.child(i)
                if ch.data(0, Qt.UserRole + 1) == "folder":
                    vis = walk(ch)
                else:
                    vis = not q or q in (ch.data(0, Qt.UserRole + 2) or "")
                ch.setHidden(not vis)
                visible_any = visible_any or vis
            return visible_any
        walk(self.tree_wf.invisibleRootItem())

    @staticmethod
    def _workflow_path(item):
        raw = item.data(0, Qt.UserRole) if item else None
        return Path(raw) if raw else None

    def _current_wf_path(self):
        return self._workflow_path(self.tree_wf.currentItem())

    def _empty_view(self, text):
        self.wf_view.set_entry(f'<div style="margin-top:60px; text-align:center; color:{C["MUTED"]}; font-size:15px;">'
                             f'{html.escape(text)}</div>')

    def show_workflow(self, item):
        path = self._workflow_path(item)
        self.btn_wf_reveal.setEnabled(bool(path))
        self.btn_wf_copy.setEnabled(bool(path))
        self.btn_wf_api.setEnabled(bool(path and path.suffix.lower() == ".json"))
        self._wf_seq = getattr(self, "_wf_seq", 0) + 1
        if not path:
            self._empty_view(tr('Выбери воркфлоу слева.'))
            return
        rel = item.data(0, Qt.UserRole + 1)
        match, card = self.ndesc.match(rel)
        snap = self.api.snapshot()
        self._empty_view(tr("Проверяю…"))

        def work():
            catalog, dependencies = nd_inspection.context(snap)
            try:
                with open(path, "rb") as stream:
                    graph = json.loads(stream.read(8 * 1024 * 1024))
                if not isinstance(graph, dict):
                    raise ValueError()
                rows = resolution.model_rows(graph, card, objects=dependencies.objects if dependencies else None)
                classes = dependencies.check(graph) if dependencies else []
            except (OSError, TypeError, AttributeError, ValueError, RecursionError):
                rows, classes = resolution.model_rows({}, card), []
            checked = [(m, catalog.lookup(m)) for m in rows[:256]]
            return card or {}, rel, match, checked, classes
        run_in_thread(self._bridge, ("wf_card", self._wf_seq, snap.target), work)

    def render_entry(self, e, rel, match="exact", checked=(), classes=()):
        esc = html.escape
        cyan, pink, muted_c, green, red = DESC["HEAD"], DESC["TAG"], C["MUTED"], DESC["OK"], DESC["BAD"]
        out = [f'<h2 style="margin:0 0 4px 0; color:{DESC["TEXT"]};">{esc(Path(rel).stem)}</h2>']
        out.append(f'<p style="color:{muted_c};">NDESC · {resolution_text(match)} · '
                   + tr("Справка не подтверждает совместимость") + "</p>")
        header = "".join(out)
        out = []
        meta = []
        if e.get("category"):
            meta.append(f'<span style="color:{cyan}; font-weight:700;">● {esc(str(e["category"]))}</span>')
        tags = as_list(e.get("tags"))
        if tags:
            meta.append(f'<span style="color:{pink};">{" ".join("#" + esc(str(t)) for t in tags)}</span>')
        if meta:
            out.append("<p>" + " &nbsp; ".join(meta) + "</p>")
        if e.get("short"):
            out.append(f'<p style="color:{muted_c}; font-size:14px;"><i>{esc(str(e["short"]))}</i></p>')
        prev = e.get("preview")
        if prev:
            base = self.ndesc.base_dir(e) or self.utils_dir
            pp = Path(prev) if Path(prev).is_absolute() else base / prev
            if pp.exists():
                pm = QPixmap(str(pp))
                if not pm.isNull():
                    w = min(pm.width(), max(200, self.wf_view.viewport().width() - 30))
                    out.append(f'<p><img src="{QUrl.fromLocalFile(str(pp)).toString()}" width="{w}"></p>')
        desc = e.get("description")
        if desc:
            if isinstance(desc, list):
                desc = "\n".join(str(x) for x in desc)
            doc = QTextDocument()
            doc.setMarkdown(str(desc))
            body = re.search(r"<body[^>]*>(.*)</body>", doc.toHtml(), re.S)
            out.append(body.group(1) if body else esc(str(desc)))
        steps = as_list(e.get("steps"))
        if steps:
            out.append(tr('<h3 style="color:{0};">Как пользоваться</h3><ol>', cyan))
            out += [f"<li>{esc(str(s))}</li>" for s in steps]
            out.append("</ol>")
        if checked:
            out.append(tr('<h3 style="color:{0};">Модели</h3><table cellspacing="0" cellpadding="3">', cyan))
            out.append('<tr><td>'+esc(model_counts(checked))+'</td></tr>')
            for m, result in checked:
                name, folder = str(m["name"]), str(m.get("folder") or "")
                color = green if result["status"] == "found" else red if result["status"] == "missing" else C["YELLOW"]
                mark = f'<span style="color:{color};">{esc(model_status(result))}</span>'
                active = m["role"] in resolution.evidence.ACTIVE
                if not active and not m["profile_required"]:
                    mark = f'<span style="color:{muted_c};">{esc(model_status(result))}</span>'
                extra = [esc(folder),esc(model_role(m)),esc(" / ".join(model_origins(m)))]
                paths = []
                for hit in result["matches"]:
                    path = Path(hit["path"])
                    try:
                        short = str(path.relative_to(self.root))
                    except ValueError:
                        short = name
                    paths.append(f'№{hit["priority"] or "—"} &nbsp; {esc(short)}')
                if m.get("size"):
                    extra.append(esc(str(m["size"])))
                if m.get("note"):
                    extra.append(esc(str(m["note"])))
                link = tr(' &nbsp;<a href="{0}">скачать</a>', esc(wf_downloads.selected(m)["url"])) if resolution.can_offer(m,result) else ""
                out.append(f'<tr><td><b>{esc(name)}</b> &nbsp; {mark}<br>'
                           f'<span style="color:{muted_c};">{" · ".join(extra)}</span>{link}')
                if paths:
                    out.append(f'<br><span style="color:{muted_c};">' + "<br>".join(paths) + "</span>")
                out.append("</td></tr>")
            out.append("</table>")
        req = []
        if e.get("vram"):
            req.append(f"<b>VRAM:</b> {esc(str(e['vram']))}")
        if e.get("time"):
            req.append(tr('<b>Время генерации:</b> {0}', esc(str(e['time']))))
        if req:
            out.append(tr('<h3 style="color:{0};">Требования</h3><p>', cyan) + "<br>".join(req) + "</p>")
        links = []
        if e.get("video"):
            links.append(tr('<a href="{0}">▶ Видео-разбор</a>', esc(str(e["video"]))))
        for l in as_list(e.get("links")):
            if isinstance(l, dict) and l.get("url"):
                links.append(f'<a href="{esc(str(l["url"]))}">{esc(str(l.get("title") or l["url"]))}</a>')
        if links:
            out.append("<p>" + " &nbsp;·&nbsp; ".join(links) + "</p>")
        foot = [esc(rel)]
        for key, lbl in (("version", "v"), ("updated", tr('обновлено ')), ("author", tr('автор: '))):
            if e.get(key):
                foot.append(f"{lbl}{esc(str(e[key]))}")
        out.append(f'<p style="color:{muted_c}; font-size:11px; margin-top:14px;">{" · ".join(foot)}</p>')
        return header, render_classes(classes) if classes else "", "".join(out)

    # ── папки / ссылки ──
    def open_rel(self, rel):
        if not self.root:
            QMessageBox.warning(self, APP_TITLE, tr('Сначала укажи папку сборки в настройках.'))
            return
        path = self.root / Path(rel)
        if rel.endswith(".yaml"):
            if not path.exists():
                ex = path.with_name("extra_model_paths.yaml.example")
                if ex.exists():
                    shutil.copy(ex, path)
                    self.console.system(tr('Создан extra_model_paths.yaml из примера'))
                else:
                    QMessageBox.information(self, APP_TITLE, tr('Файл extra_model_paths.yaml не найден.'))
                    return
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
            return
        self._open_dir(path)

    def rebuild_links(self):
        while self.links_grid.count():
            it = self.links_grid.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        links = load_links()
        if not links:
            self.links_grid.addWidget(muted(tr('Ссылки не заданы.'), False), 0, 0)
            return
        cols = 4
        bdir = brand_dir()
        for i, l in enumerate(links):
            url = str(l["url"]).strip()
            if not re.match(r"^[a-z]+://", url):
                url = "https://" + url
            b = button(l.get("title") or link_host(url), lambda _=False, u=url: QDesktopServices.openUrl(QUrl(u)), "Link")
            b.setCursor(Qt.PointingHandCursor)
            b.setToolTip(url)
            b.setIconSize(QSize(22, 22))
            pm = QPixmap(str(bdir / l["icon"])) if l.get("icon") else QPixmap()
            b.setIcon(QIcon(pm) if not pm.isNull() else QIcon(draw_icon("link", 22, gradient=True)))
            self.links_grid.addWidget(b, i // cols, i % cols)
        for c in range(cols):
            self.links_grid.setColumnStretch(c, 1)

    # ── сборка ──
    def set_root(self, path, quiet=False):
        if not path:
            return
        if not is_root(path):
            if not quiet:
                QMessageBox.warning(self, APP_TITLE, tr('В этой папке должны быть python_embeded\\python.exe и ComfyUI\\main.py.'))
            self.refresh_root_state()
            return
        selected = Path(path)
        if selected == self.root and ops.build_id(selected) == self.operations.target.build_id:
            return
        if self._platform_busy() or not self.operations.bind(selected):
            self.edit_root.setText(str(self.root or ""))
            self.console.system(tr('Дождись окончания текущей операции.'), error=True)
            return
        if self.root != selected:
            self._run_findings = None
        self.root = selected
        self.disk_monitor.configure()
        self.disk_settings.sync()
        self.api.publish()
        self._set_cfg("root", str(self.root))
        self.edit_root.setText(str(self.root))
        self.console.system(tr('Сборка: {0}', self.root))
        self.refresh_root_state()

    def browse_root(self):
        d = QFileDialog.getExistingDirectory(self, tr('Папка сборки ComfyUI'), str(self.root or app_dir()))
        if d:
            self.set_root(d)

    def auto_root(self):
        r = detect_root()
        if r:
            self.set_root(str(r))
        else:
            QMessageBox.information(self, APP_TITLE, tr('Не нашёл сборку рядом с лаунчером. Укажи папку вручную.'))

    def refresh_root_state(self):
        ok = bool(self.root) and is_root(self.root)
        if ok:
            self.lbl_root.setText(tr('<span style="color:{0}">✓ Найдены python_embeded и ComfyUI</span>', C["GREEN"]))
        else:
            self.lbl_root.setText(tr('<span style="color:{0}">✗ Сборка не найдена</span>', C["RED"]))
        for c in self.folder_cards:
            c.setEnabled(ok)
        self.refresh_nodes()
        self.refresh_workflows()
        self._refresh_src_status()
        self._refresh_platform()
        self.update_controls()

    # ── профиль из ярлыка ──
    def current_profile(self):
        return dict(preset=self.cb_preset.currentData(), options=self.current_options(),
                    listen=self.chk_listen.isChecked(), port=self.spin_port.value(), extra=self.edit_extra.text(),
                    flags={k: c.isChecked() for k, c in self._flag_checks()})

    def apply_profile(self, prof):
        """Настройки из ярлыка действуют на этот запуск и не перезаписывают сохранённые настройки лаунчера."""
        if not isinstance(prof, dict):
            return
        self._restore_profile(prof)
        self.console.system(tr('Настройки из ярлыка: пресет «{0}»', tr(prof.get('preset') or CUSTOM)))

    def _restore_profile(self, prof):
        """Выставляет виджеты по профилю, не трогая сохранённый конфиг."""
        saved = json.dumps(self.cfg)
        try:
            self.apply_options(prof.get("options") or {})
            self.chk_listen.setChecked(bool(prof.get("listen")))
            self.spin_port.setValue(int(prof.get("port") or DEFAULT_PORT))
            self.edit_extra.setText(str(prof.get("extra") or ""))
            for k, c in self._flag_checks():  # старые ярлыки без flags — все флаги включены, как раньше
                c.setChecked(bool((prof.get("flags") or {}).get(k, True)))
            name = prof.get("preset")
            known = name in BUILTIN_PRESETS or name in self.cfg.get("user_presets", {})
            self._select_preset(name if known else CUSTOM)
        finally:
            self.cfg = json.loads(saved)
            save_config(self.cfg)
        self.update_command()

    # ── смена языка ──
    def _sync_lang_buttons(self):
        for code, b in getattr(self, "lang_buttons", {}).items():
            b.setChecked(code == get_lang())

    def _appearance_busy(self):
        return bool(self.tasks.busy or self.transferring or self.dl_tasks.busy
                    or self._backup_job or self._service_busy() or self.packages.pending
                    or not self.btn_fetch.isEnabled())

    def set_language(self, code):
        if code == get_lang():
            self._sync_lang_buttons()
            return
        if self._appearance_busy():
            QMessageBox.information(self, APP_TITLE, tr("Сменить язык можно после окончания текущей операции."))
            self._sync_lang_buttons()
            return
        self._set_cfg("lang", code)
        set_lang(code)
        install_qt_translator(code)
        self.rebuild_ui()

    def set_theme(self, tid):
        if tid not in THEMES or tid == get_theme():
            return
        if self._appearance_busy():
            QMessageBox.information(self, APP_TITLE, tr("Сменить тему можно после окончания текущей операции."))
            for t, b in getattr(self, "theme_buttons", {}).items():
                b.setChecked(t == get_theme())
            return
        self._set_cfg("theme", tid)
        apply_theme(tid)
        icon = make_icon()
        self.setWindowIcon(icon)
        QApplication.instance().setWindowIcon(icon)
        self.rebuild_ui()

    def rebuild_ui(self):
        """Пересобирает интерфейс на новом языке. ComfyUI, консоль и введённые данные сохраняются."""
        page = next((k for k, i in self.page_index.items() if i == self.stack.currentIndex()), "launch")
        prof = self.current_profile()
        keep = dict(install=self.edit_install.toPlainText(), search=self.edit_wf_search.text(),
                    model_url=self.edit_model_url.text(), file_filter=self.edit_file_filter.text(),
                    src=self.edit_src.text(), state=getattr(self, "state", "stopped"))
        area = self.stack.currentWidget()
        scroll = area.verticalScrollBar().value() if isinstance(area, QScrollArea) else 0
        api_port = self.api.spin.value()
        platform = self.cb_platform.currentData()
        backup_label = self.edit_backup_label.text()
        expanded = self.btn_post_commands.isChecked(), self.btn_mp_yaml.isChecked()
        transfer = {k: getattr(self, k).isChecked() for k in
                    ("chk_t_settings", "chk_t_workflows", "chk_t_models", "chk_t_input", "chk_t_output", "chk_t_yaml")}
        src_checks = {it.data(0, Qt.UserRole): it.checkState(0) for it in
                      (self.tree_src.topLevelItem(i) for i in range(self.tree_src.topLevelItemCount()))}
        selected_nodes = set(self._selected_nodes())
        file_checks = [self.tree_files.topLevelItem(i).checkState(0) for i in range(self.tree_files.topLevelItemCount())]
        editor = self._mp_edit
        if editor:
            rows = self._mp_rows()
            for i, row in enumerate(rows):
                row["files"] = self.tree_mp_types.topLevelItem(i).text(2)
            editor = dict(editor, title=self.edit_mp_title.text(), rows=rows, is_default=self.chk_mp_default.isChecked())
        packages = self.packages
        package_state = packages.currentIndex(), packages.search.text(), packages.filters.currentIndex()
        packages.seq += 1  # ignore late results from a retired widget
        current = packages.list.currentItem()
        package_path = getattr(current.data(0, Qt.UserRole), "path", None) if current else None
        self.console.setParent(None)  # консоль не удаляем вместе со старым интерфейсом
        old = self.centralWidget()
        self._build_ui()
        if old is not None:
            old.deleteLater()
        self._restore_profile(prof)
        self.edit_install.setPlainText(keep["install"])
        self.edit_wf_search.setText(keep["search"])
        self.edit_src.setText(keep["src"])
        self.edit_model_url.setText(keep["model_url"])
        self.edit_file_filter.setText(keep["file_filter"])
        self.edit_backup_label.setText(backup_label)
        self.api.spin.setValue(api_port)
        self.btn_post_commands.setChecked(expanded[0])
        self.btn_mp_yaml.setChecked(expanded[1])
        if editor:
            self._mp_open_editor(editor)
        self.packages.setCurrentIndex(package_state[0])
        self.packages.search.setText(package_state[1])
        self.packages.filters.setCurrentIndex(package_state[2])
        self.packages.checked = packages.checked.copy()
        self.tree_files.blockSignals(True)
        for i, state in enumerate(file_checks):
            self.tree_files.topLevelItem(i).setCheckState(0, state)
        self.tree_files.blockSignals(False)
        self._update_dl_summary()
        self.refresh_root_state()
        index = self.cb_platform.findData(platform)
        if index >= 0:
            self.cb_platform.setCurrentIndex(index)
        for i in range(self.tree.topLevelItemCount()):
            item = self.tree.topLevelItem(i)
            item.setSelected(Path(item.data(0, Qt.UserRole)) in selected_nodes)
        for name, checked in transfer.items():
            getattr(self, name).setChecked(checked)
        if self.src_comfy is not None and self.src_comfy.is_dir():
            self._show_source(self.src_comfy)
            for i in range(self.tree_src.topLevelItemCount()):
                item = self.tree_src.topLevelItem(i)
                item.setCheckState(0, src_checks.get(item.data(0, Qt.UserRole), Qt.Unchecked))
        if self.tray:
            self.tray.hide()
            self.tray.deleteLater()
            self.tray = None
        self._setup_tray()
        self.set_status(keep["state"])
        QTimer.singleShot(0, self._fit_min_width)
        self.go(page)
        if page == "install":
            self.packages.keep = package_path
        area = self.stack.currentWidget()
        if scroll and isinstance(area, QScrollArea):
            QTimer.singleShot(0, area, lambda: area.verticalScrollBar().setValue(scroll))

    # ── ярлык на рабочий стол ──
    def open_shortcut_dialog(self):
        if sys.platform != "win32":
            QMessageBox.information(self, APP_TITLE, tr('Ярлыки создаются только в Windows.'))
            return
        if not self.root:
            QMessageBox.warning(self, APP_TITLE, tr('Сначала укажи папку сборки ComfyUI в настройках.'))
            return
        dlg = QDialog(self)
        dlg.setWindowTitle(tr('Ярлык на рабочий стол'))
        dlg.setMinimumWidth(520)
        lay = QVBoxLayout(dlg)
        lay.setContentsMargins(22, 20, 22, 20)
        lay.setSpacing(12)
        t = QLabel(tr('Ярлык быстрого запуска ComfyUI'))
        t.setObjectName("PanelTitle")
        lay.addWidget(t)
        lay.addWidget(muted(tr('Пресет: {0}. Аргументы запуска сохранятся в ярлыке такими, какие они сейчас на вкладке «Запуск».', self.cb_preset.currentText())))
        lay.addWidget(muted(tr('Название ярлыка'), False))
        name = QLineEdit(self.cfg.get("shortcut_name") or "ComfyUI Neural Dreamer")
        lay.addWidget(name)
        chk_min = QCheckBox(tr('Запускать лаунчер в свёрнутом виде'))
        chk_min.setChecked(bool(self.cfg.get("shortcut_minimized")))
        lay.addWidget(chk_min)
        hint = muted("")
        lay.addWidget(hint)

        def upd_hint():
            if not chk_min.isChecked():
                hint.setText(tr('Лаунчер откроется как обычно и сразу запустит ComfyUI.'))
            elif self.cfg.get("minimize_to_tray") and self.tray:
                hint.setText(tr('Лаунчер стартует в трее (у часов) и запустит ComfyUI, окно открывать не нужно.'))
            else:
                hint.setText(tr('Лаунчер свернётся на панель задач. Чтобы он прятался в трей, включи «Сворачивать в трей» в настройках лаунчера.'))
        chk_min.toggled.connect(upd_hint)
        upd_hint()
        row = QHBoxLayout()
        row.addStretch()
        row.addWidget(button(tr('Отмена'), dlg.reject))
        row.addWidget(button(tr('Создать ярлык'), dlg.accept, "Accent"))
        lay.addLayout(row)
        if dlg.exec() != QDialog.Accepted:
            return
        self.cfg["shortcut_name"] = name.text().strip() or "ComfyUI Neural Dreamer"
        self.cfg["shortcut_minimized"] = chk_min.isChecked()
        save_config(self.cfg)
        self.create_shortcut(self.cfg["shortcut_name"], chk_min.isChecked())

    def create_shortcut(self, name, minimized):
        args = ["--autostart"] + (["--minimized"] if minimized else []) + ["--profile=" + encode_profile(self.current_profile())]
        if getattr(sys, "frozen", False):
            target, argstr, icon = sys.executable, " ".join(args), f"{sys.executable},0"
        else:
            pyw = self.root / "python_embeded" / "pythonw.exe"
            target = str(pyw if pyw.exists() else Path(sys.executable).with_name("pythonw.exe"))
            argstr = f'-s "{Path(__file__).resolve()}" ' + " ".join(args)
            ico = app_dir() / "nd_icon.ico"
            icon = f"{ico},0" if ico.exists() else f"{target},0"
        safe = re.sub(r'[\\/:*?"<>|]+', "", name).strip() or "ComfyUI"
        ps = ("$d=[Environment]::GetFolderPath('Desktop');"
              "$p=Join-Path $d ($env:ND_NAME + '.lnk');"
              "$s=(New-Object -ComObject WScript.Shell).CreateShortcut($p);"
              "$s.TargetPath=$env:ND_TARGET;$s.Arguments=$env:ND_ARGS;$s.WorkingDirectory=$env:ND_WORKDIR;"
              "$s.IconLocation=$env:ND_ICON;$s.Description=$env:ND_DESC;$s.WindowStyle=1;$s.Save();"
              "[Console]::OutputEncoding=[Text.Encoding]::UTF8;Write-Output $p")
        env = os.environ.copy()
        env.update(ND_NAME=safe, ND_TARGET=str(target), ND_ARGS=argstr, ND_WORKDIR=str(app_dir()),
                   ND_ICON=icon, ND_DESC=tr('Запуск ComfyUI · {0}', BRAND_NAME))
        try:
            r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", ps],
                               env=env, capture_output=True, timeout=30, creationflags=0x08000000)
            out = r.stdout.decode("utf-8", "replace").strip()
            if r.returncode != 0:
                raise RuntimeError(r.stderr.decode("utf-8", "replace").strip() or tr('код {0}', r.returncode))
            self.console.system(tr('Ярлык создан: {0}', out or safe))
            QMessageBox.information(self, APP_TITLE, tr('Ярлык «{0}» создан на рабочем столе.', safe))
        except Exception as e:
            self.console.system(tr('Не удалось создать ярлык: {0}', e), error=True)
            QMessageBox.warning(self, APP_TITLE, tr('Не удалось создать ярлык:\n{0}', e))

    # ── трей ──
    def _setup_tray(self):
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        self.tray = QSystemTrayIcon(make_icon(), self)
        menu = QMenu(self)

        def act(text, fn):
            a = menu.addAction(text)
            a.triggered.connect(fn)
            return a
        act(tr('Открыть лаунчер'), self.bring_to_front)
        self.act_approvals = act("", self._open_approvals)
        menu.addSeparator()
        self.act_start = act(tr('Запустить ComfyUI'), self.start_comfy)
        self.act_stop = act(tr('Остановить ComfyUI'), self.stop_comfy)
        self.act_browser = act(tr('Открыть ComfyUI в браузере'), self.open_browser)
        menu.addSeparator()
        act(tr('Выход'), self.quit_from_tray)
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self._on_tray_activated)
        self.tray.setToolTip(APP_TITLE)
        self.tray.setVisible(bool(self.cfg.get("minimize_to_tray")))
        self._tray_approvals(len(self.api.pending_ids))
        self.update_controls()

    def _tray_approvals(self, count):
        if not self.tray:
            return
        self.act_approvals.setVisible(bool(count))
        self.act_approvals.setText(tr("Подтверждения") + f" ({count})")
        icon = self.windowIcon()
        if count:
            pixmap = icon.pixmap(64, 64)
            painter = QPainter(pixmap)
            painter.setRenderHint(QPainter.Antialiasing)
            painter.setPen(QPen(QColor(C["BG"]), 3))
            painter.setBrush(QColor(C["YELLOW"]))
            painter.drawEllipse(36, 2, 26, 26)
            painter.end()
            icon = QIcon(pixmap)
        self.tray.setIcon(icon)

    def _open_approvals(self):
        self.bring_to_front()
        if not QApplication.activeModalWidget():
            self.api.open_pending()

    def _tray_enabled(self):
        return bool(self.tray) and bool(self.cfg.get("minimize_to_tray"))

    def _on_tray_toggled(self, on):
        self._set_cfg("minimize_to_tray", bool(on))
        if self.tray:
            self.tray.setVisible(bool(on))
        elif on:
            QMessageBox.information(self, APP_TITLE, tr('Системный трей недоступен — лаунчер будет сворачиваться на панель задач.'))

    def _on_tray_activated(self, reason):
        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick):
            if self.isVisible() and not self.isMinimized():
                self.hide_to_tray(notify=False)
            else:
                self.bring_to_front()

    def hide_to_tray(self, notify=True):
        if not self._tray_enabled():
            self.showMinimized()
            return
        self.tray.setVisible(True)
        self.hide()
        if notify and not self._tray_hint_shown:
            self._tray_hint_shown = True
            self.tray.showMessage(APP_TITLE, tr('Лаунчер свёрнут в трей. ComfyUI продолжает работать.'),
                                  make_icon(), 3000)

    def bring_to_front(self, browser_handoff=False):
        self.show()
        if self.isMinimized():
            if self.windowState() & Qt.WindowMaximized:
                self.showMaximized()
            else:
                self.showNormal()
        self.setWindowState((self.windowState() & ~Qt.WindowMinimized) | Qt.WindowActive)
        self.raise_()
        self.activateWindow()
        if sys.platform == "win32":
            try:
                release = raise_window_windows(int(self.winId()), ensure_visible=browser_handoff)
                if release:
                    QTimer.singleShot(250, release)
            except Exception as exc:
                self.console.system(tr("Не удалось поднять окно лаунчера: {0}", exc), error=True)

    def quit_from_tray(self):
        self.bring_to_front()
        self.close()

    def changeEvent(self, e):
        super().changeEvent(e)
        if e.type() == QEvent.WindowStateChange and self.isMinimized() and self._tray_enabled():
            QTimer.singleShot(0, self.hide_to_tray)

    # ── повторный запуск лаунчера ──
    def handle_remote(self, argv):
        if "--mcp-tray" in argv:
            return
        cli = parse_cli(argv)
        if not cli["autostart"]:
            self.bring_to_front()
            return
        if self.running:  # ComfyUI уже работает — просто откроем его
            if self.server_url:
                self.open_browser()
            if not cli["minimized"]:
                self.bring_to_front()
            return
        if cli["profile"] and not self.tasks.busy and not self.transferring:
            self.apply_profile(cli["profile"])
        if not cli["minimized"]:
            self.bring_to_front()
        self._schedule_start(200)

    # ── окно ──
    def showEvent(self, e):
        super().showEvent(e)
        if not getattr(self, "_fitted", False):
            self._fitted = True
            QTimer.singleShot(0, self._fit_min_width)
        if sys.platform == "win32" and not self._dark_applied:
            self._dark_applied = True
            try:
                import ctypes
                v = ctypes.c_int(1)
                ctypes.windll.dwmapi.DwmSetWindowAttribute(int(self.winId()), 20, ctypes.byref(v), ctypes.sizeof(v))
            except Exception:
                pass

    def closeEvent(self, e):
        if self._service_busy():
            QMessageBox.information(self, APP_TITLE, tr("Дождись окончания обслуживания через API."))
            e.ignore()
            return
        if getattr(self, "_platform_quitting", False):
            e.accept()
            if self.tray:
                self.tray.hide()
            QApplication.quit()
            return
        job = getattr(self, "_backup_job", None)
        if job:   # прерванное восстановление оставит сборку наполовину старой — не даём закрыть
            if job["kind"] != "create":
                QMessageBox.information(self, APP_TITLE, tr("Идёт работа с бэкапом — дождись окончания."))
                e.ignore()
                return
            if QMessageBox.question(self, APP_TITLE, tr("Идёт создание точки восстановления. Прервать и выйти?")) != QMessageBox.Yes:
                e.ignore()
                return
            job["cancel"] = True
        if self.running or self.tasks.busy or self.transferring or self.dl_tasks.busy:
            what = (tr('ComfyUI ещё работает') if self.running else
                    tr('Идёт перенос файлов') if self.transferring else
                    tr("Идёт загрузка моделей") if self.dl_tasks.busy else tr('Идёт обновление'))
            if QMessageBox.question(self, APP_TITLE, tr('{0}. Остановить и выйти?', what)) != QMessageBox.Yes:
                e.ignore()
                return
            self.tasks.kill()
            if self.dl_tasks.busy:
                self.pause_downloads(quiet=True)   # недокачанное остаётся: при новой загрузке того же файла она продолжится
            if self._xfer_worker:
                self._xfer_worker.cancel()
                self._xfer_thread.quit()
                self._xfer_thread.wait(5000)
            if self.running:
                self._stop_requested = True
                self.proc.kill()
                self.proc.waitForFinished(3000)
        e.accept()
        if self.tray:
            self.tray.hide()
        QApplication.quit()


# ───────────────────── редактор ссылок (только для автора сборки) ─────────────

# Links Editor translations are independent of the main window's saved language.
_EDITOR_TRANSLATIONS = {
    "en": {
        "ссылки для сборки": "build links",
        "Ссылки, которые будут зашиты в ND_Launcher.exe": "Links to embed in ND_Launcher.exe",
        "Пользователи сборки их не увидят в настройках и не смогут изменить. Иконки скачиваются с сайтов автоматически при сохранении; можно выбрать и свою картинку.": "Users of the build cannot see or change these links in Settings. Website icons are downloaded automatically when saving; you can also select a custom image.",
        "Название": "Name", "Иконка": "Icon", "+  Добавить": "+  Add", "−  Удалить": "−  Remove",
        "Своя иконка…": "Custom icon…", "Перекачать иконки": "Redownload icons", "Сохранить": "Save",
        "Выбери строку со ссылкой.": "Select a link row first.", "Картинки (*.png *.ico *.jpg *.jpeg *.webp *.svg)": "Images (*.png *.ico *.jpg *.jpeg *.webp *.svg)",
        "Скачиваю иконки…": "Downloading icons…", "Сохранено ссылок: {0}": "Saved links: {0}",
        "не удалось скачать иконку для": "Could not download an icon for",
    },
    "zh": {
        "ссылки для сборки": "构建链接",
        "Ссылки, которые будут зашиты в ND_Launcher.exe": "将嵌入 ND_Launcher.exe 的链接",
        "Пользователи сборки их не увидят в настройках и не смогут изменить. Иконки скачиваются с сайтов автоматически при сохранении; можно выбрать и свою картинку.": "发行版本的用户无法在设置中查看或修改这些链接。保存时会自动下载网站图标，也可以选择自定义图片。",
        "Название": "名称", "Иконка": "图标", "+  Добавить": "+  添加", "−  Удалить": "−  删除",
        "Своя иконка…": "自定义图标…", "Перекачать иконки": "重新下载图标", "Сохранить": "保存",
        "Выбери строку со ссылкой.": "请先选择一条链接。", "Картинки (*.png *.ico *.jpg *.jpeg *.webp *.svg)": "图片 (*.png *.ico *.jpg *.jpeg *.webp *.svg)",
        "Скачиваю иконки…": "正在下载图标…", "Сохранено ссылок: {0}": "已保存链接：{0}",
        "не удалось скачать иконку для": "无法下载图标：",
    },
}


def editor_tr(source):
    return _EDITOR_TRANSLATIONS.get(get_lang(), {}).get(source, source)


class LinksEditor(QDialog):
    """Открывается через ND_Links_Editor.bat (nd_launcher.py --edit-links).
    Правит brand/links.json рядом с исходником; build_exe.bat зашивает brand внутрь .exe."""

    def __init__(self, bdir: Path):
        super().__init__()
        self.bdir = Path(bdir)
        self.setWindowTitle(f"{APP_TITLE} · {editor_tr('ссылки для сборки')}")
        self.setWindowIcon(make_icon())
        self.resize(900, 560)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 20, 22, 20)
        lay.setSpacing(12)
        t = QLabel(editor_tr("Ссылки, которые будут зашиты в ND_Launcher.exe"))
        t.setObjectName("PageTitle")
        lay.addWidget(t)
        lay.addWidget(muted(editor_tr("Пользователи сборки их не увидят в настройках и не смогут изменить. "
                            "Иконки скачиваются с сайтов автоматически при сохранении; можно выбрать и свою картинку.")))
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels([editor_tr("Название"), "URL", editor_tr("Иконка")])
        self.table.verticalHeader().hide()
        self.table.setIconSize(QSize(20, 20))
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        columns(self, self.table, "links", [180, 330, 112], (1,))
        lay.addWidget(self.table, 1)
        row = QHBoxLayout()
        row.addWidget(button(editor_tr("+  Добавить"), lambda: self._add_row({})))
        row.addWidget(button(editor_tr("−  Удалить"), self._remove, "Danger"))
        row.addWidget(button("↑", lambda: self._move(-1)))
        row.addWidget(button("↓", lambda: self._move(1)))
        row.addWidget(button(editor_tr("Своя иконка…"), self._pick_icon))
        row.addWidget(button(editor_tr("Перекачать иконки"), lambda: self._save(force_icons=True, close=False)))
        row.addStretch()
        row.addWidget(button(editor_tr("Сохранить"), lambda: self._save(close=True), "Accent"))
        lay.addLayout(row)
        self.status = muted("", False)
        lay.addWidget(self.status)
        for l in load_links(self.bdir):
            self._add_row(l)

    def _add_row(self, l):
        r = self.table.rowCount()
        self.table.insertRow(r)
        title = QTableWidgetItem(str(l.get("title", "")))
        self.table.setItem(r, 0, title)
        self.table.setItem(r, 1, QTableWidgetItem(str(l.get("url", ""))))
        ic = QTableWidgetItem(str(l.get("icon", "")))
        ic.setFlags(ic.flags() & ~Qt.ItemIsEditable)
        self.table.setItem(r, 2, ic)
        self._refresh_icon(r)

    def _refresh_icon(self, r):
        rel = self.table.item(r, 2).text()
        pm = QPixmap(str(self.bdir / rel)) if rel else QPixmap()
        self.table.item(r, 0).setIcon(QIcon(pm) if not pm.isNull() else QIcon(draw_icon("link", 20, gradient=True)))

    def _rows(self):
        out = []
        for r in range(self.table.rowCount()):
            get = lambda c: (self.table.item(r, c).text().strip() if self.table.item(r, c) else "")
            if get(1):
                d = {"title": get(0) or link_host(get(1)), "url": get(1)}
                if get(2):
                    d["icon"] = get(2)
                out.append(d)
        return out

    def _remove(self):
        r = self.table.currentRow()
        if r >= 0:
            self.table.removeRow(r)

    def _move(self, delta):
        r = self.table.currentRow()
        n = r + delta
        if r < 0 or n < 0 or n >= self.table.rowCount():
            return
        rows = self._rows_raw()
        rows[r], rows[n] = rows[n], rows[r]
        self.table.setRowCount(0)
        for l in rows:
            self._add_row(l)
        self.table.selectRow(n)

    def _rows_raw(self):
        return [{"title": self.table.item(r, 0).text(), "url": self.table.item(r, 1).text(),
                 "icon": self.table.item(r, 2).text()} for r in range(self.table.rowCount())]

    def _pick_icon(self):
        r = self.table.currentRow()
        if r < 0:
            QMessageBox.information(self, APP_TITLE, editor_tr("Выбери строку со ссылкой."))
            return
        f, _ = QFileDialog.getOpenFileName(self, editor_tr("Иконка"), "", editor_tr("Картинки (*.png *.ico *.jpg *.jpeg *.webp *.svg)"))
        if not f:
            return
        url = self.table.item(r, 1).text().strip()
        dst = self.bdir / "icons" / (link_slug(url) + Path(f).suffix.lower())
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(f, dst)
        self.table.item(r, 2).setText(dst.relative_to(self.bdir).as_posix())
        self._refresh_icon(r)

    def _save(self, close=True, force_icons=False):
        links = self._rows()
        self.status.setText(editor_tr("Скачиваю иконки…"))
        QApplication.processEvents()
        msgs = []
        fetch_link_icons(self.bdir, links, force=force_icons, log=msgs.append)
        self.bdir.mkdir(parents=True, exist_ok=True)
        (self.bdir / "links.json").write_text(json.dumps({"links": links}, ensure_ascii=False, indent=2) + "\n", "utf-8")
        self.table.setRowCount(0)
        for l in links:
            self._add_row(l)
        fails = [m for m in msgs if m.startswith("не удалось")]
        self.status.setText(editor_tr("Сохранено ссылок: {0}").format(len(links)) +
                            (" · " + "; ".join(editor_tr("не удалось скачать иконку для") +
                                               m[len("не удалось скачать иконку для"):] for m in fails) if fails else ""))
        if close and not fails:
            self.accept()


def main():
    if "--fetch-icons" in sys.argv:  # вызывается из build_exe.bat перед сборкой
        bdir = app_dir() / "brand"
        links = load_links(bdir)
        if fetch_link_icons(bdir, links, log=print):
            (bdir / "links.json").write_text(json.dumps({"links": links}, ensure_ascii=False, indent=2) + "\n", "utf-8")
        return
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("ND.ComfyUILauncher")
        except Exception:
            pass
    app = QApplication(sys.argv)
    app.setApplicationName(APP_TITLE)
    app.setStyle(LauncherStyle())
    app.setStyleSheet(build_qss())
    app.setWindowIcon(make_icon())
    if "--edit-links" in sys.argv:
        # Optional editor-only locale, e.g. --edit-links --lang en.
        if "--lang" in sys.argv:
            ix = sys.argv.index("--lang")
            if ix + 1 < len(sys.argv) and sys.argv[ix + 1] in ("ru", "en", "zh"):
                set_lang(sys.argv[ix + 1])
        install_qt_translator(get_lang())
        if getattr(sys, "frozen", False):
            QMessageBox.information(None, APP_TITLE, tr('Ссылки зашиты в эту сборку и не редактируются.'))
            return
        LinksEditor(app_dir() / "brand").exec()
        return
    # уже запущен? — передаём ему аргументы (он развернётся / запустит ComfyUI) и выходим
    key = instance_key()
    sock = QLocalSocket()
    sock.connectToServer(key)
    if sock.waitForConnected(700):
        if sys.platform == "win32":
            try:
                import ctypes
                ctypes.windll.user32.AllowSetForegroundWindow(-1)  # ASFW_ANY: разрешаем первому окну выйти на передний план
            except Exception:
                pass
        sock.write(json.dumps({"argv": sys.argv[1:]}).encode("utf-8"))
        sock.flush()
        sock.waitForBytesWritten(1500)
        sock.disconnectFromServer()
        return
    server = QLocalServer()
    if not server.listen(key):
        QLocalServer.removeServer(key)  # хвост от аварийно закрытого лаунчера
        server.listen(key)

    app.setQuitOnLastWindowClosed(False)  # окно может быть спрятано в трей; выход — только через closeEvent
    cli = parse_cli(sys.argv[1:])
    w = MainWindow(cli)

    def on_conn():
        conn = server.nextPendingConnection()
        if not conn:
            return
        buf = bytearray()

        def done():
            try:
                argv = json.loads(bytes(buf).decode("utf-8") or "{}").get("argv", [])
            except Exception:
                argv = []
            w.handle_remote(argv)
            conn.deleteLater()

        def read():
            buf.extend(bytes(conn.readAll()))
        conn.readyRead.connect(read)
        conn.disconnected.connect(lambda: (read(), done()))
    server.newConnection.connect(on_conn)
    w._instance_server = server

    if "--mcp-tray" in sys.argv:
        if w.tray:
            w.tray.show()
            w.hide()
        else:
            w.showMinimized()
    elif cli["minimized"]:
        if w._tray_enabled():
            w.hide_to_tray(notify=False)
        else:
            w.showMinimized()
    else:
        w.show()
    if cli["autostart"]:
        w._schedule_start(400)
    sys.exit(app.exec())


if __name__ == "__main__":
    main()

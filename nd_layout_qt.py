# SPDX-License-Identifier: GPL-3.0-or-later
"""Shared interactive headers and dividers for Qt views and scrolling forms."""
from shiboken6 import isValid
from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtWidgets import (QAbstractItemView, QFrame, QHeaderView, QHBoxLayout,
                               QPushButton, QSizePolicy, QSplitter, QVBoxLayout)


def workflow_heading(title, expanded):
    return ("▾  " if expanded else "▸  ") + title


class WorkflowSectionButton(QPushButton):
    """Hide the whole section, including its grip, without rebuilding controls."""
    def __init__(self, title, body, expanded):
        super().__init__()
        self.setObjectName("Collapse")
        self.setAccessibleName(title)
        self.setCheckable(True)
        self.setAutoDefault(False)
        self.setChecked(expanded)

        def display(opened):
            self.setText(workflow_heading(title, opened))
            body.setVisible(opened)

        self.toggled.connect(display)
        display(expanded)

    def keyPressEvent(self, event):
        # Enter on a heading must never invoke the default install action.
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            if not event.isAutoRepeat():
                self.click()
            event.accept()
            return
        super().keyPressEvent(event)


def _layout(owner):
    data = getattr(owner, "cfg", {}).get("ui_layout", {})
    return data if isinstance(data, dict) else {}


def _read(owner, key, count, minimum):
    values = _layout(owner).get(key)
    if (isinstance(values, list) and len(values) == count
            and all(type(v) is int and minimum <= v <= 8192 for v in values)):
        return values
    return None


def _save(owner, key, values):
    # Commit on release only. Opening a view or resizing the window never writes.
    data = _layout(owner)
    if values != data.get(key) and hasattr(owner, "_set_cfg"):
        updated = dict(data)
        if values is None:
            updated.pop(key, None)
        else:
            updated[key] = values
        owner._set_cfg("ui_layout", updated)


def _fill_header_over_scrollbar(tree, header):
    """Полоса прокрутки таблицы начинается под заголовком: над ней — продолжение заголовка того же цвета.
    Пока полоса видна, правый угол скругляет заглушка, а не последняя колонка заголовка."""
    filler = QFrame()   # у простого QWidget таблица стилей не скругляет углы
    filler.setObjectName("HeaderFiller")
    filler.setFixedHeight(max(1, header.sizeHint().height()))
    tree.addScrollBarWidget(filler, Qt.AlignTop)
    bar = tree.verticalScrollBar()

    def sync(*_):
        if not all(map(isValid, (header, filler, bar))):
            return
        filler.setFixedHeight(max(1, header.height() or header.sizeHint().height()))
        shown = bar.maximum() > 0
        if header.property("ndFilled") != shown:
            header.setProperty("ndFilled", shown)
            header.style().unpolish(header)
            header.style().polish(header)
            header.viewport().update()
    bar.rangeChanged.connect(sync)
    header.geometriesChanged.connect(sync)
    sync()


class Columns(QObject):
    """Seed widths from labels and share unused space until a manual adjustment."""
    def __init__(self, owner, view, key, widths, flexible):
        super().__init__(view)
        self.owner, self.key = owner, "columns." + key
        self.header = h = view.header() if hasattr(view, "header") else view.horizontalHeader()
        self.widths, self.flexible = widths, flexible
        self.dragging = self.changed = self.fitting = False
        self.saved = _read(owner, self.key, len(widths), 44)
        view.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
        view.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        h.setStretchLastSection(False)
        h.setMinimumSectionSize(44)
        h.setMaximumSectionSize(8192)
        h.setSectionResizeMode(QHeaderView.Interactive)
        _fill_header_over_scrollbar(view, h)
        h.viewport().installEventFilter(self)
        h.sectionResized.connect(self.resized)
        self.fit()

    def fit(self):
        """Fill the viewport, keeping past user choices independent of window size."""
        if self.fitting:
            return
        h = self.header
        if self.saved:
            widths = list(self.saved)
        else:
            widths = [max(w, h.sectionSizeHint(i) + 8) for i, w in enumerate(self.widths)]
            extra = max(0, h.viewport().width() - sum(widths))
            share, rest = divmod(extra, len(self.flexible))
            for j, i in enumerate(self.flexible):
                widths[i] += share + int(j < rest)
        self.apply(widths)

    def apply(self, widths):
        h = self.header
        widths[-1] = max(widths[-1], h.viewport().width() - sum(widths[:-1]))
        self.fitting = True
        try:
            for i, width in enumerate(widths):
                if h.sectionSize(i) != width:
                    h.resizeSection(i, width)
        finally:
            self.fitting = False

    def resized(self, index, old, new):
        if self.fitting or not self.dragging:
            return
        self.changed = True
        self.last_resized = index == self.header.count() - 1
        h = self.header
        widths = [h.sectionSize(i) for i in range(h.count())]
        if index == len(widths) - 1:
            # When the right edge is flush, shrinking the final column moves its
            # left boundary instead. A single-column tree always spans the view.
            if len(widths) > 1:
                widths[-2] = self.previous_width
                widths[-2] += max(0, h.viewport().width() - sum(widths))
        else:
            widths[-1] = self.last_preferred
        self.apply(widths)

    def eventFilter(self, obj, event):
        kind = event.type()
        if kind in (QEvent.Show, QEvent.Resize):
            if self.dragging:
                h = self.header
                self.apply([h.sectionSize(i) for i in range(h.count())])
            else:
                self.fit()
        elif kind in (QEvent.MouseButtonPress, QEvent.MouseButtonDblClick) and event.button() == Qt.LeftButton:
            self.dragging, self.changed = True, False
            h = self.header
            self.last_preferred = self.saved[-1] if self.saved else h.sectionSize(h.count() - 1)
            self.previous_width = h.sectionSize(h.count() - 2) if h.count() > 1 else 0
            self.last_resized = False
        elif kind == QEvent.MouseButtonRelease and event.button() == Qt.LeftButton:
            self.dragging = False
            if self.changed:
                self.saved = [self.header.sectionSize(i) for i in range(self.header.count())]
                if not self.last_resized:
                    self.saved[-1] = self.last_preferred
                _save(self.owner, self.key, self.saved)
                self.fit()
                self.changed = False
        return False


def columns(owner, view, key, widths, flexible=(0,)):
    view.layout_columns = Columns(owner, view, key, widths, flexible)


def _grip(handle, vertical):
    handle.setCursor(Qt.SplitVCursor if vertical else Qt.SplitHCursor)
    grip = QFrame(handle)
    grip.setObjectName("ReportGrip")
    grip.setFixedSize(*((46, 2) if vertical else (2, 46)))
    grip.setAttribute(Qt.WA_TransparentForMouseEvents)
    layout = QHBoxLayout(handle)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.addWidget(grip, 0, Qt.AlignCenter)


class _Release(QObject):
    def __init__(self, owner, key, split, defaults):
        super().__init__(split)
        self.owner, self.key, self.split = owner, key, split
        self.defaults = defaults
        self.moved = False
        split.splitterMoved.connect(self.mark)

    def mark(self, *_):
        self.moved = True

    def eventFilter(self, obj, event):
        if event.type() == QEvent.MouseButtonDblClick and event.button() == Qt.LeftButton:
            self.split.setSizes(self.defaults)
            self.moved = False
            _save(self.owner, self.key, None)
            return True
        if event.type() == QEvent.MouseButtonRelease and self.moved:
            sizes = self.split.sizes()
            if all(sizes):
                _save(self.owner, self.key, sizes)
            self.moved = False
        return False


class _FormSplit(QSplitter):
    """QSplitter ignores wrapped labels when computing its minimum height."""
    def __init__(self):
        super().__init__(Qt.Horizontal)
        self.splitterMoved.connect(self._fit)

    def _fit(self):
        needed = 0
        for i in range(self.count()):
            panel = self.widget(i)
            if panel.isHidden() or not panel.layout():
                continue
            rect = panel.contentsRect()
            height = panel.layout().minimumHeightForWidth(rect.width())
            if height >= 0:
                needed = max(needed, height + panel.height() - rect.height())
        if needed != self.minimumHeight():
            self.setMinimumHeight(needed)

    def event(self, event):
        result = super().event(event)
        if event.type() in (QEvent.Resize, QEvent.LayoutRequest, QEvent.Show):
            self._fit()
        return result


def panes(owner, key, first, second, sizes, orientation=Qt.Vertical, *, form=False):
    split = _FormSplit() if form else QSplitter(orientation)
    split.setObjectName("ReportSplit")
    split.setHandleWidth(14)
    split.setChildrenCollapsible(False)
    split.addWidget(first)
    split.addWidget(second)
    handle = split.handle(1)
    _grip(handle, orientation == Qt.Vertical)
    name = "panes." + key
    split.setSizes(_read(owner, name, 2, 1) or sizes)
    split.layout_release = _Release(owner, name, split, sizes)
    handle.installEventFilter(split.layout_release)
    return split


class HeightGrip(QFrame):
    """A scroll page can grow beyond the viewport, unlike a bounded splitter."""
    def __init__(self, owner, key, target, minimum, layout):
        super().__init__()
        self.owner, self.key = owner, "height." + key
        self.target, self.minimum = target, minimum
        self.container = layout
        self.panel = layout.parentWidget()
        self.policy = self.panel.sizePolicy()
        self.initial = target.minimumHeight(), target.maximumHeight()
        self.origin = None
        self.setObjectName("HeightGrip")
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setFixedHeight(14)
        _grip(self, True)
        saved = _read(owner, self.key, 1, minimum)
        if saved:
            self.resize_field(saved[0])

    def resize_field(self, value):
        # Let spare space pass to the page's trailing stretch, not the labels.
        policy = self.panel.sizePolicy()
        if policy.verticalPolicy() != QSizePolicy.Maximum:
            policy.setVerticalPolicy(QSizePolicy.Maximum)
            self.panel.setSizePolicy(policy)
        self.target.setFixedHeight(max(self.minimum, min(4096, value)))

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.origin = event.globalPosition().y(), self.target.height()
            event.accept()

    def mouseMoveEvent(self, event):
        if self.origin is not None:
            start, height = self.origin
            delta = round(event.globalPosition().y() - start)
            self.resize_field(height + delta)
            event.accept()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self.origin is not None:
            if self.target.height() != self.origin[1]:
                _save(self.owner, self.key, [self.target.height()])
            self.origin = None
            event.accept()

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.origin = None
            self.panel.setSizePolicy(self.policy)
            self.target.setMinimumHeight(self.initial[0])
            self.target.setMaximumHeight(self.initial[1])
            _save(self.owner, self.key, None)
            event.accept()


def adjustable(owner, layout, key, target, stretch=0, minimum=88, *, footer=None):
    """Keep the grip attached to the bottom of its field, even with spare space."""
    group = QVBoxLayout()
    group.setSpacing(0)
    group.addWidget(target)
    if footer is not None:
        group.addSpacing(6)
        group.addWidget(footer)
    grip = HeightGrip(owner, key, target, minimum, layout)
    group.addWidget(grip)
    layout.addLayout(group, stretch)
    return grip

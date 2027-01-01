"""디디디용 다운로더 - 화면."""
import ctypes
import hashlib
import html
import json
import os
import re
import subprocess
import sys
import threading
import time
from collections import OrderedDict
from pathlib import Path

# 창 모드 exe에는 콘솔이 없어서 stdout이 None이다. 라이브러리가 출력하다 죽지 않게 막는다.
if sys.stdout is None:
    sys.stdout = open(os.devnull, 'w', encoding='utf-8')
if sys.stderr is None:
    sys.stderr = open(os.devnull, 'w', encoding='utf-8')


def _system_dir(getter):
    buf = ctypes.create_unicode_buffer(260)
    getattr(ctypes.windll.kernel32, getter)(buf, 260)
    return buf.value


from PySide6.QtCore import (QAbstractTableModel, QEvent, QModelIndex, QObject, QRect, QSize, QSortFilterProxyModel, Qt,
                            QTimer, QUrl, Signal)
from PySide6.QtGui import QColor, QDesktopServices, QFont, QIcon, QPainter, QPen, QPixmap
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QButtonGroup, QComboBox, QFileDialog, QFrame,
                               QGridLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMainWindow, QMenu,
                               QMessageBox, QPlainTextEdit, QPushButton, QScrollArea, QStackedWidget, QStyle, QSystemTrayIcon,
                               QStyledItemDelegate, QTableView, QVBoxLayout, QWidget)

import engine
import runtime
from runtime import APP_NAME, APP_VERSION, history, settings

ACCENT = '#ff8a2b'
BG, PANEL, LINE, TEXT, SUB = '#17181c', '#1f2126', '#2f323a', '#eceef2', '#9aa0ab'
OK, BAD = '#58c98a', '#ff6b6b'
THUMB = QSize(112, 63)

QSS = f'''
* {{ font-family: "Malgun Gothic", "Segoe UI"; font-size: 13px; color: {TEXT}; outline: 0; }}
QMainWindow, QWidget#page, QDialog, QMessageBox {{ background: {BG}; }}
QWidget#side {{ background: {PANEL}; border-right: 1px solid {LINE}; }}
QLabel {{ background: transparent; }}
QLabel#brand {{ font-size: 17px; font-weight: 700; color: {ACCENT}; }}
QLabel#h1 {{ font-size: 20px; font-weight: 700; }}
QLabel#sub {{ color: {SUB}; }}
QFrame#alert {{ background: #3a2224; border: 1px solid {BAD}; border-radius: 10px; }}
QFrame#card {{ background: {PANEL}; border: 1px solid {LINE}; border-radius: 10px; }}
QPushButton {{ background: #2a2d34; border: 1px solid {LINE}; border-radius: 7px; padding: 7px 14px; }}
QPushButton:hover {{ background: #343841; }}
QPushButton:focus {{ border-color: {ACCENT}; }}
QPushButton:disabled {{ color: #6a6f79; background: #22242a; }}
QPushButton#primary {{ background: {ACCENT}; color: #1b1206; font-weight: 700; border: 1px solid {ACCENT}; padding: 9px 20px; }}
QPushButton#primary:hover {{ background: #ffa053; }}
QPushButton#primary:focus {{ border-color: white; }}
QPushButton#primary:disabled {{ background: #4a3a2a; color: #9b8d7e; border-color: #4a3a2a; }}
QPushButton#nav {{ text-align: left; background: transparent; border: 1px solid transparent; padding: 10px 12px; border-radius: 8px; }}
QPushButton#nav:hover {{ background: #2a2d34; }}
QPushButton#nav:checked {{ background: #3a2c1e; color: {ACCENT}; font-weight: 700; }}
QPushButton#nav:focus {{ border-color: #6b4a2a; }}
QPushButton#tab {{ border-radius: 13px; padding: 5px 16px; }}
QPushButton#tab:checked {{ background: {ACCENT}; color: #1b1206; font-weight: 700; border-color: {ACCENT}; }}
QLineEdit, QPlainTextEdit, QComboBox {{ background: {PANEL}; border: 1px solid {LINE}; border-radius: 7px; padding: 6px 10px; selection-background-color: {ACCENT}; selection-color: #1b1206; }}
QLineEdit:focus, QPlainTextEdit:focus, QComboBox:focus {{ border-color: {ACCENT}; }}
QComboBox::drop-down {{ border: 0; width: 24px; }}
QComboBox::down-arrow {{ image: url("{(runtime.BUNDLE / 'assets' / 'arrow.png').as_posix()}"); width: 10px; height: 10px; }}
QComboBox QAbstractItemView {{ background: {PANEL}; border: 1px solid {LINE}; selection-background-color: #3a2c1e; selection-color: {ACCENT}; }}
QTableView {{ background: {PANEL}; border: 1px solid {LINE}; border-radius: 10px; selection-background-color: #2c3038; selection-color: {TEXT}; }}
QHeaderView {{ background: transparent; }}
QHeaderView::section {{ background: {PANEL}; color: {SUB}; border: 0; border-bottom: 1px solid {LINE}; padding: 7px 8px; }}
QScrollBar:vertical {{ background: transparent; width: 12px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: #454954; border-radius: 4px; min-height: 36px; }}
QScrollBar::handle:vertical:hover {{ background: #5b606d; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; width: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
QMenu {{ background: {PANEL}; border: 1px solid {LINE}; padding: 5px; }}
QMenu::item {{ padding: 7px 22px; border-radius: 5px; }}
QMenu::item:selected {{ background: #3a2c1e; }}
QToolTip {{ background: {PANEL}; color: {TEXT}; border: 1px solid {LINE}; padding: 4px; }}
'''


def label(text='', name=None, wrap=False):
    w = QLabel(text)
    w.setTextFormat(Qt.PlainText)
    if name:
        w.setObjectName(name)
    w.setWordWrap(wrap)
    return w


def button(text, slot=None, name=None, tip=None):
    w = QPushButton(text)
    w.setCursor(Qt.PointingHandCursor)
    if name:
        w.setObjectName(name)
    if tip:
        w.setToolTip(tip)
    if slot:
        w.clicked.connect(lambda *_: slot())
    return w


def tooltip(text):
    """영상 제목은 남이 정한 글이다. Qt가 HTML로 해석해 외부 이미지를 불러오지 않도록 글자 그대로 보여 준다."""
    return '<qt>' + html.escape(text).replace('\n', '<br>') + '</qt>'


# 더블클릭으로 바로 열어도 되는 형식. 그 밖의 파일은 위치만 보여 준다.
OPENABLE = {'.mp4', '.mkv', '.webm', '.ts', '.mov', '.mp3', '.m4a', '.opus', '.jpg', '.jpeg', '.png', '.webp'}


def reveal(path):
    """탐색기에서 파일을 선택한 상태로 연다. 파일이 없으면 폴더만 연다."""
    p = Path(path)
    if p.is_file():
        # 이름만 쓰면 exe 옆에 있는 가짜 explorer.exe가 실행될 수 있다
        explorer = os.path.join(_system_dir('GetWindowsDirectoryW'), 'explorer.exe')
        subprocess.Popen(f'"{explorer}" /select,"{p}"')
    else:
        while not p.is_dir() and p != p.parent:
            p = p.parent
        os.startfile(p)


def key_from_url(url):
    for pattern, prefix in ((r'(?:youtu\.be/|[?&]v=|/shorts/|/live/)([\w-]{11})(?![\w-])', 'youtube:'),
                            (r'chzzk\.naver\.com/video/(\d+)', 'chzzk:'),
                            (r'chzzk\.naver\.com/(?:embed/)?clips?/([\w-]+)', 'chzzkclip:'),
                            (r'chzzk\.naver\.com/live/(\w+)', 'chzzklive:'),
                            (r'(?:x|twitter)\.com/[^?#]+/status/(\d+)', 'x:')):
        m = re.search(pattern, url)
        if m:
            return prefix + m[1]
    return ''


def ident(job):
    """같은 영상인지 가리는 값. 주소 모양이 달라도 영상이 같으면 같다."""
    return job.key or job.url


def received(key):
    path = history.data.get(key)
    return bool(path) and os.path.exists(path)


class Bus(QObject):
    """작업 스레드에서 화면으로 소식을 전하는 통로."""
    videos = Signal(int, list)
    listed = Signal(int, str)
    live = Signal(object)
    job = Signal(object)
    finished = Signal(object)
    updated = Signal(str, bool)
    version = Signal(str)


bus = None


def spawn(fn, *args):
    t = threading.Thread(target=fn, args=args, daemon=True)
    t.start()
    return t


# ---------------------------------------------------------------- 영상 목록

class VideoModel(QAbstractTableModel):
    HEAD = ['', '제목', '날짜', '길이', '상태']
    checked_changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.rows, self.checked, self.got = [], set(), set()
        self.thumbs, self.failed = OrderedDict(), set()
        self.blank = QPixmap(THUMB)
        self.blank.fill(QColor('#2a2d34'))
        self.net = QNetworkAccessManager(self)

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.HEAD)

    def headerData(self, section, orient, role=Qt.DisplayRole):
        if orient == Qt.Horizontal and role == Qt.DisplayRole:
            return self.HEAD[section]

    def clear(self):
        self.beginResetModel()
        self.rows, self.checked, self.got = [], set(), set()
        for key in self.failed:  # 받지 못한 썸네일은 새로고침하면 다시 받아 본다
            self.thumbs.pop(key, None)
        self.failed.clear()
        self.endResetModel()
        self.checked_changed.emit()

    def append(self, videos):
        known = {v.key for v in self.rows}
        videos = [v for v in videos if v.key not in known]
        if not videos:
            return
        self.beginInsertRows(QModelIndex(), len(self.rows), len(self.rows) + len(videos) - 1)
        self.rows += videos
        self.got |= {v.key for v in videos if received(v.key)}
        self.endInsertRows()

    def data(self, index, role=Qt.DisplayRole):
        v, col = self.rows[index.row()], index.column()
        if role == Qt.DisplayRole:
            if col == 1:
                return v.title
            if col == 2:
                return v.date
            if col == 3:
                return engine.time_text(v.duration) if v.duration else ''
            if col == 4:
                return '받음' if v.key in self.got else v.note
        elif role == Qt.CheckStateRole and col == 0:
            return Qt.Checked if v.key in self.checked else Qt.Unchecked
        elif role == Qt.DecorationRole and col == 1:
            return self._thumb(index.row(), v)
        elif role == Qt.ToolTipRole and col == 1:
            return tooltip(v.title)
        elif role == Qt.ForegroundRole and col in (2, 3, 4):
            return QColor(OK if col == 4 and v.key in self.got else SUB)
        elif role == Qt.TextAlignmentRole and col in (2, 3, 4):
            return Qt.AlignCenter

    def _thumb(self, row, v):
        """화면에 보이는 줄만 그려지므로, 그때 썸네일을 받아 온다."""
        pix = self.thumbs.get(v.key)
        if pix is None:
            pix = self.thumbs[v.key] = self.blank
            while len(self.thumbs) > 800:  # 클립은 수천 개라 모두 들고 있으면 메모리가 계속 는다
                self.thumbs.popitem(last=False)
            if v.thumb:
                req = QNetworkRequest(QUrl(v.thumb))
                req.setTransferTimeout(15000)
                reply = self.net.get(req)
                reply.finished.connect(lambda: self._thumb_done(reply, row, v.key))
        self.thumbs.move_to_end(v.key)
        return pix

    def _thumb_done(self, reply, row, key):
        reply.deleteLater()
        pix = QPixmap()
        if reply.error() == QNetworkReply.NoError and pix.loadFromData(reply.readAll()):
            pix = pix.scaled(THUMB, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
            self.thumbs[key] = pix.copy((pix.width() - THUMB.width()) // 2, (pix.height() - THUMB.height()) // 2,
                                        THUMB.width(), THUMB.height())
            if row < len(self.rows) and self.rows[row].key == key:
                i = self.index(row, 1)
                self.dataChanged.emit(i, i, [Qt.DecorationRole])
        else:
            self.failed.add(key)

    def set_checked(self, keys, on):
        before = len(self.checked)
        self.checked = self.checked | set(keys) if on else self.checked - set(keys)
        if len(self.checked) != before and self.rows:
            self.dataChanged.emit(self.index(0, 0), self.index(len(self.rows) - 1, 0), [Qt.CheckStateRole])
            self.checked_changed.emit()

    def mark_received(self, key):
        for row, v in enumerate(self.rows):
            if v.key == key:
                self.got.add(key)
                self.dataChanged.emit(self.index(row, 4), self.index(row, 4))
                return


class CheckDelegate(QStyledItemDelegate):
    def paint(self, p, opt, index):
        if opt.state & QStyle.State_Selected:
            p.fillRect(opt.rect, QColor('#2c3038'))
        on = Qt.CheckState(index.data(Qt.CheckStateRole)) == Qt.Checked
        r = QRect(0, 0, 18, 18)
        r.moveCenter(opt.rect.center())
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(QColor(ACCENT if on else '#5b606d'), 1.5))
        p.setBrush(QColor(ACCENT) if on else Qt.NoBrush)
        p.drawRoundedRect(r, 5, 5)
        if on:
            p.setPen(QPen(QColor('#1b1206'), 2.2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            x, y = r.x(), r.y()
            p.drawPolyline([r.topLeft().__class__(x + 4, y + 9), r.topLeft().__class__(x + 8, y + 13),
                            r.topLeft().__class__(x + 14, y + 5)])
        p.restore()


def setup_table(view):
    view.setSelectionBehavior(QAbstractItemView.SelectRows)
    view.setSelectionMode(QAbstractItemView.ExtendedSelection)
    view.setEditTriggers(QAbstractItemView.NoEditTriggers)
    view.setShowGrid(False)
    view.setFocusPolicy(Qt.StrongFocus)
    view.verticalHeader().hide()
    view.horizontalHeader().setHighlightSections(False)
    view.horizontalHeader().setSectionsClickable(False)
    view.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
    view.setContextMenuPolicy(Qt.CustomContextMenu)


class SourcePage(QWidget):
    """채널 하나의 영상 목록 화면."""

    def __init__(self, win, source):
        super().__init__(objectName='page')
        self.win, self.source = win, source
        name, _, self.home, tabs = engine.SOURCES[source]
        self.tab = next(iter(tabs.values()))
        self.token, self.loaded, self.loading = 0, False, False

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 12)
        root.setSpacing(12)
        top = QHBoxLayout()
        top.addWidget(label(name, 'h1'))
        top.addSpacing(12)
        self.tabs = QButtonGroup(self)
        for text, key in tabs.items():
            b = button(text, lambda k=key: self.switch(k), 'tab')
            b.setCheckable(True)
            b.setChecked(key == self.tab)
            self.tabs.addButton(b)
            if len(tabs) > 1:
                top.addWidget(b)
        top.addStretch()
        top.addWidget(button('채널 열기', lambda: QDesktopServices.openUrl(QUrl(self.home))))
        top.addWidget(button('새로고침', self.reload))
        root.addLayout(top)

        self.live_url = engine.LIVE_URL
        if source == 'chzzk':
            card = QFrame(objectName='card')
            row = QHBoxLayout(card)
            row.setContentsMargins(14, 8, 8, 8)
            self.live_label = label('방송 상태 확인 중…', 'sub')
            self.live_btn = button('생방송 녹화', self.record)
            self.live_btn.setEnabled(False)
            row.addWidget(self.live_label, 1)
            row.addWidget(self.live_btn)
            root.addWidget(card)
            bus.live.connect(self.on_live)
            self.live_timer = QTimer(self, interval=60000)  # 켜 둔 사이 방송이 시작되면 녹화 버튼을 켠다
            self.live_timer.timeout.connect(lambda: self.isVisible() and spawn(self._live))
            self.live_timer.start()

        self.search = QLineEdit(placeholderText='제목 검색  (예: 노래방송, 봉누도, 26.10)')
        self.search.setClearButtonEnabled(True)
        root.addWidget(self.search)

        self.model = VideoModel(self)
        self.proxy = QSortFilterProxyModel(self)
        self.proxy.setSourceModel(self.model)
        self.proxy.setFilterKeyColumn(1)
        self.proxy.setFilterCaseSensitivity(Qt.CaseInsensitive)
        self.search.textChanged.connect(self.proxy.setFilterFixedString)
        self.search.textChanged.connect(lambda: self.refresh_footer())

        self.view = QTableView()
        setup_table(self.view)
        self.view.setModel(self.proxy)
        self.view.setIconSize(THUMB)
        self.view.verticalHeader().setDefaultSectionSize(THUMB.height() + 12)
        self.view.setItemDelegateForColumn(0, CheckDelegate(self.view))
        h = self.view.horizontalHeader()
        h.setMinimumSectionSize(30)
        h.setSectionResizeMode(QHeaderView.Fixed)
        h.setSectionResizeMode(1, QHeaderView.Stretch)
        for col, width in ((0, 44), (2, 104), (3, 84), (4, 104)):
            self.view.setColumnWidth(col, width)
        self.view.clicked.connect(self.toggle)
        self.view.customContextMenuRequested.connect(self.menu)
        self.view.installEventFilter(self)
        root.addWidget(self.view, 1)

        foot = QHBoxLayout()
        foot.addWidget(button('전체 선택', lambda: self.select(lambda v: True)))
        foot.addWidget(button('안 받은 것만 선택', lambda: self.select(lambda v: v.key not in self.model.got)))
        foot.addWidget(button('선택 해제', lambda: self.model.set_checked(list(self.model.checked), False)))
        foot.addSpacing(8)
        self.status = label('', 'sub')
        foot.addWidget(self.status, 1)
        self.go = button('다운로드', self.download, 'primary')
        foot.addWidget(self.go)
        root.addLayout(foot)

        self.model.checked_changed.connect(self.refresh_footer)
        bus.videos.connect(self.on_videos)
        bus.listed.connect(self.on_listed)
        self.refresh_footer()

    # 목록 불러오기 -------------------------------------------------
    def showEvent(self, e):
        super().showEvent(e)
        if not self.loaded:
            self.reload()
        elif self.source == 'chzzk':
            spawn(self._live)

    def switch(self, tab):
        if tab != self.tab:
            self.tab = tab
            self.reload()

    def reload(self):
        SourcePage.counter = getattr(SourcePage, 'counter', 0) + 1
        self.token = SourcePage.counter
        self.loaded = self.loading = True
        self.model.clear()
        self.error = ''
        self.refresh_footer()
        spawn(self._load, self.token, self.tab)
        if self.source == 'chzzk':
            spawn(self._live)

    def _load(self, token, tab):
        batch, last, error = [], time.monotonic(), ''
        try:
            for v in engine.iter_videos(self.source, tab):
                if token != self.token:
                    return
                batch.append(v)
                if time.monotonic() - last > 0.3:
                    bus.videos.emit(token, batch)
                    batch, last = [], time.monotonic()
        except Exception as e:
            error = engine.friendly_error(e)
        bus.videos.emit(token, batch)
        bus.listed.emit(token, error)

    def _live(self):
        try:
            bus.live.emit((True, engine.live_title()))
        except Exception:
            bus.live.emit((False, None))

    def on_videos(self, token, videos):
        if token == self.token:
            self.model.append(videos)
            self.refresh_footer()

    def on_listed(self, token, error):
        if token == self.token:
            self.loading, self.error = False, error
            self.refresh_footer()

    def on_live(self, result):
        ok, title = result
        self.live_btn.setEnabled(bool(title))
        self.live_label.setText(f'● 방송 중   {title}' if title else
                                '지금은 방송 중이 아닙니다.' if ok else '방송 상태를 확인하지 못했습니다.')
        self.live_label.setStyleSheet(f'color: {BAD}; font-weight: 700;' if title else '')

    # 선택과 다운로드 -----------------------------------------------
    def visible_videos(self):
        return [self.model.rows[self.proxy.mapToSource(self.proxy.index(r, 0)).row()]
                for r in range(self.proxy.rowCount())]

    def select(self, test):
        """지금 보이는 목록에서만 고른다. 검색으로 가려진 항목의 체크는 건드리지 않는다."""
        shown = self.visible_videos()
        self.model.set_checked([v.key for v in shown if not test(v)], False)
        self.model.set_checked([v.key for v in shown if test(v)], True)

    def video_at(self, index):
        return self.model.rows[self.proxy.mapToSource(index).row()]

    def toggle(self, index):
        if QApplication.keyboardModifiers() & (Qt.ShiftModifier | Qt.ControlModifier):
            return  # 여러 줄을 고르는 중. 스페이스로 한꺼번에 체크한다.
        v = self.video_at(index)
        self.model.set_checked([v.key], v.key not in self.model.checked)

    def eventFilter(self, obj, e):
        if obj is self.view and e.type() == QEvent.KeyPress and e.key() == Qt.Key_Space:
            keys = [self.video_at(i).key for i in self.view.selectionModel().selectedRows()]
            if keys:
                self.model.set_checked(keys, any(k not in self.model.checked for k in keys))
            return True
        return super().eventFilter(obj, e)

    def refresh_footer(self):
        n, total, shown = len(self.model.checked), len(self.model.rows), self.proxy.rowCount()
        self.go.setEnabled(n > 0)
        self.go.setText(f'선택한 {n}개 다운로드' if n else '다운로드')
        if getattr(self, 'error', ''):
            text, color = f'목록을 불러오지 못했습니다: {self.error}', BAD
        elif self.loading:
            text, color = f'불러오는 중… {total}개' if total else '불러오는 중…', ACCENT
        else:
            text, color = (f'{total}개 중 {shown}개 표시' if shown != total else f'전체 {total}개'), SUB
            hidden = n - sum(v.key in self.model.checked for v in self.visible_videos()) if n and shown != total else 0
            if hidden:
                text += f' · 검색에 안 보이는 {hidden}개도 선택됨'
        self.status.setText(text)
        self.status.setStyleSheet(f'color: {color};')

    def download(self):
        videos = [v for v in self.model.rows if v.key in self.model.checked]
        if self.win.enqueue([self.make_job(v) for v in videos]):
            self.model.set_checked(list(self.model.checked), False)

    def make_job(self, v):
        return engine.Job(url=v.url, title=v.title, folder=engine.SOURCES[self.source][1],
                          quality=self.win.quality(), key=v.key)

    def record(self):
        self.win.enqueue([engine.Job(url=self.live_url, title='치지직 생방송', folder='치지직',
                                     quality=self.win.quality(), live=True, key=key_from_url(self.live_url))])

    def menu(self, pos):
        index = self.view.indexAt(pos)
        if not index.isValid():
            return
        v = self.video_at(index)
        m = QMenu(self)
        m.addAction('이 영상 다운로드', lambda: self.win.enqueue([self.make_job(v)]))
        m.addAction('브라우저에서 보기', lambda: QDesktopServices.openUrl(QUrl(v.url)))
        m.addAction('주소 복사', lambda: QApplication.clipboard().setText(v.url))
        if v.key in self.model.got:
            m.addAction('받은 파일 위치 열기', lambda: reveal(history.data[v.key]))
        m.exec(self.view.viewport().mapToGlobal(pos))


class LinkPage(QWidget):
    def __init__(self, win, title, help_text, placeholder, hosts=engine.HOSTS, home=None):
        super().__init__(objectName='page')
        self.win, self.hosts = win, hosts
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 12)
        root.setSpacing(12)
        top = QHBoxLayout()
        top.addWidget(label(title, 'h1'))
        top.addStretch()
        if home:
            top.addWidget(button(home[0], lambda: QDesktopServices.openUrl(QUrl(home[1]))))
        root.addLayout(top)
        root.addWidget(label(help_text, 'sub', wrap=True))
        self.edit = QPlainTextEdit(placeholderText=placeholder)
        self.edit.textChanged.connect(self.changed)
        root.addWidget(self.edit, 1)
        foot = QHBoxLayout()
        foot.addWidget(button('클립보드에서 붙여넣기', self.paste))
        foot.addWidget(button('비우기', self.edit.clear))
        self.status = label('', 'sub')
        foot.addWidget(self.status, 1)
        self.go = button('다운로드', self.download, 'primary')
        foot.addWidget(self.go)
        root.addLayout(foot)
        self.changed()

    def paste(self):
        text = QApplication.clipboard().text().strip()
        if text:
            old = self.edit.toPlainText().rstrip()
            self.edit.setPlainText(f'{old}\n{text}' if old else text)

    def links(self):
        links = engine.parse_links(self.edit.toPlainText())
        good = [u for u in links if engine.host_in(u, self.hosts)]
        return good, len(links) - len(good)

    def changed(self):
        good, bad = self.links()
        self.go.setEnabled(bool(good))
        self.go.setText(f'링크 {len(good)}개 다운로드' if good else '다운로드')
        self.status.setText(f'여기서 받을 수 없는 링크 {bad}개는 제외됩니다.' if bad else '')

    def download(self):
        jobs = [engine.job_from_link(u, self.win.quality()) for u in self.links()[0]]
        for j in jobs:
            j.key = key_from_url(j.url)
        if self.win.enqueue(jobs):
            self.edit.clear()


# ---------------------------------------------------------------- 다운로드 현황

class JobModel(QAbstractTableModel):
    HEAD = ['제목', '화질', '진행 상황']

    def __init__(self, parent=None):
        super().__init__(parent)
        self.jobs = []

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.jobs)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.HEAD)

    def headerData(self, section, orient, role=Qt.DisplayRole):
        if orient == Qt.Horizontal and role == Qt.DisplayRole:
            return self.HEAD[section]

    def data(self, index, role=Qt.DisplayRole):
        j, col = self.jobs[index.row()], index.column()
        if role == Qt.UserRole:
            return j
        if role == Qt.DisplayRole:
            return (j.title, engine.QUALITIES[j.quality].split(' (')[0], j.text)[col]
        if role == Qt.ToolTipRole:
            return tooltip(f'{j.title}\n{j.text}' + (f'\n{j.path}' if j.path else ''))
        if role == Qt.ForegroundRole and col == 1:
            return QColor(SUB)
        if role == Qt.TextAlignmentRole and col == 1:
            return Qt.AlignCenter

    def add(self, jobs):
        self.beginInsertRows(QModelIndex(), len(self.jobs), len(self.jobs) + len(jobs) - 1)
        self.jobs += jobs
        self.endInsertRows()

    def touch(self, job):
        for row, j in enumerate(self.jobs):
            if j is job:
                self.dataChanged.emit(self.index(row, 0), self.index(row, 2))
                return

    def touch_all(self):
        if self.jobs:
            self.dataChanged.emit(self.index(0, 0), self.index(len(self.jobs) - 1, 2))

    def drop(self, test):
        self.beginResetModel()
        self.jobs = [j for j in self.jobs if not test(j)]
        self.endResetModel()


class ProgressDelegate(QStyledItemDelegate):
    COLORS = {'pause': '#f2c14e', 'done': OK, 'fail': BAD, 'cancel': '#6a6f79', 'wait': '#454954', 'run': ACCENT}

    def paint(self, p, opt, index):
        if opt.state & QStyle.State_Selected:
            p.fillRect(opt.rect, QColor('#2c3038'))
        j = index.data(Qt.UserRole)
        r = opt.rect.adjusted(10, 8, -14, -8)
        color = QColor(self.COLORS[j.state])
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(color if j.state in ('fail', 'done', 'pause') else QColor(SUB if j.state != 'run' else TEXT))
        text = f'{j.percent:.0f}%  ·  {j.text}' if j.state == 'run' and 0 < j.percent < 100 else j.text
        text_rect = QRect(r.x(), r.y(), r.width(), r.height() - 9)
        p.drawText(text_rect, Qt.AlignVCenter | Qt.AlignLeft,
                   p.fontMetrics().elidedText(text, Qt.ElideRight, r.width()))
        bar = QRect(r.x(), r.bottom() - 4, r.width(), 5)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor('#33363e'))
        p.drawRoundedRect(bar, 2.5, 2.5)
        width = bar.width() if j.state in ('done', 'fail') or (j.live and j.state == 'run') \
            else int(bar.width() * j.percent / 100)
        if width > 2:
            p.setBrush(color)
            p.drawRoundedRect(QRect(bar.x(), bar.y(), width, bar.height()), 2.5, 2.5)
        p.restore()


class QueuePage(QWidget):
    def __init__(self, win):
        super().__init__(objectName='page')
        self.win = win
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 12)
        root.setSpacing(12)
        top = QHBoxLayout()
        top.addWidget(label('다운로드 현황', 'h1'))
        top.addSpacing(10)
        self.summary = label('', 'sub')
        top.addWidget(self.summary, 1)
        root.addLayout(top)
        self.alert = QFrame(objectName='alert')
        row = QHBoxLayout(self.alert)
        row.setContentsMargins(14, 8, 8, 8)
        self.alert_text = label('', wrap=True)
        row.addWidget(self.alert_text, 1)
        row.addWidget(button('이어서 받기', win.resume))
        self.alert.hide()
        root.addWidget(self.alert)
        self.model = JobModel(self)
        self.view = QTableView()
        setup_table(self.view)
        self.view.setModel(self.model)
        self.view.verticalHeader().setDefaultSectionSize(50)
        self.view.setItemDelegateForColumn(2, ProgressDelegate(self.view))
        h = self.view.horizontalHeader()
        h.setSectionResizeMode(QHeaderView.Fixed)
        h.setSectionResizeMode(0, QHeaderView.Stretch)
        self.view.setColumnWidth(1, 90)
        self.view.setColumnWidth(2, 400)
        self.view.doubleClicked.connect(lambda i: self.open_file(self.model.jobs[i.row()]))
        self.view.customContextMenuRequested.connect(self.menu)
        root.addWidget(self.view, 1)
        foot = QHBoxLayout()
        foot.addWidget(button('선택 취소 / 녹화 중지', lambda: win.cancel(self.selected())))
        foot.addWidget(button('모두 취소', self.cancel_all))
        foot.addWidget(button('실패·취소 다시 받기', lambda: win.retry(
            [j for j in self.model.jobs if j.state in ('fail', 'cancel') and not j.live])))
        foot.addStretch()
        foot.addWidget(button('끝난 항목 지우기', lambda: (self.model.drop(
            lambda j: j.state in ('done', 'cancel')), win.refresh_queue())))
        root.addLayout(foot)

    def selected(self):
        return [self.model.jobs[i.row()] for i in self.view.selectionModel().selectedRows()]

    def cancel_all(self):
        active = [j for j in self.model.jobs if j.state in ('wait', 'run', 'pause')]
        if active and ask(self, f'진행 중이거나 대기 중인 {len(active)}개를 모두 취소할까요?'):
            self.win.cancel(active)

    def open_file(self, j):
        if j.path and os.path.exists(j.path):
            os.startfile(j.path) if Path(j.path).suffix.lower() in OPENABLE else reveal(j.path)

    def menu(self, pos):
        index = self.view.indexAt(pos)
        if not index.isValid():
            return
        j = self.model.jobs[index.row()]
        m = QMenu(self)
        if j.state == 'done':
            m.addAction('파일 열기', lambda: self.open_file(j))
            m.addAction('파일 위치 열기', lambda: reveal(j.path))
        if j.state == 'pause':
            m.addAction('이어서 받기', self.win.resume)
        if j.state in ('wait', 'run', 'pause'):
            m.addAction('녹화 중지' if j.live else '취소', lambda: self.win.cancel([j]))
        if j.state in ('fail', 'cancel'):
            m.addAction('다시 받기', lambda: self.win.retry([j]))
        if j.state in ('done', 'fail', 'cancel'):
            m.addAction('목록에서 지우기', lambda: (self.model.drop(lambda x: x is j), self.win.refresh_queue()))
        m.addAction('원본 페이지 열기', lambda: QDesktopServices.openUrl(QUrl(j.url)))
        m.exec(self.view.viewport().mapToGlobal(pos))


# ---------------------------------------------------------------- 설정

class SettingsPage(QWidget):
    def __init__(self, win):
        super().__init__(objectName='page')
        # 창이 작아도 설명이 잘리지 않게 스크롤되도록 한다
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea(widgetResizable=True, frameShape=QFrame.NoFrame)
        body = QWidget(objectName='page')
        scroll.setWidget(body)
        outer.addWidget(scroll)
        root = QVBoxLayout(body)
        root.setContentsMargins(24, 20, 24, 12)
        root.setSpacing(12)
        root.addWidget(label('설정', 'h1'))

        card = QFrame(objectName='card')
        g = QGridLayout(card)
        g.setContentsMargins(18, 16, 18, 16)
        g.setVerticalSpacing(14)
        g.setHorizontalSpacing(14)
        g.setColumnStretch(1, 1)

        g.addWidget(label('동시에 받는 개수'), 0, 0)
        count = QComboBox()
        count.addItems(['1개', '2개', '3개', '4개'])
        count.setCurrentIndex(min(max(int(settings['parallel']), 1), 4) - 1)
        count.currentIndexChanged.connect(lambda i: (win.save_setting('parallel', i + 1), win.pump()))
        g.addWidget(count, 0, 1, Qt.AlignLeft)

        g.addWidget(label('남겨 둘 공간'), 4, 0, Qt.AlignTop)
        sizes = [1, 2, 5, 10, 20, 50, 100]
        if settings['min_free_gb'] not in sizes:
            sizes.insert(0, settings['min_free_gb'])
        keep = QComboBox()
        for n in sizes:
            keep.addItem(f'{n}GB', n)
        keep.setCurrentIndex(sizes.index(settings['min_free_gb']))
        keep.currentIndexChanged.connect(lambda _: (win.save_setting('min_free_gb', keep.currentData()), win.watch_disk()))
        col = QVBoxLayout()
        col.addWidget(keep, 0, Qt.AlignLeft)
        col.addWidget(label('저장 드라이브에 남은 공간이 이보다 적어지면 다운로드를 일시중단하고 알려 줍니다. '
                            '공간을 비우면 받던 곳부터 자동으로 이어받습니다.', 'sub', wrap=True))
        g.addLayout(col, 4, 1)

        g.addWidget(label('썸네일'), 1, 0)
        thumb = QComboBox()
        thumb.addItems(['저장 안 함', '영상과 함께 이미지로 저장'])
        thumb.setCurrentIndex(int(bool(settings['thumbnail'])))
        thumb.currentIndexChanged.connect(lambda i: win.save_setting('thumbnail', bool(i)))
        g.addWidget(thumb, 1, 1, Qt.AlignLeft)

        g.addWidget(label('쿠키 파일 (선택)'), 2, 0, Qt.AlignTop)
        row = QHBoxLayout()
        self.cookie = QLineEdit(settings['cookies'], readOnly=True, placeholderText='등록 안 함')
        row.addWidget(self.cookie, 1)
        row.addWidget(button('파일 선택', lambda: self.pick_cookie(win)))
        row.addWidget(button('해제', lambda: self.set_cookie(win, '')))
        col = QVBoxLayout()
        col.addLayout(row)
        col.addWidget(label('연령 제한·멤버십·구독자 전용 영상을 볼 수 있는 본인 계정이 있을 때만 필요합니다. 브라우저에서 내보낸 '
                            'cookies.txt를 고르세요. 로그인 정보가 들어 있으니 다른 사람에게 주지 마세요.', 'sub', wrap=True))
        g.addLayout(col, 2, 1)

        g.addWidget(label('다운로드 엔진'), 3, 0, Qt.AlignTop)
        col = QVBoxLayout()
        row = QHBoxLayout()
        self.version = label('yt-dlp 확인 중…')
        self.update_btn = button('yt-dlp 업데이트', self.update_engine)
        row.addWidget(self.version, 1)
        row.addWidget(self.update_btn)
        col.addLayout(row)
        col.addWidget(label('유튜브나 X가 바뀌어 다운로드가 안 될 때 먼저 눌러 보세요.', 'sub', wrap=True))
        g.addLayout(col, 3, 1)
        root.addWidget(card)
        root.addStretch()
        root.addWidget(label(f'{APP_NAME} {APP_VERSION} · 팬이 만든 비공식 프로그램입니다. 받은 영상의 저작권은 원작자에게 있으니 '
                             '개인 소장용으로만 쓰고 다시 올리지 마세요.', 'sub', wrap=True))
        bus.updated.connect(self.on_updated)
        bus.version.connect(lambda v: self.version.setText(f'yt-dlp {v}'))

    def pick_cookie(self, win):
        path, _ = QFileDialog.getOpenFileName(self, '쿠키 파일 선택', '', '쿠키 파일 (*.txt)')
        if not path:
            return
        try:
            count = engine.count_cookies(path)
        except OSError as e:
            return warn(self, f'파일을 읽지 못했습니다: {e}')
        if not count:
            return warn(self, '쓸 수 있는 쿠키가 없습니다. cookies.txt(Netscape) 형식으로 내보낸 파일인지 확인해 주세요.')
        self.set_cookie(win, path)

    def set_cookie(self, win, path):
        self.cookie.setText(path)
        win.save_setting('cookies', path)

    def update_engine(self):
        self.update_btn.setEnabled(False)
        self.update_btn.setText('확인 중…')

        def work():
            try:
                new = runtime.update_ytdlp()
                bus.updated.emit(f'yt-dlp {new} 설치 완료. 프로그램을 다시 켜면 적용됩니다.' if new
                                 else '이미 최신 버전입니다.', True)
            except Exception as e:
                bus.updated.emit(f'업데이트하지 못했습니다: {engine.friendly_error(e)}', False)
        spawn(work)

    def on_updated(self, text, ok):
        self.update_btn.setEnabled(True)
        self.update_btn.setText('yt-dlp 업데이트')
        self.version.setText(text)
        self.version.setStyleSheet(f'color: {OK if ok else BAD};')


# ---------------------------------------------------------------- 창

def _box(parent, text, icon):
    box = QMessageBox(parent)
    box.setWindowTitle(APP_NAME)
    box.setTextFormat(Qt.PlainText)
    box.setText(text)
    box.setIcon(icon)
    return box


def warn(parent, text):
    _box(parent, text, QMessageBox.Warning).exec()


def ask(parent, text, yes='예', no='아니요'):
    box = _box(parent, text, QMessageBox.Question)
    y = box.addButton(yes, QMessageBox.YesRole)
    box.setDefaultButton(box.addButton(no, QMessageBox.NoRole))
    box.exec()
    return box.clickedButton() is y


def choose(parent, text, *answers):
    """답을 하나 고르게 한다. 창을 닫으면 마지막 답(취소)으로 본다."""
    box = _box(parent, text, QMessageBox.Question)
    buttons = [box.addButton(a, QMessageBox.ActionRole) for a in answers[:-1]]
    last = box.addButton(answers[-1], QMessageBox.RejectRole)
    box.setEscapeButton(last)
    box.setDefaultButton(buttons[-1])
    box.exec()
    return next((a for a, b in zip(answers, buttons) if b is box.clickedButton()), answers[-1])


class Window(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(APP_NAME)
        self.setMinimumSize(900, 560)
        # 150% 배율이나 작은 노트북에서도 아래쪽 버튼이 화면 밖으로 나가지 않게 한다(제목 표시줄 몫 포함)
        room = QApplication.primaryScreen().availableGeometry()
        self.resize(min(1120, room.width() - 20), min(760, room.height() - 50))
        self.closing = False

        body = QWidget(objectName='page')
        self.setCentralWidget(body)
        outer = QHBoxLayout(body)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        side = QWidget(objectName='side')
        side.setFixedWidth(206)
        nav = QVBoxLayout(side)
        nav.setContentsMargins(12, 20, 12, 14)
        nav.setSpacing(4)
        nav.addWidget(label('디디디용 다운로더', 'brand'), 0, Qt.AlignHCenter)
        nav.addSpacing(16)
        self.stack = QStackedWidget()
        self.navs = QButtonGroup(self)
        self.queue = QueuePage(self)
        self.pages = [
            ('유튜브 메인채널', SourcePage(self, 'main')),
            ('유튜브 다시보기', SourcePage(self, 'archive')),
            ('치지직', SourcePage(self, 'chzzk')),
            ('X (트위터)', LinkPage(
                self, 'X (트위터)',
                '게시물 링크를 붙여넣으면 영상과 사진을 원본으로 저장합니다. 여러 개를 한 번에 넣어도 됩니다.\n'
                '프로필을 연 뒤, 게시물의 공유 버튼 → 링크 복사로 주소를 가져오세요.',
                f'https://x.com/{engine.X_HANDLE}/status/...', ('x.com', 'twitter.com'),
                (f'@{engine.X_HANDLE} 열기', f'https://x.com/{engine.X_HANDLE}/media'))),
            ('링크로 받기', LinkPage(
                self, '링크로 받기', '유튜브·치지직(다시보기, 클립, 생방송)·X 링크를 섞어서 넣어도 됩니다. 한 줄에 하나씩 넣어 주세요.',
                'https://www.youtube.com/watch?v=...\nhttps://chzzk.naver.com/video/...\nhttps://chzzk.naver.com/clips/...')),
            ('다운로드 현황', self.queue),
            ('설정', SettingsPage(self)),
        ]
        for i, (name, page) in enumerate(self.pages):
            if i == 5:
                nav.addStretch()
            b = button(name, None, 'nav')
            b.setCheckable(True)
            self.navs.addButton(b, i)
            nav.addWidget(b)
            self.stack.addWidget(page)
        self.navs.idClicked.connect(self.go)
        outer.addWidget(side)

        right = QVBoxLayout()
        right.setSpacing(0)
        right.addWidget(self.stack, 1)
        bar = QHBoxLayout()
        bar.setContentsMargins(24, 4, 24, 16)
        bar.setSpacing(8)
        bar.addWidget(label('화질', 'sub'))
        self.quality_box = QComboBox()
        for key, text in engine.QUALITIES.items():
            self.quality_box.addItem(text, key)
        self.quality_box.setCurrentIndex(max(0, self.quality_box.findData(settings['quality'])))
        self.quality_box.currentIndexChanged.connect(lambda _: self.save_setting('quality', self.quality()))
        bar.addWidget(self.quality_box)
        bar.addSpacing(14)
        bar.addWidget(label('저장 폴더', 'sub'))
        self.folder = QLineEdit(settings['folder'], readOnly=True)
        bar.addWidget(self.folder, 1)
        self.free_label = label('', 'sub')
        bar.addWidget(self.free_label)
        bar.addWidget(button('변경', self.pick_folder))
        bar.addWidget(button('열기', self.open_folder))
        right.addLayout(bar)
        outer.addLayout(right, 1)

        bus.job.connect(self.queue.model.touch)
        bus.finished.connect(self.on_finished)
        self.refresh_queue()
        self.tray = QSystemTrayIcon(QIcon(str(runtime.BUNDLE / 'assets' / 'icon.ico')), self)
        self.tray.messageClicked.connect(self.show_queue)
        self.disk_timer = QTimer(self, interval=3000)
        self.disk_timer.timeout.connect(self.watch_disk)
        self.disk_timer.start()
        self.watch_disk()
        self.navs.button(0).setChecked(True)
        self.go(0)
        spawn(self._prepare)

    def _prepare(self):
        """시간이 걸리는 준비(도구 풀기, yt-dlp 불러오기)를 뒤에서 미리 해 둔다."""
        try:
            runtime.tools_dir()
            bus.version.emit(runtime.load_ytdlp().version.__version__)
        except Exception as e:
            bus.version.emit(f'준비 실패: {e}')

    def go(self, i):
        self.stack.setCurrentIndex(i)

    def quality(self):
        return self.quality_box.currentData()

    def save_setting(self, key, value):
        settings[key] = value
        try:
            settings.save()
        except OSError as e:
            warn(self, f'설정을 저장하지 못했습니다: {e}')

    def pick_folder(self):
        path = QFileDialog.getExistingDirectory(self, '저장 폴더 선택', settings['folder'])
        if path:
            path = os.path.normpath(path)
            self.folder.setText(path)
            self.save_setting('folder', path)
            self.watch_disk()

    def open_folder(self):
        try:
            os.makedirs(settings['folder'], exist_ok=True)
            os.startfile(settings['folder'])
        except OSError as e:
            warn(self, f'폴더를 열지 못했습니다: {e}')

    # 대기열 -------------------------------------------------------
    def enqueue(self, jobs):
        """대기열에 넣는다. 이미 대기 중이거나 받는 중인 것은 뺀다."""
        seen = {(ident(j), j.quality) for j in self.queue.model.jobs if j.state in ('wait', 'run', 'pause')}
        fresh = []
        for j in jobs:
            if (ident(j), j.quality) not in seen:
                seen.add((ident(j), j.quality))
                fresh.append(j)
        if not fresh:
            if jobs:
                warn(self, '이미 다운로드 목록에 있습니다.')
            return False
        again = {id(j) for j in fresh if j.key and received(j.key)}
        if again:
            everything, skip = '모두 받기', '이미 받은 것은 빼기'
            answer = choose(self, f'{len(again)}개는 이미 받은 영상입니다. 다시 받을까요?', everything, skip, '취소')
            if answer == skip:
                fresh = [j for j in fresh if id(j) not in again]
            elif answer != everything:
                return False
        if fresh:
            self.queue.model.add(fresh)
            self.pump()
        return True

    def pump(self):
        if self.closing:
            return
        jobs = self.queue.model.jobs
        running = sum(j.state == 'run' and not j.live for j in jobs)
        stopped = any(j.state == 'pause' for j in jobs)  # 공간이 생길 때까지 새로 시작하지 않는다
        busy = {ident(j) for j in jobs if j.state == 'run'}  # 같은 영상을 동시에 받으면 한 파일에 섞여 써진다
        for j in jobs:
            if j.state == 'wait' and ident(j) not in busy and (
                    j.live or running < settings['parallel'] and (j.go or not stopped)):
                running += not j.live
                busy.add(ident(j))
                j.state = 'run'
                spawn(self._work, j)
        self.refresh_queue()

    @staticmethod
    def _work(job):
        engine.run_job(job, lambda: bus.job.emit(job))
        bus.finished.emit(job)

    def on_finished(self, job):
        if job.state == 'done' and job.key and not job.live:
            history[job.key] = job.path
            try:
                history.save()
            except OSError:
                pass
            for _, page in self.pages:
                if isinstance(page, SourcePage):
                    page.model.mark_received(job.key)
        self.pump()
        if job.low_disk:
            self.notify_disk(job)
        elif not any(j.state in ('wait', 'run') for j in self.queue.model.jobs):
            QApplication.alert(self)

    # 저장 공간 -----------------------------------------------------
    def show_queue(self):
        self.navs.button(5).click()
        self.showNormal() if self.isMinimized() else None
        self.activateWindow()

    def notify_disk(self, job):
        """여러 작업이 한꺼번에 멈춰도 알림 창은 하나만 띄운다."""
        job.low_disk = False
        self.watch_disk()
        free = engine.size_text(runtime.free_space(settings['folder']) or 0)
        text = (f'저장 공간이 부족해 녹화를 멈췄습니다.\n남은 공간: {free}\n\n{job.title}\n{job.text}' if job.live else
                f'저장 공간이 부족해 다운로드를 일시중단했습니다.\n남은 공간: {free}  (설정: {settings["min_free_gb"]}GB는 남겨 둠)\n\n'
                f'공간을 비우면 받던 곳부터 자동으로 이어받습니다.')
        self.navs.button(5).click()
        QApplication.alert(self)
        self.tray.show()
        self.tray.showMessage(APP_NAME, text.split('\n\n')[0], QSystemTrayIcon.Warning, 10000)
        QTimer.singleShot(12000, self.tray.hide)
        if getattr(self, 'disk_box', None) and self.disk_box.isVisible():
            return
        self.disk_box = _box(self, text, QMessageBox.Warning)
        self.disk_box.addButton('확인', QMessageBox.AcceptRole)
        self.disk_box.open()

    def watch_disk(self):
        """남은 공간을 표시하고, 공간이 확보되면 멈춘 작업을 이어받는다."""
        free = runtime.free_space(settings['folder'])
        self.free_label.setText(f'남은 공간 {engine.size_text(free)}' if free is not None else '')
        low = free is not None and free < engine.reserve()
        self.free_label.setStyleSheet(f'color: {BAD}; font-weight: 700;' if low else '')
        paused = [j for j in self.queue.model.jobs if j.state == 'pause']
        self.queue.alert.setVisible(bool(paused))
        if not paused:
            return
        if free is None:
            return self.queue.alert_text.setText(engine.NO_DRIVE)
        # 경계에서 멈춤과 재개를 되풀이하지 않도록 여유를 조금 더 보고, 들어가는 것만 골라 이어받는다
        room = free - engine.reserve() - engine.claimed() - 512 * 1024 ** 2
        fits = []
        for j in paused:
            if j.need <= room:
                fits.append(j)
                room -= j.need
        if fits:
            return self.resume(fits)
        goal = engine.reserve() + engine.claimed() + min(j.need for j in paused) + 512 * 1024 ** 2
        self.queue.alert_text.setText(
            f'저장 공간이 부족해 일시중단했습니다. 남은 공간 {engine.size_text(free)} → '
            f'{engine.size_text(goal)} 이상이 되면 자동으로 이어받습니다.')

    def resume(self, jobs=None):
        if getattr(self, 'disk_box', None):
            self.disk_box.close()
        jobs = jobs or [j for j in self.queue.model.jobs if j.state == 'pause']
        for j in jobs:
            j.go = True
            engine.hold(j, j.need)  # 다시 시작하기 전까지 다른 작업이 이 자리를 쓰지 않게 맡아 둔다
        self.retry(jobs)
        self.queue.alert.setVisible(any(j.state == 'pause' for j in self.queue.model.jobs))

    def cancel(self, jobs):
        for j in jobs:
            if j.state in ('wait', 'pause'):
                j.state, j.text, j.go = 'cancel', '취소됨', False
                engine.release(j)
            elif j.state == 'run':
                j.cancel, j.text = True, '중지하는 중…' if j.live else '취소하는 중…'
        self.queue.model.touch_all()
        self.watch_disk()
        self.pump()

    def retry(self, jobs):
        for j in jobs:
            j.cancel, j.state, j.text, j.percent, j.need, j.low_disk = False, 'wait', '대기 중', 0, 0, False
            if j.auto_live:  # 방송이 끝났으면 이번에는 영상으로 받는다
                j.live = j.auto_live = False
        self.queue.model.touch_all()
        self.pump()

    def refresh_queue(self):
        count = {s: sum(j.state == s for j in self.queue.model.jobs) for s in ('run', 'wait', 'pause', 'done', 'fail')}
        active = count['run'] + count['wait'] + count['pause']
        self.navs.button(5).setText(f'다운로드 현황  ({active})' if active else '다운로드 현황')
        self.queue.summary.setText(
            f'받는 중 {count["run"]} · 대기 {count["wait"]} · '
            + (f'일시중단 {count["pause"]} · ' if count['pause'] else '') + f'완료 {count["done"]} · 실패 {count["fail"]}'
            if self.queue.model.jobs else '아직 받은 항목이 없습니다.')
        # 받는 동안에는 PC가 절전 모드로 들어가지 않게 한다
        ctypes.windll.kernel32.SetThreadExecutionState(0x80000001 if count['run'] else 0x80000000)

    def closeEvent(self, e):
        active = [j for j in self.queue.model.jobs if j.state in ('wait', 'run', 'pause')]
        if active:
            live = any(j.live and j.state == 'run' for j in active)
            if not ask(self, f'아직 받는 중인 항목이 {len(active)}개 있습니다. 종료할까요?\n'
                             + ('녹화 중인 방송은 지금까지의 분량을 저장한 뒤 종료합니다.' if live
                                else '나중에 같은 영상을 다시 받으면 이어서 받습니다.'), '종료', '계속 받기'):
                e.ignore()
                return
            self.closing = True
            self.cancel(active)
            self.disk_timer.stop()
            self.setEnabled(False)
            self.setWindowTitle(f'{APP_NAME} - 마무리하는 중…')
            limit = time.monotonic() + 10
            while any(j.state == 'run' and (j.live or time.monotonic() < limit) for j in active):
                QApplication.processEvents()
                time.sleep(0.03)
        e.accept()


def selftest(args):
    """--selftest <결과.json> <저장 폴더> <화질> <주소...> : 화면 없이 엔진만 점검한다."""
    out, folder, quality, *urls = args
    settings.data['folder'] = folder
    result = {'yt_dlp': '', 'jobs': []}
    try:
        mod = runtime.load_ytdlp()
        result.update(yt_dlp=mod.version.__version__, yt_dlp_file=mod.__file__, tools=str(runtime.tools_dir()))
        for u in urls:
            j = engine.job_from_link(u, quality)
            start = time.time()
            engine.run_job(j, lambda: None)
            result['jobs'].append({'url': u, 'state': j.state, 'text': j.text, 'path': j.path,
                                   'seconds': round(time.time() - start, 1)})
    except Exception as e:
        result['error'] = repr(e)
    Path(out).write_text(json.dumps(result, ensure_ascii=False, indent=1), 'utf-8')


def create_app():
    global bus
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID('ddd.downloader')
    app = QApplication(sys.argv[:1])
    app.setStyle('Fusion')
    app.setFont(QFont('Malgun Gothic', 10))
    app.setStyleSheet(QSS)
    app.setWindowIcon(QIcon(str(runtime.BUNDLE / 'assets' / 'icon.ico')))
    bus = Bus()
    return app


def close_splash():
    """PyInstaller 시작 화면을 닫는다."""
    try:
        import pyi_splash
        pyi_splash.close()
    except ImportError:
        pass


def already_running():
    """두 창이 같은 설정·기록 파일을 번갈아 덮어쓰지 않게 하나만 켠다."""
    global _mutex
    k32 = ctypes.WinDLL('kernel32', use_last_error=True)
    k32.CreateMutexW.restype = ctypes.c_void_p
    k32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
    _mutex = k32.CreateMutexW(None, 0, 'Local\\DDDDownloader-' + hashlib.sha256(
        str(runtime.HOME).lower().encode()).hexdigest()[:16])
    return ctypes.get_last_error() == 183  # ERROR_ALREADY_EXISTS


def main():
    if '--selftest' in sys.argv:
        return selftest(sys.argv[sys.argv.index('--selftest') + 1:])
    app = create_app()
    if already_running():
        close_splash()
        return warn(None, '이미 실행 중입니다. 작업 표시줄에서 열려 있는 창을 확인해 주세요.')
    win = Window()
    win.show()
    close_splash()
    app.exec()


if __name__ == '__main__':
    main()

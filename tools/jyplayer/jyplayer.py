"""JYPlayer - 단축키 중심 개인용 동영상 플레이어 (PySide6 + libmpv)

사용법: jyplayer.py [폴더 또는 동영상 파일]
"""
import ctypes
import json
import os
import random
import re
import sys
import threading
from ctypes import wintypes


def resource_dir():
    if getattr(sys, "frozen", False):
        return sys._MEIPASS
    return os.path.dirname(os.path.abspath(__file__))


def app_dir():
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


# libmpv-2.dll 을 찾을 수 있도록 PATH에 추가한 뒤 mpv import
# 설치형: 설치폴더\bin (공용) 도 함께 찾는다
for _d in (resource_dir(), os.path.normpath(os.path.join(app_dir(), "..", "bin")),
           os.path.join(os.environ.get("LOCALAPPDATA", ""), "JY", "bin")):     # 공용 bin (JY_Encoder 와 같이 씀)
    if os.path.isdir(_d):
        os.environ["PATH"] = _d + os.pathsep + os.environ.get("PATH", "")
        if hasattr(os, "add_dll_directory"):
            os.add_dll_directory(_d)

_COMMON = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "common")
if os.path.isdir(_COMMON):  # 개발 중(스크립트 실행)에는 repo 의 common 폴더를 사용
    sys.path.insert(0, _COMMON)
import queue  # noqa: E402
import tempfile  # noqa: E402
import time  # noqa: E402
import jyupdate  # noqa: E402
import mpv  # noqa: E402
from send2trash import send2trash  # noqa: E402
from PySide6.QtCore import QByteArray, QDir, QEvent, QEventLoop, QMimeData, QObject, QPoint, QPointF, QRect, QRectF, QSize, Qt, QTimer, QUrl, Signal  # noqa: E402
from PySide6.QtSvg import QSvgRenderer  # noqa: E402
from PySide6.QtGui import (  # noqa: E402
    QActionGroup, QColor, QCursor, QDrag, QFont, QFontMetrics, QIcon, QPainter, QPainterPath, QPalette, QPen, QPixmap,
    QPolygonF,
)
from PySide6.QtWidgets import (  # noqa: E402
    QAbstractItemView, QApplication, QCheckBox, QComboBox, QDialog, QFileDialog, QFileSystemModel, QHBoxLayout, QLabel, QLineEdit, QListView,
    QListWidget, QPushButton, QVBoxLayout,
    QListWidgetItem, QMainWindow, QMenu, QMessageBox, QSizePolicy, QSlider, QSplitter, QStyle, QStyledItemDelegate, QToolButton,
    QVBoxLayout, QWidget,
)

VIDEO_EXTS = {
    ".mp4", ".mkv", ".avi", ".mov", ".wmv", ".flv", ".webm", ".m4v", ".mpg", ".mpeg",
    ".ts", ".m2ts", ".mts", ".3gp", ".ogv", ".vob", ".rm", ".rmvb", ".asf", ".divx",
}
SUB_EXTS = (".srt", ".smi", ".ass", ".ssa", ".vtt", ".sub")  # 재생목록에 표시할 자막 파일 (앞에 있는 것이 먼저)
SETTINGS_PATH = os.path.join(app_dir(), "JYPlayer_settings.json")

# Windows 가상키 코드 - 키보드 배열/한글 입력 상태와 무관하게 동작시키기 위해 사용
VK_SHIFT, VK_CONTROL, VK_HANJA = 0x10, 0x11, 0x19
VK_HANGUL = 0x15  # 한국 키보드의 오른쪽 Alt (한/영 키)
VK_ESCAPE, VK_RETURN, VK_SPACE, VK_PRIOR, VK_NEXT = 0x1B, 0x0D, 0x20, 0x21, 0x22
VK_LEFT, VK_UP, VK_RIGHT, VK_DOWN, VK_DELETE = 0x25, 0x26, 0x27, 0x28, 0x2E
VK_F, VK_P, VK_R = 0x46, 0x50, 0x52
VK_OEM_4 = 0xDB  # [ 키
VK_J = 0x4A
VK_OEM_COMMA, VK_OEM_PERIOD = 0xBC, 0xBE  # , . 키
VK_C, VK_X = 0x43, 0x58
VK_A, VK_L, VK_Z = 0x41, 0x4C, 0x5A
VK_MULTIPLY, VK_ADD, VK_SUBTRACT = 0x6A, 0x6B, 0x6D  # 숫자패드 * + -
VK_NUMPAD2, VK_NUMPAD4, VK_NUMPAD6, VK_NUMPAD8 = 0x62, 0x64, 0x66, 0x68  # 숫자패드 2 4 6 8 (NumLock 켜진 상태)
ZOOM_STEP = 0.1  # mpv video-zoom 은 로그(2^x) 단위
PAN_STEP = 0.05  # 화면 크기 대비 비율 (확대했을 때만 움직임)
OSD_FONT_SIZE = 22  # 화면에 뜨는 안내 글자 크기 (720p 기준)

# (Ctrl, Shift) -> 이동 초
SEEK_STEPS = {(False, False): 5, (False, True): 10, (True, False): 30, (True, True): 60}
WATCHED_SEC = 10  # 이만큼(초) 재생해야 '본 파일'로 표시 (잠깐 열어 본 것은 제외)
UNDO_MAX = 20     # 재생목록 되돌리기(Ctrl+Z) 횟수
VOLUME_STEP = 5
VOLUME_MAX = 130
AUDIO_DELAY_STEP = 0.1  # 소리 싱크 조절 단위(초). . 은 소리를 늦춤, , 는 앞당김
# 하드웨어 디코딩 선택지 (표시 이름, mpv hwdec 값). 자동-안전은 GPU 가 되는 경우만 쓰고 안 되면 CPU
HWDEC_CHOICES = [("자동 (권장)", "auto-safe"), ("자동 (모든 방식)", "auto"), ("끔 (CPU 디코딩)", "no"),
                 ("Direct3D 11", "d3d11va"), ("DXVA2", "dxva2")]
# 미리 읽기(디스크에서 미리 가져다 두는 양, MB). 느린 디스크(내장 HDD 등)에서 재생/구간 이동을 부드럽게
READAHEAD_CHOICES = [("2GB (기본, 최대)", 2048), ("1GB", 1024), ("500MB", 500), ("150MB", 150)]

user32 = ctypes.windll.user32
user32.GetKeyState.restype = ctypes.c_short
user32.GetAsyncKeyState.restype = ctypes.c_short
WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)


def key_down(vk):
    return bool(user32.GetKeyState(vk) & 0x8000)


def async_key_down(vk):
    return bool(user32.GetAsyncKeyState(vk) & 0x8000)


GWL_EXSTYLE = -20
WS_EX_TRANSPARENT = 0x00000020


def disable_child_windows(hwnd):
    """mpv가 만든 자식 창 처리.
    - 클릭 통과(WS_EX_TRANSPARENT): 자식 창이 클릭을 가로채지 않아서 마우스가 Qt(영상 영역)로 온다 → 화면 드래그/더블클릭/우클릭 동작
    - 비활성화(EnableWindow False): 클릭해도 키보드 포커스를 뺏지 않는다"""
    def cb(h, _):
        ex = user32.GetWindowLongW(h, GWL_EXSTYLE)
        if not ex & WS_EX_TRANSPARENT:
            user32.SetWindowLongW(h, GWL_EXSTYLE, ex | WS_EX_TRANSPARENT)
        if user32.IsWindowEnabled(h):
            user32.EnableWindow(h, False)
        return True
    user32.EnumChildWindows(hwnd, WNDENUMPROC(cb), 0)


def natural_key(path):
    # 전체 경로를 기준으로 자연 정렬 → 하위 폴더도 폴더별로 묶이고, 폴더 안에서는 파일명 순서대로 정렬됨
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", path)]


def fmt_time(sec):
    if sec is None:
        return "--:--"
    sec = int(max(0, sec))
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def elide_middle(name, max_chars):
    """긴 파일명의 가운데를 ...으로 줄이되 확장자(뒷부분)는 남긴다."""
    if len(name) <= max_chars:
        return name
    keep = max_chars - 3
    tail = keep // 2
    return name[:keep - tail] + "..." + name[-tail:]


def no_recycle_bin(path):
    """휴지통이 없는 위치(네트워크 드라이브·USB 등)면 True. 이런 곳은 '휴지통으로' 보내도 완전히 지워질 수 있다."""
    root = os.path.splitdrive(os.path.abspath(path))[0] + "\\"
    return ctypes.windll.kernel32.GetDriveTypeW(ctypes.c_wchar_p(root)) != 3  # 3 = 내장 디스크


def fmt_size(num_bytes):
    if num_bytes is None:
        return "알 수 없음"
    size = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024


class MpvBridge(QObject):
    """mpv 이벤트 스레드 → Qt 메인 스레드 전달용"""
    eof = Signal()
    load_error = Signal()
    file_loaded = Signal()


class UpdateBridge(QObject):
    found = Signal(str)  # 새 버전 문자열 (백그라운드 확인 스레드 -> UI)


class VideoWidget(QWidget):
    doubleClicked = Signal()
    pressed = Signal()  # 왼쪽 버튼을 누를 때 (전체 화면에서 제목 표시줄을 잠깐 띄우는 데 쓴다)
    rightClicked = Signal()
    wheeled = Signal(int)  # 휠 한 칸 = +1(위) / -1(아래)

    def __init__(self):
        super().__init__()
        self.setAttribute(Qt.WA_DontCreateNativeAncestors)
        self.setAttribute(Qt.WA_NativeWindow)
        self.setAutoFillBackground(True)
        pal = self.palette()
        pal.setColor(QPalette.Window, QColor(0, 0, 0))
        self.setPalette(pal)
        self.setMouseTracking(True)
        self.setContextMenuPolicy(Qt.NoContextMenu)
        self._drag_start = None
        self._win_start = None
        self._dragged = False

    def mousePressEvent(self, ev):
        if ev.button() == Qt.RightButton:
            self.rightClicked.emit()
        elif ev.button() == Qt.LeftButton:
            self.pressed.emit()
            self._drag_start = ev.globalPosition().toPoint()
            # self.pos 는 재생목록 위치(숫자)라서 QWidget.pos() 를 가린다 -> 창 위치는 frameGeometry 로 읽는다
            self._win_start = self.window().frameGeometry().topLeft()
        super().mousePressEvent(ev)

    def mouseMoveEvent(self, ev):
        # 화면을 클릭한 채 끌면 창 이동 (전체화면/최대화 상태에서는 이동 안 함)
        win = self.window()
        if (ev.buttons() & Qt.LeftButton) and self._drag_start is not None and not win.isFullScreen():
            cur = ev.globalPosition().toPoint()
            delta = cur - self._drag_start
            if delta.manhattanLength() > 4 or self._dragged:
                if win.isMaximized():
                    # 최대화 상태에서 끌면 원래 크기로 복원하고 커서 위치에 맞춰 창을 옮긴다
                    frac_x = (cur.x() - win.x()) / max(1, win.width())
                    win.showNormal()
                    self._win_start = cur - QPoint(int(win.width() * frac_x), 15)
                    self._drag_start = cur
                    delta = QPoint(0, 0)
                self._dragged = True
                win.move(self._win_start + delta)
        super().mouseMoveEvent(ev)

    def mouseReleaseEvent(self, ev):
        self._drag_start = None
        self._dragged = False
        super().mouseReleaseEvent(ev)

    def mouseDoubleClickEvent(self, ev):
        if ev.button() == Qt.LeftButton:
            self.doubleClicked.emit()

    def wheelEvent(self, ev):
        dy = ev.angleDelta().y()
        if dy:
            self.wheeled.emit(1 if dy > 0 else -1)
        ev.accept()


# 화면 색 ("불 꺼진 영화관"): 색은 여기서만 정하고, 스타일시트에서는 @이름 으로 쓴다
THEME = {
    "bg": "#211e22",       # 바탕
    "field": "#2d292e",    # 입력 칸, 메뉴
    "hover": "#332e34",    # 마우스를 올린 곳
    "now": "#3a343b",      # 재생 중인 줄, 눌린 버튼
    "line": "#443e45",     # 선, 막대 바탕
    "edge": "#6b616c",     # 고른 줄 테두리
    "text": "#ece6df",     # 글자, 주요 버튼
    "muted": "#a39b9c",    # 흐린 글자
    "brass": "#e0b062",    # 별, 재생 위치, 켜짐 표시
    "danger": "#f0917f",   # 오류
}


def qss(text):
    return re.sub(r"@([a-z]+)", lambda m: THEME[m.group(1)], text)


def dark_title(widget):
    """창 틀을 윈도우가 그리는 창(추가·경고·비교)의 제목 표시줄도 어둡게."""
    try:
        on = ctypes.c_int(1)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(wintypes.HWND(int(widget.winId())), 20, ctypes.byref(on), ctypes.sizeof(on))
    except (OSError, AttributeError):
        pass  # 오래된 윈도우에서는 기본 색 그대로


_ICON_CACHE = {}


# Lucide 아이콘 (ISC 라이선스, 24x24 선 아이콘). 색은 실행 때 지정한 색으로 칠한다.
_LUCIDE = {
    "play": '<polygon points="5 3 19 12 5 21 5 3"/>',
    "play_f": '<polygon points="6 4 20 12 6 20 6 4"/>',
    "pause_f": '<rect x="6" y="4" width="4" height="16" rx="1"/><rect x="14" y="4" width="4" height="16" rx="1"/>',
    "stop_f": '<rect x="5" y="5" width="14" height="14" rx="2"/>',
    "pause": '<rect x="14" y="4" width="4" height="16" rx="1"/><rect x="6" y="4" width="4" height="16" rx="1"/>',
    "stop": '<rect width="18" height="18" x="3" y="3" rx="2"/>',
    "volume": ('<path d="M11 4.702a.705.705 0 0 0-1.203-.498L6.413 7.587A1.4 1.4 0 0 1 5.416 8H3a1 1 0 0 0-1 1v6a1 1 0 0 0 1 1h2.416a1.4 1.4 0 0 1 .997.413l3.383 3.384A.705.705 0 0 0 11 19.298z"/>'
               '<path d="M16 9a5 5 0 0 1 0 6"/><path d="M19.364 18.364a9 9 0 0 0 0-12.728"/>'),
    "check": '<path d="M20 6 9 17l-5-5"/>',
    "star": '<polygon points="12 2 15.09 8.26 22 9.27 17 14.14 18.18 21.02 12 17.77 5.82 21.02 7 14.14 2 9.27 8.91 8.26 12 2"/>',
    "star_f": '<polygon points="12 2 15.09 8.26 22 9.27 17 14.14 18.18 21.02 12 17.77 5.82 21.02 7 14.14 2 9.27 8.91 8.26 12 2"/>',
    "shuffle": ('<path d="m18 14 4 4-4 4"/><path d="m18 2 4 4-4 4"/><path d="M2 18h1.973a4 4 0 0 0 3.3-1.7l5.454-8.6a4 4 0 0 1 3.3-1.7H22"/>'
                '<path d="M2 6h1.972a4 4 0 0 1 3.6 2.2"/><path d="M22 18h-6.041a4 4 0 0 1-3.3-1.8l-.359-.45"/>'),
    "captions": '<rect width="18" height="14" x="3" y="5" rx="2" ry="2"/><path d="M7 15h4M15 15h2M7 11h2M13 11h4"/>',
    "settings": '<path d="M20 7h-9"/><path d="M14 17H5"/><circle cx="17" cy="17" r="3"/><circle cx="7" cy="7" r="3"/>',
    "search": '<path d="m21 21-4.34-4.34"/><circle cx="11" cy="11" r="8"/>',
    "plus": '<path d="M5 12h14"/><path d="M12 5v14"/>',
    "x": '<path d="M18 6 6 18"/><path d="m6 6 12 12"/>',
    "square": '<rect width="18" height="18" x="3" y="3" rx="2"/>',
    "minus": '<path d="M5 12h14"/>',
    "folder": ('<path d="m6 14 1.5-2.9A2 2 0 0 1 9.24 10H20a2 2 0 0 1 1.94 2.5l-1.54 6a2 2 0 0 1-1.95 1.5H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h3.9a2 2 0 0 1 1.69.9l.81 1.2a2 2 0 0 0 1.67.9H18a2 2 0 0 1 2 2v2"/>'),
    "save": ('<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" x2="12" y1="15" y2="3"/>'),
    "open": ('<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="17 8 12 3 7 8"/><line x1="12" x2="12" y1="3" y2="15"/>'),
    "sort": '<path d="m3 16 4 4 4-4"/><path d="M7 20V4"/><path d="m21 8-4-4-4 4"/><path d="M17 4v16"/>',
    "panel": '<rect width="18" height="18" x="3" y="3" rx="2"/><path d="M15 3v18"/>',
    "refresh": ('<path d="M3 12a9 9 0 0 1 9-9 9.75 9.75 0 0 1 6.74 2.74L21 8"/><path d="M21 3v5h-5"/>'
                '<path d="M21 12a9 9 0 0 1-9 9 9.75 9.75 0 0 1-6.74-2.74L3 16"/><path d="M8 16H3v5"/>'),
}


def draw_icon(kind, color=THEME["text"], size=16):
    """Lucide 아이콘을 지정한 색·크기로 그린다 (유니코드 글자/이모지 대신). kind 가 없으면 빈 칸."""
    key = (kind, color, size)
    if key in _ICON_CACHE:
        return _ICON_CACHE[key]
    body = _LUCIDE.get(kind, "")
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{size}" height="{size}" viewBox="0 0 24 24" '
           f'fill="{color if kind.endswith('_f') else 'none'}" stroke="{'none' if kind.endswith('_f') else color}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">{body}</svg>')
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    if body:
        p = QPainter(pm)
        QSvgRenderer(QByteArray(svg.encode("utf-8"))).render(p, QRectF(0, 0, size, size))
        p.end()
    icon = QIcon(pm)
    _ICON_CACHE[key] = icon
    return icon


def icon_btn(btn, kind):
    """버튼에 아이콘을 붙이고 글자는 옆에 그대로 둔다."""
    btn.setIcon(draw_icon(kind))
    btn.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
    btn.setIconSize(QSize(16, 16))


def icon_only(btn, kind, tip):
    """아이콘만 보이게 (글자는 마우스를 올리면 말풍선으로)."""
    btn.setIcon(draw_icon(kind, size=18))
    btn.setToolButtonStyle(Qt.ToolButtonIconOnly)
    btn.setIconSize(QSize(18, 18))
    btn.setFixedSize(32, 32)
    btn.setObjectName("icon")
    btn.setToolTip(tip)


ROLE_PATH = Qt.UserRole
ROLE_FOLDER = Qt.UserRole + 1    # 둘째 줄에 작게 보일 폴더
ROLE_LENGTH = Qt.UserRole + 2    # 영상 길이(초)
ROLE_PLAYING = Qt.UserRole + 3   # 지금 재생 중인 줄인지
ROLE_FAV = Qt.UserRole + 4       # 즐겨찾기(별) 한 파일인지


ROLE_SUB = Qt.UserRole + 5       # 자막 표시 글자 (SRT, SMI, 내장 …). 없으면 빈 글자


def find_sub_files(paths):
    """영상 경로 -> 옆에 있는 자막 종류("SRT" 등). 재생할 때 자동으로 붙는 이름만 본다: 영상이름.srt, 영상이름.ko.srt"""
    by_folder = {}
    for p in paths:
        by_folder.setdefault(os.path.dirname(p), []).append(p)
    result = {}
    for folder, videos in by_folder.items():
        subs = {}   # 자막 이름(확장자 뺀 소문자) -> 가장 앞선 종류의 번호
        try:
            names = os.listdir(folder)
        except OSError:
            names = []
        for n in names:
            stem, ext = os.path.splitext(n.lower())
            if ext in SUB_EXTS:
                rank = SUB_EXTS.index(ext)
                for key in {stem, re.sub(r"\.[a-z]{2,3}([-_][a-z0-9]+)?$", "", stem)}:
                    subs[key] = min(rank, subs.get(key, rank))
        for v in videos:
            rank = subs.get(os.path.splitext(os.path.basename(v))[0].lower())
            result[v] = "" if rank is None else SUB_EXTS[rank][1:].upper()
    return result


def name_problem(folder, old_name, new_name):
    """새 파일 이름에 문제가 있으면 이유를, 없으면 빈 글자를 돌려준다."""
    stem = new_name[:len(new_name) - len(os.path.splitext(old_name)[1])]  # splitext(".mp4") 는 이름으로 보므로 직접 자른다
    if not stem.strip():
        return "이름을 입력하세요"
    if re.search(r'[<>:"/\\|?*\x00-\x1f]', new_name):
        return '이름에 쓸 수 없는 글자가 있습니다:  < > : " / \\ | ? *'
    if re.fullmatch(r"(con|prn|aux|nul|com[0-9]|lpt[0-9])", stem.split(".")[0].strip(), re.I):
        return "윈도우가 쓰는 이름이라 사용할 수 없습니다"
    if new_name.lower() != old_name.lower() and os.path.exists(os.path.join(folder, new_name)):
        return "같은 이름의 파일이 이미 있습니다"
    return ""


def matching_subs(video):
    """이 영상에 딸린 자막 파일 이름들 (영상이름.srt, 영상이름.ko.srt). 이름이 같은 다른 영상이 있으면 같이 쓰는 것이라 뺀다."""
    folder, name = os.path.split(video)
    stem = os.path.splitext(name)[0].lower()
    try:
        names = os.listdir(folder)
    except OSError:
        return []
    if any(n.lower() != name.lower() and os.path.splitext(n)[0].lower() == stem
           and os.path.splitext(n)[1].lower() in VIDEO_EXTS for n in names):
        return []
    return [n for n in names if os.path.splitext(n)[1].lower() in SUB_EXTS and n.lower().startswith(stem)
            and re.fullmatch(r"(\.[a-z]{2,3}([-_][a-z0-9]+)?)?", os.path.splitext(n)[0].lower()[len(stem):])]


def star_rect(row_rect):
    """재생목록 한 줄에서 별이 차지하는 칸 (첫 줄 오른쪽 끝). 그리기와 누르기가 같은 자리를 쓴다."""
    return QRect(row_rect.right() - 40, row_rect.y() + 5, 26, 26)


class PlaylistDelegate(QStyledItemDelegate):
    """재생목록 한 줄: 첫 줄 파일 이름, 둘째 줄 폴더 + 영상 길이.
    재생 중인 줄이 가장 밝고, 거기서 먼 줄일수록 조금씩 어두워진다. 재생 중인 줄 아래 선은 재생 위치."""

    def _fonts(self, base):
        name, small, tag = QFont(base), QFont(base), QFont(base)
        name.setWeight(QFont.Medium)
        small.setPointSizeF(max(7.0, base.pointSizeF() - 1.25))
        tag.setPointSizeF(max(6.5, base.pointSizeF() - 2.25))
        tag.setWeight(QFont.DemiBold)
        return name, small, tag

    def sizeHint(self, option, index):
        _, small, _ = self._fonts(option.font)
        return QSize(100, QFontMetrics(option.font).height() + QFontMetrics(small).height() + 16)

    def paint(self, p, option, index):
        listw = option.widget
        now_row = getattr(listw, "now_row", -1)
        playing = bool(index.data(ROLE_PLAYING))
        selected = bool(option.state & QStyle.State_Selected)
        hover = bool(option.state & QStyle.State_MouseOver)
        far = 0 if now_row < 0 or selected or hover else abs(index.row() - now_row)
        r = option.rect
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        bg = "now" if playing else "hover" if hover else "field" if selected else None
        if bg:
            p.fillRect(r, QColor(THEME[bg]))
        if selected:
            p.setPen(QPen(QColor(THEME["brass" if playing else "edge"]), 1))
            p.setBrush(Qt.NoBrush)
            p.drawRect(QRectF(r).adjusted(0.5, 0.5, -0.5, -0.5))
        name_font, small, tag = self._fonts(option.font)
        if playing:
            name_font.setWeight(QFont.Bold)
            name_font.setPointSizeF(option.font.pointSizeF() + 0.75)
        fm, sfm, tfm = QFontMetrics(name_font), QFontMetrics(small), QFontMetrics(tag)
        name_h = QFontMetrics(option.font).height()
        top = r.y() + (r.height() - name_h - sfm.height() - 2) / 2
        x, right = r.x() + 44, r.right() - 20
        name_a, sub_a = max(0.6, 1 - far * 0.06), max(0.82, 1 - far * 0.03)  # 멀어도 읽을 수 있는 밝기까지만
        p.setOpacity(name_a)
        icon = index.data(Qt.DecorationRole)   # 본 파일 체크
        if isinstance(icon, QIcon):
            icon.paint(p, r.x() + 18, r.y() + (r.height() - 14) // 2, 14, 14)
        fav = bool(index.data(ROLE_FAV))
        if fav or hover:   # 별: 즐겨찾기는 늘 보이고, 빈 별은 마우스를 올린 줄에만
            star = draw_icon("star_f", THEME["brass"]) if fav else draw_icon("star", THEME["muted"])
            star.paint(p, star_rect(r).adjusted(6, 6, -6, -6))
        sub = index.data(ROLE_SUB)
        nx = x
        if sub:   # 파일 이름 왼쪽의 작은 자막 표시
            box = QRectF(x, top + (name_h - tfm.height()) / 2, tfm.horizontalAdvance(sub) + 10, tfm.height())
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(THEME["edge" if playing else "line"]))
            p.drawRoundedRect(box, 2, 2)
            p.setFont(tag)
            p.setPen(QColor(THEME["text"]))
            p.drawText(box, Qt.AlignCenter, sub)
            nx = x + box.width() + 7
        p.setFont(name_font)
        p.setPen(QColor(THEME["text"]))
        w = right - 22 - nx
        name = fm.elidedText(index.data(Qt.DisplayRole) or "", Qt.ElideMiddle, int(w))
        p.drawText(QRectF(nx, top - 2, w, name_h + 4), Qt.AlignLeft | Qt.AlignVCenter, name)
        p.setOpacity(sub_a)
        p.setFont(small)
        p.setPen(QColor(THEME["muted"]))
        y, length, lw = top + name_h + 2, index.data(ROLE_LENGTH), 0
        if length:
            text = fmt_time(length)
            lw = sfm.horizontalAdvance(text) + 10
            p.drawText(QRectF(x, y, right - x, sfm.height()), Qt.AlignRight | Qt.AlignVCenter, text)
        folder = sfm.elidedText(index.data(ROLE_FOLDER) or "", Qt.ElideMiddle, max(0, int(right - x - lw)))
        p.drawText(QRectF(x, y, right - x - lw, sfm.height()), Qt.AlignLeft | Qt.AlignVCenter, folder)
        p.setOpacity(1)
        if playing:
            p.fillRect(QRectF(r.x(), r.bottom() - 1, r.width() * getattr(listw, "progress", 0.0), 2), QColor(THEME["brass"]))
        p.restore()


class PlaylistWidget(QListWidget):
    """오른쪽 재생목록 패널 - 밖에서 끌어다 놓으면 (교체가 아니라) 추가된다.
    안에서는: 고르지 않은 줄에서 끌면 여러 개 선택, 이미 고른 줄을 끌면 순서 바꾸기."""
    filesDropped = Signal(list)
    rowsMoved = Signal(list, int)  # 옮길 줄들, 끼워 넣을 자리
    starClicked = Signal(str)      # 별을 누른 줄의 파일 경로
    MIME = "application/x-jyplayer-rows"

    def __init__(self):
        super().__init__()
        self.setAcceptDrops(True)
        self.setMouseTracking(True)
        self.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)  # 마우스 드래그/휠 스크롤이 부드럽게
        self._drop_row = None
        self.now_row = -1         # 재생 중인 줄 (없으면 -1)
        self.progress = 0.0       # 재생 위치 0~1 (재생 중인 줄 아래 선)
        self._star_press = False  # 별을 누르고 있는 중 (고르기·끌기로 이어지지 않게)

    def set_now(self, row):
        if row != self.now_row:
            self.now_row, self.progress = row, 0.0
            self.viewport().update()

    def set_progress(self, value):
        if self.now_row >= 0 and abs(value - self.progress) >= 0.002:
            self.progress = value
            self.viewport().update(self.visualItemRect(self.item(self.now_row)))

    def _press_star(self, ev):
        """별 자리를 눌렀으면 별만 켜고 끈다. 선택·재생은 그대로 둔다."""
        pos = ev.position().toPoint()
        item = self.itemAt(pos)
        self._star_press = (ev.button() == Qt.LeftButton and item is not None
                            and star_rect(self.visualItemRect(item)).contains(pos))
        if self._star_press:
            self.starClicked.emit(item.data(ROLE_PATH))
            ev.accept()
        return self._star_press

    def mouseMoveEvent(self, ev):
        if not self._star_press:
            super().mouseMoveEvent(ev)

    def mouseReleaseEvent(self, ev):
        if self._star_press:
            self._star_press = False
            ev.accept()
            return
        super().mouseReleaseEvent(ev)

    def mouseDoubleClickEvent(self, ev):
        if not self._press_star(ev):  # 별을 빠르게 두 번 눌러도 재생되지 않게
            super().mouseDoubleClickEvent(ev)

    def mousePressEvent(self, ev):
        if self._press_star(ev):
            return
        item = self.itemAt(ev.position().toPoint())
        self.setDragEnabled(ev.button() == Qt.LeftButton and ev.modifiers() == Qt.NoModifier
                            and item is not None and item.isSelected())
        super().mousePressEvent(ev)

    def startDrag(self, _actions):
        mime = QMimeData()
        mime.setData(self.MIME, b"1")
        drag = QDrag(self)
        drag.setMimeData(mime)
        drag.exec(Qt.MoveAction)
        self._set_drop_row(None)

    def _set_drop_row(self, row):
        if row != self._drop_row:
            self._drop_row = row
            self.viewport().update()

    def _row_at(self, pos):
        """놓을 자리: 줄의 위쪽 절반이면 그 줄 앞, 아래쪽 절반이면 그 줄 뒤."""
        idx = self.indexAt(pos)
        if not idx.isValid():
            return 0 if pos.y() < 0 else self.count()
        return idx.row() + (1 if pos.y() > self.visualRect(idx).center().y() else 0)

    def _is_own(self, ev):
        return ev.source() is self and ev.mimeData().hasFormat(self.MIME)

    def dragEnterEvent(self, ev):
        if self._is_own(ev) or ev.mimeData().hasUrls():
            ev.acceptProposedAction()

    def dragMoveEvent(self, ev):
        if self._is_own(ev):
            pos = ev.position().toPoint()
            self._set_drop_row(self._row_at(pos))
            if pos.y() < 24 or pos.y() > self.viewport().height() - 24:
                self.startAutoScroll()
            ev.acceptProposedAction()
        elif ev.mimeData().hasUrls():
            ev.acceptProposedAction()

    def dragLeaveEvent(self, ev):
        self._set_drop_row(None)
        super().dragLeaveEvent(ev)

    def dropEvent(self, ev):
        if self._is_own(ev):
            rows = sorted({i.row() for i in self.selectedIndexes()})
            target = self._row_at(ev.position().toPoint())
            self._set_drop_row(None)
            ev.acceptProposedAction()
            QTimer.singleShot(0, lambda: self.rowsMoved.emit(rows, target))  # 끌기가 끝난 뒤 목록을 다시 만든다
            return
        urls = [u.toLocalFile() for u in ev.mimeData().urls() if u.isLocalFile()]
        if urls:
            self.filesDropped.emit(urls)
        ev.acceptProposedAction()

    def paintEvent(self, ev):
        super().paintEvent(ev)
        if not self.count():
            p = QPainter(self.viewport())
            p.setPen(QColor(THEME["muted"]))
            p.drawText(self.viewport().rect().adjusted(20, 24, -20, 0), Qt.AlignTop | Qt.AlignHCenter | Qt.TextWordWrap,
                       "영상 파일이나 폴더를\n여기에 끌어다 놓으세요")
            p.end()
            return
        if self._drop_row is None:
            return
        last = self._drop_row >= self.count()
        rect = self.visualItemRect(self.item(self.count() - 1 if last else self._drop_row))
        y = rect.bottom() if last else rect.top()
        p = QPainter(self.viewport())
        p.setPen(QPen(QColor(THEME["brass"]), 2))
        p.drawLine(4, y, self.viewport().width() - 4, y)
        p.end()


class LengthProbe(QObject):
    """목록에 보일 영상 길이와 내장 자막 유무를 뒤에서 하나씩 읽는다 (화면·소리 없는 mpv 를 따로 하나 씀)."""
    found = Signal(str, float, bool)

    def __init__(self):
        super().__init__()
        self._q = queue.Queue()
        self._gen = 0
        self._stop = False
        self._thread = None

    def request(self, paths, reset=False):
        if reset:
            self._gen += 1
        for p in paths:
            self._q.put((self._gen, p))
        if self._thread is None and paths:
            self._thread = threading.Thread(target=self._run, daemon=True)
            self._thread.start()

    def close(self):
        self._stop = True
        self._q.put((-1, ""))
        if self._thread is not None:
            self._thread.join(2)

    def _run(self):
        pl = None
        try:
            pl = mpv.MPV(vo="null", ao="null", hwdec="no", pause=True, idle="yes", ytdl=False, sub_auto="no",
                         demuxer_max_bytes="4MiB", input_default_bindings=False)
            while not self._stop:
                gen, path = self._q.get()
                if self._stop:
                    break
                if gen != self._gen:
                    continue
                d, has_sub = self._read(pl, path)
                if d and not self._stop:
                    self.found.emit(path, d, has_sub)
        except Exception:
            pass  # 길이는 참고용이라 못 읽어도 재생에는 영향 없음
        finally:
            if pl is not None:
                pl.terminate()

    def _read(self, pl, path):
        d, has_sub = None, False
        try:
            pl.loadfile(path)
            t0 = time.monotonic()
            while not self._stop and time.monotonic() - t0 < 8:
                if pl.path == path and pl.duration:
                    d = float(pl.duration)
                    has_sub = any(t.get("type") == "sub" for t in (pl.track_list or []))
                    break
                if pl.idle_active and time.monotonic() - t0 > 0.5:
                    break  # 열지 못한 파일
                time.sleep(0.02)
            pl.command("stop")  # 파일을 붙잡고 있지 않게 바로 놓는다 (지울 수 있어야 함)
            t0 = time.monotonic()
            while not pl.idle_active and time.monotonic() - t0 < 1:
                time.sleep(0.01)
        except Exception:
            pass
        return d, has_sub


class ClickSlider(QSlider):
    """클릭한 위치로 바로 이동하는 진행 바"""
    seekRequested = Signal(float, bool)  # 비율(0~1), 정확 탐색 여부

    def __init__(self):
        super().__init__(Qt.Horizontal)
        self.setRange(0, 1000)
        self.setFocusPolicy(Qt.NoFocus)
        self.dragging = False

    def _frac(self, ev):
        return min(1.0, max(0.0, ev.position().x() / max(1, self.width())))

    def mousePressEvent(self, ev):
        if ev.button() == Qt.LeftButton:
            self.dragging = True
            f = self._frac(ev)
            self.setValue(int(f * 1000))
            self.seekRequested.emit(f, False)

    def mouseMoveEvent(self, ev):
        if self.dragging:
            f = self._frac(ev)
            self.setValue(int(f * 1000))
            self.seekRequested.emit(f, False)

    def mouseReleaseEvent(self, ev):
        if self.dragging:
            self.dragging = False
            self.seekRequested.emit(self._frac(ev), True)


class VolumeSlider(QSlider):
    """클릭/드래그한 위치로 바로 볼륨이 바뀌는 슬라이더 (휠로도 조절)"""
    volumeRequested = Signal(int)

    def __init__(self):
        super().__init__(Qt.Horizontal)
        self.setRange(0, VOLUME_MAX)
        self.setFixedWidth(90)
        self.setFocusPolicy(Qt.NoFocus)
        self.setToolTip("볼륨")
        self._drag = False

    def _vol(self, ev):
        return round(min(1.0, max(0.0, ev.position().x() / max(1, self.width()))) * VOLUME_MAX)

    def mousePressEvent(self, ev):
        if ev.button() == Qt.LeftButton:
            self._drag = True
            self.volumeRequested.emit(self._vol(ev))

    def mouseMoveEvent(self, ev):
        if self._drag:
            self.volumeRequested.emit(self._vol(ev))

    def mouseReleaseEvent(self, ev):
        self._drag = False

    def wheelEvent(self, ev):
        dy = ev.angleDelta().y()
        if dy:
            self.volumeRequested.emit(max(0, min(VOLUME_MAX, self.value() + (VOLUME_STEP if dy > 0 else -VOLUME_STEP))))
        ev.accept()


class FullscreenBar(QWidget):
    """전체화면에서 마우스를 화면 아래로 가져가면 뜨는 재생바 (mpv 창 위에 올리려고 별도의 맨 위 창으로 만든다)."""
    HEIGHT = 46

    def __init__(self, parent):
        super().__init__(parent, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setFocusPolicy(Qt.NoFocus)
        self.setObjectName("fsbar")
        self.btn_play = QToolButton()
        self.btn_play.setIcon(draw_icon("play_f", THEME["bg"]))
        self.btn_play.setFixedSize(34, 34)
        self.btn_play.setFocusPolicy(Qt.NoFocus)
        self.slider = ClickSlider()
        self.lbl_time = QLabel("--:-- / --:--")
        self.lbl_vol = QLabel()
        self.lbl_vol.setPixmap(draw_icon("volume").pixmap(16, 16))
        self.vol_slider = VolumeSlider()
        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 6, 14, 6)
        lay.addWidget(self.btn_play)
        lay.addWidget(self.slider, 1)
        lay.addWidget(self.lbl_time)
        lay.addWidget(self.lbl_vol)
        lay.addWidget(self.vol_slider)
        self.setStyleSheet(qss("""
            QWidget#fsbar { background: @bg; border-top: 1px solid @line; }
            QLabel { color: @text; }
            QToolButton { color: @text; background: @bg; border: 1px solid @line; border-radius: 4px; padding: 6px 12px; }
            QToolButton:hover { background: @hover; }
            QToolButton#primary { background: @text; border: none; border-radius: 17px; padding: 0; }
            QToolButton#primary:hover { background: #ffffff; }
            QSlider::groove:horizontal { height: 4px; background: @line; border-radius: 2px; }
            QSlider::sub-page:horizontal { background: @text; border-radius: 2px; }
            QSlider::handle:horizontal { width: 14px; margin: -5px 0; background: @text; border-radius: 7px; }
        """))
        self.btn_play.setObjectName("primary")
        self.setWindowOpacity(0.94)

    def place_on(self, screen_geo):
        self.setGeometry(screen_geo.x(), screen_geo.y() + screen_geo.height() - self.HEIGHT,
                         screen_geo.width(), self.HEIGHT)


class TitleBar(QWidget):
    """창 틀을 뺀 뒤 우리가 그리는 제목 표시줄: 파일명 · 최소화 · 최대화 · 닫기.
    끌면 창이 움직이고, 더블클릭하면 최대화/원래 크기."""

    def __init__(self, win):
        super().__init__(win)
        self.win = win
        self.setObjectName("titlebar")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setFixedHeight(36)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 0, 0, 0)
        lay.setSpacing(0)
        self.lbl = QLabel(win.windowTitle())
        self.lbl.setObjectName("wintitle")
        win.windowTitleChanged.connect(self.lbl.setText)
        lay.addWidget(self.lbl, 1)
        self.btn_min = self._wbtn("minus", "최소화", "winbtn")
        self.btn_max = self._wbtn("square", "최대화", "winbtn")
        self.btn_close = self._wbtn("x", "닫기", "wincls")
        self.btn_min.clicked.connect(win.showMinimized)
        self.btn_max.clicked.connect(self._toggle_max)
        self.btn_close.clicked.connect(win.close)
        for b in (self.btn_min, self.btn_max, self.btn_close):
            lay.addWidget(b)

    def _wbtn(self, kind, tip, name):
        b = QToolButton()
        b.setObjectName(name)
        b.setIcon(draw_icon(kind, size=14))
        b.setIconSize(QSize(14, 14))
        b.setFixedSize(46, 36)
        b.setToolTip(tip)
        b.setFocusPolicy(Qt.NoFocus)
        return b

    def _toggle_max(self):
        if self.win.isMaximized():
            self.win.showNormal()
        else:
            self.win.showMaximized()

    def mousePressEvent(self, ev):
        if ev.button() == Qt.LeftButton and self.win.windowHandle() is not None:
            self.win.windowHandle().startSystemMove()

    def mouseDoubleClickEvent(self, ev):
        if ev.button() == Qt.LeftButton:
            self._toggle_max()


class AddDialog(QDialog):
    """+ 추가 창. 파일을 고르면 그 파일들을, 아무것도 고르지 않으면 지금 보고 있는 폴더 전체를 넣는다."""

    def __init__(self, parent, start_dir):
        super().__init__(parent)
        self.setWindowTitle("재생목록에 추가")
        self.resize(680, 480)
        self.setStyleSheet((parent.styleSheet() if parent is not None else "") +
                           qss("QDialog { background: @bg; } "
                           "QListView { background: @bg; color: @text; border: 1px solid @line; border-radius: 6px; } "
                           "QPushButton { color: @text; background: @bg; border: 1px solid @line; border-radius: 6px; padding: 6px 14px; } "
                           "QPushButton:default { background: @text; color: @bg; border-color: @text; } "
                               "QListView::item { padding: 3px; } QListView::item:selected { background: @now; color: @text; }"))
        self.model = QFileSystemModel(self)
        self.model.setFilter(QDir.AllDirs | QDir.Files | QDir.NoDotAndDotDot)
        self.model.setNameFilters(["*" + e for e in sorted(VIDEO_EXTS)])
        self.model.setNameFilterDisables(False)  # 동영상이 아닌 파일은 숨긴다 (폴더는 그대로 보임)
        self.view = QListView()
        self.view.setModel(self.model)
        self.view.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.view.doubleClicked.connect(self._on_double_click)
        self.view.selectionModel().selectionChanged.connect(self._update_ok)
        self.lbl_path = QLabel()
        self.lbl_path.setObjectName("title")
        btn_up = QPushButton("상위 폴더")
        btn_up.clicked.connect(self._go_up)
        self.btn_ok = QPushButton()
        self.btn_ok.setDefault(True)
        self.btn_ok.clicked.connect(self.accept)
        btn_cancel = QPushButton("취소")
        btn_cancel.clicked.connect(self.reject)
        top = QHBoxLayout()
        top.addWidget(btn_up)
        top.addWidget(self.lbl_path, 1)
        bottom = QHBoxLayout()
        bottom.addStretch(1)
        bottom.addWidget(btn_cancel)
        bottom.addWidget(self.btn_ok)
        lay = QVBoxLayout(self)
        lay.addLayout(top)
        lay.addWidget(self.view, 1)
        lay.addLayout(bottom)
        self.current = ""
        self._go(start_dir)

    def _go(self, path):
        self.current = os.path.abspath(path)
        idx = self.model.setRootPath(self.current)
        self.view.setRootIndex(idx)
        self.lbl_path.setText(self.current)
        self._update_ok()

    def _on_double_click(self, idx):
        path = self.model.filePath(idx)
        if os.path.isdir(path):
            self._go(path)

    def _go_up(self):
        parent = os.path.dirname(self.current)
        if parent and parent != self.current:
            self._go(parent)

    def _update_ok(self, *_):
        n = len(self.view.selectedIndexes())
        self.btn_ok.setText(f"선택한 {n}개 추가" if n else "이 폴더 추가")

    def chosen_paths(self):
        paths = [self.model.filePath(i) for i in self.view.selectedIndexes()]
        return paths or [self.current]


class RenameDialog(QDialog):
    """파일 이름 바꾸기 창. 확장자(.mp4 등)는 그대로 두고 앞부분만 고친다."""

    def __init__(self, parent, path):
        super().__init__(parent)
        self.setWindowTitle("파일 이름 바꾸기")
        self.setMinimumWidth(520)
        self.folder, self.old_name = os.path.split(path)
        stem, self.ext = os.path.splitext(self.old_name)
        self.edit = QLineEdit(stem)
        self.edit.selectAll()
        self.edit.textChanged.connect(self._check)
        ext = QLabel(self.ext)
        ext.setObjectName("caption")
        self.lbl_error = QLabel(" ")
        self.lbl_error.setStyleSheet(f"color: {THEME['danger']};")
        self.btn_ok = QPushButton("이름 바꾸기")
        self.btn_ok.setDefault(True)
        self.btn_ok.clicked.connect(self.accept)
        btn_cancel = QPushButton("취소")
        btn_cancel.clicked.connect(self.reject)
        row = QHBoxLayout()
        row.addWidget(self.edit, 1)
        row.addWidget(ext)
        bottom = QHBoxLayout()
        bottom.addStretch(1)
        bottom.addWidget(btn_cancel)
        bottom.addWidget(self.btn_ok)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 18, 20, 16)
        lay.setSpacing(8)
        lay.addLayout(row)
        lay.addWidget(self.lbl_error)
        lay.addLayout(bottom)
        self._check()

    def new_name(self):
        return self.edit.text().strip() + self.ext

    def _check(self, *_):
        problem = name_problem(self.folder, self.old_name, self.new_name())
        self.lbl_error.setText(problem or " ")
        self.btn_ok.setEnabled(not problem and self.new_name() != self.old_name)


class MainWindow(QMainWindow):
    _EDGE = 6  # 창 가장자리에서 이만큼 안쪽이면 크기 조절

    def __init__(self):
        super().__init__()
        self.setWindowFlags(Qt.FramelessWindowHint)  # 창 틀을 빼고 아래에서 제목 표시줄을 직접 그린다
        self.setWindowTitle("JY_Player")
        self.resize(1280, 800)
        self.setAcceptDrops(True)

        self.settings = self._load_settings()
        self.rotations = self.settings.setdefault("rotation", {})
        self.random_mode = bool(self.settings.get("random", False))
        self.audio_delays = self.settings.setdefault("audio_delay", {})  # 파일 경로 -> 소리 싱크(초), 파일마다 저장
        self.watched = set(self.settings.get("watched", []))  # 한 번이라도 재생을 시작한 파일 (재생목록에 ✔ 표시)
        self.favorites = set(self.settings.get("favorites", []))  # 즐겨찾기한 파일 경로 (재생목록에 별 표시)

        self.files = []   # 폴더 내(하위 폴더 포함) 동영상 (자연 정렬)
        self.order = []   # 재생 순서 (랜덤이면 섞인 순서)
        self.root_folder = ""  # 표시용 상대경로 계산 기준
        self.pos = -1
        self._now_playing_item = None  # 선택(selection)과 별개로 "현재 재생 중" 표시용
        self.lengths = {}          # 경로 -> 영상 길이(초). 켜져 있는 동안만 기억
        self.sub_files = {}        # 경로 -> 옆에 있는 자막 파일 종류 ("SRT" 등, 없으면 "")
        self.sub_inside = set()    # 영상 안에 자막이 들어 있는 파일
        self.undo_stack = []       # 재생목록 되돌리기용 (files, order, 현재 파일, root_folder)
        self._scrolled_for = None  # 마지막으로 이 파일 위치로 목록을 움직였음 (같은 영상이면 다시 움직이지 않는다)
        self._play_ticks = 0       # 지금 영상을 실제로 재생한 시간 (0.2초 단위)
        self._last_flash = ("", 0.0)
        self.pending_deletes = []  # [경로, 완전삭제 여부, 시도 횟수]
        self.consecutive_errors = 0
        self.hanja_held = False           # 한국어 키보드에서 오른쪽 Ctrl이 한자키로 잡히는 경우 대비
        self.hanja_release_seen = False
        self.hangul_held = False          # 한국 키보드의 오른쪽 Alt(한/영 키) 누르고 있는지
        self._msg_token = 0
        self._was_maximized = False
        self._last_cursor_pos = None
        self._cursor_idle_ticks = 0

        self._build_ui()
        self.fs_bar = FullscreenBar(self)
        self.fs_bar.btn_play.clicked.connect(self.toggle_pause)
        self.fs_bar.slider.seekRequested.connect(self._seek_fraction)
        self.fs_bar.vol_slider.volumeRequested.connect(self.set_volume)

        self.bridge = MpvBridge()
        self.bridge.eof.connect(self._on_eof)
        self.bridge.load_error.connect(self._on_load_error)
        self.bridge.file_loaded.connect(self._on_file_loaded)
        self.length_probe = LengthProbe()
        self.length_probe.found.connect(self._on_length_found)
        self.update_bridge = UpdateBridge()
        self.update_bridge.found.connect(self._on_update_found)

        self.player = mpv.MPV(
            wid=str(int(self.video.winId())),
            vo="gpu",
            hwdec=self.settings.get("hwdec", "auto-safe"),
            cache="yes",
            demuxer_max_bytes=f"{self.settings.get('readahead_mb', 2048)}MiB",
            keep_open="yes",
            idle="yes",
            input_default_bindings=False,
            input_vo_keyboard=False,
            input_cursor=False,
            window_dragging=False,
            cursor_autohide="no",
            ytdl=False,
            osd_font="Malgun Gothic",
            osd_font_size=OSD_FONT_SIZE,
            osd_duration=1200,
        )
        self.player.observe_property("eof-reached", self._mpv_eof_changed)
        self.player.register_event_callback(self._mpv_event)
        self.player.volume = self.settings.get("volume", 100)

        self.volume_save_timer = QTimer(self)
        self.volume_save_timer.setSingleShot(True)
        self.volume_save_timer.setInterval(500)
        self.volume_save_timer.timeout.connect(self._save_settings)

        self.del_timer = QTimer(self)
        self.del_timer.setInterval(100)
        self.del_timer.timeout.connect(self._process_deletes)

        self.tick = QTimer(self)
        self.tick.setInterval(200)
        self.tick.timeout.connect(self._on_tick)
        self.tick.start()

        geo = self.settings.get("geometry")
        if geo:
            self.restoreGeometry(QByteArray.fromBase64(geo.encode()))
        self.right_panel.setVisible(not self.settings.get("panel_hidden", False))
        QTimer.singleShot(0, self._restore_panel_width)
        self._update_mode_label()
        QApplication.instance().installEventFilter(self)
        QTimer.singleShot(4000, self._start_update_check)

    # ---------------------------------------------------------------- UI
    def _build_ui(self):
        self.video = VideoWidget()
        self.video.doubleClicked.connect(self.toggle_fullscreen)
        self.video.pressed.connect(self._fs_reveal_chrome)
        self.video.rightClicked.connect(self._show_file_info)
        self.video.wheeled.connect(lambda d: self.change_volume(d * VOLUME_STEP))

        self.btn_play = QToolButton()
        self.btn_play.setObjectName("primary")
        self.btn_play.setIcon(draw_icon("play_f", THEME["bg"]))
        self.btn_play.setFixedSize(44, 44)
        self.btn_play.setIconSize(QSize(20, 20))
        self.btn_play.setFocusPolicy(Qt.NoFocus)
        self.btn_play.setToolTip("재생/일시정지")
        self.btn_play.clicked.connect(self.toggle_pause)
        self.btn_stop = QToolButton()
        self.btn_stop.setIcon(draw_icon("stop", size=16))
        self.btn_stop.setObjectName("icon")
        self.btn_stop.setFixedSize(36, 36)
        self.btn_stop.setIconSize(QSize(16, 16))
        self.btn_stop.setFocusPolicy(Qt.NoFocus)
        self.btn_stop.setToolTip("정지")
        self.btn_stop.clicked.connect(self.stop_playback)
        self.slider = ClickSlider()
        self.slider.seekRequested.connect(self._seek_fraction)
        self.lbl_time = QLabel("--:-- / --:--")
        self.lbl_time.setObjectName("time")
        self.lbl_vol = QLabel()
        self.lbl_vol.setPixmap(draw_icon("volume").pixmap(16, 16))
        self.vol_slider = VolumeSlider()
        self.vol_slider.volumeRequested.connect(self.set_volume)

        self.lbl_name = QLabel("폴더를 열거나 이 창에 끌어다 놓으세요")
        self.lbl_name.setObjectName("title")
        self.lbl_name.setMinimumWidth(0)
        self.lbl_name.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)  # 줄어들 수 있게 (창이 좁을 때 잘림)
        self.lbl_mode = QLabel("")
        self.lbl_mode.setObjectName("mode")
        self.lbl_msg = QLabel("")
        self.lbl_msg.setObjectName("msg")
        self.lbl_index = QLabel("0 / 0")
        self.lbl_index.setObjectName("caption")
        self.lbl_index.setToolTip("지금 영상 순서 / 전체")
        self.chk_random = QToolButton()
        self.chk_random.setText(" 랜덤")
        self.chk_random.setCheckable(True)
        self.chk_random.setToolTip("랜덤 재생 켜기 / 끄기 (R)")
        self.chk_random.setObjectName("toggle")
        icon_btn(self.chk_random, "shuffle")
        self.chk_random.setFocusPolicy(Qt.NoFocus)
        self.chk_random.toggled.connect(self._on_random_checkbox)
        self.btn_open = QToolButton()
        self.btn_open.setText("폴더 열기")
        self.btn_open.setFocusPolicy(Qt.NoFocus)
        self.btn_open.clicked.connect(self.choose_folder)
        icon_only(self.btn_open, "folder", "폴더 열기")

        row1 = QHBoxLayout()
        row1.addWidget(self.slider, 1)
        row2 = QHBoxLayout()
        row2.setSpacing(6)
        row2.addWidget(self.btn_play)
        row2.addWidget(self.btn_stop)
        row2.addSpacing(6)
        row2.addWidget(self.lbl_time)
        row2.addSpacing(8)
        row2.addWidget(self.lbl_index)
        row2.addWidget(self.lbl_mode)
        self.lbl_msg.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        row2.addWidget(self.lbl_msg, 1)  # 안내 글 (영상이 없을 때도 보이게)
        row2.addWidget(self.lbl_vol)
        row2.addWidget(self.vol_slider)
        row2.addSpacing(10)
        row2.addWidget(self.chk_random)
        self.btn_sub = QToolButton()
        self.btn_sub.setText(" 자막")
        self.btn_sub.setObjectName("toggle")
        self.btn_sub.setFocusPolicy(Qt.NoFocus)
        self.btn_sub.setToolTip("영상에 들어 있는 자막 고르기 / 자막 파일 불러오기 (J = 자막 바꾸기)")
        self.btn_sub.clicked.connect(self._show_sub_menu)
        icon_btn(self.btn_sub, "captions")
        row2.addWidget(self.btn_sub)
        # 자주 안 바꾸는 것(디코딩·미리 읽기·업데이트)은 이 버튼 하나에 모은다
        self.new_version = ""
        self.btn_settings = QToolButton()
        self.btn_settings.setText(" 새 버전")
        self.btn_settings.setFocusPolicy(Qt.NoFocus)
        self.btn_settings.clicked.connect(self._show_settings_menu)
        icon_only(self.btn_settings, "settings", "설정 (디코딩 · 미리 읽기 · 업데이트)")
        row2.addWidget(self.btn_settings)
        self.btn_panel = QToolButton()
        self.btn_panel.setFocusPolicy(Qt.NoFocus)
        self.btn_panel.clicked.connect(self.toggle_panel)
        icon_only(self.btn_panel, "panel", "재생목록 숨기기 / 보이기 (L)")
        row2.addWidget(self.btn_panel)

        self.bar = QWidget()
        self.bar.setObjectName("bar")
        self.bar.setAttribute(Qt.WA_StyledBackground, True)
        bar_layout = QVBoxLayout(self.bar)
        bar_layout.setContentsMargins(16, 6, 16, 12)
        bar_layout.setSpacing(4)
        bar_layout.addLayout(row1)
        bar_layout.addLayout(row2)

        left = QWidget()
        left.setObjectName("leftpane")
        left.setAttribute(Qt.WA_StyledBackground, True)
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.setSpacing(0)
        left_layout.addWidget(self.video, 1)
        left_layout.addWidget(self.bar)

        self.listw = PlaylistWidget()
        self.listw.setFocusPolicy(Qt.NoFocus)
        self.listw.itemDoubleClicked.connect(self._on_list_double_click)
        self.listw.filesDropped.connect(self.drop_to_playlist)
        self.listw.rowsMoved.connect(self.move_rows)
        self.listw.starClicked.connect(lambda p: self._set_favorite([p], p not in self.favorites))
        self.listw.setContextMenuPolicy(Qt.CustomContextMenu)
        self.listw.customContextMenuRequested.connect(self._on_list_context_menu)
        # 긴 파일명: 가로 스크롤 없이 가운데를 줄인다 (두 줄 표시)
        self.listw.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.listw.setItemDelegate(PlaylistDelegate(self.listw))

        def mkbtn(text, slot, icon_kind):
            b = QToolButton()
            b.setText(text)
            b.setFocusPolicy(Qt.NoFocus)
            b.clicked.connect(slot)
            icon_only(b, icon_kind, text)
            return b

        # 추가 버튼 하나 - 누르면 파일 또는 폴더를 고르는 메뉴가 뜬다
        self.btn_add = QToolButton()
        self.btn_add.setText("추가")
        self.btn_add.setFocusPolicy(Qt.NoFocus)
        self.btn_add.clicked.connect(self._open_add_dialog)
        icon_only(self.btn_add, "plus", "추가 (파일 또는 폴더)")
        self.btn_remove = mkbtn("고른 것을 목록에서 빼기 (파일은 그대로)", self.remove_selected_from_playlist, "minus")
        self.btn_save_list = mkbtn("목록 저장", self.save_playlist, "save")
        self.btn_load_list = mkbtn("목록 열기", self.load_playlist, "open")
        self.lbl_list_count = QLabel("<b>재생목록</b>")
        self.lbl_list_count.setObjectName("listhead")

        # 한 줄: 재생목록 개수 + 아이콘 버튼 (추가, 폴더 열기, 제거, 목록 저장, 목록 열기)
        list_tools = QHBoxLayout()
        list_tools.setSpacing(0)
        list_tools.setContentsMargins(20, 0, 14, 0)
        list_tools.addWidget(self.lbl_list_count)
        list_tools.addStretch(1)
        list_tools.addWidget(self.btn_add)
        list_tools.addWidget(self.btn_open)
        list_tools.addWidget(self.btn_remove)
        list_tools.addWidget(self.btn_save_list)
        list_tools.addWidget(self.btn_load_list)

        # 둘째 줄: 이름으로 찾기 + 정렬
        self.search = QLineEdit()
        self.search.setPlaceholderText("이름으로 찾기 (Ctrl+F)")
        self.search.setClearButtonEnabled(True)
        self.search.setFocusPolicy(Qt.ClickFocus)
        self.search.addAction(draw_icon("search", THEME["muted"]), QLineEdit.LeadingPosition)
        self.search.textChanged.connect(self._apply_filter)
        self.btn_sort = QToolButton()
        self.btn_sort.setFocusPolicy(Qt.NoFocus)
        self.btn_sort.clicked.connect(self._show_sort_menu)
        icon_only(self.btn_sort, "sort", "정렬")
        find_row = QHBoxLayout()
        find_row.setSpacing(6)
        find_row.setContentsMargins(20, 0, 14, 0)
        find_row.addWidget(self.search, 1)
        find_row.addWidget(self.btn_sort)

        self.right_panel = QWidget()
        self.right_panel.setMinimumWidth(300)
        self.right_panel.setObjectName("side")
        self.right_panel.setAttribute(Qt.WA_StyledBackground, True)
        right_layout = QVBoxLayout(self.right_panel)
        right_layout.setContentsMargins(0, 10, 0, 0)
        right_layout.setSpacing(8)
        right_layout.addLayout(list_tools)
        right_layout.addLayout(find_row)
        right_layout.addWidget(self.listw, 1)

        self.splitter = QSplitter(Qt.Horizontal)
        self.splitter.setHandleWidth(4)  # 바탕색과 같아 선은 안 보이고, 마우스를 올리면 진해진다 (끌어서 목록 폭 조절)
        self.splitter.addWidget(left)
        self.splitter.addWidget(self.right_panel)
        self.splitter.setStretchFactor(0, 1)
        self.splitter.setStretchFactor(1, 0)
        self.splitter.setCollapsible(0, False)
        self.splitter.setCollapsible(1, False)
        self.splitter.setSizes([930, 350])
        self.splitter.splitterMoved.connect(self._on_panel_resized)
        self.titlebar = TitleBar(self)
        body = QWidget()
        body_lay = QVBoxLayout(body)
        body_lay.setContentsMargins(0, 0, 0, 0)
        body_lay.setSpacing(0)
        body_lay.addWidget(self.titlebar)
        body_lay.addWidget(self.splitter, 1)
        self.setCentralWidget(body)

        self.setStyleSheet(qss("""
            QMainWindow, QSplitter, QWidget#bar, QWidget#leftpane, QWidget#side, QWidget#titlebar { background: @bg; }
            QSplitter::handle { background: @bg; }
            QSplitter::handle:hover { background: @edge; }
            QLabel { color: @text; background: transparent; }
            QLabel#wintitle { color: @muted; font-size: 12px; padding-left: 4px; }
            QLabel#title { font-size: 13px; font-weight: 600; }
            QLabel#listhead { font-size: 12pt; }
            QLabel#caption { color: @muted; }
            QLabel#mode { color: @brass; padding: 0 8px; }
            QLabel#msg { color: @text; padding: 0 8px; }
            QToolTip { background: @field; color: @text; border: 1px solid @edge; padding: 4px; }
            QDialog { background: @bg; }
            QDialog QPushButton { color: @text; background: @field; border: 1px solid @edge; border-radius: 4px; padding: 6px 16px; min-width: 64px; }
            QDialog QPushButton:hover { background: @now; }
            QDialog QPushButton:default { background: @text; color: @bg; border-color: @text; font-weight: 600; }
            QDialog QPushButton:default:hover { background: #ffffff; }
            QDialog QPushButton:disabled, QDialog QPushButton:default:disabled { background: @field; color: @edge; border-color: @line; }
            QListWidget { background: @bg; border: none; outline: 0; }
            QLineEdit { background: @field; color: @text; border: 1px solid @field; border-radius: 6px; padding: 5px 6px; selection-background-color: @brass; selection-color: @bg; }
            QLineEdit:focus { border-color: @brass; }
            QScrollBar:vertical { background: @bg; width: 10px; margin: 0; }
            QScrollBar::handle:vertical { background: @line; min-height: 32px; border-radius: 3px; margin: 0 2px; }
            QScrollBar::handle:vertical:hover { background: @edge; }
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
            QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: none; }
            QToolButton { color: @text; background: transparent; border: none; border-radius: 6px; padding: 7px 10px; }
            QToolButton:hover { background: @hover; }
            QToolButton:pressed { background: @now; }
            QToolButton:disabled { color: @edge; }
            QToolButton#icon { padding: 0; }
            QToolButton#toggle:checked { background: @now; color: @brass; }
            QToolButton#update { color: @bg; background: @brass; font-weight: 600; }
            QToolButton#primary { background: @text; border-radius: 22px; padding: 0; }
            QToolButton#primary:hover { background: #ffffff; }
            QToolButton#primary:pressed { background: @muted; }
            QToolButton#winbtn, QToolButton#wincls { border-radius: 0; padding: 0; }
            QToolButton#wincls:hover { background: #c42b1c; }
            QMenu { background: @field; color: @text; border: 1px solid @edge; padding: 4px; }
            QMenu::item { padding: 6px 24px 6px 12px; border-radius: 3px; }
            QMenu::item:checked { color: @brass; }
            QMenu::item:selected { background: @edge; color: #ffffff; }
            QMenu::item:disabled { color: @muted; background: transparent; }
            QMenu::separator { height: 1px; background: @line; margin: 4px 8px; }
            QSlider::groove:horizontal { height: 4px; background: @line; border-radius: 2px; }
            QSlider::sub-page:horizontal { background: @text; border-radius: 2px; }
            QSlider::handle:horizontal { width: 14px; margin: -5px 0; background: @text; border-radius: 7px; }
        """))

    # ---------------------------------------------------------------- 설정
    def _load_settings(self):
        try:
            with open(SETTINGS_PATH, encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return {}

    def _save_settings(self):
        self.settings["random"] = self.random_mode
        tmp = SETTINGS_PATH + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.settings, f, ensure_ascii=False, indent=1)
            os.replace(tmp, SETTINGS_PATH)
        except OSError:
            pass

    # ---------------------------------------------------------------- 재생목록
    @property
    def current(self):
        return self.order[self.pos] if 0 <= self.pos < len(self.order) else None

    def choose_folder(self):
        start = self.settings.get("last_folder", "")
        folder = QFileDialog.getExistingDirectory(self, "동영상 폴더 열기", start)
        if folder:
            self.open_path(folder)

    def restore_last_session(self):
        """더블클릭으로 그냥 실행했을 때 - 폴더 선택 창 대신 지난번 재생목록을 그대로 불러온다."""
        saved = self.settings.get("last_playlist") or []
        files = [p for p in saved if os.path.isfile(p)]
        if not files:
            self.flash("폴더를 열거나 이 창에 끌어다 놓으세요")
            return
        self.root_folder = self.settings.get("last_root_folder", "")
        start = self.settings.get("last_current")
        if start not in files:
            start = None
        self._set_playlist(files, start=start, autoplay=False)

    @staticmethod
    def _scan_folder_only(folder):
        """그 폴더 안의 동영상만 (하위 폴더 제외)."""
        try:
            return [os.path.join(folder, n) for n in os.listdir(folder)
                    if os.path.splitext(n)[1].lower() in VIDEO_EXTS and os.path.isfile(os.path.join(folder, n))]
        except OSError:
            return []

    @staticmethod
    def _scan_videos(path):
        """폴더면 하위 폴더까지 재귀적으로, 파일이면 그 파일 하나를 동영상 목록으로 반환."""
        if os.path.isdir(path):
            found = []
            for root, _dirs, names in os.walk(path):
                for n in names:
                    if os.path.splitext(n)[1].lower() in VIDEO_EXTS:
                        found.append(os.path.join(root, n))
            return found
        if os.path.isfile(path) and os.path.splitext(path)[1].lower() in VIDEO_EXTS:
            return [path]
        return []

    def open_path(self, path):
        path = os.path.abspath(path)
        if os.path.isdir(path):
            folder, start = path, None
        elif os.path.isfile(path):
            folder, start = os.path.dirname(path), path
        else:
            return
        if not os.path.isdir(folder):
            self.flash("폴더를 열 수 없음")
            return
        # 파일 하나를 열면 같은 폴더의 영상만, 폴더를 열면 하위 폴더까지
        files = self._scan_folder_only(folder) if start else self._scan_videos(folder)
        if start and start not in files:
            files.append(start)
        files.sort(key=natural_key)
        self._push_undo()
        self.root_folder = folder
        self.settings["last_folder"] = folder
        self._save_settings()
        self._set_playlist(files, start=start)

    def _set_playlist(self, files, start=None, autoplay=True):
        """전달된 목록으로 재생목록을 통째로 교체한다 (폴더 열기 / 재생목록 불러오기 공용)."""
        self.files = files
        self.search.clear()  # 찾기 글자가 남아 새 목록이 가려지지 않게
        self._scrolled_for = None
        self.sub_files.update(find_sub_files(files))
        self._rebuild_list()
        if not files:
            self.order, self.pos = [], -1
            self.player.command("stop")
            self._update_labels()
            self.flash("동영상 파일이 없습니다")
            return
        if self.random_mode:
            first = start or random.choice(files)
            rest = [p for p in files if p != first]
            random.shuffle(rest)
            self.order, self.pos = [first] + rest, 0
        else:
            self.order = files[:]
            self.pos = files.index(start) if start else 0
        if autoplay:
            self.play_current()
        else:
            self._update_labels()  # 목록과 현재 위치만 복원하고 재생은 사용자가 시작할 때까지 대기

    def _display_name(self, path):
        """하위 폴더 파일은 상대경로로 표시해 같은 이름의 파일을 구분한다."""
        try:
            rel = os.path.relpath(path, self.root_folder)
        except ValueError:
            rel = os.path.basename(path)
        return rel

    def _rebuild_list(self, keep_scroll=False):
        bar = self.listw.verticalScrollBar()
        old = bar.value()
        self.listw.clear()
        self._now_playing_item = None  # clear()가 기존 아이템을 C++ 쪽에서 파괴하므로 참조도 함께 정리
        for p in self.files:
            self.listw.addItem(self._make_item(p))
        self._apply_filter()
        if keep_scroll:
            self.listw.doItemsLayout()
            bar.setValue(old)
        self.length_probe.request([p for p in self.files if p not in self.lengths], reset=True)

    def _folder_text(self, path):
        """둘째 줄에 보일 폴더. 연 폴더 안이면 그 아래 경로만, 다른 곳의 파일이면 전체 경로."""
        folder = os.path.dirname(path)
        if not self.root_folder:
            return folder
        try:
            rel = os.path.relpath(folder, self.root_folder)
        except ValueError:
            return folder
        if rel == ".":
            return os.path.basename(folder) or folder
        return folder if rel.startswith("..") else rel

    def _watch_icon(self, path):
        """'본 파일' 표시 - 체크 아이콘. 안 본 파일도 같은 칸을 비워 두어 글자 위치를 맞춘다."""
        return draw_icon("check", THEME["muted"]) if path in self.watched else draw_icon("none")

    def _sub_text(self, path):
        return self.sub_files.get(path) or ("내장" if path in self.sub_inside else "")

    def _make_item(self, path):
        item = QListWidgetItem(os.path.basename(path))
        item.setIcon(self._watch_icon(path))
        item.setData(ROLE_PATH, path)
        item.setData(ROLE_FOLDER, self._folder_text(path))
        item.setData(ROLE_LENGTH, self.lengths.get(path))
        item.setData(ROLE_FAV, path in self.favorites)
        item.setData(ROLE_SUB, self._sub_text(path))
        item.setToolTip(path)
        return item

    def _on_length_found(self, path, seconds, has_sub):
        self.lengths[path] = seconds
        if has_sub:
            self.sub_inside.add(path)
        if path in self.files:
            item = self.listw.item(self.files.index(path))
            item.setData(ROLE_LENGTH, seconds)
            item.setData(ROLE_SUB, self._sub_text(path))

    def _set_watched(self, paths, value):
        changed = False
        for p in paths:
            if (p in self.watched) != value:
                changed = True
                if value:
                    self.watched.add(p)
                else:
                    self.watched.discard(p)
                if p in self.files:
                    self.listw.item(self.files.index(p)).setIcon(self._watch_icon(p))
        if changed:
            self.settings["watched"] = sorted(self.watched)
            self._save_settings()

    def _set_favorite(self, paths, value):
        """즐겨찾기(별) 켜기·끄기. 파일 경로로 기억하므로 목록에서 뺐다 다시 넣어도 남는다."""
        if value:
            self.favorites.update(paths)
        else:
            self.favorites.difference_update(paths)
        targets = set(paths)
        for i, p in enumerate(self.files):
            if p in targets:
                self.listw.item(i).setData(ROLE_FAV, value)
        self.settings["favorites"] = sorted(self.favorites)
        self._save_settings()

    def _mark_now_playing(self, item):
        """재생 중 표시 - Qt 의 선택(selection)과 분리해서, 고른 것과 재생 중인 것이 섞이지 않게 한다."""
        if self._now_playing_item is not None:
            self._now_playing_item.setData(ROLE_PLAYING, False)
        self._now_playing_item = item
        if item is not None:
            item.setData(ROLE_PLAYING, True)
        self.listw.set_now(self.listw.row(item) if item is not None else -1)

    # ---------------------------------------------------------------- 재생목록: 찾기 · 정렬 · 순서 · 되돌리기 · 폭
    def _apply_filter(self, *_):
        if self.listw.count() != len(self.files):
            return  # 목록을 다시 만드는 중 (다 만든 뒤 다시 불린다)
        words = self.search.text().lower().split()
        shown = 0
        for i, p in enumerate(self.files):
            hit = all(w in p.lower() for w in words)
            self.listw.setRowHidden(i, not hit)
            if hit:
                shown += 1
            else:
                self.listw.item(i).setSelected(False)  # 안 보이는 파일이 골라진 채 남아 같이 지워지지 않게
        self._update_count(shown)

    def _update_count(self, shown=None):
        n = len(self.files)
        if shown is None:
            shown = sum(not self.listw.isRowHidden(i) for i in range(self.listw.count()))
        count = f"{n}개" if shown == n else f"{shown}/{n}개"
        self.lbl_list_count.setText(f"<b>재생목록</b> <span style='color:{THEME['muted']}; font-size:9.5pt'>&nbsp;{count}</span>")

    def _show_sort_menu(self):
        def stat(p, attr):
            try:
                return getattr(os.stat(p), attr)
            except OSError:
                return 0
        options = [
            ("즐겨찾기 먼저", lambda p: p not in self.favorites, False),  # 별끼리·나머지끼리는 지금 순서 그대로
            None,
            ("이름순", lambda p: natural_key(os.path.basename(p)), False),
            ("폴더별 이름순", natural_key, False),
            None,
            ("최근 파일 먼저", lambda p: stat(p, "st_mtime"), True),
            ("오래된 파일 먼저", lambda p: stat(p, "st_mtime"), False),
            None,
            ("용량 큰 것 먼저", lambda p: stat(p, "st_size"), True),
            ("용량 작은 것 먼저", lambda p: stat(p, "st_size"), False),
        ]
        menu = QMenu(self)
        acts = {}
        for o in options:
            if o is None:
                menu.addSeparator()
            else:
                acts[menu.addAction(o[0])] = o
        chosen = acts.get(menu.exec(self.btn_sort.mapToGlobal(QPoint(0, self.btn_sort.height()))))
        if chosen and self.files:
            self._push_undo()
            self._scrolled_for = None
            self._reorder(sorted(self.files, key=chosen[1], reverse=chosen[2]))
            self.flash(f"정렬: {chosen[0]}")

    def _reorder(self, files, keep_scroll=False):
        """같은 파일들의 순서만 바꾼다. 재생 중인 영상은 끊기지 않는다."""
        cur = self.current
        self.files = files
        if not self.random_mode:
            self.order = files[:]
            self.pos = files.index(cur) if cur in files else (0 if files else -1)
        self._rebuild_list(keep_scroll)
        self._update_labels()

    def move_rows(self, rows, target):
        """목록에서 끌어서 순서 바꾸기."""
        if self.search.text().strip():
            self.flash("찾기를 지운 뒤 순서를 바꾸세요")
            return
        picked = set(rows)
        moving = [self.files[r] for r in rows]
        rest = [p for i, p in enumerate(self.files) if i not in picked]
        at = target - sum(r < target for r in rows)
        new = rest[:at] + moving + rest[at:]
        if new == self.files:
            return
        self._push_undo()
        self._reorder(new, keep_scroll=True)
        for i in range(at, at + len(moving)):
            self.listw.item(i).setSelected(True)

    def _push_undo(self):
        if self.files:
            self.undo_stack.append((self.files[:], self.order[:], self.current, self.root_folder))
            del self.undo_stack[:-UNDO_MAX]

    def undo_playlist(self):
        """Ctrl+Z - 재생목록을 바로 전 상태로. 휴지통으로 보낸 파일은 되살리지 않는다 (목록만 되돌림)."""
        if not self.undo_stack:
            self.flash("되돌릴 것이 없습니다")
            return
        files, order, cur, root = self.undo_stack.pop()
        deleting = {d[0] for d in self.pending_deletes}
        alive = {p for p in files if p not in deleting and os.path.isfile(p)}
        if not alive:
            self.flash("되돌릴 목록의 파일이 없습니다", error=True)
            return
        playing, was_playing = self.current, self._is_playing()
        self.files = [p for p in files if p in alive]
        self.order = [p for p in order if p in alive] if self.random_mode else self.files[:]
        self.root_folder = root
        self._scrolled_for = None
        self._rebuild_list()
        if playing in alive:
            self.pos = self.order.index(playing)  # 보던 영상은 끊지 않는다
        else:
            self.pos = self.order.index(cur) if cur in alive else 0
            if was_playing:
                self.play_current()
        self._update_labels()
        self.flash("재생목록을 되돌렸습니다")

    def _on_panel_resized(self, *_):
        w = self.splitter.sizes()[1]
        if w > 0:
            self.settings["panel_width"] = w
            self.volume_save_timer.start()

    def _restore_panel_width(self):
        w = self.settings.get("panel_width")
        if w:
            self.splitter.setSizes([max(1, self.splitter.width() - w - self.splitter.handleWidth()), w])

    def toggle_panel(self):
        """L - 재생목록 숨기기/보이기 (전체 화면에서는 원래 숨겨져 있음)."""
        if self.isFullScreen():
            return
        hide = self.right_panel.isVisible()
        self.right_panel.setVisible(not hide)
        self.settings["panel_hidden"] = hide
        self._save_settings()

    def _on_list_double_click(self, item):
        path = item.data(Qt.UserRole)
        if path in self.order:
            self.pos = self.order.index(path)
            self.play_current()

    def play_current(self):
        path = self.current
        if not path:
            return
        self._play_ticks = 0
        self.player["video-rotate"] = self.rotations.get(path, 0)
        self.player.audio_delay = self.audio_delays.get(path, 0.0)  # 이 파일의 소리 싱크 복원
        self.player.loadfile(path)
        self.player.pause = False
        self._update_labels()

    def next_video(self, auto=False):
        if not self.order:
            return
        if self.pos + 1 < len(self.order):
            self.pos += 1
        elif self.random_mode and len(self.order) > 1:
            cur = self.current
            rest = [p for p in self.files if p != cur]
            random.shuffle(rest)
            self.order, self.pos = [cur] + rest, 1
        else:
            self.flash("마지막 영상입니다")
            return
        self.play_current()

    def prev_video(self):
        if self.pos > 0:
            self.pos -= 1
            self.play_current()
        elif self.order:
            self.flash("첫 영상입니다")

    def toggle_random(self):
        self.random_mode = not self.random_mode
        cur = self.current
        if self.random_mode:
            rest = [p for p in self.files if p != cur]
            random.shuffle(rest)
            self.order = ([cur] if cur else []) + rest
            self.pos = 0 if self.order else -1
        else:
            self.order = self.files[:]
            self.pos = self.files.index(cur) if cur in self.files else (0 if self.files else -1)
        self._save_settings()
        self._update_mode_label()
        self.flash("랜덤 재생 ON" if self.random_mode else "랜덤 재생 OFF")

    @staticmethod
    def _choice_label(choices, value):
        return next((label for label, v in choices if v == value), str(value))

    def _show_settings_menu(self):
        """설정 버튼: 디코딩 방식 / 미리 읽기 양 / 업데이트."""
        menu = QMenu(self)
        picks = {}
        for title, choices, cur, slot in (
                ("디코딩 (영상이 끊기면 바꿔 보세요)", HWDEC_CHOICES, self.settings.get("hwdec", "auto-safe"), self._set_hwdec),
                ("미리 읽기 (느린 디스크는 크게)", READAHEAD_CHOICES, self.settings.get("readahead_mb", 2048), self._set_readahead)):
            menu.addAction(title).setEnabled(False)
            group = QActionGroup(menu)
            for label, value in choices:
                act = menu.addAction(label)
                act.setCheckable(True)
                act.setChecked(value == cur)
                group.addAction(act)
                picks[act] = (slot, value)
            menu.addSeparator()
        act_update = menu.addAction(f"새 버전 v{self.new_version} 업데이트" if self.new_version else "업데이트 확인")
        size = menu.sizeHint()
        chosen = menu.exec(self.btn_settings.mapToGlobal(QPoint(self.btn_settings.width() - size.width(), -size.height() - 4)))
        if chosen is act_update:
            self.on_update_clicked()
        elif chosen in picks:
            slot, value = picks[chosen]
            slot(value)

    def _set_readahead(self, mb):
        """미리 읽기 양 변경: 바로 적용하고 설정(readahead_mb)에 저장."""
        self.settings["readahead_mb"] = mb
        self.player["demuxer-max-bytes"] = f"{mb}MiB"
        self.volume_save_timer.start()
        self.flash(f"미리 읽기: {self._choice_label(READAHEAD_CHOICES, mb)}")

    def _set_hwdec(self, val):
        """하드웨어 디코딩 방식 변경: 바로 적용하고 설정에 저장 (다음에 켤 때도 같은 방식)."""
        self.settings["hwdec"] = val
        self.player.hwdec = val
        self.volume_save_timer.start()
        self.flash(f"디코딩: {self._choice_label(HWDEC_CHOICES, val)}")

    def _on_random_checkbox(self, _checked):
        self.toggle_random()

    # ---------------------------------------------------------------- 재생목록 편집
    def _open_add_dialog(self):
        """+ 버튼: 우리 창에서 파일을 고르면 파일을, 아무것도 안 고르면 지금 보는 폴더를 재생목록에 넣는다."""
        start_dir = self.root_folder or self.settings.get("last_folder", "")
        if not os.path.isdir(start_dir):
            start_dir = os.path.expanduser("~")
        dlg = AddDialog(self, start_dir)
        if dlg.exec() == QDialog.Accepted:
            self.add_to_playlist(dlg.chosen_paths())

    def drop_to_playlist(self, urls):
        """끌어다 놓은 항목을 재생목록에 넣는 규칙 (끌어온 것만, 주변 파일은 넣지 않음).
        - 파일: 그 파일만
        - 폴더: 그 안 하위 폴더까지 전부 (add_to_playlist 안의 _scan_videos 가 재귀로 읽음)"""
        self.add_to_playlist(urls)

    def drop_to_screen(self, urls):
        """영상 화면에 끌어다 놓은 항목: 기존 재생목록을 지우고, 끌어온 것으로 새로 채운 뒤 첫 번째 동영상을 바로 재생한다.
        폴더 1개는 호출하는 쪽(dropEvent)에서 기존처럼 그 폴더로 재생목록을 연다."""
        found = []
        for u in urls:
            for v in self._scan_videos(os.path.abspath(u)):
                if v not in found:
                    found.append(v)
        if not found:
            self.flash("동영상 파일이 아닙니다", error=True)
            return
        self._push_undo()
        self._set_playlist(found, start=found[0])

    def add_to_playlist(self, paths, start=None):
        """추가 버튼으로 고른 항목이나 drop_to_playlist 가 고른 경로들을 재생목록 끝에 붙인다.
        start 는 재생목록이 비어 있었을 때 처음 재생할 파일."""
        new_paths = []
        for p in paths:
            for v in self._scan_videos(os.path.abspath(p)):
                if v not in self.files and v not in new_paths:
                    new_paths.append(v)
        if not new_paths:
            self.flash("추가할 새 동영상이 없습니다")
            return
        new_paths.sort(key=natural_key)
        self._push_undo()
        self.files.extend(new_paths)
        self.sub_files.update(find_sub_files(new_paths))
        for p in new_paths:
            self.listw.addItem(self._make_item(p))
        if self.random_mode:
            insert_at = self.pos + 1 if self.pos >= 0 else len(self.order)
            shuffled = new_paths[:]
            random.shuffle(shuffled)
            self.order[insert_at:insert_at] = shuffled
        else:
            self.order.extend(new_paths)
        if self.pos < 0 and self.order:
            self.pos = self.order.index(start) if start in self.order else 0
            self.play_current()
        self._apply_filter()
        self.length_probe.request([p for p in new_paths if p not in self.lengths])
        self._update_labels()
        self.flash(f"{len(new_paths)}개 재생목록에 추가")

    def _selected_paths(self):
        rows = sorted({idx.row() for idx in self.listw.selectedIndexes()})
        return [self.files[r] for r in rows if not self.listw.isRowHidden(r)]

    def select_all(self):
        """Ctrl+A - 보이는 줄 전부 선택 (찾기로 가려진 것은 빼고)."""
        for i in range(self.listw.count()):
            self.listw.item(i).setSelected(not self.listw.isRowHidden(i))

    def _on_list_context_menu(self, pos):
        """재생목록 우클릭 메뉴 - 항상 '고른 파일'이 대상이다 (재생 중인 영상은 키보드 Delete)."""
        item = self.listw.itemAt(pos)
        if item is None:
            return
        if not item.isSelected():
            self.listw.clearSelection()
            item.setSelected(True)
        paths = self._selected_paths()
        head = "" if len(paths) == 1 else f"고른 {len(paths)}개 "
        menu = QMenu(self)
        act_play = menu.addAction("재생") if len(paths) == 1 else None
        act_rename = menu.addAction("파일 이름 바꾸기...") if len(paths) == 1 else None
        if act_play:
            menu.addSeparator()
        act_copy = menu.addAction(head + "파일 복사\tCtrl+C")
        act_cut = menu.addAction(head + "파일 잘라내기\tCtrl+X")
        menu.addSeparator()
        act_remove = menu.addAction(head + "목록에서 빼기 (파일은 그대로)")
        act_trash = menu.addAction(head + "파일 삭제 (휴지통)")
        menu.addSeparator()
        act_fav = menu.addAction(head + "즐겨찾기 (별 표시)")
        act_unfav = menu.addAction(head + "즐겨찾기 해제")
        act_fav.setEnabled(any(p not in self.favorites for p in paths))
        act_unfav.setEnabled(any(p in self.favorites for p in paths))
        menu.addSeparator()
        act_seen = menu.addAction(head + "'본 파일' 표시")
        act_unseen = menu.addAction(head + "'본 파일' 표시 지우기")
        act_unseen_all = menu.addAction("목록 전체의 '본 파일' 표시 지우기")
        act_seen.setEnabled(any(p not in self.watched for p in paths))
        act_unseen.setEnabled(any(p in self.watched for p in paths))
        chosen = menu.exec(self.listw.viewport().mapToGlobal(pos))
        if chosen is None:
            return
        if chosen is act_play:
            if paths[0] in self.order:
                self.pos = self.order.index(paths[0])
                self.play_current()
        elif chosen is act_rename:
            self.rename_file(paths[0])
        elif chosen is act_copy:
            self.copy_files(paths)
        elif chosen is act_cut:
            self.cut_files(paths)
        elif chosen is act_remove:
            self.remove_paths(paths)
        elif chosen is act_trash:
            self.trash_selected(paths)
        elif chosen in (act_fav, act_unfav):
            self._set_favorite(paths, chosen is act_fav)
        elif chosen is act_seen:
            self._set_watched(paths, True)
        elif chosen is act_unseen:
            self._set_watched(paths, False)
        elif chosen is act_unseen_all:
            self._set_watched(list(self.files), False)

    def copy_selected_to_clipboard(self):
        """Ctrl+C - 고른 파일을 복사."""
        self.copy_files(self._selected_paths())

    def cut_selected_from_playlist(self):
        """Ctrl+X - 고른 파일을 잘라내기."""
        self.cut_files(self._selected_paths())

    @staticmethod
    def _files_to_clipboard(paths, move):
        """탐색기에 붙여넣으면 파일이, 메모장 같은 곳에 붙여넣으면 경로 글자가 들어가게 담는다."""
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(p) for p in paths])
        mime.setText("\n".join(paths))
        # 탐색기가 보는 표시: 2 = 옮기기(잘라내기), 5 = 복사
        mime.setData('application/x-qt-windows-mime;value="Preferred DropEffect"', bytes([2 if move else 5, 0, 0, 0]))
        QApplication.clipboard().setMimeData(mime)

    def copy_files(self, paths):
        """파일 복사. 읽기만 하므로 재생 중인 영상도 끊지 않는다."""
        paths = [p for p in paths if os.path.isfile(p)]
        if not paths:
            self.flash("복사할 파일을 목록에서 먼저 고르세요")
            return
        self._files_to_clipboard(paths, move=False)
        what = os.path.basename(paths[0]) if len(paths) == 1 else f"{len(paths)}개"
        self.flash(f"파일 복사됨 (원하는 폴더에 붙여넣기): {what}")

    def cut_files(self, paths):
        """파일 잘라내기. 붙여넣을 때 옮겨질 수 있게 목록에서 빼고, 재생 중이면 다음 영상으로 넘어간다.
        붙여넣기 전까지 파일은 원래 자리에 있다 (Ctrl+Z 로 목록에 되돌릴 수 있음)."""
        paths = [p for p in paths if os.path.isfile(p)]
        if not paths:
            self.flash("잘라낼 파일을 목록에서 먼저 고르세요")
            return
        self._files_to_clipboard(paths, move=True)
        self._push_undo()
        self._take_from_list(paths)
        what = os.path.basename(paths[0]) if len(paths) == 1 else f"{len(paths)}개"
        self.flash(f"잘라냄 (원하는 폴더에 붙여넣으면 옮겨짐): {what}")

    def rename_file(self, path):
        """우클릭 메뉴 - 디스크의 파일 이름을 바꾼다. 재생 중이면 잠깐 멈췄다가 보던 위치에서 이어 재생한다."""
        dlg = RenameDialog(self, path)
        if dlg.exec() != QDialog.Accepted:
            return
        self._rename_to(path, os.path.join(dlg.folder, dlg.new_name()))

    def _rename_to(self, path, new):
        resume = None
        if path == self.current and self._is_playing():
            sid = self._mpv_get("sid")
            inside = any(t.get("id") == sid and not t.get("external") for t in self._sub_tracks())
            resume = (self._mpv_get("time_pos") or 0, bool(self._mpv_get("pause")), sid if inside else None)
            self.player.command("stop")
        subs = matching_subs(path)
        error = self._rename_retry(path, new)
        lost = 0
        if error is None:
            old_len, new_stem = len(os.path.splitext(os.path.basename(path))[0]), os.path.splitext(new)[0]
            for n in subs:  # 딸린 자막도 같은 이름으로 (안 그러면 자막이 안 붙는다)
                try:
                    os.rename(os.path.join(os.path.dirname(path), n), new_stem + n[old_len:])
                except OSError:
                    lost += 1
            self._replace_path(path, new)
        if resume is not None:
            if self.current == (new if error is None else path):
                self._resume_at(*resume)  # 멈추는 중이어도 새로 여는 것이 뒤에 처리된다
        if error is not None:
            self.flash(f"이름을 바꾸지 못했습니다: {error.strerror or error}", error=True)
        elif lost:
            self.flash(f"이름을 바꿨지만 자막 {lost}개는 못 바꿨습니다", error=True)
        else:
            self.flash("이름 바꿈: " + os.path.basename(new) + (f" (자막 {len(subs)}개도 같이)" if subs else ""))

    @staticmethod
    def _rename_retry(path, new):
        """재생기가 파일을 놓을 때까지 최대 3초 다시 시도한다. 성공하면 None, 아니면 오류."""
        end = time.monotonic() + 3
        while True:
            try:
                os.rename(path, new)
                return None
            except PermissionError as e:
                if time.monotonic() > end:
                    return e
            except OSError as e:
                return e
            QApplication.processEvents(QEventLoop.ExcludeUserInputEvents)
            time.sleep(0.03)

    def _resume_at(self, seconds, paused, sid):
        path, ticks = self.current, self._play_ticks
        self.player["video-rotate"] = self.rotations.get(path, 0)
        self.player.audio_delay = self.audio_delays.get(path, 0.0)
        options = {"start": f"{seconds:.3f}"}
        if sid:
            options["sid"] = str(sid)
        self.player.pause = paused
        self.player.loadfile(path, **options)
        self._play_ticks = ticks
        self._update_labels()

    def _replace_path(self, old, new):
        """이름이 바뀐 파일의 기록(별·본 파일·회전·소리 싱크·순서·되돌리기)을 새 이름으로 옮긴다."""
        def swap(paths):
            return [new if p == old else p for p in paths]

        for table in (self.rotations, self.audio_delays, self.lengths):
            table.pop(new, None)
            if old in table:
                table[new] = table.pop(old)
        for group in (self.watched, self.favorites, self.sub_inside):
            group.discard(new)
            if old in group:
                group.discard(old)
                group.add(new)
        self.settings["watched"] = sorted(self.watched)
        self.settings["favorites"] = sorted(self.favorites)
        self.files, self.order = swap(self.files), swap(self.order)
        self.undo_stack = [(swap(f), swap(o), new if c == old else c, root) for f, o, c, root in self.undo_stack]
        if self._scrolled_for == old:
            self._scrolled_for = new
        self.sub_files.pop(old, None)
        self.sub_files.update(find_sub_files([new]))
        if new in self.files:
            item = self.listw.item(self.files.index(new))
            item.setText(os.path.basename(new))
            item.setData(ROLE_PATH, new)
            item.setData(ROLE_SUB, self._sub_text(new))
            item.setToolTip(new)
            if new not in self.lengths:
                self.length_probe.request([new])
        self._save_settings()
        self._apply_filter()
        self._update_labels()

    def remove_selected_from_playlist(self):
        """- 버튼: 고른 항목을 재생목록에서만 뺀다."""
        paths = self._selected_paths()
        if not paths:
            self.flash("뺄 항목을 목록에서 먼저 고르세요")
            return
        self.remove_paths(paths)

    def remove_current_from_playlist(self):
        """Delete - 항상 지금 재생 중인 영상을 목록에서 빼고 다음 영상으로 (파일은 그대로)."""
        if not self._is_playing():
            self.flash("재생 중인 영상이 없습니다 (고른 파일은 우클릭으로 빼기)")
            return
        self.remove_paths([self.current])

    def remove_paths(self, paths):
        """재생목록에서만 뺀다 (디스크 파일은 그대로 둠). Ctrl+Z 로 되돌릴 수 있다."""
        self._push_undo()
        self._take_from_list(paths)
        what = os.path.basename(paths[0]) if len(paths) == 1 else f"{len(paths)}개"
        self.flash(f"목록에서 뺌 (파일은 그대로): {what}")

    def save_playlist(self):
        if not self.files:
            self.flash("저장할 재생목록이 없습니다")
            return
        start_dir = self.settings.get("last_playlist_dir", self.root_folder)
        path, _ = QFileDialog.getSaveFileName(self, "재생목록 저장", start_dir, "M3U8 재생목록 (*.m3u8)")
        if not path:
            return
        if not path.lower().endswith((".m3u8", ".m3u")):
            path += ".m3u8"
        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write("#EXTM3U\n")
                for p in self.files:
                    f.write(p + "\n")
        except OSError as e:
            self.flash(f"저장 실패: {e}", error=True)
            return
        self.settings["last_playlist_dir"] = os.path.dirname(path)
        self._save_settings()
        self.flash("재생목록 저장됨: " + os.path.basename(path))

    def load_playlist(self):
        start_dir = self.settings.get("last_playlist_dir", self.root_folder)
        path, _ = QFileDialog.getOpenFileName(self, "재생목록 열기", start_dir, "재생목록 (*.m3u *.m3u8 *.txt)")
        if not path:
            return
        try:
            with open(path, encoding="utf-8") as f:
                lines = f.readlines()
        except OSError as e:
            self.flash(f"열기 실패: {e}", error=True)
            return
        files = []
        for line in lines:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if os.path.isfile(line):
                files.append(os.path.abspath(line))
        if not files:
            self.flash("재생목록에 유효한 파일이 없습니다", error=True)
            return
        self._push_undo()
        self.root_folder = os.path.dirname(path)
        self.settings["last_playlist_dir"] = self.root_folder
        self._save_settings()
        self._set_playlist(files)
        self.flash(f"재생목록 열림: {os.path.basename(path)} ({len(files)}개)")

    # ---------------------------------------------------------------- 삭제
    def _is_playing(self):
        """재생 중(일시정지 포함)이면 True, 정지 상태(아무것도 안 올라간 상태)면 False."""
        return bool(self.current) and bool(self._mpv_get("path"))

    def _confirm_trash(self, title, paths):
        """파일을 지우기 전에는 항상 묻는다."""
        lines = [title, ""]
        lines += ["· " + elide_middle(os.path.basename(p), 70) for p in paths[:8]]
        if len(paths) > 8:
            lines.append(f"  … 외 {len(paths) - 8}개")
        danger = any(no_recycle_bin(p) for p in paths)
        lines += ["", "휴지통이 없는 위치(네트워크·USB 등)라 완전히 지워질 수 있습니다." if danger
                  else "파일은 휴지통으로 이동합니다."]
        box = QMessageBox(self)
        box.setWindowTitle("파일 삭제")
        box.setIcon(QMessageBox.Warning)
        box.setTextFormat(Qt.PlainText)
        box.setText("\n".join(lines))
        ok = box.addButton("확인", QMessageBox.AcceptRole)
        cancel = box.addButton("취소", QMessageBox.RejectRole)
        box.setDefaultButton(cancel if danger else ok)  # 되돌릴 수 없는 위치면 Enter 로 바로 지워지지 않게
        box.setEscapeButton(cancel)
        box.exec()
        return box.clickedButton() is ok

    def trash_current(self):
        """Shift+Delete - 항상 지금 재생 중인 영상. 다음 영상으로 넘어간 뒤 휴지통으로 보낸다.
        확인 창이 떠 있는 동안 영상이 끝나 넘어가도, 창에 적힌 그 파일을 지운다."""
        if not self._is_playing():
            self.flash("재생 중인 영상이 없습니다 (고른 파일은 우클릭으로 삭제)")
            return
        path = self.current
        if self._confirm_trash("현재 재생 중인 파일이 지워집니다.", [path]):
            self.delete_paths([path])

    def trash_selected(self, paths):
        """우클릭 메뉴 - 목록에서 고른 파일."""
        title = ("재생목록에서 선택한 파일이 지워집니다." if len(paths) == 1
                 else f"재생목록에서 선택한 파일 {len(paths)}개가 지워집니다.")
        if self._is_playing() and self.current in paths:
            title += "\n(지금 재생 중인 영상이 들어 있습니다)"
        if self._confirm_trash(title, paths):
            self.delete_paths(paths)

    def _take_from_list(self, paths):
        """목록에서 빼고, 재생 중이던 영상이 빠지면 다음 영상으로 넘어간다 (마지막이었으면 그 앞 영상)."""
        gone = set(paths)
        cur = self.current
        removed_current = cur in gone
        was_playing = self._is_playing()
        for row in sorted((i for i, p in enumerate(self.files) if p in gone), reverse=True):
            item = self.listw.takeItem(row)
            if item is self._now_playing_item:
                self._now_playing_item = None
        self.files = [p for p in self.files if p not in gone]
        kept_before = sum(1 for p in self.order[:max(self.pos, 0)] if p not in gone)
        self.order = [p for p in self.order if p not in gone]
        if not self.order:
            self.pos = -1
            self.player.command("stop")
        elif removed_current:
            self.pos = kept_before
            if self.pos >= len(self.order):
                if self.random_mode:
                    self.order = self.files[:]
                    random.shuffle(self.order)
                    self.pos = 0
                else:
                    self.pos = len(self.order) - 1
            if was_playing:
                self.play_current()
        elif cur:
            self.pos = self.order.index(cur)
        self._update_labels()

    def delete_paths(self, paths):
        """목록에서 먼저 빼서 다음 영상으로 넘어간 뒤(재생 중 파일 잠금 회피), 휴지통으로 보낸다."""
        self._take_from_list(paths)
        for p in paths:
            self.rotations.pop(p, None)
            self.pending_deletes.append([p, False, 0])
        self._process_deletes()
        if self.pending_deletes:
            self.del_timer.start()

    def _process_deletes(self):
        remaining = []
        for item in self.pending_deletes:
            path, permanent, tries = item
            name = os.path.basename(path)
            try:
                if permanent:
                    os.remove(path)
                else:
                    send2trash(path)
                self.flash(("완전 삭제: " if permanent else "파일 삭제함: ") + name)
            except FileNotFoundError:
                pass
            except OSError as e:
                item[2] = tries + 1
                if item[2] < 50:  # 약 5초
                    remaining.append(item)
                else:
                    self.flash(f"삭제 실패: {name} ({e})", error=True)
        self.pending_deletes = remaining
        if not remaining:
            self.del_timer.stop()

    # ---------------------------------------------------------------- 재생 조작
    def _codec_label(self):
        """지금 영상의 코덱 이름 (HEVC, H264 …). 아직 모르면 빈 문자열."""
        fmt = (self._mpv_get("video-format") or "").lower()
        names = {"h264": "H264", "hevc": "HEVC", "vp9": "VP9", "av1": "AV1", "mpeg4": "MPEG-4", "mpeg2video": "MPEG-2"}
        return names.get(fmt, fmt.upper())

    def seek_relative(self, seconds):
        if not self.current:
            return
        t = self.player.time_pos
        d = self.player.duration
        self.player.seek(seconds, "relative", "exact")
        if t is not None:
            target = t + seconds
            if d:
                target = min(target, d)
            sign = "+" if seconds > 0 else "-"
            amount = f"{abs(seconds)}초"  # 60초도 1분이 아니라 60초로 표시
            pct = f"  {max(0, target) / d * 100:.0f}%" if d else ""
            # 파일명은 % 옆에 한 줄로 붙이고, 화면 폭에 안 들어가면 가운데를 ...으로 줄인다
            # (OSD 글자 크기는 화면 높이의 OSD_FONT_SIZE/720)
            head = f"{sign}{amount}  {fmt_time(target)} / {fmt_time(d)}{pct}  "
            font = QFont("Malgun Gothic")
            font.setPixelSize(max(1, int(self.video.height() * OSD_FONT_SIZE / 720)))
            fm = QFontMetrics(font)
            room = int(self.video.width() * 0.92) - fm.horizontalAdvance(head)
            name = os.path.basename(self.current)
            # 실제 글자 폭을 재서, 화면 폭에 들어올 때까지만 가운데를 줄인다
            while len(name) > 10 and fm.horizontalAdvance(name) > room:
                name = elide_middle(name, len(name) - 1)
            codec = self._codec_label()
            self.player.show_text(head + name + (f"  [{codec}]" if codec else ""), "1000")

    def _seek_fraction(self, frac, exact):
        if self.current:
            self.player.seek(frac * 100, "absolute-percent", "exact" if exact else "keyframes")

    def change_volume(self, delta):
        self.set_volume(round(self.player.volume) + delta)

    def set_volume(self, vol):
        vol = max(0, min(VOLUME_MAX, int(vol)))
        self.player.volume = vol
        self.settings["volume"] = vol
        self.volume_save_timer.start()  # 연타/길게 누름 중 매번 디스크에 쓰지 않도록 묶어서 저장
        self.player.show_text(f"볼륨 {vol}%", "800")
        self._update_mode_label()

    def adjust_audio_delay(self, delta):
        """. 는 소리를 늦추고 , 는 앞당긴다 (0.1초 단위). 파일마다 값을 저장해서 다시 열어도 유지된다."""
        if not self.current:
            return
        new = round(self.audio_delays.get(self.current, 0.0) + delta, 3)
        self.player.audio_delay = new
        if abs(new) < 1e-6:
            self.audio_delays.pop(self.current, None)  # 0이면 기록을 지움
        else:
            self.audio_delays[self.current] = new
        self.volume_save_timer.start()  # 연타해도 디스크에는 잠깐 뒤에 한 번만 씀
        self._update_mode_label()
        self.player.show_text(f"소리 싱크 {new:+.1f}초", "1000")

    def change_zoom(self, delta):
        """delta=None 이면 원래 크기로."""
        if not self.current:
            return
        zoom = 0.0 if delta is None else max(-2.0, min(3.0, (self._mpv_get("video_zoom") or 0.0) + delta))
        self.player["video-zoom"] = zoom
        if abs(zoom) < 0.005:
            self.player["video-pan-x"] = 0
            self.player["video-pan-y"] = 0
        self._clamp_pan()
        self.player.show_text(f"확대 {2 ** zoom * 100:.0f}%", "800")

    def _pan_limit(self):
        """확대한 뒤 화면 가장자리에 검은 여백이 보이지 않도록 허용되는 이동 범위(화면 크기 대비)."""
        return max(0.0, (2 ** (self._mpv_get("video_zoom") or 0.0) - 1) / 2)

    def _clamp_pan(self, dx=0.0, dy=0.0):
        limit = self._pan_limit()
        x = (self._mpv_get("video_pan_x") or 0.0) + dx
        y = (self._mpv_get("video_pan_y") or 0.0) + dy
        self.player["video-pan-x"] = max(-limit, min(limit, x))
        self.player["video-pan-y"] = max(-limit, min(limit, y))

    def pan_video(self, dx=0.0, dy=0.0):
        if not self.current:
            return
        if self._pan_limit() == 0:
            self.player.show_text("확대한 뒤 숫자패드 2/4/6/8 로 이동", "800")
            return
        self._clamp_pan(dx, dy)

    def toggle_pause(self):
        if not self.current:
            return
        if not self._mpv_get("path"):
            # 정지(stop) 상태라 아무것도 로드돼 있지 않음 -> 같은 파일을 다시 재생
            self.play_current()
            return
        self.player.pause = not self.player.pause
        self.player.show_text("일시정지" if self.player.pause else "재생", "800")

    def stop_playback(self):
        """일시정지와 달리 재생을 완전히 멈춘다 (다시 재생하면 처음부터)."""
        if not self.current:
            return
        self.player.command("stop")
        self.flash("정지")

    def rotate(self, delta):
        path = self.current
        if not path:
            return
        deg = (self.rotations.get(path, 0) + delta) % 360
        if deg:
            self.rotations[path] = deg
        else:
            self.rotations.pop(path, None)
        self.player["video-rotate"] = deg
        self._save_settings()
        self._update_mode_label()
        self.player.show_text(f"회전 {deg}°", "1000")

    def _sub_tracks(self):
        return [t for t in (self._mpv_get("track_list") or []) if t.get("type") == "sub"]

    def _show_sub_menu(self):
        """자막 버튼: 들어 있는 자막 고르기 / 끄기 / 자막 파일 불러오기."""
        menu = QMenu(self)
        playing = self._is_playing()
        subs = self._sub_tracks() if playing else []
        cur = self._mpv_get("sid") if subs else None
        group = QActionGroup(menu)
        picks = {}
        if not subs:
            menu.addAction("이 영상에는 자막이 없습니다" if playing else "재생 중인 영상이 없습니다").setEnabled(False)
        for i, t in enumerate(subs, 1):
            name = " ".join(x for x in (t.get("lang"), t.get("title")) if x) or t.get("codec") or ""
            act = menu.addAction(f"{i}. {name}".replace("&", "&&") + ("  (파일)" if t.get("external") else ""))
            picks[act] = t["id"]
        if subs:
            picks[menu.addAction("자막 끄기")] = None
        for act, sid in picks.items():
            act.setCheckable(True)
            act.setChecked(sid == (cur or None))
            group.addAction(act)
        menu.addSeparator()
        act_file = menu.addAction("자막 파일 불러오기...")
        act_file.setEnabled(playing)
        chosen = menu.exec(self.btn_sub.mapToGlobal(QPoint(0, -menu.sizeHint().height())))
        if chosen is act_file:
            self.load_subtitle_file()
        elif chosen in picks:
            sid = picks[chosen]
            self.player["sid"] = "no" if sid is None else sid
            self.player.show_text("자막 끔" if sid is None else "자막: " + chosen.text().replace("&&", "&"), "1200")

    def load_subtitle_file(self):
        """고른 자막 파일을 불러와 다른 자막 대신 바로 보여 준다."""
        video = self.current
        path, _ = QFileDialog.getOpenFileName(self, "자막 파일 불러오기", os.path.dirname(video),
                                              "자막 파일 (*.srt *.smi *.ass *.ssa *.vtt *.sub)")
        if not path:
            return
        if self.current != video:
            self.flash("고르는 동안 다음 영상으로 넘어가 자막을 붙이지 않았습니다", error=True)
            return
        self.attach_subtitle(path)

    def attach_subtitle(self, path):
        try:
            self.player.command("sub-add", os.path.normpath(path), "select")
            self.flash("자막 불러옴: " + os.path.basename(path))
        except Exception:
            self.flash("자막 파일을 읽지 못했습니다: " + os.path.basename(path), error=True)

    def cycle_subtitle(self):
        """J - 자막 트랙을 끔 -> 1번 -> 2번 ... -> 끔 순으로 바꾼다."""
        subs = [t for t in (self._mpv_get("track_list") or []) if t.get("type") == "sub"]
        if not self.current or not subs:
            self.player.show_text("자막 없음", "1000")
            return
        ids = [t["id"] for t in subs]
        cur = self._mpv_get("sid")
        nxt = ids[0] if not cur else (ids[ids.index(cur) + 1] if cur in ids and ids.index(cur) + 1 < len(ids) else None)
        if nxt is None:
            self.player["sid"] = "no"
            self.player.show_text("자막 끔", "1000")
        else:
            self.player.sid = nxt
            t = next(x for x in subs if x["id"] == nxt)
            self.player.show_text(f"자막 {ids.index(nxt) + 1}/{len(ids)}  {t.get('lang') or ''} {t.get('title') or t.get('codec') or ''}".strip(), "1200")

    def reset_rotation(self):
        if self.current and self.rotations.get(self.current, 0):
            self.rotate(-self.rotations[self.current])
        else:
            self.player.show_text("회전 0°", "1000")

    def _fs_reveal_chrome(self):
        """전체 화면에서 화면을 누르면 제목 표시줄을 3초 띄웠다가 다시 숨긴다."""
        if not self.isFullScreen():
            return
        self.titlebar.show()
        self._fs_token = getattr(self, "_fs_token", 0) + 1
        token = self._fs_token
        QTimer.singleShot(3000, lambda: token == self._fs_token and self._fs_hide_chrome())

    def _fs_hide_chrome(self):
        if self.isFullScreen():
            self.titlebar.hide()

    def toggle_fullscreen(self):
        if self.isFullScreen():
            self.exit_fullscreen()
        else:
            self._was_maximized = self.isMaximized()
            self.bar.hide()
            self.right_panel.hide()
            self.titlebar.hide()  # 전체 화면에서는 제목 표시줄(최소화·최대화·닫기)도 숨긴다
            self.showFullScreen()

    def exit_fullscreen(self):
        if not self.isFullScreen():
            return
        self.fs_bar.hide()
        self.bar.show()
        self.right_panel.setVisible(not self.settings.get("panel_hidden", False))
        self.titlebar.show()
        self.video.unsetCursor()
        if self._was_maximized:
            self.showMaximized()
        else:
            self.showNormal()

    # ---------------------------------------------------------------- 키 입력
    def _edges_at(self, gp):
        """마우스(전역 좌표)가 창 가장자리에 있으면 그 가장자리 값, 아니면 None."""
        if self.isMaximized() or self.isFullScreen() or not self.frameGeometry().contains(gp):
            return None
        p = self.mapFromGlobal(gp)
        r = self.rect()
        m = self._EDGE
        edges = []
        if p.x() < m:
            edges.append(Qt.LeftEdge)
        elif p.x() > r.width() - m:
            edges.append(Qt.RightEdge)
        if p.y() < m:
            edges.append(Qt.TopEdge)
        elif p.y() > r.height() - m:
            edges.append(Qt.BottomEdge)
        if not edges:
            return None
        result = edges[0]
        for e in edges[1:]:
            result = result | e
        return result

    def eventFilter(self, obj, ev):
        et = ev.type()
        if et == QEvent.Show and isinstance(obj, (QDialog, QMessageBox)):
            dark_title(obj)
        if et in (QEvent.MouseMove, QEvent.MouseButtonPress) and self.windowHandle() is not None:
            edges = self._edges_at(QCursor.pos())
            if et == QEvent.MouseButtonPress and edges is not None and ev.button() == Qt.LeftButton:
                self.windowHandle().startSystemResize(edges)
                return True
            if et == QEvent.MouseMove:
                if edges is None:
                    self.unsetCursor()
                else:
                    horiz = bool(edges & (Qt.LeftEdge | Qt.RightEdge))
                    vert = bool(edges & (Qt.TopEdge | Qt.BottomEdge))
                    if horiz and vert:
                        self.setCursor(Qt.SizeFDiagCursor)
                    elif horiz:
                        self.setCursor(Qt.SizeHorCursor)
                    else:
                        self.setCursor(Qt.SizeVerCursor)
        if et == QEvent.KeyRelease:
            if ev.nativeVirtualKey() == VK_HANJA and not ev.isAutoRepeat():
                self.hanja_held = False
                self.hanja_release_seen = True
            if ev.nativeVirtualKey() == VK_HANGUL and not ev.isAutoRepeat():
                self.hangul_held = False
            return False
        if et == QEvent.WindowDeactivate and obj is self:
            self.hanja_held = False
            self.hangul_held = False
            return False
        if (et == QEvent.MouseButtonPress and self.search.hasFocus()
                and not self.search.rect().contains(self.search.mapFromGlobal(QCursor.pos()))):
            self.search.clearFocus()  # 다른 곳을 누르면 단축키가 다시 먹게
        if (et != QEvent.KeyPress or QApplication.activeModalWidget() is not None
                or QApplication.activePopupWidget() is not None):
            return False
        if self.search.hasFocus():  # 찾기 칸에 글자를 치는 중에는 단축키를 쓰지 않는다
            if ev.nativeVirtualKey() == VK_ESCAPE:
                self.search.clear()
                self.search.clearFocus()
                return True
            if ev.nativeVirtualKey() == VK_RETURN:
                self.search.clearFocus()
                return True
            return False
        return self.handle_key(ev)

    def handle_key(self, ev):
        vk = ev.nativeVirtualKey()
        if vk == VK_HANJA:
            self.hanja_held = True
            return True
        if vk == VK_HANGUL:  # 오른쪽 Alt(한/영 키) 눌림 - 누르고 있는 동안만 Alt 로 취급
            self.hangul_held = True
            return True
        qmods = ev.modifiers()
        shift = bool(qmods & Qt.ShiftModifier) or key_down(VK_SHIFT)
        # 한자키(=한국어 키보드의 오른쪽 Ctrl)는 눌림 이벤트만 믿으면 안 떼졌을 때 계속 눌린 걸로 남을 수 있어서,
        # 실제 키 상태(GetAsyncKeyState)가 지금 눌려 있을 때만 Ctrl로 취급한다.
        ctrl = (bool(qmods & Qt.ControlModifier) or key_down(VK_CONTROL)
                or (self.hanja_held and async_key_down(VK_HANJA)))

        # Alt = 60초 이동. 왼쪽 Alt, 오른쪽 Alt(VK_RMENU), 한국 키보드의 오른쪽 Alt(한/영 키) 모두 인정
        alt = (bool(qmods & Qt.AltModifier) or key_down(0x12) or key_down(0xA5)
               or (self.hangul_held and async_key_down(VK_HANGUL)))
        if vk in (VK_LEFT, VK_RIGHT):
            step = 60 if alt else SEEK_STEPS[(ctrl, shift)]
            self.seek_relative(step if vk == VK_RIGHT else -step)
        elif vk in (VK_UP, VK_DOWN):
            self.change_volume(VOLUME_STEP if vk == VK_UP else -VOLUME_STEP)
        elif vk == VK_ADD:
            self.change_zoom(ZOOM_STEP)
        elif vk == VK_SUBTRACT:
            self.change_zoom(-ZOOM_STEP)
        elif vk == VK_MULTIPLY:
            self.change_zoom(None)
        elif vk in (VK_NUMPAD2, VK_NUMPAD4, VK_NUMPAD6, VK_NUMPAD8):
            # 8 위 / 2 아래 / 4 왼쪽 / 6 오른쪽 - 화면(영상)이 그 방향으로 움직인다
            dx = {VK_NUMPAD4: -PAN_STEP, VK_NUMPAD6: PAN_STEP}.get(vk, 0.0)
            dy = {VK_NUMPAD8: -PAN_STEP, VK_NUMPAD2: PAN_STEP}.get(vk, 0.0)
            self.pan_video(dx, dy)
        elif vk == VK_PRIOR:
            self.prev_video()
        elif vk == VK_NEXT:
            self.next_video()
        elif vk == VK_DELETE:
            # 키보드는 항상 '지금 재생 중인 영상'만. 목록에서 고른 파일은 우클릭 메뉴로 지운다
            # Delete = 재생목록에서만 빼기 (파일은 그대로), Shift+Delete = 확인 후 휴지통
            if not ev.isAutoRepeat():
                if shift:
                    self.trash_current()
                else:
                    self.remove_current_from_playlist()
        elif vk == VK_SPACE:
            if not ev.isAutoRepeat():
                self.toggle_pause()
        elif vk == VK_R:
            if not ev.isAutoRepeat():
                self.toggle_random()
        elif vk == VK_C and ctrl:
            if not ev.isAutoRepeat():
                self.copy_selected_to_clipboard()
        elif vk == VK_X and ctrl:
            if not ev.isAutoRepeat():
                self.cut_selected_from_playlist()
        elif vk == VK_A and ctrl:
            self.select_all()
        elif vk == VK_Z and ctrl:
            if not ev.isAutoRepeat():
                self.undo_playlist()
        elif vk == VK_F and ctrl:
            if not self.isFullScreen():
                if not self.right_panel.isVisible():
                    self.toggle_panel()
                self.search.setFocus()
                self.search.selectAll()
        elif vk == VK_L:
            if not ev.isAutoRepeat():
                self.toggle_panel()
        elif vk == VK_P:
            if not ev.isAutoRepeat():
                self.rotate(-90 if shift else 90)
        elif vk == VK_J:
            if not ev.isAutoRepeat():
                self.cycle_subtitle()
        elif vk == VK_OEM_PERIOD:
            self.adjust_audio_delay(AUDIO_DELAY_STEP)
        elif vk == VK_OEM_COMMA:
            self.adjust_audio_delay(-AUDIO_DELAY_STEP)
        elif vk == VK_OEM_4:
            if not ev.isAutoRepeat():
                self.reset_rotation()
        elif vk in (VK_F, VK_RETURN):
            if not ev.isAutoRepeat():
                self.toggle_fullscreen()
        elif vk == VK_ESCAPE:
            self.exit_fullscreen()
        else:
            return False
        return True

    # ---------------------------------------------------------------- mpv 이벤트
    def _mpv_eof_changed(self, _name, value):
        if value:
            self.bridge.eof.emit()

    def _mpv_event(self, event):
        eid = event.event_id.value
        if eid == mpv.MpvEventID.END_FILE:
            if event.data.reason == mpv.MpvEventEndFile.ERROR:
                self.bridge.load_error.emit()
        elif eid == mpv.MpvEventID.FILE_LOADED:
            self.bridge.file_loaded.emit()

    def _on_eof(self):
        if self.current and self.player.eof_reached:
            self._set_watched([self.current], True)  # 10초보다 짧은 영상도 끝까지 보면 표시
            self.next_video(auto=True)

    def _on_load_error(self):
        name = os.path.basename(self.current or "")
        self.consecutive_errors += 1
        if self.consecutive_errors > len(self.order):
            self.flash("재생할 수 있는 영상이 없습니다", error=True)
            return
        self.flash(f"재생 실패: {name}", error=True)
        self.next_video(auto=True)

    def _on_file_loaded(self):
        self.consecutive_errors = 0
        if self.current:
            name = os.path.basename(self.current)
            msg, when = self._last_flash
            if msg and time.monotonic() - when < 2:
                name = f"{msg}\n{name}"  # 방금 뜬 안내(무엇을 지웠는지 등)가 새 파일명에 덮이지 않게 같이 보여 준다
            try:
                self.player.show_text(name, "3000")  # 처음 열 때 파일명을 3초
            except Exception:
                pass
        # 기본(default) 표시가 없는 자막(캠코더 MTS 의 PGS 등)은 mpv 가 자동으로 안 켜므로 첫 자막을 켠다
        subs = [t for t in (self._mpv_get("track_list") or []) if t.get("type") == "sub"]
        if subs and not self._mpv_get("sid"):
            try:
                self.player.sid = subs[0]["id"]
            except Exception:
                pass
        disable_child_windows(int(self.video.winId()))

    def _mpv_get(self, name, default=None):
        try:
            return getattr(self.player, name)
        except Exception:
            return default

    def _show_file_info(self):
        path = self.current
        if not path:
            self.flash("재생 중인 영상이 없습니다")
            return
        try:
            size = os.path.getsize(path)
        except OSError:
            size = None
        w, h = self._mpv_get("width"), self._mpv_get("height")
        dur = self._mpv_get("duration")
        vcodec = self._mpv_get("video_codec") or "알 수 없음"
        acodec = self._mpv_get("audio_codec") or "없음"
        fps = self._mpv_get("container_fps") or self._mpv_get("estimated_vf_fps")
        vbr = abr = None
        for tr in self._mpv_get("track_list") or []:
            br = tr.get("demux-bitrate")
            if tr.get("type") == "video" and vbr is None:
                vbr = br
            elif tr.get("type") == "audio" and abr is None:
                abr = br
        total_br = size * 8 / dur if size and dur else None

        def fmt_br(bps):
            if not bps:
                return "알 수 없음"
            return f"{bps / 1000:,.0f} kbps"

        lines = [
            f"파일: {os.path.basename(path)}",
            f"경로: {path}",
            f"크기: {fmt_size(size)}",
            f"재생시간: {fmt_time(dur)}",
            f"해상도: {w}x{h}" if w and h else "해상도: 알 수 없음",
            f"영상 코덱: {vcodec}",
            f"음성 코덱: {acodec}",
            f"FPS: {fps:.2f}" if fps else "FPS: 알 수 없음",
            f"디코딩: {self._mpv_get('hwdec_current') or '알 수 없음'} (설정: {self._choice_label(HWDEC_CHOICES, self.settings.get("hwdec", "auto-safe"))})",
            f"비트레이트: {fmt_br(total_br)} (전체 평균)",
            f"  영상: {fmt_br(vbr)}   음성: {fmt_br(abr)}",
        ]
        box = QMessageBox(self)
        box.setWindowTitle("파일 정보")
        box.setIcon(QMessageBox.NoIcon)
        box.setText("\n".join(lines))
        # Windows 다크 모드에서 기본 QMessageBox 글자가 흐릿하게(밝은 회색) 나오는 문제 방지 - 명시적으로 검정 글씨 강제
        box.exec()

    # ---------------------------------------------------------------- 업데이트
    def _start_update_check(self):
        """켤 때 한 번, 조용히 확인. gh 가 없거나 로그인이 안 돼 있으면 아무것도 하지 않는다."""
        cur = jyupdate.installed_version()
        if not cur:
            return

        def work():
            gh = jyupdate.find_gh()
            if gh and jyupdate.logged_in(gh):
                latest = jyupdate.latest_version(gh)
                if latest and jyupdate.is_newer(latest, cur):
                    self.update_bridge.found.emit(latest)

        threading.Thread(target=work, daemon=True).start()

    def _on_update_found(self, latest):
        self.new_version = latest
        self.btn_settings.setObjectName("update")  # 설정 버튼이 '새 버전' 글자가 있는 눈에 띄는 버튼으로 바뀐다
        self.btn_settings.setIcon(draw_icon("settings", THEME["bg"], 18))
        self.btn_settings.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.btn_settings.setMinimumSize(0, 32)
        self.btn_settings.setMaximumSize(16777215, 32)
        self.btn_settings.style().polish(self.btn_settings)
        self.flash(f"새 버전 v{latest} 이 있습니다 (아래 '새 버전' 버튼)")

    def _busy(self, fn):
        """fn 을 스레드에서 실행하는 동안 화면이 멈추지 않게 이벤트를 처리하고 결과를 돌려준다."""
        box = {}

        def work():
            try:
                box["r"] = fn()
            except Exception as e:  # noqa: BLE001
                box["e"] = e

        t = threading.Thread(target=work, daemon=True)
        t.start()
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            while t.is_alive():
                QApplication.processEvents()
                t.join(0.03)
        finally:
            QApplication.restoreOverrideCursor()
        return box.get("r")

    def _ask(self, text):
        return QMessageBox.question(self, "JY_Player 업데이트", text) == QMessageBox.Yes

    def _warn(self, text):
        QMessageBox.warning(self, "JY_Player 업데이트", text)

    def on_update_clicked(self):
        self.btn_settings.setEnabled(False)
        try:
            self._do_update()
        finally:
            self.btn_settings.setEnabled(True)

    def _do_update(self):
        cur = jyupdate.installed_version()
        if not cur:
            QMessageBox.information(self, "JY_Player 업데이트", "설치된 JY_Player 에서만 업데이트할 수 있습니다.")
            return
        gh = jyupdate.find_gh()
        if not gh:
            if not self._ask("업데이트에는 GitHub CLI(gh)가 필요합니다.\n지금 설치할까요? (콘솔 창이 열립니다)"):
                return
            self._busy(jyupdate.install_gh_in_console)
            gh = jyupdate.find_gh()
            if not gh:
                self._warn("gh 를 찾지 못했습니다. 설치가 끝났다면 JY_Player 를 다시 켠 뒤 시도하세요.")
                return
        if not self._busy(lambda: jyupdate.logged_in(gh)):
            if not self._ask("GitHub 로그인이 필요합니다.\n콘솔 창이 열리면 안내에 따라 로그인하세요. 열까요?"):
                return
            self._busy(lambda: jyupdate.login_in_console(gh))
            if not self._busy(lambda: jyupdate.logged_in(gh)):
                self._warn("로그인이 완료되지 않았습니다.")
                return
        latest = self._busy(lambda: jyupdate.latest_version(gh))
        if not latest:
            self._warn("최신 버전을 확인하지 못했습니다. (인터넷 연결이나 저장소 접근 권한을 확인하세요)")
            return
        if not jyupdate.is_newer(latest, cur):
            QMessageBox.information(self, "JY_Player 업데이트", f"이미 최신 버전입니다. (v{cur})")
            return
        if not self._ask(f"v{cur} → v{latest} 로 업데이트할까요?\n받은 뒤 JY_Player 가 종료되고 다시 시작됩니다."):
            return
        self.flash("업데이트 파일을 받는 중...")
        setup = self._busy(lambda: jyupdate.download_setup(gh, latest, "JYPlayer-Setup-*.exe"))
        if not setup:
            self._warn("업데이트 파일을 받지 못했습니다.")
            return
        jyupdate.launch_setup(setup, "jyplayer")
        self.close()
    # ---------------------------------------------------------------- 표시
    def flash(self, msg, error=False):
        self._msg_token += 1
        token = self._msg_token
        self.lbl_msg.setStyleSheet(f"color: {THEME['danger']};" if error else "")
        self.lbl_msg.setText(msg)
        self._last_flash = (msg, time.monotonic())
        try:
            self.player.show_text(msg, "3000")
        except Exception:
            pass
        QTimer.singleShot(3000, lambda: token == self._msg_token and self.lbl_msg.setText(""))

    def _update_labels(self):
        path = self.current
        if path:
            name = self._display_name(path)
            self.lbl_name.setText(name)
            self.setWindowTitle(f"{os.path.basename(path)} - JY_Player")
            idx = self.files.index(path) + 1 if path in self.files else 0
            self.lbl_index.setText(f"{idx} / {len(self.files)}")
            self._mark_now_playing(self.listw.item(idx - 1) if idx else None)
            if idx and self._scrolled_for != path:  # 영상이 바뀔 때만 목록을 움직인다
                self._scrolled_for = path
                self.listw.scrollToItem(self.listw.item(idx - 1))
        else:
            self.lbl_name.setText("재생 중인 영상 없음")
            self.setWindowTitle("JY_Player")
            self.lbl_index.setText(f"0 / {len(self.files)}")
            self.lbl_time.setText("--:-- / --:--")
            self.slider.setValue(0)
        self._update_count()
        self._update_mode_label()

    def _update_mode_label(self):
        parts = []
        deg = self.rotations.get(self.current, 0) if self.current else 0
        if deg:
            parts.append(f"회전 {deg}°")
        d = getattr(self, "audio_delays", {}).get(self.current, 0.0) if self.current else 0.0
        if abs(d) > 1e-6:
            parts.append(f"소리 싱크 {d:+.1f}초")
        vol = round(self.player.volume) if hasattr(self, "player") else 100
        for sl in (self.vol_slider, self.fs_bar.vol_slider):
            if sl.value() != vol:
                sl.setValue(vol)
        if vol != 100:
            parts.append(f"볼륨 {vol}%")
        self.lbl_mode.setText("  ".join(parts))
        self.chk_random.blockSignals(True)
        self.chk_random.setChecked(self.random_mode)
        self.chk_random.setIcon(draw_icon("shuffle", THEME["brass" if self.random_mode else "text"]))
        self.chk_random.blockSignals(False)

    def _on_tick(self):
        disable_child_windows(int(self.video.winId()))
        if self.current:
            try:
                t, d, paused = self.player.time_pos, self.player.duration, self.player.pause
            except Exception:
                t = d = paused = None
            pct = f"  ({t / d * 100:.0f}%)" if d and t is not None else ""
            self.lbl_time.setText(f"<b>{fmt_time(t)}</b> <span style='color:{THEME['muted']}'>/ {fmt_time(d)}{pct}</span>")
            self.fs_bar.lbl_time.setText(self.lbl_time.text())
            # 버튼은 "누르면 일어날 동작"을 보여줌: 재생 중엔 일시정지 아이콘, 멈춰 있으면 재생 아이콘
            self.btn_play.setIcon(draw_icon("play_f" if (t is None or paused) else "pause_f", THEME["bg"]))
            self.fs_bar.btn_play.setIcon(self.btn_play.icon())
            if t is not None and not paused:
                self._play_ticks += 1
                if self._play_ticks == WATCHED_SEC * 5:
                    self._set_watched([self.current], True)
            if d and t is not None:
                self.listw.set_progress(min(1.0, t / d))
                for sl in (self.slider, self.fs_bar.slider):
                    if not sl.dragging:
                        sl.setValue(int(t / d * 1000))
        else:
            self.btn_play.setIcon(draw_icon("play_f", THEME["bg"]))
            self.fs_bar.btn_play.setIcon(draw_icon("play_f", THEME["bg"]))

        # 전체화면에서 마우스가 2초간 멈추면 커서 숨김
        if self.isFullScreen():
            # 영상 창(mpv)은 별도 창이라 클릭 신호가 안 올 수 있어서, 버튼이 눌린 순간을 직접 확인한다
            buttons_down = bool(QApplication.mouseButtons() & (Qt.LeftButton | Qt.RightButton))
            if buttons_down and not getattr(self, "_mouse_was_down", False):
                self._fs_reveal_chrome()
            self._mouse_was_down = buttons_down
            pos = QCursor.pos()
            geo = self.screen().geometry()
            # 마우스를 화면 아래쪽으로 가져가면 재생바가 뜨고, 위로 올리면 사라진다 (드래그 중에는 유지)
            zone = FullscreenBar.HEIGHT + (30 if self.fs_bar.isVisible() else 0)
            near_bottom = geo.contains(pos) and pos.y() >= geo.y() + geo.height() - zone
            if near_bottom or self.fs_bar.slider.dragging or self.fs_bar.vol_slider._drag:
                if not self.fs_bar.isVisible():
                    self.fs_bar.place_on(geo)
                    self.fs_bar.show()
                self._cursor_idle_ticks = 0
                self.video.unsetCursor()
            elif self.fs_bar.isVisible():
                self.fs_bar.hide()
            if pos != self._last_cursor_pos:
                self._last_cursor_pos = pos
                self._cursor_idle_ticks = 0
                self.video.unsetCursor()
            else:
                self._cursor_idle_ticks += 1
                if self._cursor_idle_ticks == 10 and not self.fs_bar.isVisible():
                    self.video.setCursor(Qt.BlankCursor)

    # ---------------------------------------------------------------- 드래그 앤 드롭 / 종료
    def dragEnterEvent(self, ev):
        if ev.mimeData().hasUrls():
            ev.acceptProposedAction()

    def dropEvent(self, ev):
        urls = [u.toLocalFile() for u in ev.mimeData().urls() if u.isLocalFile()]
        if len(urls) == 1 and os.path.isdir(urls[0]):
            self.open_path(urls[0])  # 폴더 1개를 끌어다 놓으면 지금까지처럼 그 폴더로 재생목록을 연다
        elif urls:
            self.drop_to_screen(urls)

    def closeEvent(self, ev):
        self.exit_fullscreen()
        self._process_deletes()
        self.settings["geometry"] = bytes(self.saveGeometry().toBase64()).decode()
        self.settings["last_playlist"] = self.files
        self.settings["last_current"] = self.current
        self.settings["last_root_folder"] = self.root_folder
        self._save_settings()
        self.length_probe.close()
        try:
            self.player.terminate()
        except Exception:
            pass
        super().closeEvent(ev)


class CompareVideo(QWidget):
    """비교 창의 영상 한 칸 (mpv 가 그리는 자리). 휠 = 확대/축소, 끌기 = 확대한 화면 옮기기, 더블클릭 = 전체 화면"""
    wheeled = Signal(int)
    dragged = Signal(float, float)   # 칸 크기 대비 이동 비율
    doubleClicked = Signal()

    def __init__(self):
        super().__init__()
        self.setAttribute(Qt.WA_DontCreateNativeAncestors)
        self.setAttribute(Qt.WA_NativeWindow)
        self.setAutoFillBackground(True)
        pal = self.palette()
        pal.setColor(QPalette.Window, QColor(0, 0, 0))
        self.setPalette(pal)
        self.setMinimumSize(200, 150)
        self._last = None

    def mousePressEvent(self, ev):
        if ev.button() == Qt.LeftButton:
            self._last = ev.position()

    def mouseMoveEvent(self, ev):
        if self._last is not None and ev.buttons() & Qt.LeftButton:
            d = ev.position() - self._last
            self._last = ev.position()
            self.dragged.emit(d.x() / max(1, self.width()), d.y() / max(1, self.height()))

    def mouseReleaseEvent(self, ev):
        self._last = None

    def mouseDoubleClickEvent(self, ev):
        if ev.button() == Qt.LeftButton:
            self.doubleClicked.emit()

    def wheelEvent(self, ev):
        dy = ev.angleDelta().y()
        if dy:
            self.wheeled.emit(1 if dy > 0 else -1)
        ev.accept()


class CompareWindow(QWidget):
    """원본 ↔ 결과 나란히 비교 (jyplayer --compare 원본 결과).
    왼쪽이 기준: 재생/멈춤·이동·프레임 이동·확대를 두 화면에 똑같이 하고, 오른쪽이 0.25초 넘게 어긋나면 왼쪽 시각으로 맞춘다.
    소리는 한쪽만 (기본 왼쪽, A 키로 바꿈). 설정 파일에는 쓰지 않는다 (본 플레이어 설정을 건드리지 않게)."""
    SYNC_TOL = 0.25

    def __init__(self, left, right):
        super().__init__()
        self.setWindowTitle("JY_Player 비교 - " + os.path.basename(left))
        self.resize(1600, 760)
        self.paths = [left, right]
        self.zoom, self.pan = 0.0, [0.0, 0.0]
        self.audio_side = 0
        try:
            with open(SETTINGS_PATH, encoding="utf-8") as f:
                hwdec = json.load(f).get("hwdec", "auto-safe")
        except Exception:
            hwdec = "auto-safe"

        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(6)
        self.view_mode = 0                  # 0 나란히, 1 왼쪽만, 2 오른쪽만
        self._audio_saved = None            # 한쪽만 볼 때 나란히 시절의 소리 쪽을 기억
        self.splitter = QSplitter(Qt.Horizontal)
        self.splitter.setHandleWidth(8)     # 가운데 경계선: 끌어서 두 화면 크기 조절
        self.splitter.setChildrenCollapsible(False)
        self.videos, self.heads, self.players, self.cols = [], [], [], []
        for i, p in enumerate(self.paths):
            colw = QWidget()
            col = QVBoxLayout(colw)
            col.setContentsMargins(0, 0, 0, 0)
            col.setSpacing(4)
            head = QLabel()
            head.setObjectName("head")
            head.setTextInteractionFlags(Qt.TextSelectableByMouse)
            v = CompareVideo()
            v.wheeled.connect(lambda d: self.change_zoom(d * ZOOM_STEP))
            v.dragged.connect(self.drag_pan)
            v.doubleClicked.connect(self.toggle_fullscreen)
            col.addWidget(head)
            col.addWidget(v, 1)
            self.splitter.addWidget(colw)
            self.cols.append(colw)
            self.videos.append(v)
            self.heads.append(head)
            pl = mpv.MPV(wid=str(int(v.winId())), vo="gpu", hwdec=hwdec, keep_open="yes", idle="yes",
                         input_default_bindings=False, input_vo_keyboard=False, input_cursor=False,
                         window_dragging=False, cursor_autohide="no", ytdl=False, pause=True,
                         osd_font="Malgun Gothic", osd_font_size=OSD_FONT_SIZE, osd_duration=900)
            pl.mute = (i != self.audio_side)
            self.players.append(pl)
        self.splitter.setStretchFactor(0, 1)
        self.splitter.setStretchFactor(1, 1)
        self.splitter.handle(1).setToolTip("끌어서 두 화면 크기 조절 · 더블클릭 = 반반으로")
        self.splitter.handle(1).installEventFilter(self)
        lay.addWidget(self.splitter, 1)
        QTimer.singleShot(0, self.split_even)

        bar = QHBoxLayout()
        bar.setSpacing(8)
        self.btn_play = QToolButton()
        self.btn_play.setObjectName("primary")
        self.btn_play.setFixedSize(36, 36)
        self.btn_play.setIconSize(QSize(18, 18))
        self.btn_play.setIcon(draw_icon("play_f", THEME["bg"]))
        self.btn_play.setToolTip("재생 / 멈춤 (Space)")
        self.btn_play.setFocusPolicy(Qt.NoFocus)
        self.btn_play.clicked.connect(self.toggle_pause)
        self.slider = ClickSlider()
        self.slider.seekRequested.connect(self.seek_fraction)
        self.lbl_time = QLabel("--:-- / --:--")
        self.lbl_time.setObjectName("time")
        self.btn_audio = QToolButton()
        self.btn_audio.setFocusPolicy(Qt.NoFocus)
        self.btn_audio.setToolTip("소리를 낼 쪽 바꾸기 (A)")
        self.btn_audio.clicked.connect(self.toggle_audio)
        self.btn_swap = QToolButton()
        self.btn_swap.setText("좌우 바꾸기")
        self.btn_swap.setFocusPolicy(Qt.NoFocus)
        self.btn_swap.setToolTip("왼쪽·오른쪽 영상 자리 바꾸기 (S)")
        self.btn_swap.clicked.connect(self.swap_sides)
        self.mode_btns = []
        for m, (text, tip) in enumerate((("나란히", "두 화면 나란히 (1)"), ("왼쪽만", "왼쪽 화면만 크게 (2)"),
                                         ("오른쪽만", "오른쪽 화면만 크게 (3)"))):
            b = QToolButton()
            b.setObjectName("mode")
            b.setText(text)
            b.setToolTip(tip + " · Tab = 왼쪽만↔오른쪽만")
            b.setCheckable(True)
            b.setFocusPolicy(Qt.NoFocus)
            b.clicked.connect(lambda _=False, m=m: self.set_view_mode(m))
            self.mode_btns.append(b)
        bar.addWidget(self.btn_play)
        bar.addWidget(self.slider, 1)
        bar.addWidget(self.lbl_time)
        for b in self.mode_btns:
            bar.addWidget(b)
        bar.addWidget(self.btn_audio)
        bar.addWidget(self.btn_swap)
        lay.addLayout(bar)
        hint = QLabel("Space 재생/멈춤 · ←/→ 5초 (Shift 10초, Ctrl 30초) · , / . 한 프레임 · 휠 확대 · 끌기 화면 이동 · "
                      "0 확대 원래대로 · 1 나란히 · 2 왼쪽만 · 3 오른쪽만 · Tab 왼쪽만↔오른쪽만 · 가운데 경계선 끌기 = 크기 조절 · "
                      "A 소리 쪽 · S 좌우 바꾸기 · F/더블클릭 전체 화면 · Esc 닫기")
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        lay.addWidget(hint)

        self.setStyleSheet(qss("""
            QWidget { background: @bg; color: @text; }
            QLabel#head { color: @text; font-size: 12px; padding: 2px 2px; }
            QLabel#time { color: @muted; padding: 0 6px; }
            QLabel#hint { color: @muted; font-size: 11px; }
            QToolButton { color: @text; background: @bg; border: 1px solid @line; border-radius: 4px; padding: 6px 12px; }
            QToolButton:hover { background: @hover; }
            QToolButton#primary { background: @text; border-color: @text; color: @bg; border-radius: 18px; padding: 0; }
            QToolButton#primary:hover { background: #ffffff; }
            QToolButton#mode:checked { background: @text; border-color: @text; color: @bg; }
            QSplitter::handle { background: @line; }
            QSplitter::handle:hover { background: @edge; }
            QSlider::groove:horizontal { height: 4px; background: @line; border-radius: 2px; }
            QSlider::sub-page:horizontal { background: @text; border-radius: 2px; }
            QSlider::handle:horizontal { width: 14px; margin: -5px 0; background: @text; border-radius: 7px; }
        """))

        dark_title(self)
        for pl, p in zip(self.players, self.paths):
            pl.play(p)
        self.mode_btns[0].setChecked(True)
        self._update_heads()
        self.tick = QTimer(self)
        self.tick.setInterval(200)
        self.tick.timeout.connect(self._on_tick)
        self.tick.start()
        QTimer.singleShot(600, lambda: self._set_pause(False))       # 두 파일이 다 열린 뒤 같이 재생 시작

    # ---- 표시 ----
    def _update_heads(self):
        names = ("왼쪽", "오른쪽")
        for i, (h, p) in enumerate(zip(self.heads, self.paths)):
            try:
                size = fmt_size(os.path.getsize(p))
            except OSError:
                size = "?"
            fmt = (self._get(i, "video-format") or "").upper()
            w, hh = self._get(i, "width"), self._get(i, "height")
            res = f"{w}x{hh}" if w and hh else ""
            rate = self._get(i, "video-bitrate")
            rate = f"{rate / 1_000_000:.1f} Mbps" if rate else ""
            sound = "  🔊" if i == self.audio_side else ""
            info = "  ·  ".join(x for x in (size, fmt, res, rate) if x)
            h.setText(f"<b>{names[i]}</b>  {os.path.basename(p)}  <span style='color:{THEME["muted"]}'>{info}</span>{sound}")
            h.setToolTip(p)
        self.btn_audio.setText("소리: " + names[self.audio_side])

    def _get(self, i, name):
        try:
            return getattr(self.players[i], name.replace("-", "_"))     # 본 플레이어의 _mpv_get 과 같은 방식
        except Exception:
            return None

    # ---- 함께 조작 ----
    def _set_pause(self, v):
        for pl in self.players:
            try:
                pl.pause = v
            except Exception:
                pass
        if not v:
            self._resync()
        self.btn_play.setIcon(draw_icon("play_f" if v else "pause_f", THEME["bg"]))

    def toggle_pause(self):
        self._set_pause(not bool(self._get(0, "pause")))

    def _resync(self):
        t = self._get(0, "time-pos")
        if t is not None:
            try:
                self.players[1].seek(t, "absolute", "exact")
            except Exception:
                pass

    def seek_relative(self, sec):
        t = self._get(0, "time-pos")
        if t is None:
            return
        target = max(0.0, t + sec)
        for pl in self.players:
            try:
                pl.seek(target, "absolute", "exact")
            except Exception:
                pass
        self.players[0].show_text(f"{'+' if sec > 0 else '-'}{abs(sec)}초  {fmt_time(target)}", "800")

    def seek_fraction(self, frac, exact):
        d = self._get(0, "duration")
        if not d:
            return
        for pl in self.players:
            try:
                pl.seek(frac * d, "absolute", "exact" if exact else "keyframes")
            except Exception:
                pass

    def frame_step(self, forward):
        self._set_pause(True)
        for pl in self.players:
            try:
                pl.command("frame-step" if forward else "frame-back-step")
            except Exception:
                pass

    def change_zoom(self, delta):
        self.zoom = max(-2.0, min(4.0, self.zoom + delta))
        if self.zoom <= 0:
            self.pan = [0.0, 0.0]
        self._apply_view()

    def drag_pan(self, fx, fy):
        if self.zoom <= 0:
            return
        scale = 2 ** self.zoom
        lim = (scale - 1) / (2 * scale) + 0.01
        self.pan = [max(-lim, min(lim, self.pan[0] + fx / scale)), max(-lim, min(lim, self.pan[1] + fy / scale))]
        self._apply_view()

    def reset_view(self):
        self.zoom, self.pan = 0.0, [0.0, 0.0]
        self._apply_view()

    def _apply_view(self):
        for pl in self.players:
            try:
                pl.video_zoom = self.zoom
                pl.video_pan_x, pl.video_pan_y = self.pan
            except Exception:
                pass

    def toggle_audio(self):
        self.audio_side = 1 - self.audio_side
        for i, pl in enumerate(self.players):
            pl.mute = (i != self.audio_side)
        self._update_heads()

    def swap_sides(self):
        """두 영상의 자리를 바꾼다 (같은 시각에서 이어서). 소리는 같은 영상을 따라감"""
        t = self._get(0, "time-pos") or 0
        paused = bool(self._get(0, "pause"))
        self.paths.reverse()
        self.audio_side = 1 - self.audio_side
        if self.view_mode != 0:                                # 한쪽만 볼 때는 소리를 계속 보이는 쪽에서
            self.audio_side = self.view_mode - 1
            if self._audio_saved is not None:
                self._audio_saved = 1 - self._audio_saved
        for i, (pl, p) in enumerate(zip(self.players, self.paths)):
            pl.mute = (i != self.audio_side)
            pl.pause = True
            pl.command("loadfile", p, "replace", "-1", f"start={t:.3f}")     # mpv 0.38+ 형식 (index 자리 -1)
        self._update_heads()
        QTimer.singleShot(600, lambda: self._set_pause(paused))

    def toggle_fullscreen(self):
        if self.isFullScreen():
            self.showNormal()
        else:
            self.showFullScreen()

    # ---- 보기 방식 (나란히 / 왼쪽만 / 오른쪽만) ----
    def split_even(self):
        """가운데 경계선을 반반 위치로"""
        total = sum(self.splitter.sizes()) or self.splitter.width()
        self.splitter.setSizes([total // 2, total - total // 2])

    def set_view_mode(self, mode):
        """0 나란히, 1 왼쪽만, 2 오른쪽만. 숨긴 쪽도 계속 같은 시각으로 재생된다. 소리는 보이는 쪽에서"""
        if mode != 0 and self.view_mode == 0:
            self._audio_saved = self.audio_side
        self.view_mode = mode
        for i, c in enumerate(self.cols):
            c.setVisible(mode == 0 or mode == i + 1)
        if mode == 0:
            want = self._audio_saved if self._audio_saved is not None else self.audio_side
            self._audio_saved = None
        else:
            want = mode - 1
        if want != self.audio_side:
            self.toggle_audio()
        for m, b in enumerate(self.mode_btns):
            b.setChecked(m == mode)
        if mode != 0:
            self._resync()                                     # 숨겨 둔 쪽이 늦었을 수 있으니 바로 맞춤
            names = ("", "왼쪽만", "오른쪽만")
            try:
                self.players[mode - 1].show_text(names[mode], "700")
            except Exception:
                pass

    def toggle_single_side(self):
        """Tab: 왼쪽만 ↔ 오른쪽만 (나란히일 때는 왼쪽만부터)"""
        self.set_view_mode(2 if self.view_mode == 1 else 1)

    def eventFilter(self, obj, ev):
        if obj is self.splitter.handle(1) and ev.type() == QEvent.MouseButtonDblClick:
            self.split_even()
            return True
        return super().eventFilter(obj, ev)

    def focusNextPrevChild(self, nxt):
        return False                                           # Tab 을 포커스 이동 대신 화면 바꾸기에 씀

    def keyPressEvent(self, ev):
        k, mods = ev.key(), ev.modifiers()
        step = 30 if mods & Qt.ControlModifier else 10 if mods & Qt.ShiftModifier else 5
        if k == Qt.Key_Space:
            self.toggle_pause()
        elif k == Qt.Key_Left:
            self.seek_relative(-step)
        elif k == Qt.Key_Right:
            self.seek_relative(step)
        elif k == Qt.Key_Period:
            self.frame_step(True)
        elif k == Qt.Key_Comma:
            self.frame_step(False)
        elif k in (Qt.Key_0, Qt.Key_Insert):
            self.reset_view()
        elif k in (Qt.Key_Plus, Qt.Key_Equal):
            self.change_zoom(ZOOM_STEP)
        elif k == Qt.Key_Minus:
            self.change_zoom(-ZOOM_STEP)
        elif k == Qt.Key_A:
            self.toggle_audio()
        elif k == Qt.Key_S:
            self.swap_sides()
        elif k in (Qt.Key_1, Qt.Key_2, Qt.Key_3):
            self.set_view_mode((Qt.Key_1, Qt.Key_2, Qt.Key_3).index(k))
        elif k in (Qt.Key_Tab, Qt.Key_Backtab):
            self.toggle_single_side()
        elif k == Qt.Key_F:
            self.toggle_fullscreen()
        elif k == Qt.Key_Escape:
            if self.isFullScreen():
                self.showNormal()
            else:
                self.close()
        else:
            super().keyPressEvent(ev)

    def _on_tick(self):
        for v in self.videos:
            disable_child_windows(int(v.winId()))           # mpv 자식 창이 키보드·마우스를 가로채지 않게
        t, d = self._get(0, "time-pos"), self._get(0, "duration")
        if not self.slider.dragging and t is not None and d:
            self.slider.setValue(int(t / d * 1000))
        self.lbl_time.setText(f"{fmt_time(t)} / {fmt_time(d)}")
        t2 = self._get(1, "time-pos")
        if t is not None and t2 is not None and not self._get(0, "pause") and abs(t - t2) > self.SYNC_TOL:
            self._resync()                                     # 재생 중 어긋나면 오른쪽을 왼쪽 시각으로
        if not getattr(self, "_heads_done", False) and self._get(0, "width") and self._get(1, "width"):
            self._heads_done = True
            self._update_heads()                               # 코덱·해상도는 파일이 열린 뒤에 알 수 있음

    def closeEvent(self, ev):
        self.tick.stop()
        for pl in self.players:
            try:
                pl.terminate()
            except Exception:
                pass
        super().closeEvent(ev)


def main():
    app = QApplication(sys.argv)
    app.setStyle("Fusion")  # 위젯 기본 모양이 OS마다 달라서, 스타일시트 색이 어디서나 같게 나오도록
    font = QFont("Noto Sans KR", 10)  # 윈도우 11 에 들어 있는 글꼴. 없으면 맑은 고딕
    font.setFamilies(["Noto Sans KR", "Malgun Gothic"])
    app.setFont(font)
    if len(sys.argv) >= 4 and sys.argv[1] == "--compare":     # jyplayer --compare 원본 결과 : 나란히 비교 창만 띄움
        cw = CompareWindow(sys.argv[2], sys.argv[3])
        cw.show()
        sys.exit(app.exec())
    win = MainWindow()
    win.show()
    if len(sys.argv) > 1:
        win.open_path(sys.argv[1])
    else:
        QTimer.singleShot(0, win.restore_last_session)
    sys.exit(app.exec())


if __name__ == "__main__":
    main()

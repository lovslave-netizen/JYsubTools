"""H.265 인코딩 도구 - 폴더 스캔(하위폴더 포함) → 코덱/비트레이트 확인 → 선택해서 인코딩.

인코더: CPU(libx265) / N150(Intel QSV) / 9070XT(AMD AMF) / CPU AV1(libaom)
해상도·오디오·자막은 원본 그대로 복사하고 영상 코덱만 H.265(또는 AV1)로 바꾼다.
ffmpeg/ffprobe는 bin 폴더(빌드 시 exe에 번들)에서 찾는다.
"""
import json
import os
import subprocess
import sys
import threading
import time
import datetime
import queue
import re
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
sys.path.insert(0, os.path.join(_HERE, "..", "..", "common"))  # 개발 중 실행용 (설치본은 불필요)
import jyupdate  # 자체 업데이트 (gh 로 확인/받기)
try:
    import remote_web
except Exception:
    remote_web = None
try:
    from tkinterdnd2 import TkinterDnD  # 탐색기에서 끌어다 넣기 (없으면 그 기능만 빠진다)
except Exception:
    TkinterDnD = None

VIDEO_EXT = {".mp4", ".mkv", ".avi", ".mov", ".wmv", ".m4v", ".ts", ".m2ts",
             ".mts", ".flv", ".webm", ".mpg", ".mpeg", ".vob", ".3gp"}
PREFIX = "h265_"  # 결과 파일명 앞에 붙임 (이름순 정렬 시 한데 모임)
NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)

# 인코더: 키 -> (표시명, 기본 품질값)
ENCODERS = {
    "cpu": ("CPU  (libx265)", 23),
    "qsv": ("N150  (Intel QSV)", 24),
    "amf": ("9070XT  (AMD AMF)", 24),
    "cpu_av1": ("CPU  (AV1 libaom)", 32),
}

MERGE_MODES = {
    "keep_res": "원본 해상도 유지 · MKV",
    "max_res": "가장 큰 해상도 맞춤",
    "copy": "단순 합치기 (재인코딩 없음)",
}

MERGE_MODE_SHORT = {
    "keep_res": "원본유지·MKV",
    "max_res": "최대해상도",
    "copy": "단순합치기",
}

MERGE_MODE_DESC = {
    "keep_res": "각 영상 원래 해상도 그대로 압축 후 MKV 결합 (PC 플레이어용 · 용량 절감 최적)",
    "max_res": "묶음 중 가장 큰 해상도에 맞춰 압축 (폰·TV 포함 모든 기기 호환)",
    "copy": "재인코딩 없이 초고속 이어 붙이기 (코덱·해상도 동일 권장 · 원본/자동삭제 보호)",
}

# 포켓 시간표 (Timetable Rack) 색상 토큰
THEME = {
    "slate": "#1b2024",
    "slate_btn": "#2b343b",
    "slate_hover": "#39454e",
    "slate_line": "#444f57",
    "slate_muted": "#c9c3b4",
    "ivory": "#f4efe2",
    "ivory_strip": "#e8e1cf",
    "ivory_sel": "#e4dbc4",
    "ivory_line": "#cfc7b4",
    "ink": "#1b2024",
    "muted": "#4a4f55",
    "vermilion": "#d94e28",
    "vermilion_hi": "#be3f1d",
    "green": "#227a56",
    "green_hi": "#1a6144",
}

SETTINGS = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), "인코딩도구.json")


def base_dir():
    return getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))


def tool(name):
    # 설치형: 설치폴더\bin (공용) -> exe 옆 bin -> (예전 빌드) 번들 bin -> PATH
    exe_dir = os.path.dirname(sys.executable) if getattr(sys, "frozen", False) else os.path.dirname(os.path.abspath(__file__))
    for d in (os.path.join(exe_dir, "..", "bin"), os.path.join(exe_dir, "bin"), os.path.join(base_dir(), "bin"),
              os.path.join(os.environ.get("LOCALAPPDATA", ""), "JY", "bin")):    # 공용 (모든 JY 프로그램이 같이 씀)
        p = os.path.normpath(os.path.join(d, name + ".exe"))
        if os.path.exists(p):
            return p
    return name


FFMPEG = tool("ffmpeg")
FFPROBE = tool("ffprobe")


def trash(path):
    """휴지통으로 이동 (SHFileOperationW). 성공 여부 반환."""
    import ctypes
    from ctypes import wintypes

    class OP(ctypes.Structure):
        _fields_ = [("hwnd", wintypes.HWND), ("func", wintypes.UINT), ("src", wintypes.LPCWSTR),
                    ("dst", wintypes.LPCWSTR), ("flags", ctypes.c_ushort),
                    ("aborted", wintypes.BOOL), ("maps", ctypes.c_void_p), ("title", wintypes.LPCWSTR)]

    # FO_DELETE, FOF_ALLOWUNDO|FOF_NOCONFIRMATION|FOF_NOERRORUI|FOF_SILENT
    op = OP(None, 3, os.path.abspath(path) + "\0", None, 0x40 | 0x10 | 0x400 | 0x4, False, None, None)
    return ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op)) == 0 and not op.aborted


def delete_file(path):
    """휴지통 없이 바로 삭제 (쓸모없는 결과 파일용). 성공 여부 반환."""
    try:
        os.remove(path)
        return True
    except OSError:
        return False


def copy_times(src, dst):
    """원본의 만든 날짜/수정한 날짜/액세스 날짜를 결과 파일에 복사."""
    import ctypes
    from ctypes import wintypes
    st = os.stat(src)
    os.utime(dst, ns=(st.st_atime_ns, st.st_mtime_ns))
    k32 = ctypes.windll.kernel32
    k32.CreateFileW.restype = wintypes.HANDLE
    k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                                wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    h = k32.CreateFileW(dst, 0x100, 0, None, 3, 0x80, None)  # FILE_WRITE_ATTRIBUTES, OPEN_EXISTING
    if h == wintypes.HANDLE(-1).value or h is None:
        return

    def ft(ns):  # ns(1970) -> FILETIME(1601, 100ns)
        return ctypes.c_ulonglong(ns // 100 + 116444736000000000)

    c, a, m = ft(st.st_ctime_ns), ft(st.st_atime_ns), ft(st.st_mtime_ns)  # Windows: st_ctime = 만든 날짜
    k32.SetFileTime(h, ctypes.byref(c), ctypes.byref(a), ctypes.byref(m))
    k32.CloseHandle(h)


def fmt_mtime(path):
    """파일 수정한 날짜/시각 (예: 2026-11-09 23:41). 못 읽으면 빈 문자열."""
    try:
        return datetime.datetime.fromtimestamp(os.path.getmtime(path)).strftime("%Y-%m-%d %H:%M")
    except OSError:
        return ""


def fmt_size(n):
    for u in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or u == "TB":
            return f"{n:.0f} {u}" if u == "B" else f"{n:.1f} {u}"
        n /= 1024


def fmt_dur(sec):
    sec = int(sec)
    h, r = divmod(sec, 3600)
    m = r // 60
    return f"{h}시간 {m}분" if h else f"{m}분" if m else f"{sec}초"


def pixels(res):
    try:
        w, h = res.split("x")
        return int(w) * int(h)
    except ValueError:
        return 1920 * 1080


def fmt_rate(bps):
    if not bps:
        return "?"
    return f"{bps / 1e6:.2f} Mbps" if bps >= 1e6 else f"{bps / 1e3:.0f} kbps"


def probe(path):
    """ffprobe로 영상 정보. 실패하면 None."""
    try:
        r = subprocess.run(
            [FFPROBE, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", path],
            capture_output=True, creationflags=NOWIN, timeout=60)
        j = json.loads(r.stdout.decode("utf-8", "replace"))
    except Exception:
        return None
    v = next((s for s in j.get("streams", [])
              if s.get("codec_type") == "video" and not s.get("disposition", {}).get("attached_pic")), None)
    if not v:
        return None
    fmt = j.get("format", {})
    has_audio = any(s.get("codec_type") == "audio" for s in j.get("streams", []))
    w, h = v.get("width"), v.get("height")
    rot = 0
    try:
        for sd in v.get("side_data_list", []):
            if "rotation" in sd:
                rot = int(float(sd["rotation"]))
        rot = rot or int(float(v.get("tags", {}).get("rotate", 0) or 0))
    except (TypeError, ValueError):
        rot = 0
    if w and h and rot % 180 == 90:  # 폰 영상: 화면에 보이는 방향 기준으로 표시/합치기
        w, h = h, w
    fps = v.get("avg_frame_rate") or ""
    if not fps or fps.startswith("0/"):
        fps = v.get("r_frame_rate") or "30"
    dur = float(fmt.get("duration") or v.get("duration") or 0)
    size = int(fmt.get("size") or os.path.getsize(path))
    br = int(v.get("bit_rate") or 0)
    if not br and dur:  # 컨테이너에 영상 비트레이트가 없으면 전체 비트레이트로 대체
        br = int(fmt.get("bit_rate") or size * 8 / dur)
    return {
        "codec": v.get("codec_name", "?"),
        "bitrate": br,
        "res": f"{w or '?'}x{h or '?'}",
        "audio": has_audio,
        "fps": fps,
        "tenbit": "10" in (v.get("pix_fmt") or ""),
        "duration": dur,
        "vdur": float(v.get("duration") or dur),  # 영상 자체 길이 (합치기 때 소리를 이 길이에 맞춘다)
        "size": size,
    }


# 예약 동작: 인코딩 시작 / 일시정지 / 재개 / 컴퓨터 끄기 / 전원 옵션 변경(뒤에 전원 옵션 이름이 붙음)
ACT_START, ACT_PAUSE, ACT_RESUME, ACT_OFF, ACT_POWER = "인코딩 시작", "일시정지", "재개", "컴퓨터 끄기", "전원 옵션: "
WEEK = "월화수목금토일"
LEN_TOL = 2  # 결과 길이가 원본과 이 초보다 더 다르면 '잘못된 인코딩'
UI_FONT = 12  # 글자 크기 (원격·폰에서도 누르기 쉽게 크게)
FALLBACK_PLANS = (("2d089f6d-7dc4-4c53-978a-ed487e2596fa", "70%"),
                  ("381b4222-f694-41f0-9685-ff5bb260df2e", "균형 조정"),
                  ("7554aa1e-585a-48b7-b063-92c6d4535797", "조용한 인코딩"),
                  ("8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c", "고성능"),
                  ("a1841308-3541-4fab-bc81-f71556f20b4a", "절전"))


def power_plans():
    """이 PC 의 전원 옵션 목록 [(GUID, 이름)]. 못 읽으면 기본 5개."""
    try:
        out = subprocess.run(["powercfg", "/list"], capture_output=True, creationflags=NOWIN, timeout=10).stdout
        txt = out.decode("mbcs", "replace")
        plans = re.findall(r"([0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12})\s+\((.+?)\)", txt)
        if plans:
            return plans
    except Exception:
        pass
    return list(FALLBACK_PLANS)


def set_power_plan(guid):
    subprocess.Popen(["powercfg", "/setactive", guid], creationflags=NOWIN)


def parse_clock(text):
    """'19:30', '1930', '8:30', '830', '19' → (시, 분). 못 읽으면 None."""
    t = text.strip().replace("：", ":").replace(" ", "")
    m = re.fullmatch(r"(\d{1,2}):(\d{2})", t) or re.fullmatch(r"(\d{1,2})(\d{2})", t) or re.fullmatch(r"(\d{1,2})()", t)
    if not m:
        return None
    h, mi = int(m[1]), int(m[2] or 0)
    return (h, mi) if h < 24 and mi < 60 else None


def next_clock(h, mi, days=None, after=None):
    """지금(after) 이후 처음 오는 h:mi. days = 허용 요일(0=월 … 6=일), None 이면 매일."""
    after = after or datetime.datetime.now()
    t = after.replace(hour=h, minute=mi, second=0, microsecond=0)
    for k in range(8):
        c = t + datetime.timedelta(days=k)
        if c > after and (not days or c.weekday() in days):
            return c
    return None


def fmt_when(dt):
    """12/19(토) 08:30"""
    return f"{dt.month}/{dt.day}({WEEK[dt.weekday()]}) {dt:%H:%M}"


def fmt_len(sec):
    sec = int(round(sec or 0))
    h, r = divmod(sec, 3600)
    return f"{h}:{r // 60:02d}:{r % 60:02d}" if h else f"{r // 60}:{r % 60:02d}"


_CIRCLED = "①②③④⑤⑥⑦⑧⑨⑩⑪⑫⑬⑭⑮⑯⑰⑱⑲⑳"


def merge_badge(n):
    """합침 묶음 번호를 동그란 모양(①②③…)으로 표시. 미지정은 '·'."""
    n = int(n or 0)
    if n <= 0:
        return "·"
    return _CIRCLED[n - 1] if n <= len(_CIRCLED) else f"({n})"


def next_start_schedule(sched, favs, now_ts=None):
    """대기 중인 가장 빠른 '인코딩 시작' 예약 시각(timestamp). 없으면 None."""
    now_ts = time.time() if now_ts is None else float(now_ts)
    cands = [e["at"] for e in (sched or [])
             if not e.get("done") and e.get("act") == ACT_START and e.get("at", 0) > now_ts]
    cands += [f["next"] for f in (favs or [])
              if f.get("on") and f.get("act") == ACT_START and f.get("next") and f["next"] > now_ts]
    return min(cands) if cands else None


def calc_eta(selected_items, speed_px_per_sec, par=1, start_ts=None, now_ts=None):
    """선택된 항목들의 총 재생시간·예상 인코딩 시간·예상 완료 시각을 계산한다."""
    now_ts = time.time() if now_ts is None else float(now_ts)
    sel = list(selected_items or [])
    if not sel:
        return {"count": 0, "total_dur": 0.0, "est_sec": None, "start_ts": now_ts,
                "end_ts": None, "from_sched": False, "headline": "선택 없음",
                "detail": "선택된 항목 없음"}
    dur = sum(it["info"]["duration"] for it in sel)
    work = sum(it["info"]["duration"] * pixels(it["info"]["res"]) * (1 - it.get("pct", 0) / 100) for it in sel)
    from_sched = start_ts is not None and float(start_ts) > now_ts
    base_ts = float(start_ts) if from_sched else now_ts
    if not speed_px_per_sec:
        return {"count": len(sel), "total_dur": dur, "est_sec": None, "start_ts": base_ts,
                "end_ts": None, "from_sched": from_sched,
                "headline": f"선택 {len(sel)}개 · {fmt_dur(dur)}",
                "detail": f"선택 {len(sel)}개  |  총 재생시간 {fmt_dur(dur)}  |  예상 시간은 첫 인코딩 후 계산됩니다"}
    est_sec = work / (float(speed_px_per_sec) * (2 if par == 2 else 1))
    end_ts = base_ts + est_sec
    now_dt = datetime.datetime.fromtimestamp(now_ts)
    start_dt = datetime.datetime.fromtimestamp(base_ts)
    end_dt = datetime.datetime.fromtimestamp(end_ts)
    diff_days = (end_dt.date() - now_dt.date()).days
    day_prefix = "" if diff_days == 0 else ("내일 " if diff_days == 1 else f"{end_dt.month}/{end_dt.day}({WEEK[end_dt.weekday()]}) ")
    lead = f"{start_dt:%H:%M}" if from_sched else "지금"
    headline = f"{lead} → {day_prefix}{end_dt:%H:%M}"
    wd = WEEK[end_dt.weekday()]
    ampm = "오전" if end_dt.hour < 12 else "오후"
    detail = (f"선택 {len(sel)}개  |  총 재생 {fmt_dur(dur)}  |  예상 {fmt_dur(est_sec)}"
              f"  |  예상 완료 {end_dt.month}/{end_dt.day}({wd}) {ampm} {end_dt.hour % 12 or 12}:{end_dt.minute:02d}")
    if from_sched:
        detail += f" ({fmt_when(start_dt)} 시작 기준)"
    return {"count": len(sel), "total_dur": dur, "est_sec": est_sec, "start_ts": base_ts,
            "end_ts": end_ts, "from_sched": from_sched, "headline": headline, "detail": detail}


def suspend_proc(proc, on):
    """ffmpeg 프로세스 일시정지/재개 (Windows NtSuspendProcess / NtResumeProcess)."""
    try:
        import ctypes
        fn = ctypes.windll.ntdll.NtSuspendProcess if on else ctypes.windll.ntdll.NtResumeProcess
        fn(ctypes.c_void_p(int(proc._handle)))
    except Exception:
        pass


PRESETS = ("slow", "medium", "fast")
# 해상도 = 짧은 변 기준 (가로/세로 영상 모두 방향과 비율 유지). 원본보다 큰 값으로는 올리지 않음
RES_SHORT = {"원본": 0, "4K": 2160, "QHD": 1440, "FHD": 1080, "HD": 720, "SD": 480}
RES_OPTIONS = tuple(RES_SHORT)


def fit_short(w, h, short):
    """(w, h) 를 짧은 변 = short 로 줄인 크기. 이미 작거나 short 가 0이면 그대로. 비율 유지, 짝수 픽셀."""
    if not short or w <= 0 or h <= 0 or min(w, h) <= short:
        return w, h
    if w >= h:  # 가로 영상: 높이를 줄임
        return (int(round(w * short / h)) // 2) * 2, short
    return short, (int(round(h * short / w)) // 2) * 2  # 세로 영상: 너비를 줄임
AMF_QUALITY = {"slow": "quality", "medium": "balanced", "fast": "speed"}
AV1_CPU_USED = {"slow": "4", "medium": "6", "fast": "8"}  # libaom 속도 (0=가장 느림/고화질, 8=빠름)


CACHE = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), "인코딩도구_cache.json")


def load_cache():
    try:
        with open(CACHE, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def save_cache(cache):
    try:
        with open(CACHE, "w", encoding="utf-8") as f:
            json.dump(cache, f, ensure_ascii=False)
    except Exception:
        pass


def cached_probe(path, cache):
    """파일 크기+수정시각이 같으면 저장해 둔 ffprobe 결과를 재사용. (info, 캐시적중 0/1)
    존재 여부와 결과 파일 연결은 항상 실제 파일시스템으로 확인하므로 수동 삭제와 충돌하지 않는다."""
    try:
        st = os.stat(path)
    except OSError:
        return None, 0
    key = os.path.normpath(path)
    c = cache.get(key)
    if c and c["size"] == st.st_size and c["mtime"] == st.st_mtime and "vdur" in c["info"]:
        return c["info"], 1
    info = probe(path)
    if info:
        cache[key] = {"size": st.st_size, "mtime": st.st_mtime, "info": info}
    return info, 0


def out_view(it):
    """(결과 크기, 비교할 원본 크기). 일반 결과는 그 파일 기준, 합친 결과는 묶음 원본 합계 기준. 없으면 None."""
    if it.get("out"):
        return it["out"]["size"], it["info"]["size"]
    if it.get("mout"):
        return it["mout"]["size"], it["mout"]["orig_size"]
    return None


def build_cmd(src, dst, enc, q, preset, info, hmax=0):
    ext = os.path.splitext(dst)[1].lower()
    cmd = [FFMPEG, "-hide_banner", "-nostats", "-y", "-progress", "pipe:1", "-i", src]
    if ext == ".mkv":
        cmd += ["-map", "0", "-c", "copy"]
    else:  # mp4 등: 영상/오디오/자막(mov_text)만
        cmd += ["-map", "0:V", "-map", "0:a?", "-map", "0:s?", "-c:a", "copy", "-c:s", "mov_text"]
    cmd += ["-map_metadata", "0"]
    try:
        sw, sh = (int(x) for x in info["res"].split("x"))
    except (ValueError, KeyError):
        sw = sh = 0
    tw, th = fit_short(sw, sh, hmax)
    if (tw, th) != (sw, sh):  # 해상도 조절 (비율·방향 유지)
        cmd += ["-vf", f"scale={tw}:{th}"]
    cmd += enc_args(enc, q, preset, info["tenbit"])
    cmd += tag_args(enc) + [dst]
    return cmd


def find_jyplayer():
    """설치된 JYPlayer.exe (JY_Player 설치 위치: %LOCALAPPDATA%\\Programs\\JY_Player\\jyplayer). 없으면 None"""
    p = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "JY_Player", "jyplayer", "JYPlayer.exe")
    return p if os.path.isfile(p) else None


def open_side_by_side(orig, out):
    """JYPlayer 의 나란히 비교 창 (jyplayer --compare 원본 결과). JYPlayer 가 없으면 두 파일을 따로 연다"""
    jp = find_jyplayer()
    if jp:
        subprocess.Popen([jp, "--compare", orig, out])
    else:
        os.startfile(orig)
        os.startfile(out)


def is_hevc(it):
    """목록 항목이 이미 H.265(hevc) 이면 True (다시 H.265 로 인코딩하지 않는다)"""
    return it["info"]["codec"] == "hevc"


def tag_args(enc):
    # hvc1 태그는 HEVC 전용 (mp4 호환). AV1 은 태그 없이 기본값을 쓴다.
    return [] if enc.endswith("av1") else ["-tag:v", "hvc1"]


def enc_args(enc, q, preset, ten):
    if enc == "cpu_av1":
        return ["-c:v", "libaom-av1", "-crf", str(q), "-b:v", "0", "-cpu-used", AV1_CPU_USED[preset],
                "-row-mt", "1", "-pix_fmt", "yuv420p10le" if ten else "yuv420p"]
    if enc == "cpu":
        return ["-c:v", "libx265", "-crf", str(q), "-preset", preset,
                "-pix_fmt", "yuv420p10le" if ten else "yuv420p"]
    if enc == "qsv":
        return ["-c:v", "hevc_qsv", "-global_quality", str(q), "-preset", preset,
                "-pix_fmt", "p010le" if ten else "nv12"]
    return ["-c:v", "hevc_amf", "-quality", AMF_QUALITY[preset], "-rc", "cqp",
            "-qp_i", str(q), "-qp_p", str(q + 2),
            "-pix_fmt", "p010le" if ten else "nv12"]


def clipboard_files():
    """탐색기에서 복사(Ctrl+C)한 파일·폴더 경로 목록. 없으면 []"""
    if sys.platform != "win32":
        return []
    import ctypes
    from ctypes import wintypes as wt
    u, sh = ctypes.WinDLL("user32"), ctypes.WinDLL("shell32")
    u.OpenClipboard.argtypes = [wt.HWND]
    u.GetClipboardData.argtypes = [wt.UINT]
    u.GetClipboardData.restype = wt.HANDLE
    sh.DragQueryFileW.argtypes = [wt.HANDLE, wt.UINT, wt.LPWSTR, wt.UINT]
    sh.DragQueryFileW.restype = wt.UINT
    if not u.OpenClipboard(None):
        return []
    try:
        h = u.GetClipboardData(15)  # CF_HDROP
        if not h:
            return []
        out = []
        for i in range(sh.DragQueryFileW(h, 0xFFFFFFFF, None, 0)):
            n = sh.DragQueryFileW(h, i, None, 0) + 1
            buf = ctypes.create_unicode_buffer(n)
            sh.DragQueryFileW(h, i, buf, n)
            out.append(buf.value)
        return out
    finally:
        u.CloseClipboard()


def write_concat_list(paths, list_path):
    """ffmpeg concat demuxer 용 목록 파일을 UTF-8 로 작성한다 (작은따옴표 이스케이프 포함)."""
    with open(list_path, "w", encoding="utf-8") as f:
        for p in paths:
            esc = os.path.abspath(p).replace("'", "'\\''")
            f.write(f"file '{esc}'\n")


def check_copy_compat(items):
    """단순 합치기(-c copy) 전 호환성 점검. 서로 다른 속성이 있으면 경고 문구 목록을 돌려준다."""
    warns = []
    codecs = sorted({i.get("codec", "?") for _, i in items})
    if len(codecs) > 1:
        warns.append(f"코덱이 다름 ({', '.join(codecs)})")
    reses = sorted({i.get("res", "?") for _, i in items})
    if len(reses) > 1:
        warns.append(f"해상도가 다름 ({', '.join(reses)})")
    audios = {bool(i.get("audio", True)) for _, i in items}
    if len(audios) > 1:
        warns.append("소리 있는 영상과 없는 영상이 섞여 있음")
    tens = {bool(i.get("tenbit", False)) for _, i in items}
    if len(tens) > 1:
        warns.append("8비트와 10비트 영상이 섞여 있음")
    return warns


def build_copy_merge_cmd(list_path, dst):
    """재인코딩 없이 ffmpeg concat demuxer(-c copy)로 그대로 이어 붙이는 명령."""
    return [FFMPEG, "-hide_banner", "-nostats", "-y", "-progress", "pipe:1",
            "-f", "concat", "-safe", "0", "-i", list_path,
            "-c", "copy", "-map_metadata", "0", "-map_chapters", "-1", dst]


def build_keep_res_seg_cmd(src, dst, enc, q, preset, info, any_audio, hmax=0, tenbit=None):
    """원본 해상도 유지 합치기용 개별 조각(.mkv) 인코딩 명령.
    각 파일 원래 해상도를 유지(상단 해상도 상한 hmax 만 적용)하고, 오디오는 48kHz stereo AAC 로 통일한다."""
    cmd = [FFMPEG, "-hide_banner", "-nostats", "-y", "-progress", "pipe:1", "-i", src]
    vd = info.get("vdur") or info.get("duration") or 0
    try:
        sw, sh = (int(x) for x in info["res"].split("x"))
    except (ValueError, KeyError):
        sw = sh = 0
    tw, th = fit_short(sw, sh, hmax)
    vf = "[0:v:0]"
    if (tw, th) != (sw, sh) and tw > 0 and th > 0:
        vf += f"scale={tw}:{th},"
    trim_v = f",trim=duration={vd:.3f}" if vd > 0 else ""
    parts = [f"{vf}setsar=1,setpts=PTS-STARTPTS{trim_v},setpts=PTS-STARTPTS[outv]"]
    if any_audio:
        trim_a = f",atrim=duration={vd:.3f}" if vd > 0 else ""
        if info.get("audio", True):
            parts.append(f"[0:a:0]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,"
                         f"asetpts=PTS-STARTPTS,apad{trim_a},asetpts=PTS-STARTPTS[outa]")
        else:
            parts.append(f"anullsrc=r=48000:cl=stereo{trim_a},asetpts=PTS-STARTPTS[outa]")
    cmd += ["-filter_complex", ";".join(parts), "-map", "[outv]"]
    if any_audio:
        cmd += ["-map", "[outa]", "-c:a", "aac", "-b:a", "192k"]
    cmd += ["-map_metadata", "0", "-map_chapters", "-1"]
    use_ten = info.get("tenbit", False) if tenbit is None else bool(tenbit)
    cmd += enc_args(enc, q, preset, use_ten)
    if not enc.endswith("av1"):
        # 결합(-c copy) 하면 파일 머리의 해독 정보는 첫 조각 것만 남는다. 해상도가 다른 뒤 조각이
        # 소리만 나오지 않게, 키프레임마다 그 조각의 해독 정보(VPS/SPS/PPS)를 영상 안에 넣는다
        cmd += ["-bsf:v", "dump_extra=freq=keyframe"]
    return cmd + [dst]


def build_merge_cmd(items, dst, enc, q, preset, hmax=0):
    """items = [(경로, info), ...] 를 순서대로 이어 붙이면서 H.265 로 인코딩 (concat 필터 - 해상도/코덱이 달라도 됨).
    해상도는 묶음 중 가장 큰 영상 기준(다르면 비율 유지 + 검은 여백), 음성이 없는 영상은 무음으로 채우고, 자막/챕터는 버린다."""
    cmd = [FFMPEG, "-hide_banner", "-nostats", "-y", "-progress", "pipe:1"]
    for path, _ in items:
        cmd += ["-i", path]
    best = max((i for _, i in items), key=lambda i: pixels(i["res"]))
    # 프레임은 묶음 중 가장 높은 값에 맞춘다 (낮은 영상은 같은 장면을 반복해 채움 → 높은 영상이 깎이지 않음)
    def _fps_val(s):
        try:
            a, _, b = str(s).partition("/")
            return float(a) / float(b or 1)
        except (ValueError, ZeroDivisionError):
            return 0.0
    fps = max((i.get("fps") or "30" for _, i in items), key=_fps_val)
    if _fps_val(fps) <= 0:
        fps = "30"
    same_res = len({i["res"] for _, i in items}) == 1
    try:
        w, h = (int(x) for x in best["res"].split("x"))
    except ValueError:
        w = h = 0
        same_res = True
    tw, th = fit_short(w, h, hmax)  # 해상도 조절: 기준 크기를 줄이고, 모든 조각을 그 크기에 맞춤
    if (tw, th) != (w, h):
        w, h = tw, th
        same_res = False
    any_audio = any(i.get("audio", True) for _, i in items)
    parts, labels = [], ""
    for n, (_, info) in enumerate(items):
        # 소리가 영상보다 조금 긴 원본(0.1초 안팎)을 그대로 이으면 파일마다 어긋남이 쌓이므로
        # 영상과 소리 모두 영상 길이로 맞춘 뒤 이어 붙인다
        vd = info.get("vdur") or info["duration"]
        vf = f"[{n}:v:0]"
        if not same_res:
            vf += f"scale={w}:{h}:force_original_aspect_ratio=decrease,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,"
        parts.append(f"{vf}setsar=1,fps={fps},setpts=PTS-STARTPTS,trim=duration={vd:.3f},setpts=PTS-STARTPTS[v{n}]")
        labels += f"[v{n}]"
        if any_audio:
            if info.get("audio", True):
                parts.append(f"[{n}:a:0]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,"
                             f"asetpts=PTS-STARTPTS,apad,atrim=duration={vd:.3f},asetpts=PTS-STARTPTS[a{n}]")
            else:
                parts.append(f"anullsrc=r=48000:cl=stereo,atrim=duration={vd:.3f},"
                             f"asetpts=PTS-STARTPTS[a{n}]")
            labels += f"[a{n}]"
    parts.append(f"{labels}concat=n={len(items)}:v=1:a={1 if any_audio else 0}[outv]" + ("[outa]" if any_audio else ""))
    cmd += ["-filter_complex", ";".join(parts), "-map", "[outv]"]
    if any_audio:
        cmd += ["-map", "[outa]", "-c:a", "aac", "-b:a", "192k"]
    cmd += ["-map_metadata", "0", "-map_chapters", "-1"]
    cmd += enc_args(enc, q, preset, any(i["tenbit"] for _, i in items))
    cmd += tag_args(enc) + [dst]
    return cmd


class App(tk.Tk):
    # ---- 업데이트: 켤 때 한 번 조용히 확인 → 새 버전이 있으면 물어보고, 받아서 설치 후 다시 시작
    def _start_update_check(self):
        cur = jyupdate.installed_version()
        if not cur:
            return
        box = queue.Queue()

        def work():
            gh = jyupdate.find_gh()
            box.put(jyupdate.latest_version(gh) if gh and jyupdate.logged_in(gh) else None)

        threading.Thread(target=work, daemon=True).start()

        def poll():
            try:
                latest = box.get_nowait()
            except queue.Empty:
                self.after(500, poll)
                return
            if latest and jyupdate.is_newer(latest, cur):
                if messagebox.askyesno("JY_Encoder 업데이트",
                                       f"v{cur} → v{latest} 로 업데이트할까요?\n받은 뒤 JY_Encoder가 종료되고 다시 시작됩니다."):
                    self._download_update(latest)
        self.after(500, poll)

    def _download_update(self, latest):
        box = queue.Queue()

        def work():
            gh = jyupdate.find_gh()
            box.put(jyupdate.download_setup(gh, latest, "JYEncoder-Setup-*.exe") if gh else None)

        threading.Thread(target=work, daemon=True).start()

        def poll():
            try:
                setup = box.get_nowait()
            except queue.Empty:
                self.after(500, poll)
                return
            if not setup:
                messagebox.showwarning("JY_Encoder 업데이트", "업데이트 파일을 받지 못했습니다.")
                return
            jyupdate.launch_setup(setup, "encoder")
            self.destroy()
        self.after(500, poll)

    def __init__(self):
        super().__init__()
        self.title("JY_Encoder")
        self.geometry("1560x900")
        self._big_fonts()
        self.items = {}            # iid -> dict(path, info, checked, status)
        self.q = queue.Queue()     # 워커 -> UI 메시지
        self.procs = set()         # 지금 돌아가는 ffmpeg 프로세스들 (동시 작업 때문에 여러 개)
        self.plock = threading.Lock()
        self.paused = False
        self.pause_since = 0.0
        self.pause_acc = 0.0       # 지금까지 일시정지로 쉰 총 시간(초) - 속도 측정에서 뺌
        self.n_started = self.n_finished = self.n_ok = 0
        self.workers = 0
        self.job_pct = {}          # 작업별 진행률 (전체 진행 막대 계산용)
        self.sched = []            # 한 번만 하는 예약 [{at, act, guid, done}]
        self.favs = []             # 즐겨찾기 예약 (요일 반복) [{time "08:30", act, guid, days [0..6], on, next}]
        self._off_win = None       # 컴퓨터 끄기 카운트다운 창
        self.run_args = None       # 지금 인코딩의 (enc, q, preset, auto_del, hmax) - 작업자 추가용
        self.par_target = 1        # 동시 작업 개수 (작업자 스레드가 읽음)
        self.stop_flag = False
        self.busy = False          # 스캔 중
        self._scan_wait = []       # 스캔 중에 더 넣은 것 (지금 스캔이 끝나면 이어서)
        self._range = None         # Shift 범위 선택 (기준 행, 끝 행, 그때 선택된 행들)
        self.encoding = False      # 인코딩 중 (이때도 파일 추가/대기 항목 삭제 가능)
        self.queue = []            # 대기열: 작업 목록 [[iid, ...], ...] (합치기는 iid 여러 개). 접근은 qlock 으로
        self.qlock = threading.Lock()
        self.worker_alive = False
        self.cur_job = []          # 지금 인코딩 중인 iid 들
        self.sort_rev = {}
        self._sum_pending = False
        self._remote_srv = None
        self.remote_urls = []
        self._ui()
        self._load_settings()
        self._apply_remote_state()
        self._upd_cfg_summary()
        self._upd_sched_label()
        self.sched_summary()
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.after(100, self._pump)
        self.after(1000, self._sched_tick)

    def _on_close(self):
        if self._remote_srv is not None:
            self._remote_srv.stop()
            self._remote_srv = None
        self.destroy()

    def run_on_ui(self, fn, timeout=8.0):
        """다른 스레드(원격 웹 요청 등)에서 안전하게 Tkinter 메인 스레드 함수를 실행하고 결과를 받는다."""
        if threading.current_thread() is threading.main_thread():
            return fn()
        ev = threading.Event()
        box = {}

        def _work():
            try:
                box["val"] = fn()
            except Exception as ex:
                box["err"] = ex
            finally:
                ev.set()

        self.after(0, _work)
        if not ev.wait(timeout):
            raise TimeoutError("UI 응답 시간 초과")
        if "err" in box:
            raise box["err"]
        return box.get("val")

    def _apply_remote_state(self):
        if remote_web is None:
            self.remote_urls = []
            return
        if self.remote_enabled.get():
            if self._remote_srv is None:
                try:
                    self._remote_srv = remote_web.RemoteWebServer(self._make_remote_bridge(), port=self.remote_port)
                    self._remote_srv.start()
                    self.remote_urls = list(self._remote_srv.urls)
                except OSError as ex:
                    self._remote_srv = None
                    self.remote_urls = []
                    self.msg.config(text=f"원격 웹 시작 실패 (포트 {self.remote_port}): {ex}")
        else:
            if self._remote_srv is not None:
                self._remote_srv.stop()
                self._remote_srv = None
            self.remote_urls = []
        self._upd_sched_label()

    def _make_remote_bridge(self):
        app = self

        class _Bridge:
            def get_state(self):
                def _collect():
                    items = []
                    for iid in app.tree.get_children():
                        it = app.items[iid]
                        i = it["info"]
                        ov = out_view(it)
                        ratio = ""
                        if it.get("bad"):
                            ratio = "⚠ 잘못됨"
                        elif ov:
                            ratio = f"-{100 - ov[0] / ov[1] * 100:.0f}%" if ov[0] < ov[1] else f"+{ov[0] / ov[1] * 100 - 100:.0f}%"
                        items.append({
                            "iid": iid, "label": it["label"], "dur": fmt_len(i["duration"]),
                            "codec": i["codec"], "res": i["res"], "size": fmt_size(i["size"]),
                            "outsize": fmt_size(ov[0]) if ov else "", "ratio": ratio,
                            "status": it["status"], "checked": bool(it["checked"]),
                            "merge": int(it.get("merge") or 0), "bad": bool(it.get("bad")),
                        })
                    favs = [{
                        "time": f["time"], "act": f["act"], "on": bool(f.get("on")),
                        "days_text": app._days_text(f.get("days")),
                        "next_text": fmt_when(datetime.datetime.fromtimestamp(f["next"])) if f.get("on") and f.get("next") else "",
                    } for f in app.favs]
                    sched = [{
                        "when": fmt_when(datetime.datetime.fromtimestamp(e["at"])),
                        "act": e["act"],
                        "state": "놓침" if e.get("missed") else ("완료" if e.get("done") else "대기"),
                    } for e in app.sched]
                    return {
                        "encoding": bool(app.encoding), "paused": bool(app.paused), "busy": bool(app.busy),
                        "progress": float(app.pb["value"]), "msg": app.msg.cget("text"),
                        "eta": app.current_eta(),
                        "settings": {
                            "enc": app.enc.get(), "q": app.qual.get(), "res": app.res.get(),
                            "preset": app.preset.get(), "par": app.par.get(),
                            "merge_mode": app.merge_mode.get(), "auto_del": bool(app.auto_del.get()),
                        },
                        "encoders": {k: v[0] for k, v in ENCODERS.items()},
                        "merge_modes": dict(MERGE_MODES),
                        "res_options": list(RES_OPTIONS),
                        "presets": list(PRESETS),
                        "items": items,
                        "schedule": {"off_after": bool(app.off_after.get()), "favs": favs,
                                     "sched": sched, "acts": app._acts()},
                    }
                return app.run_on_ui(_collect)

            def scan(self, path):
                def _do():
                    p = (path or "").strip()
                    if not p or not os.path.isdir(p):
                        return {"ok": False, "error": "유효한 폴더 경로가 아닙니다"}
                    if app.busy:
                        return {"ok": False, "error": "이미 스캔 중입니다"}
                    app._scan([p], True)
                    return {"ok": True}
                return app.run_on_ui(_do)

            def toggle(self, body):
                def _do():
                    act = body.get("action")
                    if act == "all":
                        app.set_all(True)
                    elif act == "none":
                        app.set_all(False)
                    elif act == "non_hevc":
                        app.select_non_hevc()
                    elif act == "not_encoded":
                        app.select_not_encoded()
                    elif act == "clear":
                        app.clear()
                    elif body.get("iid") in app.items:
                        iid = body["iid"]
                        it = app.items[iid]
                        if app.encoding:
                            if iid not in app.cur_job:
                                it["checked"] = not it["checked"]
                                if it["checked"]:
                                    app._enqueue([iid])
                                else:
                                    app._dequeue(iid)
                                app.refresh(iid)
                        elif not app.busy:
                            it["checked"] = not it["checked"]
                            app.refresh(iid)
                    return {"ok": True}
                return app.run_on_ui(_do)

            def merge_group(self, iid):
                def _do():
                    if app.busy or app.encoding or iid not in app.items:
                        return {"ok": False}
                    it = app.items[iid]
                    top = max((x.get("merge") or 0 for k, x in app.items.items() if k != iid), default=0)
                    nxt = (it.get("merge") or 0) + 1
                    it["merge"] = nxt if nxt <= top + 1 else 0
                    if it["merge"]:
                        it["checked"] = True
                    app.refresh(iid)
                    return {"ok": True}
                return app.run_on_ui(_do)

            def update_settings(self, body):
                def _do():
                    if body.get("enc") in ENCODERS:
                        changed = body["enc"] != app.enc.get()
                        app.enc.set(body["enc"])
                        if changed and body.get("enc_changed"):
                            app.on_enc()
                    if "q" in body and not (body.get("enc_changed")):
                        try:
                            q = int(body["q"])
                            if 16 <= q <= 34:
                                app.qual.set(q)
                        except (TypeError, ValueError):
                            pass
                    if body.get("res") in RES_SHORT:
                        app.res.set(body["res"])
                    if body.get("preset") in PRESETS:
                        app.preset.set(body["preset"])
                    if body.get("par") in (1, 2):
                        app.par.set(body["par"])
                    if body.get("merge_mode") in MERGE_MODES:
                        app.merge_mode.set(body["merge_mode"])
                    if "auto_del" in body:
                        app.auto_del.set(bool(body["auto_del"]))
                    app._save_settings()
                    return {"ok": True}
                return app.run_on_ui(_do)

            def control(self, action):
                def _do():
                    if action == "start":
                        if app.encoding or app.busy:
                            return {"ok": False, "error": "이미 작업 중입니다"}
                        app.start(auto=True)
                    elif action == "pause":
                        if app.encoding:
                            app._set_pause(True)
                    elif action == "resume":
                        if app.encoding:
                            app._set_pause(False)
                    elif action == "stop":
                        if app.encoding:
                            app.stop()
                    return {"ok": True}
                return app.run_on_ui(_do)

            def schedule_action(self, body):
                def _do():
                    act = body.get("action")
                    if act == "toggle_off_after":
                        app.off_after.set(not app.off_after.get())
                        app._upd_sched_label()
                    elif act == "toggle_fav":
                        idx = int(body.get("index", -1))
                        if 0 <= idx < len(app.favs):
                            f = app.favs[idx]
                            f["on"] = not f.get("on")
                            f["next"] = app._fav_next(f) if f["on"] else None
                            app._save_settings()
                            app._upd_sched_label()
                    elif act == "add_one":
                        hm = parse_clock(str(body.get("time", "")))
                        if not hm:
                            return {"ok": False, "error": "시각 형식이 맞지 않습니다 (예: 20:00)"}
                        dt = next_clock(*hm)
                        acts = app._acts()
                        a = body.get("act") if body.get("act") in acts else ACT_START
                        app.sched.append({"at": dt.timestamp(), "act": a,
                                          "guid": getattr(app, "_plan_guid", {}).get(a), "done": False})
                        app.sched.sort(key=lambda e: e["at"])
                        app._upd_sched_label()
                    elif act == "del_one":
                        idx = int(body.get("index", -1))
                        if 0 <= idx < len(app.sched):
                            del app.sched[idx]
                            app._upd_sched_label()
                    w = getattr(app, "_sched_win", None)
                    if w and w.winfo_exists() and hasattr(app, "_sched_redraw"):
                        app._sched_redraw()
                    return {"ok": True}
                return app.run_on_ui(_do)

        return _Bridge()

    # ---------- UI (포켓 시간표 · Timetable Rack) ----------
    def _big_fonts(self):
        """글자·줄 높이·버튼을 크게 (원격으로 폰에서 눌러도 잘 맞도록) + 포켓 시간표 테마."""
        import tkinter.font as tkfont
        for n in ("TkDefaultFont", "TkTextFont", "TkHeadingFont", "TkMenuFont", "TkCaptionFont", "TkSmallCaptionFont"):
            try:
                tkfont.nametofont(n).configure(size=UI_FONT)
            except tk.TclError:
                pass
        lh = tkfont.nametofont("TkDefaultFont").metrics("linespace")
        self.row_h = int(lh * 2.1)
        self.configure(bg=THEME["ivory"])
        st = ttk.Style(self)
        try:
            st.theme_use("clam")
        except tk.TclError:
            pass
        st.configure(".", font=("", UI_FONT), background=THEME["ivory"], foreground=THEME["ink"])
        st.configure("TFrame", background=THEME["ivory"])
        st.configure("TLabelframe", background=THEME["ivory"], bordercolor=THEME["ivory_line"])
        st.configure("TLabelframe.Label", background=THEME["ivory"], foreground=THEME["ink"], font=("", UI_FONT, "bold"))
        st.configure("TLabel", background=THEME["ivory"], foreground=THEME["ink"])
        st.configure("TCheckbutton", background=THEME["ivory"], foreground=THEME["ink"], padding=(4, 6))
        st.configure("TRadiobutton", background=THEME["ivory"], foreground=THEME["ink"], padding=(4, 6))
        st.configure("TButton", padding=(11, 6), background="#e5decb", foreground=THEME["ink"],
                     bordercolor="#c2b9a5", lightcolor="#e5decb", darkcolor="#c2b9a5", relief="flat", borderwidth=1)
        st.map("TButton", background=[("active", "#d8ceb6"), ("disabled", "#ece6d8")],
               foreground=[("disabled", "#9a9486")])
        st.configure("Go.TButton", padding=(18, 9), background=THEME["vermilion"], foreground="#ffffff",
                     bordercolor=THEME["vermilion"], font=("", UI_FONT + 1, "bold"))
        st.map("Go.TButton", background=[("active", THEME["vermilion_hi"]), ("disabled", "#8d5b4d")],
               foreground=[("disabled", "#e5dbd8")])
        st.configure("Treeview", rowheight=self.row_h, background=THEME["ivory"], fieldbackground=THEME["ivory"],
                     foreground=THEME["ink"], bordercolor=THEME["ivory_line"], relief="flat")
        st.configure("Treeview.Heading", padding=(6, 9), background=THEME["ivory_strip"], foreground=THEME["ink"],
                     font=("", UI_FONT, "bold"), relief="flat", bordercolor=THEME["ink"])
        st.map("Treeview.Heading", background=[("active", THEME["ivory_sel"])])
        st.map("Treeview",
               background=[("selected", THEME["slate"])],
               foreground=[("selected", THEME["ivory"])])
        st.configure("Rack.Horizontal.TProgressbar", troughcolor="#364048", background=THEME["green"],
                     bordercolor="#364048", lightcolor=THEME["green"], darkcolor=THEME["green"], thickness=10)
        self.option_add("*TCombobox*Listbox.font", "TkDefaultFont")
        self.option_add("*TCombobox*Listbox.background", THEME["ivory"])
        self.option_add("*TCombobox*Listbox.foreground", THEME["ink"])

    def _slate_btn(self, parent, text, cmd, accent=False, state="normal"):
        bg = THEME["vermilion"] if accent else THEME["slate_btn"]
        abg = THEME["vermilion_hi"] if accent else THEME["slate_hover"]
        fg = "#ffffff" if accent else THEME["ivory"]
        b = tk.Button(parent, text=text, command=cmd, bg=bg, fg=fg, activebackground=abg, activeforeground=fg,
                      disabledforeground="#778087", relief="flat", bd=0, highlightthickness=1,
                      highlightbackground=THEME["vermilion"] if accent else THEME["slate_line"],
                      padx=16 if accent else 12, pady=7 if accent else 6, cursor="hand2",
                      font=("", UI_FONT + (1 if accent else 0), "bold"), state=state)
        return b

    def _strip_btn(self, parent, text, cmd):
        return tk.Button(parent, text=text, command=cmd, bg=THEME["ivory"], fg=THEME["ink"],
                         activebackground=THEME["ivory_sel"], activeforeground=THEME["ink"],
                         relief="flat", bd=0, highlightthickness=1, highlightbackground="#c2b9a5",
                         padx=11, pady=5, cursor="hand2", font=("", UI_FONT, "bold"))

    def _popup_menu(self, widget, entries):
        m = tk.Menu(self, tearoff=0, bg=THEME["ivory"], fg=THEME["ink"],
                    activebackground=THEME["slate"], activeforeground=THEME["ivory"])
        for item in entries:
            if item is None:
                m.add_separator()
            else:
                m.add_command(label=item[0], command=item[1])
        x = widget.winfo_rootx()
        y = widget.winfo_rooty() + widget.winfo_height()
        m.tk_popup(x, y)

    def _ui(self):
        # 설정 변수 (설정 팝업·원격 웹과 공유)
        self.off_after = tk.BooleanVar(value=False)
        self.enc = tk.StringVar(value="cpu")
        self.qual = tk.IntVar(value=23)
        self.res = tk.StringVar(value=RES_OPTIONS[0])
        self.preset = tk.StringVar(value="medium")
        self.par = tk.IntVar(value=1)
        self.merge_mode = tk.StringVar(value="keep_res")
        self.auto_del = tk.BooleanVar(value=True)
        self.remote_enabled = tk.BooleanVar(value=True)
        self.remote_port = 8780
        self.par.trace_add("write", lambda *a: self.on_par())
        for v in (self.enc, self.qual, self.res, self.preset, self.par, self.merge_mode, self.auto_del):
            v.trace_add("write", lambda *a: (self._upd_cfg_summary(), self.sched_summary()))

        # ---- 1행: 어두운 슬레이트 헤더 + 반전 예상 완료 시각 플레이트 + 핵심 실행 버튼 ----
        head = tk.Frame(self, bg=THEME["slate"], padx=16, pady=12)
        head.pack(fill="x")
        tk.Label(head, text="JY_Encoder", bg=THEME["slate"], fg=THEME["ivory"],
                 font=("", UI_FONT + 6, "bold")).pack(side="left", padx=(0, 14))
        self.eta_plate = tk.Label(head, text="선택 없음", bg=THEME["ivory"], fg=THEME["ink"],
                                  font=("", UI_FONT + 3, "bold"), padx=14, pady=5)
        self.eta_plate.pack(side="left", padx=(0, 14))
        self.sumlbl = tk.Label(head, text="폴더를 스캔하거나 파일을 추가하세요.", bg=THEME["slate"],
                               fg=THEME["slate_muted"], font=("", UI_FONT))
        self.sumlbl.pack(side="left")
        self.btn_go = self._slate_btn(head, "인코딩 시작", self.start, accent=True)
        self.btn_go.pack(side="right", padx=(8, 0))
        self._slate_btn(head, "설정", self.open_settings).pack(side="right", padx=4)
        self._slate_btn(head, "예약", self.open_schedule).pack(side="right", padx=4)
        tk.Frame(self, bg=THEME["vermilion"], height=3).pack(fill="x")

        # ---- 2행: 아이보리 압축 도구 띠 (선택▾ / 정리▾ / 현재 설정 요약 / 따로 설정 토글) ----
        strip = tk.Frame(self, bg=THEME["ivory_strip"], padx=14, pady=8)
        strip.pack(fill="x")
        self._strip_btn(strip, "폴더", self.add_folder).pack(side="left", padx=(0, 6))
        self._strip_btn(strip, "파일", self.add_files).pack(side="left", padx=(0, 6))
        self._strip_btn(strip, "비우기", self.clear).pack(side="left", padx=(0, 10))
        btn_sel = self._strip_btn(strip, "선택 ▾", lambda: self._popup_menu(btn_sel, [
            ("전체 선택", lambda: self.set_all(True)),
            ("전체 해제", lambda: self.set_all(False)),
            None,
            ("H.265 아닌 것만", self.select_non_hevc),
            ("인코딩 안 한 것만", self.select_not_encoded),
        ]))
        btn_sel.pack(side="left", padx=(0, 6))
        btn_clean = self._strip_btn(strip, "정리 ▾", lambda: self._popup_menu(btn_clean, [
            ("줄어든 원본 삭제 (휴지통)", self.delete_originals),
            ("잘못된 인코딩 결과 삭제", self.delete_bad),
        ]))
        btn_clean.pack(side="left", padx=(0, 6))

        self.ov_open = False
        self.btn_ov_toggle = self._strip_btn(strip, "▸ 따로 설정", self._toggle_ov_panel)
        self.btn_ov_toggle.pack(side="right")
        self.cfg_lbl = tk.Button(strip, text="", command=self.open_settings, bg=THEME["ivory_strip"],
                                 fg=THEME["ink"], activebackground=THEME["ivory_sel"], activeforeground=THEME["ink"],
                                 relief="flat", bd=0, padx=10, pady=4, cursor="hand2", font=("", UI_FONT, "bold"))
        self.cfg_lbl.pack(side="right", padx=(0, 8))
        tk.Frame(self, bg=THEME["ink"], height=1).pack(fill="x")

        # ---- 접히는 패널: 줄마다 따로 설정 (평소 숨김) ----
        self.ov_panel = tk.Frame(self, bg=THEME["ivory_sel"], padx=14, pady=8)
        KEEP = "위 설정 따름"
        self.ov_res = tk.StringVar(value=KEEP)
        self.ov_q = tk.StringVar(value=KEEP)
        self.ov_pre = tk.StringVar(value=KEEP)
        tk.Label(self.ov_panel, text="줄마다 따로:", bg=THEME["ivory_sel"], fg=THEME["ink"],
                 font=("", UI_FONT, "bold")).pack(side="left", padx=(0, 8))
        tk.Label(self.ov_panel, text="해상도", bg=THEME["ivory_sel"], fg=THEME["ink"]).pack(side="left")
        ttk.Combobox(self.ov_panel, textvariable=self.ov_res, values=[KEEP] + list(RES_OPTIONS), width=11,
                     state="readonly").pack(side="left", padx=(4, 10))
        tk.Label(self.ov_panel, text="품질", bg=THEME["ivory_sel"], fg=THEME["ink"]).pack(side="left")
        ttk.Combobox(self.ov_panel, textvariable=self.ov_q, values=[KEEP] + [str(k) for k in range(16, 35)], width=10,
                     state="readonly").pack(side="left", padx=(4, 10))
        tk.Label(self.ov_panel, text="속도", bg=THEME["ivory_sel"], fg=THEME["ink"]).pack(side="left")
        ttk.Combobox(self.ov_panel, textvariable=self.ov_pre, values=[KEEP] + list(PRESETS), width=10,
                     state="readonly").pack(side="left", padx=(4, 12))
        self._strip_btn(self.ov_panel, "선택한 줄 적용", lambda: self.apply_ov(False)).pack(side="left", padx=4)
        self._strip_btn(self.ov_panel, "체크한 줄 적용", lambda: self.apply_ov(True)).pack(side="left", padx=4)
        self._strip_btn(self.ov_panel, "모두 지우기", self.clear_ov).pack(side="left", padx=4)
        self._ov_keep = KEEP

        # ---- 하단: 슬레이트 진행·제어 바 (목록보다 먼저 pack 해야 창 축소 시 안 잘림) ----
        bottom = tk.Frame(self, bg=THEME["slate"], padx=16, pady=10)
        bottom.pack(side="bottom", fill="x")
        self.pb = ttk.Progressbar(bottom, maximum=100, style="Rack.Horizontal.TProgressbar")
        self.pb.pack(fill="x", pady=(0, 8))
        row = tk.Frame(bottom, bg=THEME["slate"])
        row.pack(fill="x")
        self.msg = tk.Label(row, text="폴더를 스캔하거나 파일을 추가하세요.", bg=THEME["slate"],
                            fg=THEME["ivory"], font=("", UI_FONT))
        self.msg.pack(side="left")
        self.sdlbl = tk.Label(row, text="", bg=THEME["slate"], fg="#f5b895", font=("", UI_FONT, "bold"))
        self.sdlbl.pack(side="left", padx=16)
        self.btn_stop = self._slate_btn(row, "중지", self.stop, state="disabled")
        self.btn_stop.pack(side="right")
        self.btn_pause = self._slate_btn(row, "일시정지", self.toggle_pause, state="disabled")
        self.btn_pause.pack(side="right", padx=6)
        self.btn_rm_pending = self._slate_btn(row, "대기 제거", self.remove_pending, state="disabled")
        self.btn_rm_pending.pack(side="right", padx=6)

        # ---- 가운데: 넓은 아이보리 파일 표 ----
        self.table_wrap = tk.Frame(self, bg=THEME["ivory"], padx=12, pady=6)
        self.table_wrap.pack(fill="both", expand=True)
        cols = ("sel", "merge", "name", "dur", "mtime", "codec", "bitrate", "res", "size", "outsize", "ratio", "status")
        heads = ("선택", "합침", "파일 (폴더)", "재생시간", "수정한 날짜", "코덱", "비트레이트", "해상도", "원본", "결과", "감소", "상태")
        widths = (56, 62, 360, 92, 136, 66, 98, 170, 92, 92, 82, 260)
        self.tree = ttk.Treeview(self.table_wrap, columns=cols, show="headings", selectmode="extended")
        for c, h, w in zip(cols, heads, widths):
            self.tree.heading(c, text=h, command=lambda c=c: self.sort_by(c))
            self.tree.column(c, width=w, anchor="w" if c in ("name", "status") else "center",
                             stretch=(c == "name"))
        self.tree.tag_configure("checked", background=THEME["ivory_sel"])
        self.tree.tag_configure("done", foreground=THEME["green"])
        self.tree.tag_configure("bad", foreground=THEME["vermilion"])
        sb = ttk.Scrollbar(self.table_wrap, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="left", fill="y")
        self.tree.bind("<Button-1>", self.on_click)
        self.tree.bind("<Double-1>", lambda e: "break")
        self.tree.bind("<Delete>", lambda e: self.remove_selected())
        self.tree.bind("<Button-3>", self.on_rclick)
        for k in ("Up", "Down", "Home", "End", "Prior", "Next"):
            self.tree.bind(f"<Shift-{k}>", lambda e, k=k: self._key_move(k, True))
        for k in ("Home", "End"):
            self.tree.bind(f"<{k}>", lambda e, k=k: self._key_move(k, False))
        self.bind("<Control-KeyPress>", self._on_ctrl_key)
        self._init_drop()

    # ---- 목록: 범위 선택 · 끌어다 넣기 · 붙여넣기
    def _extend_to(self, iid):
        """기준 행부터 iid 까지 선택 (Shift). 바로 앞도 Shift 선택이었으면 그 기준 행을 그대로 쓴다."""
        order = list(self.tree.get_children())
        cur = self.tree.focus()
        r = self._range
        if r and r[1] == cur and r[0] in order and set(self.tree.selection()) == r[2]:
            anchor = r[0]
        else:
            anchor = cur if cur in order else iid
        a, b = sorted((order.index(anchor), order.index(iid)))
        rows = order[a:b + 1]
        self.tree.selection_set(rows)
        self.tree.focus(iid)
        self.tree.see(iid)
        self._range = (anchor, iid, set(rows))

    def _key_move(self, key, extend):
        order = list(self.tree.get_children())
        if not order:
            return "break"
        cur = self.tree.focus()
        if cur not in order:
            cur = order[0]
            self.tree.focus(cur)
        page = max(1, self.tree.winfo_height() // self.row_h - 2)
        n = order.index(cur)
        n = {"Up": n - 1, "Down": n + 1, "Prior": n - page, "Next": n + page, "Home": 0, "End": len(order) - 1}[key]
        iid = order[max(0, min(len(order) - 1, n))]
        if extend:
            self._extend_to(iid)
        else:
            self.tree.selection_set(iid)
            self.tree.focus(iid)
            self.tree.see(iid)
        return "break"

    def select_all_rows(self):
        self.tree.selection_set(self.tree.get_children())

    def _on_ctrl_key(self, e):
        # 글자 대신 키 번호로 본다 (한글 입력 상태·Caps Lock 에서도 되게)
        if e.keycode == 0x56:  # V
            fs = clipboard_files()
            if fs:
                self.add_paths(fs)
            else:
                self.msg.config(text="붙여넣을 파일이 없습니다 (탐색기에서 파일이나 폴더를 복사한 뒤 Ctrl+V)")
            return "break"
        if e.keycode == 0x41:  # A
            self.tree.focus_set()
            self.select_all_rows()
            return "break"

    def _init_drop(self):
        """창 어디에나 탐색기에서 파일·폴더를 끌어다 놓을 수 있게 한다."""
        self.drop_ready = False
        if TkinterDnD is None:
            return
        try:
            TkinterDnD._require(self)
            self.tk.call("tkdnd::drop_target", "register", ".", ("DND_Files",))
            self.tk.call("bind", ".", "<<Drop>>", self.register(self.on_drop) + " %D")
            self.drop_ready = True
        except Exception:
            pass

    def on_drop(self, data):
        paths = list(self.tk.splitlist(data))
        # 놓기 처리 안에서 바로 오래 걸리는 일을 하면 탐색기가 멈추므로 나중에 한다
        self.after(10, lambda: self.add_paths(paths))
        return "copy"

    def add_paths(self, paths):
        """끌어다 놓거나 붙여넣은 파일·폴더를 목록에 추가 (폴더는 하위 폴더까지, 영상이 아닌 파일은 뺌)."""
        good = [p for p in paths if os.path.isdir(p) or os.path.splitext(p)[1].lower() in VIDEO_EXT]
        if not good:
            self.msg.config(text="넣을 수 있는 영상 파일이나 폴더가 없습니다")
            return
        self._scan(good, None)

    def _toggle_ov_panel(self):
        self.ov_open = not self.ov_open
        if self.ov_open:
            self.ov_panel.pack(fill="x", before=self.table_wrap)
            self.btn_ov_toggle.config(text="▾ 따로 설정")
        else:
            self.ov_panel.pack_forget()
            self.btn_ov_toggle.config(text="▸ 따로 설정")

    def _upd_cfg_summary(self):
        if not hasattr(self, "cfg_lbl"):
            return
        enc_short = ENCODERS.get(self.enc.get(), ("CPU", 23))[0].split()[0]
        mm = MERGE_MODE_SHORT.get(self.merge_mode.get(), "원본유지·MKV")
        txt = f"{enc_short} · Q{self.qual.get()} · {self.res.get()} · {self.preset.get()} · 동시{self.par.get()} · 합침:{mm}"
        self.cfg_lbl.config(text=txt)

    def open_settings(self):
        """인코딩 설정 + 합치기 방식 + 폰 원격 웹 설정 팝업."""
        if getattr(self, "_cfg_win", None) and self._cfg_win.winfo_exists():
            self._cfg_win.lift()
            return
        w = self._cfg_win = tk.Toplevel(self)
        w.title("인코딩 설정")
        w.transient(self)
        w.configure(bg=THEME["ivory"])
        w.geometry("680x560")

        hdr = tk.Frame(w, bg=THEME["slate"], padx=18, pady=12)
        hdr.pack(fill="x")
        tk.Label(hdr, text="인코딩 · 합치기 · 원격 설정", bg=THEME["slate"], fg=THEME["ivory"],
                 font=("", UI_FONT + 3, "bold")).pack(side="left")
        tk.Frame(w, bg=THEME["vermilion"], height=3).pack(fill="x")

        body = tk.Frame(w, bg=THEME["ivory"], padx=20, pady=14)
        body.pack(fill="both", expand=True)

        def row(label):
            f = tk.Frame(body, bg=THEME["ivory"])
            f.pack(fill="x", pady=7)
            tk.Label(f, text=label, width=13, anchor="w", bg=THEME["ivory"], fg=THEME["ink"],
                     font=("", UI_FONT, "bold")).pack(side="left")
            return f

        # 인코더 드롭다운
        enc_labels = {k: v[0] for k, v in ENCODERS.items()}
        enc_rev = {v: k for k, v in enc_labels.items()}
        enc_disp = tk.StringVar(value=enc_labels.get(self.enc.get(), enc_labels["cpu"]))
        r_enc = row("인코더")
        cb_enc = ttk.Combobox(r_enc, textvariable=enc_disp, values=list(enc_labels.values()), width=26, state="readonly")
        cb_enc.pack(side="left")

        def on_enc_pick(*_):
            k = enc_rev.get(enc_disp.get())
            if k and k != self.enc.get():
                self.enc.set(k)
                self.on_enc()
                self._save_settings()
        cb_enc.bind("<<ComboboxSelected>>", on_enc_pick)

        # 품질 / 해상도
        r_q = row("품질 / 해상도")
        ttk.Combobox(r_q, textvariable=self.qual, values=list(range(16, 35)), width=5, state="readonly").pack(side="left")
        tk.Label(r_q, text=" (낮을수록 고화질)     해상도:", bg=THEME["ivory"], fg=THEME["muted"]).pack(side="left")
        ttk.Combobox(r_q, textvariable=self.res, values=list(RES_OPTIONS), width=8, state="readonly").pack(side="left", padx=6)

        # 속도 / 동시 작업
        r_p = row("속도 / 동시")
        ttk.Combobox(r_p, textvariable=self.preset, values=PRESETS, width=10, state="readonly").pack(side="left")
        tk.Label(r_p, text="     동시 작업:", bg=THEME["ivory"], fg=THEME["muted"]).pack(side="left")
        ttk.Combobox(r_p, textvariable=self.par, values=(1, 2), width=4, state="readonly").pack(side="left", padx=6)

        # 합치기 방식 3종
        mm_rev = {v: k for k, v in MERGE_MODES.items()}
        mm_disp = tk.StringVar(value=MERGE_MODES.get(self.merge_mode.get(), MERGE_MODES["keep_res"]))
        r_m = row("합치기 방식")
        cb_m = ttk.Combobox(r_m, textvariable=mm_disp, values=list(MERGE_MODES.values()), width=30, state="readonly")
        cb_m.pack(side="left")
        mm_desc = tk.Label(body, text=MERGE_MODE_DESC.get(self.merge_mode.get(), ""), bg=THEME["ivory"],
                           fg=THEME["green"], anchor="w", justify="left", wraplength=620, font=("", UI_FONT - 1))
        mm_desc.pack(fill="x", padx=(125, 0), pady=(0, 8))

        def on_mm_pick(*_):
            k = mm_rev.get(mm_disp.get())
            if k:
                self.merge_mode.set(k)
                mm_desc.config(text=MERGE_MODE_DESC.get(k, ""))
                self._save_settings()
        cb_m.bind("<<ComboboxSelected>>", on_mm_pick)

        ttk.Checkbutton(body, text="원본보다 커지면 결과 자동 삭제 (단순 합치기에는 적용 안 함)",
                        variable=self.auto_del, command=self._save_settings).pack(anchor="w", pady=(6, 10))

        # 폰 원격 웹 정보
        tk.Frame(body, bg=THEME["ivory_line"], height=1).pack(fill="x", pady=8)
        r_rem = row("폰 원격 웹")
        ttk.Checkbutton(r_rem, text=f"원격 웹 켜기 (포트 {self.remote_port})", variable=self.remote_enabled,
                        command=self._toggle_remote_server).pack(side="left")
        urls = getattr(self, "remote_urls", [])
        url_txt = "접속 주소: " + ("  /  ".join(urls) if urls else "꺼져 있음")
        self._cfg_url_lbl = tk.Label(body, text=url_txt, bg=THEME["ivory_strip"], fg=THEME["ink"],
                                     padx=10, pady=6, anchor="w")
        self._cfg_url_lbl.pack(fill="x", pady=(4, 10))

        ft = tk.Frame(w, bg=THEME["ivory_strip"], padx=18, pady=10)
        ft.pack(fill="x", side="bottom")
        self._slate_btn(ft, "닫기", lambda: (self._save_settings(), w.destroy()), accent=True).pack(side="right")

    def _toggle_remote_server(self):
        self._save_settings()
        if hasattr(self, "_apply_remote_state"):
            self._apply_remote_state()
        if getattr(self, "_cfg_url_lbl", None) and self._cfg_url_lbl.winfo_exists():
            urls = getattr(self, "remote_urls", [])
            self._cfg_url_lbl.config(text="접속 주소: " + ("  /  ".join(urls) if urls else "꺼져 있음"))

    def on_enc(self):
        self.qual.set(ENCODERS[self.enc.get()][1])

    def on_par(self):
        """동시 작업 개수 변경 - 인코딩 중이면 바로 반영 (늘리면 작업자 추가, 줄이면 지금 파일이 끝난 뒤 하나가 쉼)."""
        try:
            self.par_target = max(1, int(self.par.get()))
        except (tk.TclError, ValueError):
            return
        if self.encoding:
            self._spawn_workers()
        self.sched_summary()

    def apply_ov(self, checked):
        """'줄마다 따로 설정'의 세 값을 선택한 줄(또는 체크한 줄 전부)에 적용."""
        iids = ([i for i in self.tree.get_children() if self.items[i]["checked"]] if checked
                else list(self.tree.selection()))
        iids = [i for i in iids if i not in self.cur_job]
        if not iids:
            self.msg.config(text="적용할 줄이 없습니다 (" + ("체크한 줄이 없음" if checked else "목록에서 줄을 눌러 선택하세요") + ")")
            return
        k = self._ov_keep
        r, q, p = self.ov_res.get(), self.ov_q.get(), self.ov_pre.get()
        for iid in iids:
            it = self.items[iid]
            it["res_ov"] = None if r == k else r
            it["q_ov"] = None if q == k else int(q)
            it["pre_ov"] = None if p == k else p
            self.refresh(iid)
        self.msg.config(text=f"{len(iids)}줄에 따로 설정 적용")

    def clear_ov(self):
        n = 0
        for iid, it in self.items.items():
            if iid in self.cur_job or not (it.get("res_ov") or it.get("q_ov") or it.get("pre_ov")):
                continue
            it["res_ov"] = it["q_ov"] = it["pre_ov"] = None
            self.refresh(iid)
            n += 1
        self.msg.config(text=f"따로 설정 {n}줄 지움 (모두 위 기본값을 따름)")

    # ---------- 예상 시간 ----------
    def _speed_key(self):
        # 동시 2개일 때는 파일 하나당 속도가 따로 측정됨 (서로 나눠 쓰므로)
        return f"{self.enc.get()}|{self.preset.get()}" + ("|x2" if self.par.get() == 2 else "")

    def sched_summary(self):
        if not self._sum_pending:
            self._sum_pending = True
            self.after(200, self.update_summary)

    def current_eta(self):
        sel = [it for it in self.items.values() if it["checked"]]
        start_ts = None if self.encoding else next_start_schedule(self.sched, self.favs)
        return calc_eta(sel, self.speed.get(self._speed_key()), par=self.par.get(), start_ts=start_ts)

    def update_summary(self):
        """선택된(아직 안 끝난) 항목의 총 재생시간 / 예상 인코딩 시간 / 예상 완료 시각."""
        self._sum_pending = False
        eta = self.current_eta()
        self.sumlbl.config(text=eta["detail"])
        if hasattr(self, "eta_plate"):
            self.eta_plate.config(text=eta["headline"])

    # ---------- 설정 ----------
    def _load_settings(self):
        self.speed = {}
        self.bigger = {}
        self._old_linked = 0
        self.merges = {}  # 합친 결과 파일 경로 -> {members:[{path,size,mtime}], size, orig_size, orig_dur}
        try:
            with open(SETTINGS, encoding="utf-8") as f:
                s = json.load(f)
            self.bigger = s.get("bigger", {})
            self.merges = s.get("merges", {})
            self.auto_del.set(bool(s.get("auto_del", True)))
            self.speed = {k: float(v) for k, v in s.get("speed", {}).items()}
            if s.get("enc") in ENCODERS:
                self.enc.set(s["enc"])
            self.qual.set(int(s.get("q", ENCODERS[self.enc.get()][1])))
            if s.get("res") in RES_SHORT:
                self.res.set(s["res"])
            if s.get("preset") in PRESETS:
                self.preset.set(s["preset"])
            if s.get("par") in (1, 2):
                self.par.set(s["par"])
            if s.get("merge_mode") in MERGE_MODES:
                self.merge_mode.set(s["merge_mode"])
            if "remote_enabled" in s:
                self.remote_enabled.set(bool(s["remote_enabled"]))
            if isinstance(s.get("remote_port"), int) and 1024 <= s["remote_port"] <= 65535:
                self.remote_port = s["remote_port"]
            self.favs = [f for f in s.get("favs", []) if isinstance(f, dict) and parse_clock(f.get("time", ""))]
            for f in self.favs:
                f["next"] = self._fav_next(f) if f.get("on") else None
        except Exception:
            self.on_enc()

    def _save_settings(self):
        try:
            with open(SETTINGS, "w", encoding="utf-8") as f:
                json.dump({"enc": self.enc.get(), "q": self.qual.get(), "res": self.res.get(),
                           "preset": self.preset.get(), "par": self.par.get(),
                           "merge_mode": self.merge_mode.get(),
                           "remote_enabled": self.remote_enabled.get(), "remote_port": self.remote_port,
                           "speed": self.speed, "bigger": self.bigger, "merges": self.merges,
                           "auto_del": self.auto_del.get(),
                           "favs": [{k: v for k, v in x.items() if k != "next"} for x in self.favs]},
                          f, ensure_ascii=False)
        except Exception:
            pass

    # ---------- 목록 ----------
    def add_folder(self):
        d = filedialog.askdirectory(title="스캔할 폴더")
        if d:
            self._scan([d], True)

    def add_files(self):
        fs = filedialog.askopenfilenames(
            title="영상 파일", filetypes=[("영상", " ".join("*" + e for e in VIDEO_EXT)), ("전체", "*.*")])
        if fs:
            self._scan(list(fs), False)

    def _scan(self, paths, folders):
        """folders: True 폴더 / False 파일 / None 섞여 있음 (끌어다 놓기)"""
        if self.busy:  # 스캔 중에 더 넣은 것은 버리지 않고 이어서 한다
            self._scan_wait.append((paths, folders))
            self.msg.config(text="지금 스캔이 끝나면 이어서 추가합니다")
            return
        self.busy = True
        self._old_linked = 0
        self.msg.config(text="스캔 중...")

        def work():
            files = []
            roots = {}  # 파일 -> 이름을 줄여 보여 줄 기준 폴더
            for p in paths:
                if os.path.isdir(p) if folders is None else folders:
                    for root, _, names in os.walk(p):
                        for n in names:
                            if os.path.splitext(n)[1].lower() in VIDEO_EXT:
                                files.append(os.path.join(root, n))
                                roots[files[-1]] = p
                else:
                    files.append(p)
            merged_found = [os.path.normpath(f) for f in sorted(files)
                            if os.path.basename(f).startswith(PREFIX + "합침_")]
            known = {it["path"] for it in self.items.values()}
            # 결과 파일(h265_ 접두사)은 원본 행에 연결되므로 목록에서 뺀다
            files = [f for f in sorted(set(files)) if os.path.normpath(f) not in known
                     and not os.path.basename(f).startswith(PREFIX)]
            cache = load_cache()
            hits = 0
            for i, f in enumerate(files, 1):
                self.q.put(("scanmsg", f"스캔 중... {i}/{len(files)} (캐시 {hits})"))
                info, hit = cached_probe(f, cache)
                hits += hit
                if info:
                    # 결과 파일이 이미 있으면 그 길이도 읽어 둔다 (원본과 다르면 '잘못된 인코딩' 표시). 못 읽으면 -1
                    dst = self.out_path(f)
                    odur = None
                    if os.path.exists(dst):
                        oi, _ = cached_probe(dst, cache)
                        odur = oi["duration"] if oi else -1
                    self.q.put(("add", os.path.normpath(f), info, roots.get(f), odur))
            for mp in merged_found:  # 이전에 합쳐서 만든 결과: 원본과 짝지어 감소율/원본 삭제에 쓸 수 있게
                info, hit = cached_probe(mp, cache)
                if info:
                    self.q.put(("oldmerge", mp, info))
            save_cache(cache)
            self.q.put(("scandone", len(files)))

        threading.Thread(target=work, daemon=True).start()

    def _row_values(self, it):
        i = it["info"]
        ov = out_view(it)  # (결과 크기, 비교 기준 원본 크기)
        if it.get("bad"):
            ratio = "⚠ 잘못됨"
        elif ov:
            ratio = f"-{100 - ov[0] / ov[1] * 100:.0f}%" if ov[0] < ov[1] else f"+{ov[0] / ov[1] * 100 - 100:.0f}%"
        else:
            ratio = ""
        return ("●" if it["checked"] else "○", merge_badge(it.get("merge")), it["label"],
                fmt_len(i["duration"]), it.get("mtime", ""), i["codec"], fmt_rate(i["bitrate"]),
                i["res"] + "".join(t for t in (f" → {it['res_ov']}" if it.get("res_ov") else "",
                                              f" · 품질{it['q_ov']}" if it.get("q_ov") else "",
                                              f" · {it['pre_ov']}" if it.get("pre_ov") else "") if t),
                fmt_size(i["size"]), fmt_size(ov[0]) if ov else "", ratio, it["status"])

    def refresh(self, iid):
        it = self.items[iid]
        is_done = not it.get("bad") and (it["status"].startswith(("완료", "합침 완료", "단순 합침", "합쳐서 인코딩됨", "결과 있음")))
        tags = (("checked",) if it["checked"] else ()) + (("bad",) if it.get("bad") else (("done",) if is_done else ()))
        self.tree.item(iid, values=self._row_values(it), tags=tags)
        self.sched_summary()

    def _check_out(self, it, odur):
        """결과 파일 길이(odur, 못 읽으면 -1)를 원본과 비교해 잘못된 인코딩이면 it['bad'] 에 이유를 적는다."""
        it.pop("bad", None)
        if odur is None:
            return
        it["out"]["dur"] = odur
        src = it["info"]["duration"]
        if odur < 0:
            it["bad"] = "결과 파일을 읽을 수 없음 (손상)"
        elif src and abs(odur - src) > LEN_TOL:
            it["bad"] = f"길이 다름 (원본 {fmt_len(src)} / 결과 {fmt_len(odur)})"
        if it.get("bad"):
            it["status"] = "⚠ 잘못된 인코딩: " + it["bad"]

    def on_click(self, e):
        if self.tree.identify_region(e.x, e.y) != "cell":
            return
        col = self.tree.identify_column(e.x)
        iid = self.tree.identify_row(e.y)
        if iid and e.state & 0x0001:  # Shift+클릭: 어느 칸이든 범위 선택 (체크는 안 바꿈)
            self.tree.focus_set()
            self._extend_to(iid)
            return "break"
        if e.state & 0x0004:  # Ctrl+클릭: 어느 칸이든 한 줄씩 더하기/빼기 (기본 동작)
            return
        if col in ("#1", "#2"):
            if iid:  # 이어서 Shift 선택이나 Delete 가 되게 이 줄을 기준으로 잡는다
                self.tree.focus_set()
                self.tree.focus(iid)
                if iid not in self.tree.selection():
                    self.tree.selection_set(iid)
            if iid and self.encoding:
                # 인코딩 중에는 체크로 대기열에 넣고 빼는 것만 가능 (진행 중인 항목/합치기 표시는 변경 불가)
                it = self.items[iid]
                if col == "#1" and iid not in self.cur_job:
                    it["checked"] = not it["checked"]
                    if it["checked"]:
                        self._enqueue([iid])
                    else:
                        self._dequeue(iid)
                    self.refresh(iid)
            elif iid and not self.busy:
                it = self.items[iid]
                if col == "#1":
                    it["checked"] ^= True
                else:  # 합치기 번호 순환 (☐ → 1 → 2 → … → ☐). 번호가 같은 행끼리 하나로 합쳐짐
                    top = max((x.get("merge") or 0 for k, x in self.items.items() if k != iid), default=0)
                    nxt = (it.get("merge") or 0) + 1
                    it["merge"] = nxt if nxt <= top + 1 else 0
                    if it["merge"]:
                        it["checked"] = True
                self.refresh(iid)
            return "break"

    def on_rclick(self, e):
        iid = self.tree.identify_row(e.y)
        if iid and iid not in self.tree.selection():
            self.tree.selection_set(iid)
        m = tk.Menu(self, tearoff=0)
        it = self.items.get(iid) if iid else None
        plays = self.play_entries(iid) if it else []
        for text, p in plays:
            m.add_command(label=text, command=lambda p=p: self.play(p))
        if len(plays) > 1 and plays[1][0] == "인코딩된 것 실행":  # 원본과 결과를 나란히 비교
            jp = find_jyplayer()
            m.add_command(label="JYPlayer 로 나란히 비교" if jp else "JYPlayer 로 나란히 비교 (JYPlayer 가 설치돼 있지 않음)",
                          state="normal" if jp else "disabled",
                          command=lambda a=it["path"], b=plays[1][1]: open_side_by_side(a, b))
        if plays:
            m.add_separator()
        rm = tk.Menu(m, tearoff=0)
        cur = (it or {}).get("res_ov")
        rm.add_command(label=("● " if not cur else "    ") + f"위 설정 따름 (지금: {self.res.get()})", command=lambda: self.set_res_ov(None))
        for k in RES_OPTIONS:
            rm.add_command(label=("● " if cur == k else "    ") + ("원본 해상도 유지" if k == "원본" else k),
                           command=lambda k=k: self.set_res_ov(k))
        m.add_cascade(label="선택한 행만 해상도 따로" + (f" (지금: {cur})" if cur else ""), menu=rm)
        qm = tk.Menu(m, tearoff=0)
        curq = (it or {}).get("q_ov")
        qm.add_command(label=("● " if not curq else "    ") + f"위 설정 따름 (지금: {self.qual.get()})", command=lambda: self.set_ov("q_ov", None))
        for k in range(16, 35):
            qm.add_command(label=("● " if curq == k else "    ") + str(k), command=lambda k=k: self.set_ov("q_ov", k))
        m.add_cascade(label="선택한 행만 품질 따로" + (f" (지금: {curq})" if curq else ""), menu=qm)
        pm = tk.Menu(m, tearoff=0)
        curp = (it or {}).get("pre_ov")
        pm.add_command(label=("● " if not curp else "    ") + f"위 설정 따름 (지금: {self.preset.get()})", command=lambda: self.set_ov("pre_ov", None))
        for k in PRESETS:
            pm.add_command(label=("● " if curp == k else "    ") + k, command=lambda k=k: self.set_ov("pre_ov", k))
        m.add_cascade(label="선택한 행만 속도 따로" + (f" (지금: {curp})" if curp else ""), menu=pm)
        m.add_separator()
        m.add_command(label="선택한 행 체크", command=lambda: self.check_selected(True))
        m.add_command(label="선택한 행 체크 해제", command=lambda: self.check_selected(False))
        m.add_separator()
        m.add_command(label="선택한 행을 하나로 합치기 (새 묶음)", command=lambda: self.mark_merge(True))
        m.add_command(label="선택한 행 합치기 해제", command=lambda: self.mark_merge(False))
        m.add_command(label="위로 이동 (합치는 순서)", command=lambda: self.move_selected(-1))
        m.add_command(label="아래로 이동 (합치는 순서)", command=lambda: self.move_selected(1))
        m.add_separator()
        m.add_command(label="목록에서 제거", command=self.remove_selected)
        m.add_command(label="폴더 열기", command=self.open_folder)
        m.tk_popup(e.x_root, e.y_root)

    def play_entries(self, iid):
        """우클릭 메뉴의 실행 항목 [(글, 경로)]: 원본, 인코딩된 것, 합친 파일 (있는 것만)."""
        it = self.items[iid]
        res = [("원본 실행", it["path"])]
        for key, text in (("out", "인코딩된 것 실행"), ("mout", "합친 파일 실행")):
            p = (it.get(key) or {}).get("path")
            if p and os.path.exists(p):
                res.append((text, p))
        return res

    def play(self, path):
        """윈도우에 연결된 기본 프로그램으로 연다."""
        try:
            os.startfile(path)
        except OSError as e:
            messagebox.showerror("실행", f"파일을 열 수 없습니다.\n\n{path}\n\n{e.strerror or e}")

    def set_res_ov(self, k):
        self.set_ov("res_ov", k)

    def set_ov(self, key, k):
        """선택한 행만 해상도/품질/속도를 따로 지정 (None = 위쪽 설정을 따름). 합치기 묶음에는 적용 안 됨."""
        for iid in self.tree.selection():
            if iid in self.cur_job:
                continue
            self.items[iid][key] = k
            self.refresh(iid)

    def check_selected(self, v):
        self._bulk_check(lambda it: v, self.tree.selection())

    def mark_merge(self, v):
        if self.busy or self.encoding:
            return
        sel = set(self.tree.selection())
        new = max((x.get("merge") or 0 for k, x in self.items.items() if k not in sel), default=0) + 1
        for iid in sel:
            self.items[iid]["merge"] = new if v else 0
            if v:
                self.items[iid]["checked"] = True
            self.refresh(iid)

    def move_selected(self, delta):
        """선택한 행을 위/아래로 한 칸 이동 (합치기는 목록에 보이는 순서대로 이어 붙인다)."""
        if self.busy or self.encoding:
            return
        order = self.tree.get_children()
        sel = [i for i in order if i in self.tree.selection()]
        if not sel:
            return
        if delta < 0:
            if order[0] == sel[0]:
                return
        else:
            if order[-1] == sel[-1]:
                return
            sel.reverse()
        for iid in sel:
            self.tree.move(iid, "", self.tree.index(iid) + delta)

    def _enqueue(self, iids):
        """인코딩 중 대기열 맨 뒤에 추가 (작업자가 이미 끝나는 중이면 추가하지 않음 - 다시 시작을 눌러야 함)."""
        if not iids:
            return
        with self.qlock:
            if not self.worker_alive:
                return
            self.queue.append(list(iids))
        for i in iids:
            self.items[i]["status"] = "대기 중"
            self.refresh(i)
        self._spawn_workers()  # 쉬고 있는 칸이 있으면 바로 시작 (동시 작업)

    def _dequeue(self, iid):
        """대기열에서 항목을 뺀다. 이미 인코딩이 시작된 항목은 영향 없음."""
        with self.qlock:
            for job in self.queue:
                if iid in job:
                    job.remove(iid)
            self.queue[:] = [j for j in self.queue if j]
        it = self.items.get(iid)
        if it and it["status"] == "대기 중":
            it["status"] = ""

    def remove_pending(self):
        """인코딩 중 아직 시작하지 않은(대기 중인) 항목을 전부 목록에서 제거."""
        with self.qlock:
            ids = [i for job in self.queue for i in job]
        if not ids:
            self.msg.config(text="대기 중인 항목이 없습니다")
            return
        if not messagebox.askyesno("대기 항목 제거",
                                   f"아직 인코딩하지 않은 대기 항목 {len(ids)}개를 목록에서 제거합니다.\n"
                                   f"(파일은 지우지 않고 지금 인코딩 중인 것은 계속합니다)\n\n진행할까요?"):
            return
        for iid in ids:
            self._dequeue(iid)
            if iid in self.items and iid not in self.cur_job:
                self.items.pop(iid)
                self.tree.delete(iid)
        self.sched_summary()
        self.msg.config(text=f"대기 항목 {len(ids)}개 제거")

    def remove_selected(self):
        if self.busy:
            self.msg.config(text="스캔이 끝난 뒤에 제거할 수 있습니다")
            return
        skipped = 0
        for iid in self.tree.selection():
            if self.encoding and iid in self.cur_job:
                skipped += 1  # 지금 인코딩 중인 파일은 못 지움
                continue
            self._dequeue(iid)
            self.items.pop(iid, None)
            self.tree.delete(iid)
        if skipped:
            self.msg.config(text="인코딩 중인 항목은 제거할 수 없습니다 (중지 후 제거)")
        self.sched_summary()

    def open_folder(self):
        sel = self.tree.selection()
        if sel:
            subprocess.Popen(["explorer", "/select,", self.items[sel[0]]["path"]])

    def clear(self):
        if self.busy or self.encoding:
            return
        self.items.clear()
        self.tree.delete(*self.tree.get_children())
        self.pb["value"] = 0
        self.sched_summary()

    def _bulk_check(self, want, iids=None):
        """여러 줄을 한꺼번에 체크/해제. want(it) -> 체크할지. 인코딩 중에는 대기열에도 바로 반영한다."""
        every = iids is None
        skip = 0
        for iid in list(self.tree.get_children() if every else iids):
            it = self.items[iid]
            v = bool(want(it))
            if self.encoding:
                if v == it["checked"]:
                    continue
                # 진행 중인 것·합치기 묶음·이미 결과가 있는 것은 그대로 둔다. 전체 선택 때는 시작할 때의
                # 확인 창을 거치지 못하므로 H.265·예전에 커졌던 파일도 넣지 않는다 (줄을 골라 체크하면 됨)
                if (iid in self.cur_job or it.get("merge") or it.get("out") or it.get("mout")
                        or (v and every and (is_hevc(it) or it.get("bigger")))):
                    skip += 1
                    continue
                it["checked"] = v
                if v:
                    self._enqueue([iid])
                else:
                    self._dequeue(iid)
            else:
                it["checked"] = v
            self.refresh(iid)
        if self.encoding:
            with self.qlock:
                n = sum(len(j) for j in self.queue)
            self.msg.config(text=f"인코딩 중: 대기 {n}개로 바꿈"
                                 + (f" (진행 중·합치기·결과 있음·H.265 등 {skip}개는 그대로)" if skip else ""))

    def set_all(self, v):  # 전체 선택 = 말 그대로 전부 (H.265·예전에 커졌던 파일 포함. 시작할 때 따로 확인 창이 뜬다)
        self._bulk_check(lambda it: v)

    def select_non_hevc(self):
        """H.265 가 아니고 아직 결과가 없는 것만 체크 (예전에 커졌던 파일은 뺌)"""
        self._bulk_check(lambda it: not is_hevc(it) and not it.get("out") and not it.get("mout") and not it.get("bigger"))

    def select_not_encoded(self):
        """아직 인코딩 결과가 없는 항목만 체크 (결과가 있는 것은 해제). H.265 도 결과가 없으면 체크"""
        self._bulk_check(lambda it: not it.get("out") and not it.get("mout"))

    def apply_sort(self):
        """스캔이 끝나면 이름순 (다른 정렬은 열 제목을 눌러서)."""
        for n, iid in enumerate(sorted(self.items, key=lambda i: self.items[i]["label"].lower())):
            self.tree.move(iid, "", n)

    def sort_by(self, col):
        def key(iid):
            it = self.items[iid]
            i = it["info"]
            ov = out_view(it)
            return {"sel": it["checked"], "merge": it.get("merge") or 0, "name": it["label"].lower(),
                    "dur": i["duration"], "mtime": it.get("mtime_ts", 0), "codec": i["codec"], "bitrate": i["bitrate"],
                    "res": i["res"], "size": i["size"], "outsize": ov[0] if ov else 0,
                    "ratio": ov[0] / ov[1] if ov else 9, "status": it["status"]}[col]

        rev = self.sort_rev[col] = not self.sort_rev.get(col, True)
        for n, iid in enumerate(sorted(self.items, key=key, reverse=rev)):
            self.tree.move(iid, "", n)

    # ---------- 인코딩 ----------
    def out_path(self, src):
        d, name = os.path.split(src)
        base, ext = os.path.splitext(name)
        ext = ext if ext.lower() in (".mp4", ".mkv") else ".mkv"
        return os.path.join(d, PREFIX + base + ext)

    def merge_path(self, its, mode=None):
        if mode is None:
            mode = self.merge_mode.get() if hasattr(self, "merge_mode") else "keep_res"
        d, name = os.path.split(its[0]["path"])
        base, ext = os.path.splitext(name)
        ext = ext if ext.lower() in (".mp4", ".mkv") else ".mkv"
        if mode == "keep_res":
            return os.path.join(d, f"{PREFIX}합침_{base}_외{len(its) - 1}개.mkv")
        if mode == "copy":
            return os.path.join(d, f"합침_{base}_외{len(its) - 1}개{ext}")
        return os.path.join(d, f"{PREFIX}합침_{base}_외{len(its) - 1}개{ext}")

    def start(self, auto=False):
        """auto=True: 예약으로 시작할 때. 확인 창 없이 진행 (예전에 커졌던 파일만 뺌)."""
        if self.busy or self.encoding:
            return
        todo = [iid for iid in self.tree.get_children() if self.items[iid]["checked"]]
        if auto:
            todo = [i for i in todo if not self.items[i].get("bigger")]
        if not todo:
            if auto:
                self.msg.config(text="예약 시작: 선택된 파일이 없어 시작하지 못했습니다")
            else:
                messagebox.showinfo("인코딩", "선택된 파일이 없습니다.")
            return
        done = [] if auto else [iid for iid in todo if is_hevc(self.items[iid])]     # 이미 H.265 인 파일: 직접 체크했을 때만 확인
        if done:
            names = "\n".join(f"· {self.items[i]['label']}" for i in done[:8])
            more = f"\n… 외 {len(done) - 8}개" if len(done) > 8 else ""
            if not messagebox.askyesno("이미 H.265", f"체크한 {len(done)}개는 이미 H.265(hevc) 파일입니다.\n\n{names}{more}\n\n"
                                       "그래도 다시 인코딩할까요?\n(아니오 = 이 파일들은 빼고 진행)"):
                for i in done:
                    self.items[i]["checked"] = False
                    self.refresh(i)
                todo = [i for i in todo if i not in done]
                if not todo:
                    return
        warn = [] if auto else [iid for iid in todo if self.items[iid].get("bigger")]
        if warn:  # 예전에 인코딩했더니 원본보다 커졌던 파일이 체크돼 있으면 알려 준다
            lines = "\n".join(f"· {self.items[i]['label']}  —  {self._bigger_text(self.items[i]['bigger'])}"
                              for i in warn[:8])
            more = f"\n… 외 {len(warn) - 8}개" if len(warn) > 8 else ""
            ans = messagebox.askyesnocancel(
                "예전에 커졌던 파일",
                f"체크한 파일 중 {len(warn)}개는 예전에 인코딩했더니 원본보다 커져서 결과를 지운 적이 있습니다.\n\n"
                f"{lines}{more}\n\n예 = 그래도 전부 인코딩\n아니오 = 이 파일들만 빼고 진행\n취소 = 시작 안 함")
            if ans is None:
                return
            if ans is False:
                for i in warn:
                    self.items[i]["checked"] = False
                    self.refresh(i)
                todo = [i for i in todo if i not in warn]
                if not todo:
                    return
        # 작업 목록: 같은 합치기 번호의 항목(2개 이상)은 목록 순서대로 하나의 작업, 나머지는 각각 하나씩
        groups = {}
        for i in todo:
            g = self.items[i].get("merge") or 0
            if g:
                groups.setdefault(g, []).append(i)
        groups = {g: ids for g, ids in groups.items() if len(ids) >= 2}
        if groups and auto:
            jobs, placed = [], set()
            for i in todo:
                g = self.items[i].get("merge") or 0
                if g in groups:
                    if g not in placed:
                        jobs.append(groups[g])
                        placed.add(g)
                else:
                    jobs.append([i])
        elif groups:
            mmode = self.merge_mode.get()
            blocks = []
            for g, ids in sorted(groups.items()):
                its = [self.items[i] for i in ids]
                lines = "\n".join(f"   {n}. {it['label']}" for n, it in enumerate(its[:8], 1))
                more = f"\n   … 외 {len(its) - 8}개" if len(its) > 8 else ""
                warn = ""
                if mmode == "copy":
                    cw = check_copy_compat([(it["path"], it["info"]) for it in its])
                    if cw:
                        warn = "\n   ⚠ 단순 합치기 주의: " + " · ".join(cw) + "\n   (재생 중 깨지거나 소리가 어긋날 수 있습니다)"
                elif mmode == "max_res":
                    res = sorted({it["info"]["res"] for it in its})
                    if len(res) > 1:
                        best_res = max((it["info"]["res"] for it in its), key=pixels)
                        warn = f"\n   ※ 해상도가 다름 ({', '.join(res)}) → 가장 큰 {best_res} 기준, 남는 곳은 검은 여백"
                blocks.append(f"[묶음 {g}] {len(its)}개 → {os.path.basename(self.merge_path(its, mmode))}\n{lines}{more}{warn}")
            n_single = len(todo) - sum(len(v) for v in groups.values())
            if mmode == "copy":
                note = "(재인코딩 없이 그대로 이어 붙입니다 · 원본 자동 삭제/원본 정리 대상 제외)"
            elif mmode == "keep_res":
                note = "(각 영상 원래 해상도 그대로 인코딩 후 MKV 로 합칩니다 · JYPlayer 등 PC 플레이어용)"
            else:
                note = "(합치면 자막/챕터는 버려지고 음성은 AAC 로 다시 인코딩됩니다)"
            if not messagebox.askokcancel(
                    "합치기",
                    f"합치기 방식: {MERGE_MODES[mmode]}\n합치기 묶음 {len(groups)}개를 각각 파일 1개로 이어 붙입니다.\n\n"
                    + "\n\n".join(blocks) + f"\n\n나머지 {n_single}개는 각각 따로 인코딩합니다.\n{note}"):
                return
            jobs, placed = [], set()
            for i in todo:
                g = self.items[i].get("merge") or 0
                if g in groups:
                    if g not in placed:
                        jobs.append(groups[g])
                        placed.add(g)
                else:
                    jobs.append([i])
        else:
            jobs = [[i] for i in todo]
        self._save_settings()
        self.encoding = True
        self.stop_flag = False
        with self.qlock:
            self.queue = [list(j) for j in jobs]
            self.worker_alive = True
        for job in jobs:
            for i in job:
                self.items[i]["status"] = "대기 중"
                self.refresh(i)
        self.btn_go.config(state="disabled")
        self.btn_stop.config(state="normal")
        self.btn_pause.config(state="normal", text="일시정지")
        self.btn_rm_pending.config(state="normal")
        self.run_args = (self.enc.get(), self.qual.get(), self.preset.get(), self.auto_del.get(),
                         RES_SHORT.get(self.res.get(), 0), self.merge_mode.get())
        self.paused = False
        self.n_started = self.n_finished = self.n_ok = 0
        self.job_pct = {}
        self.cur_job = []
        self.workers = 0
        self.on_par()  # par_target 갱신 + 작업자 띄우기

    def _spawn_workers(self):
        """동시 작업 개수만큼 작업자를 띄운다. 인코딩 도중 개수를 늘리거나 파일을 추가했을 때도 불림
        (예전에는 시작할 때 정한 개수로 고정돼서, 1개로 시작한 뒤 파일을 추가하면 계속 1개씩만 돌았음)."""
        if not self.run_args:
            return
        with self.qlock:
            if not self.worker_alive and self.workers:
                return
            n = max(0, min(self.par_target - self.workers, len(self.queue)))
            self.workers += n
            if n:
                self.worker_alive = True
        for _ in range(n):
            threading.Thread(target=self._worker, args=self.run_args, daemon=True).start()

    def stop(self):
        self.stop_flag = True
        if self.paused:  # 멈춘 상태로는 kill 도 안 먹히는 경우가 있어 먼저 깨움
            self._set_pause(False)
        with self.plock:
            for p in list(self.procs):
                if p.poll() is None:
                    p.kill()

    # ---------- 일시정지 ----------
    def toggle_pause(self):
        if self.encoding:
            self._set_pause(not self.paused)

    def _set_pause(self, on):
        if on == self.paused:
            return
        with self.plock:
            self.paused = on
            for p in list(self.procs):
                if p.poll() is None:
                    suspend_proc(p, on)
        if on:
            self.pause_since = time.time()
        else:
            self.pause_acc += time.time() - self.pause_since
        self.btn_pause.config(text="재개" if on else "일시정지")
        self.msg.config(text="일시정지됨 (재개를 누르거나 예약된 시각에 이어 갑니다)" if on else "재개")

    def _worker(self, enc, qv, pre, auto_del, hmax=0, mmode="keep_res"):
        while True:
            while self.paused and not self.stop_flag:  # 일시정지 중에는 새 작업을 시작하지 않음
                time.sleep(0.3)
            with self.qlock:
                if self.stop_flag or not self.queue:
                    break
                if self.workers > self.par_target:  # 동시 작업 개수를 줄였으면 이 작업자는 쉼 (남은 작업자가 이어감)
                    self.workers -= 1
                    return
                iids = self.queue.pop(0)
                self.n_started += 1
                n = self.n_started
                total = n + len(self.queue)
                self.cur_job = self.cur_job + iids
            ok = self._do_job(iids, n, total, enc, qv, pre, auto_del, hmax, mmode)
            with self.qlock:
                self.cur_job = [i for i in self.cur_job if i not in iids]
                self.job_pct.pop(iids[0], None)
                self.n_finished += 1
                self.n_ok += 1 if ok else 0
            if self.stop_flag:
                break
        with self.qlock:
            self.workers -= 1
            last = self.workers == 0
            if last:
                self.worker_alive = False
        if last:
            self.cur_job = []
            self.q.put(("done", self.n_ok, self.n_started))

    def _run_ffmpeg(self, cmd, iids, merge, duration, base_sec=0.0):
        """ffmpeg 명령 하나를 실행하며 진행률을 보고한다. (rc, tail_lines) 반환."""
        tail = []
        proc = None
        try:
            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                    creationflags=NOWIN)
            with self.plock:
                self.procs.add(proc)
                if self.paused:
                    suspend_proc(proc, True)
            for raw in proc.stdout:
                line = raw.decode("utf-8", "replace").strip()
                if line.startswith("out_time_us=") and duration:
                    try:
                        pct = min(99, (base_sec + int(line[12:]) / 1e6) / duration * 100)
                    except ValueError:
                        continue
                    with self.qlock:
                        self.job_pct[iids[0]] = pct
                        cnt = self.n_finished + len(self.job_pct) + len(self.queue)
                        allp = (self.n_finished + sum(self.job_pct.values()) / 100) / max(1, cnt) * 100
                    self.q.put(("prog", iids, pct, allp, merge))
                elif "=" not in line or line.startswith(("Error", "[")):
                    tail.append(line)
                    tail = tail[-15:]
            rc = proc.wait()
        except Exception as e:
            rc, tail = -1, [str(e)]
        finally:
            if proc is not None:
                with self.plock:
                    self.procs.discard(proc)
        return rc, tail

    def _do_job(self, iids, n, total, enc, qv, pre, auto_del, hmax=0, mmode="keep_res"):
        """작업 하나(파일 1개 또는 합치기 묶음)를 인코딩. 성공(결과 유지)하면 True."""
        its = [self.items[i] for i in iids]
        merge = len(iids) > 1
        infos = [it["info"] for it in its]
        duration = sum(i["duration"] for i in infos)
        orig_size = sum(i["size"] for i in infos)

        def status(text):
            for i in iids:
                self.q.put(("status", i, text))

        if merge:
            dst = self.merge_path(its, mmode)
            name = f"합치기 {len(its)}개 → {os.path.basename(dst)}"
        else:
            dst = self.out_path(its[0]["path"])
            name = os.path.basename(its[0]["path"])
        status("합치는 중 0%" if merge else "인코딩 중 0%")
        self.q.put(("msg", f"[{n}/{total}] {name}"))
        if os.path.exists(dst):
            status("건너뜀 (결과 파일 있음)")
            return False
        part = dst + ".part" + os.path.splitext(dst)[1]
        is_copy = merge and mmode == "copy"
        temps = []
        tail = []
        ok = False
        t0 = time.time()
        pause0 = self.pause_acc
        try:
            if merge and mmode == "copy":
                lp = dst + ".part_list.txt"
                temps.append(lp)
                write_concat_list([it["path"] for it in its], lp)
                rc, tail = self._run_ffmpeg(build_copy_merge_cmd(lp, part), iids, True, duration)
            elif merge and mmode == "keep_res":
                any_audio = any(i.get("audio", True) for i in infos)
                any_ten = any(i.get("tenbit", False) for i in infos)
                segs = []
                done_sec = 0.0
                rc = 0
                for k, it in enumerate(its):
                    if self.stop_flag:
                        rc = -1
                        break
                    seg = f"{dst}.part_seg_{k}.mkv"
                    segs.append(seg)
                    temps.append(seg)
                    scmd = build_keep_res_seg_cmd(it["path"], seg, enc, qv, pre, it["info"],
                                                  any_audio, hmax, tenbit=any_ten)
                    rc, tail = self._run_ffmpeg(scmd, iids, True, duration, base_sec=done_sec)
                    if rc != 0 or self.stop_flag:
                        break
                    done_sec += it["info"].get("duration", 0)
                if rc == 0 and not self.stop_flag:
                    lp = dst + ".part_list.txt"
                    temps.append(lp)
                    write_concat_list(segs, lp)
                    rc, tail = self._run_ffmpeg(build_copy_merge_cmd(lp, part), iids, True, duration)
            elif merge:
                cmd = build_merge_cmd([(it["path"], it["info"]) for it in its], part, enc, qv, pre, hmax)
                rc, tail = self._run_ffmpeg(cmd, iids, True, duration)
            else:
                ov = its[0].get("res_ov")
                qv = its[0].get("q_ov") or qv
                pre = its[0].get("pre_ov") or pre
                cmd = build_cmd(its[0]["path"], part, enc, qv, pre, infos[0],
                                RES_SHORT[ov] if ov in RES_SHORT else hmax)
                rc, tail = self._run_ffmpeg(cmd, iids, False, duration)
        finally:
            for tp in temps:
                self._rm(tp)
        if self.stop_flag:
            self._rm(part)
            status("중지됨")
            return False
        if rc == 0 and os.path.exists(part):
            os.replace(part, dst)
            try:
                copy_times(its[0]["path"], dst)
            except Exception:
                pass
            el = time.time() - t0 - (self.pause_acc - pause0)  # 일시정지로 쉰 시간은 뺌
            if not is_copy and el > 3 and duration:  # 단순 합치기는 인코딩 속도 통계에 섞지 않음
                self.q.put(("speed", f"{enc}|{pre}" + ("|x2" if self.workers >= 2 else ""),
                            sum(i["duration"] * pixels(i["res"]) for i in infos) / el))
            new = os.path.getsize(dst)
            odur = None
            if not merge:  # 결과 길이 확인: 원본과 다르면 '잘못된 인코딩' (결과는 남겨 두고 '잘못된 인코딩 결과 삭제'로 정리)
                oi = probe(dst)
                odur = oi["duration"] if oi else -1
                src_d = infos[0]["duration"]
                if odur < 0 or (src_d and abs(odur - src_d) > LEN_TOL):
                    self.q.put(("out", iids[0], dst, odur))
                    return False
            if is_copy:
                self.q.put(("mout", iids, dst, new, orig_size, duration, True))
                status("단순 합침 완료")
                return True
            if new >= orig_size:  # 원본보다 커지면 인코딩 의미가 없음
                pct = new / orig_size * 100 - 100
                if auto_del and delete_file(dst):
                    if not merge:
                        self.q.put(("bigger", iids[0], new, enc, qv, pre))
                    status(f"커져서 삭제됨 (+{pct:.0f}%)")
                    return False
                if not merge:
                    self.q.put(("out", iids[0], dst, odur))
                status(f"커짐 (+{pct:.0f}%) 결과 삭제 권장")
                return True
            if merge:
                self.q.put(("mout", iids, dst, new, orig_size, duration, False))
                status(f"합침 완료 (-{100 - new / orig_size * 100:.0f}%)")
            else:
                self.q.put(("out", iids[0], dst, odur))
                status("완료")
            ok = True
        else:
            self._rm(part)
            status("실패")
            self.q.put(("log", name, "\n".join(tail)))
        return ok

    @staticmethod
    def _rm(p):
        try:
            os.remove(p)
        except OSError:
            pass

    # ---------- 원본 삭제 ----------
    def _mark_bigger(self, it, pct, enc=None, q=None, pre=None):
        """결과가 원본보다 커졌던 기록을 남긴다 (원본의 크기+수정시각이 같은 동안만 유효)."""
        try:
            st = os.stat(it["path"])
        except OSError:
            return
        rec = {"size": st.st_size, "mtime": st.st_mtime, "pct": round(pct),
               "enc": enc, "q": q, "preset": pre, "date": datetime.date.today().isoformat()}
        self.bigger[it["path"]] = rec
        it["bigger"] = rec
        self._save_settings()

    def _set_merge(self, iids, out, out_size, orig_size, dur, status=None, is_copy=False):
        """합친 결과를 멤버 항목들에 연결하고 설정에 기록한다 (새로 합쳤을 때 / 예전 결과를 찾았을 때 공용)."""
        paths = [self.items[i]["path"] for i in iids]
        rec = {"members": [], "size": out_size, "orig_size": orig_size, "orig_dur": dur, "copy": bool(is_copy)}
        for pth in paths:
            try:
                st = os.stat(pth)
                rec["members"].append({"path": pth, "size": st.st_size, "mtime": st.st_mtime})
            except OSError:
                pass
        self.merges[out] = rec
        self._save_settings()
        for iid in iids:
            it = self.items[iid]
            it["mout"] = {"path": out, "size": out_size, "orig_size": orig_size, "orig_dur": dur,
                          "members": paths, "copy": bool(is_copy)}
            it["checked"] = False
            if status:
                it["status"] = status
            self.refresh(iid)

    def _link_old_merge(self, path, info):
        """`h265_합침_<첫파일>_외N개.확장자` 를 같은 폴더의 원본과 짝짓는다. 첫 파일부터 이름순으로 N+1개의 길이
        합이 합친 결과의 길이와 맞을 때만 연결 (원본 삭제 때 다시 한 번 검증함)."""
        if path in self.merges:
            return
        mt = re.match(r"^" + re.escape(PREFIX) + r"합침_(.+)_외(\d+)개\.(mp4|mkv)$", os.path.basename(path), re.I)
        if not mt:
            return
        base, n = mt.group(1), int(mt.group(2)) + 1
        d = os.path.normcase(os.path.dirname(path))
        same = sorted(((k, x) for k, x in self.items.items() if os.path.normcase(os.path.dirname(x["path"])) == d),
                      key=lambda kx: kx[1]["label"].lower())
        idx = next((n_ for n_, (k, x) in enumerate(same)
                    if os.path.splitext(os.path.basename(x["path"]))[0] == base), None)
        if idx is None:
            return
        cand = same[idx: idx + n]
        if len(cand) != n or any(x.get("mout") for _, x in cand):
            return
        dur = sum(x["info"]["duration"] for _, x in cand)
        if abs(dur - info["duration"]) > max(2, 0.5 * n):
            return
        orig = sum(x["info"]["size"] for _, x in cand)
        pct = info["size"] / orig * 100 - 100
        self._set_merge([k for k, _ in cand], path, info["size"], orig, dur,
                        "합쳐서 인코딩됨 (" + (f"+{pct:.0f}%)" if pct >= 0 else f"-{-pct:.0f}%)"))
        self._old_linked += 1

    def _merge_record(self, path):
        """이 파일이 예전에 합쳐서 인코딩된 적이 있고(원본이 그대로이고 결과 파일도 그대로면) 그 기록을 돌려준다."""
        try:
            st = os.stat(path)
        except OSError:
            return None
        for out, r in self.merges.items():
            mem = next((x for x in r["members"] if x["path"] == path), None)
            if not mem or mem["size"] != st.st_size or mem["mtime"] != st.st_mtime:
                continue
            try:
                if os.path.getsize(out) != r["size"]:
                    continue
            except OSError:
                continue
            return {"path": out, "size": r["size"], "orig_size": r["orig_size"], "orig_dur": r["orig_dur"],
                    "members": [x["path"] for x in r["members"]], "copy": bool(r.get("copy", False))}
        return None

    def _was_bigger(self, path):
        b = self.bigger.get(path)
        try:
            st = os.stat(path)
        except OSError:
            return None
        if isinstance(b, dict) and b.get("size") == st.st_size and b.get("mtime") == st.st_mtime:
            return b
        return None

    @staticmethod
    def _bigger_text(rec):
        opts = ", ".join(str(x) for x in (ENCODERS.get(rec.get("enc"), ("",))[0].split()[0] if rec.get("enc") else None,
                                          f"품질 {rec['q']}" if rec.get("q") is not None else None,
                                          rec.get("preset")) if x)
        return f"+{rec.get('pct', 0)}% 커짐" + (f" ({opts}, {rec.get('date', '')})" if opts else f" ({rec.get('date', '')})")

    def delete_originals(self):
        """줄어든 결과가 있는 원본 중 체크된 것을 휴지통으로. 길이가 다르면 안전상 제외.
        합쳐서 인코딩한 묶음은 멤버 중 하나만 체크해도 묶음 전체 원본을 지운다 (합친 결과를 검증한 뒤)."""
        cand, skipped, merged_ok, groups = [], [], {}, {}
        for iid in self.tree.get_children():
            it = self.items[iid]
            o = it.get("out")
            if it["checked"] and not o and it.get("mout"):  # 합쳐서 인코딩한 멤버: 합친 파일을 검증
                m = it["mout"]
                if m["path"] not in merged_ok:
                    mi = probe(m["path"]) if os.path.exists(m["path"]) else None
                    if m.get("copy"):
                        merged_ok[m["path"]] = "단순 합치기(원본 보호)"
                    elif m["size"] >= m["orig_size"]:
                        merged_ok[m["path"]] = "합친 결과가 안 줄어듦"
                    elif not mi or abs(mi["duration"] - m["orig_dur"]) > max(2, 0.5 * len(m["members"])):
                        merged_ok[m["path"]] = "합친 결과 길이 불일치/손상"
                    else:
                        merged_ok[m["path"]] = ""
                        # 묶음 전체: 목록에 남아 있는 멤버를 전부 대상으로 (체크 여부와 상관없이)
                        for k, x in self.items.items():
                            if x.get("mout") and x["mout"]["path"] == m["path"] and k not in [c[0] for c in cand]:
                                cand.append((k, x))
                        groups[m["path"]] = m
                if merged_ok[m["path"]] and it["label"] not in " ".join(skipped):
                    skipped.append(f"{it['label']}  ({merged_ok[m['path']]})")
                continue
            if not it["checked"] or not o:
                continue
            if o["size"] >= it["info"]["size"]:
                skipped.append(f"{it['label']}  (안 줄어듦)")
                continue
            oi = probe(o["path"])
            if not oi or abs(oi["duration"] - it["info"]["duration"]) > 2:
                skipped.append(f"{it['label']}  (결과 길이 불일치/손상)")
                continue
            cand.append((iid, it))
        if not cand:
            messagebox.showinfo("원본 삭제", "삭제 대상이 없습니다.\n(체크된 항목 중 결과가 있고 크기가 줄어든 것만 대상)"
                                + ("\n\n제외:\n" + "\n".join(skipped[:10]) if skipped else ""))
            return
        saved = sum(it["info"]["size"] - it["out"]["size"] for _, it in cand if it.get("out"))
        lines = []
        for path, m in groups.items():
            mem = [it for _, it in cand if it.get("mout") and it["mout"]["path"] == path]
            orig = sum(it["info"]["size"] for it in mem)
            saved += max(0, orig - m["size"])  # 합친 파일 크기를 뺀 순수 확보 용량
            missing = len(m["members"]) - len(mem)
            lines.append(f"· 합친 묶음 {len(mem)}개 → {os.path.basename(path)}  (-{100 - m['size'] / m['orig_size'] * 100:.0f}%)"
                         + (f"  ※ 목록에 없는 원본 {missing}개는 삭제 안 됨" if missing > 0 else ""))
        msg = (f"원본 {len(cand)}개를 휴지통으로 보냅니다.\n확보 용량: {fmt_size(saved)}"
               + ("\n\n" + "\n".join(lines) if lines else "")
               + (f"\n\n제외 {len(skipped)}개:\n" + "\n".join(skipped[:10]) if skipped else ""))
        if not messagebox.askyesno("원본 삭제", msg + "\n\n진행할까요?"):
            return
        fails = 0
        for iid, it in cand:
            if trash(it["path"]):
                self.tree.delete(iid)
                del self.items[iid]
            else:
                fails += 1
        self.msg.config(text=f"원본 {len(cand) - fails}개 삭제, {fmt_size(saved)} 확보"
                             + (f" (실패 {fails})" if fails else ""))

    # ---------- 잘못된 인코딩 결과 삭제 ----------
    def delete_bad(self):
        """체크한 줄 중 '잘못된 인코딩'(결과 길이가 원본과 다르거나 결과를 읽을 수 없음)의 결과 파일만 휴지통으로.
        원본은 건드리지 않는다. 지운 줄은 바로 다시 인코딩할 수 있게 그 줄들만 체크해 둔다."""
        allbad = [i for i, it in self.items.items() if it.get("bad") and it.get("out")]
        cand = [i for i in allbad if self.items[i]["checked"] and i not in self.cur_job]
        if not cand:
            messagebox.showinfo("잘못된 인코딩 결과 삭제", "체크한 줄 중에 잘못된 인코딩이 없습니다."
                                + (f"\n\n목록에 잘못된 인코딩이 {len(allbad)}개 있습니다. '전체 선택'을 누른 뒤 다시 누르세요."
                                   if allbad else ""))
            return
        lines = "\n".join(f"· {self.items[i]['label']}  —  {self.items[i]['bad']}" for i in cand[:10])
        more = f"\n… 외 {len(cand) - 10}개" if len(cand) > 10 else ""
        if not messagebox.askyesno("잘못된 인코딩 결과 삭제",
                                   f"잘못 인코딩된 결과 파일 {len(cand)}개를 휴지통으로 보냅니다.\n(원본은 그대로 둡니다)\n\n"
                                   f"{lines}{more}\n\n진행할까요?"):
            return
        done, fails = [], 0
        for iid in cand:
            it = self.items[iid]
            p = it["out"]["path"]
            if not os.path.exists(p) or trash(p) or delete_file(p):
                it.pop("out", None)
                it.pop("bad", None)
                it["status"] = "잘못된 결과 지움 → 다시 인코딩 가능"
                done.append(iid)
            else:
                fails += 1
        for iid, it in self.items.items():  # 다시 인코딩할 줄만 체크된 상태로
            it["checked"] = iid in done
            self.refresh(iid)
        self.msg.config(text=f"잘못된 결과 {len(done)}개 삭제 — 그 줄들만 체크해 두었습니다 (인코딩 시작을 누르면 다시 만듦)"
                             + (f"  (실패 {fails})" if fails else ""))

    # ---------- 예약 (시각 지정 + 요일 반복 즐겨찾기 + 컴퓨터 끄기) ----------
    def _acts(self):
        plans = power_plans()
        self._plan_guid = {ACT_POWER + name: g for g, name in plans}
        return [ACT_START, ACT_PAUSE, ACT_RESUME, ACT_OFF] + list(self._plan_guid)

    @staticmethod
    def _fav_next(f):
        """즐겨찾기의 다음 실행 시각 (timestamp). 요일을 하나도 안 골랐으면 매일."""
        hm = parse_clock(f.get("time", ""))
        dt = next_clock(*hm, days=set(f.get("days") or range(7))) if hm else None
        return dt.timestamp() if dt else None

    @staticmethod
    def _days_text(days):
        days = sorted(set(days or range(7)))
        if len(days) == 7:
            return "매일"
        if days == [0, 1, 2, 3, 4]:
            return "평일 (월~금)"
        if days == [5, 6]:
            return "주말 (토·일)"
        return "".join(WEEK[d] for d in days)

    def _make_time_picker(self, parent, init_h, init_m, on_change=None):
        """시간(00~23)·분(00~59) 클릭 선택 팝업 피커. (frame, get_str, set_hm) 반환."""
        f = tk.Frame(parent, bg=THEME["ivory"])
        state = {"h": int(init_h) % 24, "m": int(init_m) % 60, "pop": None}

        def close_pop():
            p = state.get("pop")
            if p and p.winfo_exists():
                p.destroy()
            state["pop"] = None

        def open_grid(anchor_btn, count, cols, cur_val, on_pick, hi_step=0):
            close_pop()
            pop = state["pop"] = tk.Toplevel(parent.winfo_toplevel())
            pop.overrideredirect(True)
            pop.configure(bg=THEME["slate"], padx=2, pady=2)
            # transient 를 걸지 않는다: overrideredirect 창에 걸면 윈도우에서 예약 창 뒤로 깔려 안 보인다
            inner = tk.Frame(pop, bg=THEME["ivory"], padx=6, pady=6)
            inner.pack()
            for v in range(count):
                r, c = divmod(v, cols)
                is_cur = (v == cur_val)
                is_hi = (hi_step and v % hi_step == 0)
                bg = THEME["slate"] if is_cur else (THEME["ivory_strip"] if is_hi else THEME["ivory"])
                fg = THEME["ivory"] if is_cur else THEME["ink"]
                b = tk.Button(inner, text=f"{v:02d}", width=3, bg=bg, fg=fg,
                              activebackground=THEME["vermilion"], activeforeground="#ffffff",
                              relief="flat", bd=0, highlightthickness=1, highlightbackground="#d5cebd",
                              font=("", UI_FONT - (1 if count > 24 else 0), "bold" if (is_cur or is_hi) else "normal"),
                              cursor="hand2", command=lambda val=v: (on_pick(val), close_pop()))
                b.grid(row=r, column=c, padx=2, pady=2)
            pop.update_idletasks()
            x = anchor_btn.winfo_rootx()
            y = anchor_btn.winfo_rooty() + anchor_btn.winfo_height() + 2
            sw, sh = pop.winfo_screenwidth(), pop.winfo_screenheight()
            pw, ph = pop.winfo_width(), pop.winfo_height()
            if x + pw > sw - 12:
                x = max(12, sw - pw - 12)
            if y + ph > sh - 40:
                y = max(12, anchor_btn.winfo_rooty() - ph - 2)
            pop.geometry(f"+{x}+{y}")
            pop.focus_force()
            pop.bind("<FocusOut>", lambda e: pop.after(120, lambda: close_pop() if pop.winfo_exists() and pop.focus_get() is None else None))
            pop.bind("<Escape>", lambda e: close_pop())

        btn_h = tk.Button(f, text=f"{state['h']:02d} 시 ▾", bg="#ffffff", fg=THEME["ink"],
                          activebackground=THEME["ivory_sel"], activeforeground=THEME["ink"],
                          relief="flat", bd=0, highlightthickness=1, highlightbackground="#c2b9a5",
                          padx=10, pady=5, cursor="hand2", font=("", UI_FONT + 1, "bold"))
        btn_h.pack(side="left")
        tk.Label(f, text=":", bg=THEME["ivory"], fg=THEME["ink"], font=("", UI_FONT + 1, "bold"), padx=4).pack(side="left")
        btn_m = tk.Button(f, text=f"{state['m']:02d} 분 ▾", bg="#ffffff", fg=THEME["ink"],
                          activebackground=THEME["ivory_sel"], activeforeground=THEME["ink"],
                          relief="flat", bd=0, highlightthickness=1, highlightbackground="#c2b9a5",
                          padx=10, pady=5, cursor="hand2", font=("", UI_FONT + 1, "bold"))
        btn_m.pack(side="left")

        def pick_h(v):
            state["h"] = v
            btn_h.config(text=f"{v:02d} 시 ▾")
            if on_change:
                on_change()

        def pick_m(v):
            state["m"] = v
            btn_m.config(text=f"{v:02d} 분 ▾")
            if on_change:
                on_change()

        btn_h.config(command=lambda: open_grid(btn_h, 24, 6, state["h"], pick_h, hi_step=0))
        btn_m.config(command=lambda: open_grid(btn_m, 60, 10, state["m"], pick_m, hi_step=5))

        def get_str():
            return f"{state['h']:02d}:{state['m']:02d}"

        return f, get_str

    def open_schedule(self):
        if getattr(self, "_sched_win", None) and self._sched_win.winfo_exists():
            self._sched_win.lift()
            return
        w = self._sched_win = tk.Toplevel(self)
        w.title("예약")
        w.transient(self)
        w.configure(bg=THEME["ivory"])
        w.geometry("960x820")
        w.minsize(880, 720)
        acts = self._acts()

        # ---- 상단 슬레이트 헤더 ----
        hdr = tk.Frame(w, bg=THEME["slate"], padx=16, pady=12)
        hdr.pack(fill="x")
        head = tk.Label(hdr, bg=THEME["slate"], fg=THEME["ivory"], font=("", UI_FONT + 4, "bold"))
        head.pack(side="left")

        def toggle_off_btn():
            self.off_after.set(not self.off_after.get())
            upd_off_btn()
            self._upd_sched_label()

        off_btn = tk.Button(hdr, command=toggle_off_btn, relief="flat", bd=0, padx=14, pady=6,
                            cursor="hand2", font=("", UI_FONT, "bold"))
        off_btn.pack(side="right")

        def upd_off_btn():
            on = self.off_after.get()
            off_btn.config(text="끝나면 컴퓨터 끄기: 켜짐" if on else "끝나면 컴퓨터 끄기: 꺼짐",
                           bg=THEME["green"] if on else THEME["slate_btn"],
                           fg="#ffffff" if on else THEME["ivory"],
                           activebackground=THEME["green_hi"] if on else THEME["slate_hover"],
                           activeforeground="#ffffff")

        upd_off_btn()
        tk.Frame(w, bg=THEME["vermilion"], height=3).pack(fill="x")

        # ---- 하단 닫기 바를 먼저 pack 해 창이 작아져도 절대 안 잘리게 ----
        last = tk.Frame(w, bg=THEME["ivory_strip"], padx=16, pady=10)
        last.pack(side="bottom", fill="x")
        tk.Label(last, text="'인코딩 시작' 예약을 켜면 메인 화면 예상 완료 시각이 그 시각 기준으로 계산됩니다.",
                 bg=THEME["ivory_strip"], fg=THEME["muted"], font=("", UI_FONT - 1)).pack(side="left")
        self._slate_btn(last, "닫기", w.destroy, accent=True).pack(side="right")

        body = tk.Frame(w, bg=THEME["ivory"], padx=14, pady=10)
        body.pack(fill="both", expand=True)

        # --- 자주 쓰는 예약 (요일 반복 · 클릭 토글) ---
        fav = ttk.LabelFrame(body, text="자주 쓰는 예약 (요일 반복 · 상태 칸을 눌러 켜기/끄기)", padding=10)
        fav.pack(fill="both", expand=True, pady=(0, 8))
        fbar = tk.Frame(fav, bg=THEME["ivory"])
        fbar.pack(fill="x")
        tk.Label(fbar, text="시각", bg=THEME["ivory"], fg=THEME["ink"], font=("", UI_FONT, "bold")).pack(side="left", padx=(0, 6))
        fpick_frame, fget_time = self._make_time_picker(fbar, 8, 30)
        fpick_frame.pack(side="left", padx=(0, 14))
        fact = tk.StringVar(value=ACT_OFF)
        tk.Label(fbar, text="동작", bg=THEME["ivory"], fg=THEME["ink"], font=("", UI_FONT, "bold")).pack(side="left", padx=(0, 6))
        ttk.Combobox(fbar, textvariable=fact, values=acts, width=20, state="readonly").pack(side="left", padx=(0, 10))

        # 요일 토글 버튼 7개 (못생긴 x 체크박스 대체)
        drow = tk.Frame(fav, bg=THEME["ivory"])
        drow.pack(fill="x", pady=(8, 6))
        tk.Label(drow, text="요일", bg=THEME["ivory"], fg=THEME["ink"], font=("", UI_FONT, "bold")).pack(side="left", padx=(0, 8))
        dstate = [d < 5 for d in range(7)]
        dbtns = []

        def style_day(d):
            on = dstate[d]
            dbtns[d].config(
                bg=THEME["slate"] if on else "#faf6ec",
                fg=THEME["ivory"] if on else THEME["muted"],
                activebackground=THEME["slate_hover"] if on else THEME["ivory_sel"],
                activeforeground=THEME["ivory"] if on else THEME["ink"],
                highlightbackground=THEME["slate"] if on else "#c6beab",
            )

        def flip_day(d):
            dstate[d] = not dstate[d]
            style_day(d)

        for d in range(7):
            b = tk.Button(drow, text=WEEK[d], width=3, relief="flat", bd=0, highlightthickness=1,
                          pady=4, cursor="hand2", font=("", UI_FONT, "bold"),
                          command=lambda d=d: flip_day(d))
            b.pack(side="left", padx=2)
            dbtns.append(b)
            style_day(d)

        def preset_days(ds):
            for d in range(7):
                dstate[d] = d in ds
                style_day(d)

        ttk.Button(drow, text="평일", command=lambda: preset_days(range(5))).pack(side="left", padx=(14, 3))
        ttk.Button(drow, text="주말", command=lambda: preset_days((5, 6))).pack(side="left", padx=3)
        ttk.Button(drow, text="매일", command=lambda: preset_days(range(7))).pack(side="left", padx=3)

        ftv = ttk.Treeview(fav, columns=("on", "time", "days", "act", "next"), show="headings", height=4)
        for c, h, wd in (("on", "상태", 92), ("time", "시각", 84), ("days", "요일", 150), ("act", "동작", 250),
                         ("next", "다음 실행", 210)):
            ftv.heading(c, text=h)
            ftv.column(c, width=wd, anchor="center" if c in ("on", "time") else "w")
        ftv.pack(fill="both", expand=True, pady=(4, 6))
        frow = tk.Frame(fav, bg=THEME["ivory"])
        frow.pack(fill="x")

        def redraw_fav():
            sel = ftv.selection()
            ftv.delete(*ftv.get_children())
            for i, f in enumerate(self.favs):
                nxt = fmt_when(datetime.datetime.fromtimestamp(f["next"])) if f.get("on") and f.get("next") else ""
                ftv.insert("", "end", iid=str(i), values=("● 켜짐" if f.get("on") else "○ 꺼짐", f["time"],
                                                          self._days_text(f.get("days")), f["act"], nxt))
            ftv.selection_set([s for s in sel if ftv.exists(s)])
            self._upd_sched_label()

        def add_fav():
            hm = parse_clock(fget_time())
            days = [d for d in range(7) if dstate[d]]
            if not days:
                messagebox.showerror("자주 쓰는 예약", "요일을 하나 이상 고르세요.", parent=w)
                return
            f = {"time": f"{hm[0]:02d}:{hm[1]:02d}", "act": fact.get(), "guid": self._plan_guid.get(fact.get()),
                 "days": days, "on": True}
            f["next"] = self._fav_next(f)
            self.favs.append(f)
            self._save_settings()
            redraw_fav()
            ftv.selection_set(str(len(self.favs) - 1))
            self.msg.config(text="자주 쓰는 예약을 추가하고 켰습니다")

        def toggle_fav(iids=None):
            for s in iids or ftv.selection():
                f = self.favs[int(s)]
                f["on"] = not f.get("on")
                f["next"] = self._fav_next(f) if f["on"] else None
            self._save_settings()
            redraw_fav()

        def del_fav():
            for i in sorted((int(i) for i in ftv.selection()), reverse=True):
                del self.favs[i]
            self._save_settings()
            redraw_fav()

        def on_fclick(e):
            row = ftv.identify_row(e.y)
            if row and ftv.identify_column(e.x) == "#1":
                ftv.selection_set(row)
                toggle_fav([row])
                return "break"

        ftv.bind("<Button-1>", on_fclick)
        self._slate_btn(fbar, "즐겨찾기 추가", add_fav).pack(side="left")
        ttk.Button(frow, text="켜기 / 끄기", command=toggle_fav).pack(side="left")
        ttk.Button(frow, text="선택 삭제", command=del_fav).pack(side="left", padx=6)

        # --- 한 번만 예약 ---
        one = ttk.LabelFrame(body, text="한 번만 예약", padding=10)
        one.pack(fill="both", expand=True)
        bar = tk.Frame(one, bg=THEME["ivory"])
        bar.pack(fill="x")
        today = datetime.date.today()
        names = ("오늘", "내일", "모레")
        day_opts = ["자동 (다음 그 시각)"] + [
            f"{names[k] if k < 3 else ''} {d.month}/{d.day}({WEEK[d.weekday()]})".strip()
            for k, d in ((k, today + datetime.timedelta(days=k)) for k in range(8))]
        dval = tk.StringVar(value=day_opts[0])
        aval = tk.StringVar(value=ACT_START)
        preview = tk.Label(one, bg=THEME["ivory"], font=("", UI_FONT, "bold"), anchor="w", pady=4)

        def target():
            hm = parse_clock(oget_time())
            i = day_opts.index(dval.get())
            if i == 0:
                return next_clock(*hm), ""
            dt = datetime.datetime.combine(today + datetime.timedelta(days=i - 1), datetime.time(*hm))
            return (dt, "") if dt > datetime.datetime.now() else (None, "이미 지난 시각입니다")

        def upd_preview(*_):
            if not preview.winfo_exists():
                return
            dt, err = target()
            preview.config(text=f"→ {fmt_when(dt)} 에 '{aval.get()}'" if dt else f"→ {err}",
                           fg=THEME["green"] if dt else THEME["vermilion"])

        tk.Label(bar, text="시각", bg=THEME["ivory"], fg=THEME["ink"], font=("", UI_FONT, "bold")).pack(side="left", padx=(0, 6))
        opick_frame, oget_time = self._make_time_picker(bar, 20, 0, on_change=upd_preview)
        opick_frame.pack(side="left", padx=(0, 12))
        tk.Label(bar, text="날짜", bg=THEME["ivory"], fg=THEME["ink"], font=("", UI_FONT, "bold")).pack(side="left", padx=(0, 4))
        ttk.Combobox(bar, textvariable=dval, values=day_opts, width=18, state="readonly").pack(side="left", padx=(0, 12))
        tk.Label(bar, text="동작", bg=THEME["ivory"], fg=THEME["ink"], font=("", UI_FONT, "bold")).pack(side="left", padx=(0, 4))
        ttk.Combobox(bar, textvariable=aval, values=acts, width=18, state="readonly").pack(side="left", padx=(0, 10))

        for v in (dval, aval):
            v.trace_add("write", upd_preview)
        preview.pack(fill="x")

        tv = ttk.Treeview(one, columns=("when", "act", "st"), show="headings", height=3)
        for c, h, wd in (("when", "실행 시각", 230), ("act", "동작", 300), ("st", "상태", 110)):
            tv.heading(c, text=h)
            tv.column(c, width=wd, anchor="w")
        tv.pack(fill="both", expand=True, pady=(2, 6))
        brow = tk.Frame(one, bg=THEME["ivory"])
        brow.pack(fill="x")

        def redraw_one():
            tv.delete(*tv.get_children())
            self.sched.sort(key=lambda e: e["at"])
            for i, e in enumerate(self.sched):
                st = "놓침" if e.get("missed") else "완료" if e["done"] else "대기"
                tv.insert("", "end", iid=str(i), values=(fmt_when(datetime.datetime.fromtimestamp(e["at"])), e["act"], st))
            self._upd_sched_label()

        def add_one():
            dt, err = target()
            if not dt:
                messagebox.showerror("예약", err, parent=w)
                return
            self.sched.append({"at": dt.timestamp(), "act": aval.get(), "guid": self._plan_guid.get(aval.get()),
                               "done": False})
            redraw_one()

        def del_one():
            for i in sorted((int(i) for i in tv.selection()), reverse=True):
                del self.sched[i]
            redraw_one()

        def clear_done():
            self.sched[:] = [e for e in self.sched if not e["done"]]
            redraw_one()

        self._slate_btn(bar, "추가", add_one).pack(side="left")
        ttk.Button(brow, text="선택 삭제", command=del_one).pack(side="left")
        ttk.Button(brow, text="끝난 것 지우기", command=clear_done).pack(side="left", padx=6)

        def upd_head():
            now = datetime.datetime.now()
            head.config(text=f"예약   ·   오늘 {now:%m/%d}({WEEK[now.weekday()]}) {now:%H:%M}")
            upd_off_btn()
            upd_preview()

        self._sched_redraw = lambda: (redraw_one(), redraw_fav(), upd_head())
        redraw_one()
        redraw_fav()
        upd_head()

    def _upd_sched_label(self):
        parts = []
        if self.off_after.get():
            parts.append("끝나면 끄기")
        nxt = [(e["at"], e["act"]) for e in self.sched if not e["done"]]
        nxt += [(f["next"], f["act"]) for f in self.favs if f.get("on") and f.get("next")]
        if nxt:
            at, act = min(nxt)
            parts.append(f"예약: {fmt_when(datetime.datetime.fromtimestamp(at))} {act}"
                         + (f" 외 {len(nxt) - 1}건" if len(nxt) > 1 else ""))
        urls = getattr(self, "remote_urls", [])
        if urls:
            parts.append(f"폰: {urls[0]}")
        self.sdlbl.config(text="  │  ".join(parts))
        self.sched_summary()

    def _run_act(self, act, guid=None, when=""):
        try:
            if act == ACT_START:
                self.start(auto=True)
            elif act == ACT_PAUSE:
                if self.encoding:
                    self._set_pause(True)
            elif act == ACT_RESUME:
                if self.encoding:
                    self._set_pause(False)
            elif act == ACT_OFF:
                self.confirm_shutdown(reason=f"예약한 시각입니다 ({when}).")
            elif guid:
                set_power_plan(guid)
                self.msg.config(text=f"전원 옵션 변경: {act[len(ACT_POWER):]}")
        except Exception as ex:
            self.msg.config(text=f"예약 실행 실패: {act} ({ex})")

    def _sched_tick(self):
        now = time.time()
        fired = False
        for e in self.sched:
            if e["done"] or e["at"] > now:
                continue
            e["done"] = fired = True
            if now - e["at"] > 600:  # 10분 넘게 늦음 (PC 가 잠자기였던 경우 등) → 실행하지 않음
                e["missed"] = True
                continue
            self._run_act(e["act"], e.get("guid"), f"{datetime.datetime.fromtimestamp(e['at']):%H:%M}")
        for f in self.favs:
            if f.get("on") and f.get("next") and f["next"] <= now:
                late = now - f["next"]
                f["next"] = self._fav_next(f)
                fired = True
                if late <= 600:
                    self._run_act(f["act"], f.get("guid"), f["time"])
        w = getattr(self, "_sched_win", None)
        if w and w.winfo_exists():
            if fired or int(now) % 20 == 0:  # 맨 위 '지금' 시각과 미리보기를 주기적으로 갱신
                self._sched_redraw()
        elif fired or int(now) % 20 == 0:
            self._upd_sched_label()
        self.after(1000, self._sched_tick)

    # ---------- 컴퓨터 끄기 (60초 카운트다운) ----------
    def confirm_shutdown(self, secs=60, reason="", from_after=False):
        """끄기 전 카운트다운. 취소하면 끄지 않는다 (끝나면 끄기에서 온 경우 그 체크도 해제)."""
        if self._off_win and self._off_win.winfo_exists():
            return
        w = self._off_win = tk.Toplevel(self)
        w.title("컴퓨터 끄기")
        w.attributes("-topmost", True)
        w.protocol("WM_DELETE_WINDOW", lambda: None)
        lbl = ttk.Label(w, padding=24, font=("", UI_FONT + 3, "bold"), justify="center")
        lbl.pack()
        state = {"on": True}

        def cancel():
            state["on"] = False
            if from_after:
                self.off_after.set(False)
                self._upd_sched_label()
            self.msg.config(text="컴퓨터 끄기를 취소했습니다")
            w.destroy()

        ttk.Button(w, text="취소 (끄지 않음)", command=cancel, style="Go.TButton").pack(pady=(0, 18), padx=24)

        def tick(n):
            if not state["on"]:
                return
            if n <= 0:
                if self.encoding:  # 인코딩 중이면 멈추고(임시 파일 정리) 잠시 뒤 끔
                    self.stop()
                    w.after(3000, lambda: subprocess.Popen(["shutdown", "/s", "/t", "0"], creationflags=NOWIN))
                else:
                    subprocess.Popen(["shutdown", "/s", "/t", "0"], creationflags=NOWIN)
                lbl.config(text="컴퓨터를 끕니다…")
                return
            lbl.config(text=f"{reason}\n{n}초 후 컴퓨터를 끕니다.")
            w.after(1000, tick, n - 1)

        tick(secs)

    # ---------- 워커 메시지 처리 ----------
    def _pump(self):
        try:
            while True:
                m = self.q.get_nowait()
                k = m[0]
                if k == "add":
                    _, path, info, root, odur = m
                    label = os.path.relpath(path, root) if root else os.path.basename(path)
                    it = {"path": path, "info": info, "checked": info["codec"] != "hevc",
                          "status": "", "label": label, "merge": 0, "mtime": fmt_mtime(path)}
                    try:
                        it["mtime_ts"] = os.path.getmtime(path)
                    except OSError:
                        it["mtime_ts"] = 0
                    dst = self.out_path(path)
                    if os.path.exists(dst):  # 이전에 만든 결과가 있으면 비교 대상으로 연결
                        it["out"] = {"path": dst, "size": os.path.getsize(dst)}
                        it["checked"] = False
                        it["status"] = "결과 있음"
                        self._check_out(it, odur)  # 길이가 다르면 '⚠ 잘못된 인코딩'
                    elif self._merge_record(path):  # 예전에 합쳐서 인코딩한 파일 -> 결과/감소율 복원
                        mo = self._merge_record(path)
                        it["mout"] = mo
                        it["checked"] = False
                        pct = mo["size"] / mo["orig_size"] * 100 - 100
                        it["status"] = "합쳐서 인코딩됨 (" + (f"{pct:+.0f}%)" if pct >= 0 else f"-{-pct:.0f}%)")
                    else:
                        rec = self._was_bigger(path)
                        if rec:  # 예전에 인코딩했더니 커졌던 파일 → 기본 제외, 수동으로 체크하면 경고
                            it["bigger"] = rec
                            it["checked"] = False
                            it["status"] = f"이전에 {rec['pct']}% 커져서 제외"
                    iid = self.tree.insert("", "end")
                    self.items[iid] = it
                    self.refresh(iid)
                    if self.encoding and it["checked"]:  # 인코딩 중 추가한 파일은 대기열 맨 뒤로
                        self._enqueue([iid])
                elif k == "bigger":  # 결과가 원본보다 커서 자동 삭제됨 → 다음 스캔 때도 건너뛰도록 기록
                    it = self.items[m[1]]
                    it["checked"] = False
                    # 원본 이름 앞에 h265_ 를 붙여 다음 스캔 때 다시 인코딩 대상이 되지 않게 한다
                    d, n = os.path.split(it["path"])
                    newp = os.path.join(d, PREFIX + n)
                    if not n.startswith(PREFIX) and not os.path.exists(newp):
                        try:
                            os.rename(it["path"], newp)
                            it["path"] = newp
                            ld, ln = os.path.split(it["label"])
                            it["label"] = os.path.join(ld, PREFIX + ln) if ld else PREFIX + ln
                            it["status"] = (it["status"] + " · " if it["status"] else "") + "원본 이름에 h265_ 붙임"
                        except OSError as e:
                            it["status"] = f"원본 이름 변경 실패: {e}"
                    self._mark_bigger(it, m[2] / it["info"]["size"] * 100 - 100, m[3], m[4], m[5])
                    self.refresh(m[1])
                elif k == "out":
                    self.items[m[1]]["out"] = {"path": m[2], "size": os.path.getsize(m[2])}
                    self.items[m[1]]["checked"] = False
                    it = self.items[m[1]]
                    self._check_out(it, m[3])
                    if it["out"]["size"] < it["info"]["size"]:  # 이번엔 줄었으면 예전 '커짐' 기록 해제
                        it.pop("bigger", None)
                        self.bigger.pop(it["path"], None)
                    self.refresh(m[1])
                elif k == "scanmsg" or k == "msg":
                    if k == "msg" or not self.encoding:
                        self.msg.config(text=m[1])
                elif k == "scandone":
                    self.busy = False
                    if self.encoding:  # 인코딩 중에는 정렬하지 않아 새 파일이 맨 뒤에 남음
                        self.sched_summary()
                    else:
                        self.apply_sort()
                        self.msg.config(text=f"목록 {len(self.items)}개 (스캔 {m[1]}개)"
                                        + (f", 이전 합치기 결과 {self._old_linked}개 연결" if self._old_linked else ""))
                    if self._scan_wait:
                        self._scan(*self._scan_wait.pop(0))
                elif k == "status":
                    self.items[m[1]]["status"] = m[2]
                    if not m[2].startswith(("인코딩 중", "합치는 중")):
                        self.items[m[1]]["pct"] = 0
                    self.refresh(m[1])
                elif k == "prog":
                    for iid in m[1]:
                        self.items[iid]["status"] = f"{'합치는' if m[4] else '인코딩'} 중 {m[2]:.0f}%"
                        self.items[iid]["pct"] = m[2]
                        self.refresh(iid)
                    self.pb["value"] = m[3]
                elif k == "mout":  # 합치기 결과: 멤버마다 기록해 두고 '줄어든 원본 삭제'에서 검증해 사용
                    self._set_merge(m[1], m[2], m[3], m[4], m[5], is_copy=m[6] if len(m) > 6 else False)
                elif k == "oldmerge":
                    self._link_old_merge(m[1], m[2])
                elif k == "speed":  # 파일 하나 끝날 때마다 실측 속도를 이동평균으로 저장
                    old = self.speed.get(m[1])
                    self.speed[m[1]] = m[2] if not old else old * 0.5 + m[2] * 0.5
                    self._save_settings()
                    self.sched_summary()
                elif k == "log":
                    messagebox.showerror("인코딩 실패", f"{m[1]}\n\n{m[2][-1200:]}")
                elif k == "done":
                    self.encoding = False
                    self.paused = False
                    self.btn_pause.config(state="disabled", text="일시정지")
                    with self.qlock:
                        self.queue.clear()
                    for iid, it in self.items.items():  # 중지로 남은 대기 표시 정리
                        if it["status"] == "대기 중":
                            it["status"] = ""
                            self.refresh(iid)
                    self.btn_go.config(state="normal")
                    self.btn_stop.config(state="disabled")
                    self.btn_rm_pending.config(state="disabled")
                    self.pb["value"] = 100 if m[1] == m[2] else self.pb["value"]
                    nbad = sum(1 for it in self.items.values() if it.get("bad"))
                    self.msg.config(text=f"끝: {m[1]}/{m[2]}개 완료" + (f"  ·  ⚠ 잘못된 인코딩 {nbad}개" if nbad else ""))
                    if self.off_after.get() and not self.stop_flag:
                        self.confirm_shutdown(reason="인코딩이 모두 끝났습니다.", from_after=True)
        except queue.Empty:
            pass
        self.after(100, self._pump)


if __name__ == "__main__":
    app = App()
    app.after(2000, app._start_update_check)
    app.mainloop()

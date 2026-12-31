"""JY_Encoder 내장 폰 전용 원격 웹 서버 (표준 라이브러리만 사용, 포트 기본 8780).

포켓 시간표 (Timetable Rack) 시각 언어를 폰 세로 화면에 맞게 구현한다.
- 폴더 탐색 및 스캔
- 파일 체크 / 합치기 묶음 지정 (체크할 때마다 상단 예상 완료 시각 즉시 갱신)
- 인코딩 설정 / 합치기 방식 3종 변경
- 예약 원터치 스위치 (끝나면 컴퓨터 끄기, 자주 쓰는 예약, 1회 예약 추가/삭제)
- 시작 / 일시정지 / 재개 / 중지
"""
import json
import os
import socket
import string
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

VIDEO_EXT = {".mp4", ".mkv", ".avi", ".mov", ".wmv", ".m4v", ".ts", ".m2ts",
             ".mts", ".flv", ".webm", ".mpg", ".mpeg", ".vob", ".3gp"}


def detect_access_urls(port):
    """Tailscale(100.x.x.x) 주소를 최우선으로, 접속 가능한 URL 목록을 반환한다."""
    ips = []
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if ip not in ips and not ip.startswith("127."):
                ips.append(ip)
    except OSError:
        pass
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("100.100.100.100", 80))
        ip = s.getsockname()[0]
        s.close()
        if ip not in ips and not ip.startswith("127."):
            ips.append(ip)
    except OSError:
        pass

    def _prio(ip):
        if ip.startswith("100."):
            return (0, ip)
        if ip.startswith(("192.168.", "10.", "172.")):
            return (1, ip)
        return (2, ip)

    ips.sort(key=_prio)
    if not ips:
        ips = ["127.0.0.1"]
    return [f"http://{ip}:{port}" for ip in ips[:2]]


def _count_direct_videos(path):
    """폴더 바로 아래 영상 파일 개수 (빠른 미리보기용, 최대 999)."""
    n = 0
    try:
        with os.scandir(path) as it:
            for e in it:
                if e.is_file() and os.path.splitext(e.name)[1].lower() in VIDEO_EXT:
                    n += 1
                    if n >= 999:
                        break
    except OSError:
        return 0
    return n


def list_dirs(path=None):
    """드라이브 목록 또는 지정 폴더의 하위 폴더 목록을 반환한다."""
    if not path:
        drives = []
        for ch in string.ascii_uppercase:
            root = f"{ch}:\\"
            if os.path.exists(root):
                drives.append({"name": root, "path": root, "videos": 0})
        return {"path": "", "parent": "", "dirs": drives, "videos": 0}
    ap = os.path.abspath(path)
    if not os.path.isdir(ap):
        return {"error": "폴더를 찾을 수 없습니다", "path": ap, "parent": "", "dirs": [], "videos": 0}
    parent = os.path.dirname(ap.rstrip("\\/"))
    if parent == ap or (len(ap) <= 3 and ap.endswith(":\\")):
        parent = ""
    elif len(parent) == 2 and parent[1] == ":":
        parent += "\\"
    dirs = []
    videos = 0
    try:
        with os.scandir(ap) as it:
            for e in it:
                try:
                    if e.is_dir(follow_symlinks=False):
                        if e.name.startswith(("$", ".")) or e.name in ("System Volume Information", "Windows"):
                            continue
                        dirs.append({"name": e.name, "path": e.path, "videos": _count_direct_videos(e.path)})
                    elif e.is_file() and os.path.splitext(e.name)[1].lower() in VIDEO_EXT:
                        videos += 1
                except OSError:
                    continue
    except OSError as ex:
        return {"error": str(ex), "path": ap, "parent": parent, "dirs": [], "videos": 0}
    dirs.sort(key=lambda d: d["name"].lower())
    return {"path": ap, "parent": parent, "dirs": dirs, "videos": videos}


MOBILE_HTML = r"""<!doctype html>
<html lang="ko">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1,user-scalable=no">
<title>JY_Encoder 원격</title>
<style>
:root{
  --slate:#1b2024; --slate-hi:#2b343b; --slate-line:#3b464f; --slate-mut:#c9c3b4;
  --ivory:#f4efe2; --ivory-strip:#e8e1cf; --ivory-sel:#e4dbc4; --ivory-line:#cfc7b4;
  --ink:#1b2024; --mut:#4d5359; --verm:#d94e28; --verm-hi:#be3f1d; --green:#227a56; --green-hi:#1a6144;
}
*{box-sizing:border-box;margin:0;padding:0;-webkit-tap-highlight-color:transparent}
::selection{background:var(--verm);color:#fff}
html,body{height:100%;background:var(--ivory);color:var(--ink);font-family:"Malgun Gothic","Apple SD Gothic Neo",sans-serif;font-size:16px;line-height:1.4;font-variant-numeric:tabular-nums}
button,input,select{font:inherit;color:inherit}
button:focus-visible,input:focus-visible,select:focus-visible{outline:3px solid var(--verm);outline-offset:2px}
::-webkit-scrollbar{width:8px;height:8px}
::-webkit-scrollbar-track{background:var(--ivory-strip)}
::-webkit-scrollbar-thumb{background:#9c9484}

.app{display:flex;flex-direction:column;height:100dvh;width:100%;max-width:680px;margin:0 auto;overflow-x:hidden;background:var(--ivory);border-left:1px solid var(--ivory-line);border-right:1px solid var(--ivory-line)}
.hdr{background:var(--slate);color:var(--ivory);padding:12px 14px 10px;border-bottom:3px solid var(--verm);flex:none}
.hdr-top{display:flex;justify-content:space-between;align-items:center;gap:8px;margin-bottom:8px}
.brand{font-size:18px;font-weight:800;letter-spacing:.01em;display:flex;align-items:center;gap:7px;min-width:0}
.st-pill{padding:3px 9px;font-size:12px;font-weight:800;background:var(--slate-hi);border:1px solid var(--slate-line);color:var(--ivory);flex:none}
.st-pill.run{background:var(--green);border-color:var(--green);color:#fff}
.st-pill.pause{background:var(--verm);border-color:var(--verm);color:#fff}
.eta-plate{background:var(--ivory);color:var(--ink);padding:9px 12px;display:flex;justify-content:space-between;align-items:baseline;flex-wrap:wrap;gap:4px 10px}
.eta-main{font-size:clamp(20px,5.6vw,25px);font-weight:800;letter-spacing:-.02em}
.eta-sub{font-size:12px;font-weight:700;color:var(--mut);text-align:right}
.hdr-meta{margin-top:6px;font-size:12.5px;color:var(--slate-mut);display:flex;justify-content:space-between;gap:6px;flex-wrap:wrap}
.prog{height:6px;background:#364048;margin-top:8px;display:none}
.prog.show{display:block}
.prog i{display:block;height:100%;width:0%;background:var(--green);transition:width .25s ease-out}

.main{flex:1;overflow-y:auto;overflow-x:hidden;-webkit-overflow-scrolling:touch}
.pane{display:none;padding-bottom:16px}
.pane.on{display:block}

.tools{display:grid;grid-template-columns:1.1fr 1.15fr 1fr .85fr;gap:6px;padding:9px 10px;background:var(--ivory-strip);border-bottom:2px solid var(--ink);position:sticky;top:0;z-index:2}
.tbtn{min-width:0;padding:9px 4px;background:var(--ivory);border:1px solid #c2b9a5;font-size:13px;font-weight:800;cursor:pointer;display:flex;align-items:center;justify-content:center;gap:4px;white-space:nowrap;overflow:hidden}
.tbtn:active{background:var(--ivory-sel)}
.tbtn.pri{background:var(--slate);color:var(--ivory);border-color:var(--slate)}

.empty{padding:48px 20px;text-align:center;color:var(--mut)}
.empty p{margin-bottom:16px;font-size:16px}
.empty button{padding:14px 24px;background:var(--slate);color:var(--ivory);border:0;font-weight:800;font-size:16px;cursor:pointer}

.item{display:flex;align-items:center;gap:12px;padding:13px 14px;border-bottom:1px solid var(--ivory-line);min-height:68px;cursor:pointer}
.item.ck{background:var(--ivory-sel)}
.cell{width:22px;height:22px;flex:none;border-radius:50%;border:2px solid #968f80;display:flex;align-items:center;justify-content:center;background:var(--ivory)}
.cell.on{background:var(--ink);border-color:var(--ink)}
.cell.on:after{content:"";width:8px;height:8px;border-radius:50%;background:var(--ivory)}
.cell.done{background:var(--green);border-color:var(--green)}
.cell.done:after{content:"";width:8px;height:8px;border-radius:50%;background:#fff}
.cell.bad{background:var(--verm);border-color:var(--verm);color:#fff;font-size:13px;font-weight:800}
.info{flex:1;min-width:0}
.name{font-size:16px;font-weight:800;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.sub{font-size:13px;color:var(--mut);margin-top:3px;display:flex;gap:8px;flex-wrap:wrap}
.sub .ok{color:var(--green);font-weight:800}
.sub .err{color:var(--verm);font-weight:800}
.right{display:flex;flex-direction:column;align-items:flex-end;gap:5px;flex:none}
.dur{font-size:16px;font-weight:800}
.mbtn{padding:3px 9px;border:1px solid #c2b9a5;border-radius:99px;background:var(--ivory);font-size:13px;font-weight:800;cursor:pointer;min-width:52px;text-align:center}
.mbtn.on{background:var(--slate);border-color:var(--slate);color:var(--ivory)}
.mbtn.g2{background:var(--green);border-color:var(--green);color:#fff}

.back-pc{padding:4px 9px;background:var(--slate-hi);border:1px solid var(--slate-line);color:var(--ivory);font-size:13px;font-weight:700;cursor:pointer;text-decoration:none}
.tpick{display:flex;gap:8px;align-items:center;margin-bottom:10px}
.tpbtn{flex:1;padding:12px 10px;background:#fff;border:1px solid #c2b9a5;font-size:18px;font-weight:800;cursor:pointer;text-align:center}
.tpbtn.open{border-color:var(--verm);background:#fff8f5}
.tpgrid{display:none;grid-template-columns:repeat(6,1fr);gap:5px;padding:10px;background:var(--ivory-strip);border:1px solid #c2b9a5;margin-bottom:12px}
.tpgrid.min{grid-template-columns:repeat(6,1fr)}
.tpgrid.show{display:grid}
.tpcell{padding:9px 0;background:var(--ivory);border:1px solid #d5cebd;font-size:15px;font-weight:700;text-align:center;cursor:pointer}
.tpcell.hi{background:#eae3d2;font-weight:800}
.tpcell.on{background:var(--slate);color:var(--ivory);border-color:var(--slate)}

.sec{padding:16px 14px;border-bottom:1px solid var(--ivory-line)}
.sec h3{font-size:16px;font-weight:800;margin-bottom:12px;display:flex;justify-content:space-between;align-items:center}
.field{margin-bottom:14px}
.field label{display:block;font-size:14px;font-weight:800;margin-bottom:6px;color:var(--mut)}
.field select,.field input{width:100%;padding:12px;background:#fff;border:1.5px solid var(--ink);font-size:16px;font-weight:700}
.grid2{display:grid;grid-template-columns:1fr 1fr;gap:10px}
.hint{margin-top:6px;font-size:13px;color:var(--green);font-weight:700}

.sw-row{display:flex;justify-content:space-between;align-items:center;gap:12px;padding:14px;background:var(--ivory-strip);border:1.5px solid var(--ink);cursor:pointer}
.sw-row strong{font-size:16px}
.sw-pill{padding:6px 14px;font-size:14px;font-weight:800;background:var(--slate-hi);color:var(--ivory);min-width:68px;text-align:center}
.sw-pill.on{background:var(--green);color:#fff}

.fav-item{display:flex;align-items:center;justify-content:space-between;gap:10px;padding:13px 12px;border:1.5px solid var(--ivory-line);background:#faf6ec;margin-bottom:8px}
.fav-item.on{border-color:var(--green);background:var(--ivory-sel)}
.fav-t{font-size:20px;font-weight:800}
.fav-s{font-size:13px;color:var(--mut)}
.qchips{display:flex;gap:6px;flex-wrap:wrap;margin:8px 0 12px}
.qchips button{padding:7px 11px;border:1.5px solid var(--ink);background:var(--ivory);font-size:14px;font-weight:800;cursor:pointer}
.addbtn{width:100%;padding:13px;background:var(--slate);color:var(--ivory);border:0;font-size:16px;font-weight:800;cursor:pointer}
.delbtn{padding:6px 10px;border:1.5px solid var(--verm);color:var(--verm);background:transparent;font-size:13px;font-weight:800;cursor:pointer}

.foot{background:var(--slate);color:var(--ivory);padding:10px 14px 12px;border-top:2px solid var(--slate-line);flex:none}
.f-sw{display:flex;justify-content:space-between;align-items:center;font-size:14px;font-weight:700;margin-bottom:8px;cursor:pointer}
.f-sw b{padding:3px 11px;font-size:13px;background:var(--slate-hi);border:1px solid var(--slate-line)}
.f-sw b.on{background:var(--green);border-color:var(--green);color:#fff}
.f-btns{display:flex;gap:8px;margin-bottom:10px}
.go{flex:1;padding:14px;background:var(--verm);color:#fff;border:0;font-size:17px;font-weight:800;cursor:pointer}
.go:active{background:var(--verm-hi)}
.go:disabled{background:#5a4d49;color:#b8b0ad;cursor:not-allowed}
.sctl{flex:1;padding:13px;background:var(--slate-hi);color:var(--ivory);border:1.5px solid var(--slate-line);font-size:16px;font-weight:800;cursor:pointer}
.sctl.stop{border-color:var(--verm);color:#ffb098}
.tabs{display:grid;grid-template-columns:1fr 1fr 1fr;border-top:1px solid var(--slate-line);padding-top:8px}
.tab{background:none;border:0;color:var(--slate-mut);font-size:14px;font-weight:800;padding:4px 0;display:flex;flex-direction:column;align-items:center;gap:3px;cursor:pointer}
.tab.on{color:var(--ivory)}
.tab.on svg{stroke:var(--verm)}

.modal{position:fixed;inset:0;background:rgba(15,18,21,.75);display:none;align-items:flex-end;justify-content:center;z-index:20}
.modal.open{display:flex}
.sheet{width:100%;max-width:680px;height:86dvh;background:var(--ivory);display:flex;flex-direction:column;border-top:3px solid var(--verm)}
.sh-hdr{background:var(--slate);color:var(--ivory);padding:14px 16px;display:flex;justify-content:space-between;align-items:center}
.sh-path{padding:10px 14px;background:var(--ivory-strip);border-bottom:1px solid var(--ink);display:flex;gap:8px}
.sh-path input{flex:1;padding:8px 10px;border:1.5px solid var(--ink);background:#fff;font-size:14px}
.sh-list{flex:1;overflow-y:auto}
.drow{display:flex;align-items:center;justify-content:space-between;padding:14px 16px;border-bottom:1px solid var(--ivory-line);cursor:pointer;font-weight:700}
.drow:active{background:var(--ivory-sel)}
.sh-foot{padding:12px 14px;background:var(--ivory-strip);border-top:2px solid var(--ink);display:flex;gap:8px}
.toast{position:fixed;top:14px;left:50%;transform:translateX(-50%);background:var(--slate);color:var(--ivory);border:2px solid var(--verm);padding:10px 16px;font-size:14px;font-weight:800;z-index:30;display:none}
.toast.show{display:block}
</style>
</head>
<body>
<div class="app">
  <header class="hdr">
    <div class="hdr-top">
      <div class="brand">
        <a id="backPc" class="back-pc" href="http://100.64.199.14:8765/encoder">← PC 목록</a>
        <span id="brandTitle">JY_Encoder</span>
      </div>
      <span id="stPill" class="st-pill">대기</span>
    </div>
    <div class="eta-plate">
      <div id="etaMain" class="eta-main">불러오는 중…</div>
      <div id="etaSub" class="eta-sub"></div>
    </div>
    <div class="hdr-meta">
      <span id="hdrCfg">-</span>
      <span id="hdrMsg"></span>
    </div>
    <div id="progWrap" class="prog"><i id="progBar"></i></div>
  </header>

  <main class="main">
    <section id="pane-list" class="pane on">
      <div class="tools">
        <button class="tbtn pri" onclick="openFolderModal()">
          <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><path d="M3 7a2 2 0 0 1 2-2h5l2 2h7a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/></svg>
          폴더
        </button>
        <button class="tbtn" onclick="batchToggle('not_encoded')">안 한 것만</button>
        <button class="tbtn" onclick="batchToggle('none')">전체 해제</button>
        <button class="tbtn" onclick="batchToggle('clear')">비우기</button>
      </div>
      <div id="fileList"></div>
    </section>

    <section id="pane-cfg" class="pane">
      <div class="sec">
        <h3>인코딩 · 합치기 설정</h3>
        <div class="field"><label for="cfgEnc">인코더</label><select id="cfgEnc" onchange="saveCfg(true)"></select></div>
        <div class="grid2">
          <div class="field"><label for="cfgQ">품질값 (낮을수록 고화질)</label><select id="cfgQ" onchange="saveCfg(false)"></select></div>
          <div class="field"><label for="cfgRes">해상도 상한</label><select id="cfgRes" onchange="saveCfg(false)"></select></div>
        </div>
        <div class="grid2">
          <div class="field"><label for="cfgPre">속도 프리셋</label><select id="cfgPre" onchange="saveCfg(false)"></select></div>
          <div class="field"><label for="cfgPar">동시 작업</label><select id="cfgPar" onchange="saveCfg(false)"><option value="1">1개</option><option value="2">2개</option></select></div>
        </div>
        <div class="field">
          <label for="cfgMerge">합치기 방식</label>
          <select id="cfgMerge" onchange="saveCfg(false)"></select>
          <div id="mergeHint" class="hint"></div>
        </div>
        <div class="sw-row" onclick="toggleAutoDel()">
          <strong>원본보다 커지면 결과 자동 삭제</strong>
          <span id="autoDelPill" class="sw-pill">켜짐</span>
        </div>
      </div>
    </section>

    <section id="pane-sched" class="pane">
      <div class="sec">
        <div class="sw-row" onclick="schedAct({action:'toggle_off_after'})">
          <strong>인코딩 끝나면 컴퓨터 끄기</strong>
          <span id="offAfterPill" class="sw-pill">꺼짐</span>
        </div>
      </div>
      <div class="sec">
        <h3>자주 쓰는 예약 (터치해 켜기/끄기)</h3>
        <div id="favList"></div>
      </div>
      <div class="sec">
        <h3>한 번만 예약 추가</h3>
        <div class="field"><label>시각 (눌러서 시·분 선택)</label>
          <div class="tpick">
            <button type="button" id="btnPickH" class="tpbtn" onclick="toggleTimeGrid('h')">20 시 ▾</button>
            <strong style="font-size:20px">:</strong>
            <button type="button" id="btnPickM" class="tpbtn" onclick="toggleTimeGrid('m')">00 분 ▾</button>
          </div>
          <div id="gridH" class="tpgrid"></div>
          <div id="gridM" class="tpgrid min"></div>
        </div>
        <div class="field"><label for="oneAct">동작</label><select id="oneAct"></select></div>
        <div class="qchips">
          <button onclick="setQuick(20,0,'인코딩 시작')">20:00 시작</button>
          <button onclick="setQuick(21,0,'인코딩 시작')">21:00 시작</button>
          <button onclick="setQuick(8,30,'컴퓨터 끄기')">08:30 끄기</button>
          <button onclick="setQuick(7,30,'컴퓨터 끄기')">07:30 끄기</button>
        </div>
        <button class="addbtn" onclick="addOneSched()">이 시각에 예약 추가</button>
        <div id="oneList" style="margin-top:14px"></div>
      </div>
    </section>
  </main>

  <footer class="foot">
    <div class="f-sw" onclick="schedAct({action:'toggle_off_after'})">
      <span>인코딩 끝나면 컴퓨터 끄기</span>
      <b id="footOffBadge">꺼짐</b>
    </div>
    <div id="footBtns" class="f-btns"></div>
    <nav class="tabs">
      <button class="tab on" data-t="list" onclick="switchTab('list')">
        <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M8 6h13M8 12h13M8 18h13M3 6h.01M3 12h.01M3 18h.01"/></svg>
        목록
      </button>
      <button class="tab" data-t="cfg" onclick="switchTab('cfg')">
        <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M4 21v-7M4 10V3M12 21v-9M12 8V3M20 21v-5M20 12V3M2 14h4M10 8h4M18 16h4"/></svg>
        설정
      </button>
      <button class="tab" data-t="sched" onclick="switchTab('sched')">
        <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/></svg>
        예약
      </button>
    </nav>
  </footer>
</div>

<div id="folderModal" class="modal" onclick="if(event.target===this)closeFolderModal()">
  <div class="sheet">
    <div class="sh-hdr">
      <strong>스캔할 폴더 고르기</strong>
      <button class="tbtn" style="padding:6px 12px" onclick="closeFolderModal()">닫기</button>
    </div>
    <div class="sh-path">
      <input id="dirInput" placeholder="폴더 경로 입력 또는 아래에서 선택">
      <button class="tbtn" style="padding:8px 12px" onclick="browseDir(document.getElementById('dirInput').value)">이동</button>
    </div>
    <div id="dirList" class="sh-list"></div>
    <div class="sh-foot">
      <button class="tbtn" style="flex:.8" onclick="browseDir(curParent)">위로</button>
      <button class="go" style="padding:12px" onclick="scanCurrentDir()">이 폴더 스캔하기</button>
    </div>
  </div>
</div>

<div id="toast" class="toast"></div>

<script>
const MERGE_DESC = {
  keep_res: "각 영상 원래 해상도 그대로 압축 후 MKV 결합 (PC 플레이어용 · 용량 절감 최적)",
  max_res: "묶음 중 가장 큰 해상도에 맞춰 압축 (모든 기기 호환)",
  copy: "재인코딩 없이 초고속 이어 붙이기 (코덱·해상도 동일 권장 · 원본 보호)"
};
const CIRCLED = "①②③④⑤⑥⑦⑧⑨⑩⑪⑫⑬⑭⑮⑯⑰⑱⑲⑳";
function mBadge(n){ return n>0 ? (CIRCLED[n-1] || `(${n})`) : "·"; }
let S = null, curDir = "", curParent = "", cfgInited = false, toastTimer = null;
let pickH = 20, pickM = 0, openGrid = "";
(function(){
  const q = new URLSearchParams(location.search);
  const hub = q.get("hub");
  const pc = q.get("pc");
  if(hub) document.getElementById("backPc").href = hub;
  if(pc) document.getElementById("brandTitle").textContent = pc + " · 인코더";
})();
function pad2(n){ return String(n).padStart(2,"0"); }
function renderTimeGrids(){
  document.getElementById("btnPickH").textContent = pad2(pickH) + " 시 ▾";
  document.getElementById("btnPickM").textContent = pad2(pickM) + " 분 ▾";
  document.getElementById("btnPickH").classList.toggle("open", openGrid==="h");
  document.getElementById("btnPickM").classList.toggle("open", openGrid==="m");
  const gh = document.getElementById("gridH"), gm = document.getElementById("gridM");
  gh.classList.toggle("show", openGrid==="h");
  gm.classList.toggle("show", openGrid==="m");
  if(openGrid==="h"){
    gh.innerHTML = Array.from({length:24},(_,i)=>`<button type="button" class="tpcell ${i===pickH?'on':''}" onclick="chooseH(${i})">${pad2(i)}</button>`).join("");
  }
  if(openGrid==="m"){
    gm.innerHTML = Array.from({length:60},(_,i)=>`<button type="button" class="tpcell ${i===pickM?'on':(i%5===0?'hi':'')}" onclick="chooseM(${i})">${pad2(i)}</button>`).join("");
  }
}
function toggleTimeGrid(k){ openGrid = (openGrid===k ? "" : k); renderTimeGrids(); }
function chooseH(v){ pickH=v; openGrid=""; renderTimeGrids(); }
function chooseM(v){ pickM=v; openGrid=""; renderTimeGrids(); }

function showToast(msg){
  const el = document.getElementById("toast");
  el.textContent = msg; el.classList.add("show");
  clearTimeout(toastTimer); toastTimer = setTimeout(()=>el.classList.remove("show"), 2400);
}
function esc(s){return String(s??"").replace(/[&<>"']/g,m=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[m]))}

async function api(url, body){
  const opt = body ? {method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)} : {};
  const r = await fetch(url, opt);
  return await r.json();
}

function switchTab(t){
  document.querySelectorAll(".pane").forEach(p=>p.classList.toggle("on", p.id==="pane-"+t));
  document.querySelectorAll(".tab").forEach(b=>b.classList.toggle("on", b.dataset.t===t));
}

function render(){
  if(!S) return;
  const pill = document.getElementById("stPill");
  if(S.encoding){
    pill.textContent = S.paused ? "일시정지" : `진행 ${Math.round(S.progress||0)}%`;
    pill.className = "st-pill " + (S.paused ? "pause" : "run");
  } else if(S.busy){
    pill.textContent = "스캔 중"; pill.className = "st-pill run";
  } else {
    pill.textContent = "대기"; pill.className = "st-pill";
  }
  const eta = S.eta || {};
  document.getElementById("etaMain").textContent = eta.headline || "선택 없음";
  document.getElementById("etaSub").textContent = eta.count ? (eta.from_sched ? "예약 시작 기준" : "지금 시작 기준") : "";
  const cfg = S.settings || {};
  const encShort = (S.encoders && S.encoders[cfg.enc] ? S.encoders[cfg.enc].split(" ")[0] : cfg.enc || "CPU");
  const mShort = cfg.merge_mode==="copy" ? "단순합침" : (cfg.merge_mode==="max_res" ? "최대해상도" : "원본유지·MKV");
  document.getElementById("hdrCfg").textContent = `${encShort} · Q${cfg.q} · ${cfg.res} · 동시${cfg.par} · ${mShort}`;
  document.getElementById("hdrMsg").textContent = S.msg || "";
  const pw = document.getElementById("progWrap");
  pw.classList.toggle("show", !!S.encoding);
  document.getElementById("progBar").style.width = `${Math.min(100, Math.max(0, S.progress||0))}%`;

  // 파일 목록
  const fl = document.getElementById("fileList");
  if(!S.items || !S.items.length){
    fl.innerHTML = `<div class="empty"><p>불러온 영상이 없습니다.<br>폴더를 골라 스캔해 주세요.</p><button onclick="openFolderModal()">폴더 불러오기</button></div>`;
  } else {
    fl.innerHTML = S.items.map(it=>{
      const isDone = !it.bad && /^(완료|합침 완료|단순 합침|합쳐서|결과 있음)/.test(it.status||"");
      const cellCls = it.bad ? "bad" : (it.checked ? "on" : (isDone ? "done" : ""));
      const cellMark = it.bad ? "!" : "";
      const mCls = it.merge ? (it.merge % 2 === 0 ? "mbtn g2" : "mbtn on") : "mbtn";
      const mTxt = it.merge ? mBadge(it.merge) : "합침";
      const stSpan = it.bad ? `<span class="err">${esc(it.status)}</span>` :
                     (isDone ? `<span class="ok">${esc(it.ratio||it.status)}</span>` : `<span>${esc(it.status||"")}</span>`);
      return `<div class="item ${it.checked?'ck':''}" onclick="toggleItem('${esc(it.iid)}')">
        <div class="cell ${cellCls}">${cellMark}</div>
        <div class="info">
          <div class="name">${esc(it.label)}</div>
          <div class="sub"><span>${esc(it.res)}</span><span>${esc(it.codec)}</span><span>${esc(it.size)}</span>${stSpan}</div>
        </div>
        <div class="right">
          <div class="dur">${esc(it.dur)}</div>
          <button class="${mCls}" onclick="event.stopPropagation();cycleMerge('${esc(it.iid)}')">${mTxt}</button>
        </div>
      </div>`;
    }).join("");
  }

  // 설정 탭 초기화/동기화
  if(!cfgInited && S.encoders){
    document.getElementById("cfgEnc").innerHTML = Object.entries(S.encoders).map(([k,v])=>`<option value="${esc(k)}">${esc(v)}</option>`).join("");
    document.getElementById("cfgQ").innerHTML = Array.from({length:19},(_,i)=>16+i).map(v=>`<option value="${v}">${v}</option>`).join("");
    document.getElementById("cfgRes").innerHTML = (S.res_options||[]).map(v=>`<option value="${esc(v)}">${esc(v)}</option>`).join("");
    document.getElementById("cfgPre").innerHTML = (S.presets||[]).map(v=>`<option value="${esc(v)}">${esc(v)}</option>`).join("");
    document.getElementById("cfgMerge").innerHTML = Object.entries(S.merge_modes||{}).map(([k,v])=>`<option value="${esc(k)}">${esc(v)}</option>`).join("");
    document.getElementById("oneAct").innerHTML = (S.schedule && S.schedule.acts || ["인코딩 시작","컴퓨터 끄기"]).map(v=>`<option value="${esc(v)}">${esc(v)}</option>`).join("");
    cfgInited = true;
  }
  if(cfgInited){
    document.getElementById("cfgEnc").value = cfg.enc;
    document.getElementById("cfgQ").value = String(cfg.q);
    document.getElementById("cfgRes").value = cfg.res;
    document.getElementById("cfgPre").value = cfg.preset;
    document.getElementById("cfgPar").value = String(cfg.par);
    document.getElementById("cfgMerge").value = cfg.merge_mode || "keep_res";
    document.getElementById("mergeHint").textContent = MERGE_DESC[cfg.merge_mode] || "";
    const ad = document.getElementById("autoDelPill");
    ad.textContent = cfg.auto_del ? "켜짐" : "꺼짐";
    ad.classList.toggle("on", !!cfg.auto_del);
  }

  // 예약 탭
  const sc = S.schedule || {};
  const offOn = !!sc.off_after;
  ["offAfterPill","footOffBadge"].forEach(id=>{
    const el = document.getElementById(id);
    el.textContent = offOn ? "켜짐" : "꺼짐";
    el.classList.toggle("on", offOn);
  });
  const favs = sc.favs || [];
  document.getElementById("favList").innerHTML = favs.length ? favs.map((f,idx)=>`
    <div class="fav-item ${f.on?'on':''}" onclick="schedAct({action:'toggle_fav',index:${idx}})">
      <div>
        <div class="fav-t">${esc(f.time)} · ${esc(f.act)}</div>
        <div class="fav-s">${esc(f.days_text)}${f.next_text ? ' · 다음: '+esc(f.next_text) : ''}</div>
      </div>
      <span class="sw-pill ${f.on?'on':''}">${f.on?'켜짐':'꺼짐'}</span>
    </div>`).join("") : `<div class="fav-s">PC 예약 창에서 즐겨찾기를 등록해 두면 여기서 원터치로 켜고 끌 수 있습니다.</div>`;

  const ones = sc.sched || [];
  document.getElementById("oneList").innerHTML = ones.map((e,idx)=>`
    <div class="fav-item">
      <div><div class="fav-t" style="font-size:17px">${esc(e.when)} · ${esc(e.act)}</div><div class="fav-s">${esc(e.state)}</div></div>
      <button class="delbtn" onclick="schedAct({action:'del_one',index:${idx}})">삭제</button>
    </div>`).join("");

  // 하단 실행 버튼
  const fb = document.getElementById("footBtns");
  if(S.encoding){
    fb.innerHTML = `<button class="sctl" onclick="ctrl('${S.paused?'resume':'pause'}')">${S.paused?'재개':'일시정지'}</button>
                    <button class="sctl stop" onclick="if(confirm('인코딩을 중지할까요?'))ctrl('stop')">중지</button>`;
  } else {
    const cnt = eta.count || 0;
    fb.innerHTML = `<button class="go" ${cnt?'':'disabled'} onclick="ctrl('start')">${cnt ? `선택 ${cnt}개 인코딩 시작` : '인코딩할 파일을 선택하세요'}</button>`;
  }
}

async function refresh(){
  try{ S = await api("/api/state"); render(); }catch(e){}
}
async function toggleItem(iid){ await api("/api/toggle", {iid}); await refresh(); }
async function batchToggle(action){
  if(action==="clear" && !confirm("목록을 비울까요? (원본 파일은 지워지지 않습니다)")) return;
  await api("/api/toggle", {action}); await refresh();
}
async function cycleMerge(iid){ await api("/api/merge_group", {iid}); await refresh(); }
async function saveCfg(encChanged){
  const body = {
    enc: document.getElementById("cfgEnc").value,
    q: Number(document.getElementById("cfgQ").value),
    res: document.getElementById("cfgRes").value,
    preset: document.getElementById("cfgPre").value,
    par: Number(document.getElementById("cfgPar").value),
    merge_mode: document.getElementById("cfgMerge").value,
    enc_changed: !!encChanged
  };
  await api("/api/settings", body);
  await refresh();
  showToast("설정을 반영했습니다");
}
async function toggleAutoDel(){
  if(!S) return;
  await api("/api/settings", {auto_del: !S.settings.auto_del});
  await refresh();
}
async function ctrl(action){
  const r = await api("/api/control", {action});
  if(r && r.error) showToast(r.error);
  await refresh();
}
async function schedAct(body){
  const r = await api("/api/schedule", body);
  if(r && r.error) showToast(r.error);
  else if(body.action==="add_one") showToast("예약을 추가했습니다");
  await refresh();
}
function setQuick(h, m, act){
  pickH = h; pickM = m; openGrid = ""; renderTimeGrids();
  const sel = document.getElementById("oneAct");
  for(const o of sel.options){ if(o.value===act){ sel.value=act; break; } }
}
function addOneSched(){
  schedAct({action:"add_one", time:`${pad2(pickH)}:${pad2(pickM)}`, act:document.getElementById("oneAct").value});
}

async function openFolderModal(){
  document.getElementById("folderModal").classList.add("open");
  await browseDir(curDir);
}
function closeFolderModal(){ document.getElementById("folderModal").classList.remove("open"); }
async function browseDir(p){
  const d = await api("/api/dirs?path=" + encodeURIComponent(p||""));
  if(d.error){ showToast(d.error); return; }
  curDir = d.path || ""; curParent = d.parent || "";
  document.getElementById("dirInput").value = curDir;
  const dl = document.getElementById("dirList");
  const rows = [];
  if(curDir) rows.push(`<div class="drow" onclick="browseDir('')"><span>드라이브 목록으로</span><span></span></div>`);
  for(const x of (d.dirs||[])){
    rows.push(`<div class="drow" onclick="browseDir('${esc(x.path).replace(/\\/g,"\\\\")}')"><span>${esc(x.name)}</span><span style="color:var(--green);font-size:13px">${x.videos ? '영상 '+x.videos+'개' : ''}</span></div>`);
  }
  dl.innerHTML = rows.length ? rows.join("") : `<div class="empty"><p>하위 폴더가 없습니다 (현재 폴더 영상 ${d.videos||0}개)</p></div>`;
}
async function scanCurrentDir(){
  const p = document.getElementById("dirInput").value.trim() || curDir;
  if(!p){ showToast("스캔할 폴더를 먼저 선택하세요"); return; }
  const r = await api("/api/scan", {path: p});
  if(r && r.error){ showToast(r.error); return; }
  closeFolderModal();
  showToast("폴더 스캔을 시작했습니다");
  await refresh();
}

refresh();
setInterval(refresh, 2000);
</script>
</body>
</html>
"""


class RemoteWebServer:
    """표준 ThreadingHTTPServer 기반 폰 원격 서버."""

    def __init__(self, bridge, host="0.0.0.0", port=8780):
        self.bridge = bridge
        self.host = host
        self.port = port
        self._srv = None
        self._thread = None
        self.urls = []

    def start(self):
        if self._srv is not None:
            return
        bridge = self.bridge

        class Handler(BaseHTTPRequestHandler):
            def _send(self, code, data, ctype="application/json; charset=utf-8"):
                body = data.encode("utf-8") if isinstance(data, str) else data
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)

            def _read_json(self):
                n = min(int(self.headers.get("Content-Length", "0") or 0), 65536)
                raw = self.rfile.read(n) if n else b"{}"
                try:
                    return json.loads(raw.decode("utf-8", "replace"))
                except Exception:
                    return {}

            def do_GET(self):
                u = urllib.parse.urlsplit(self.path)
                if u.path == "/":
                    self._send(200, MOBILE_HTML, "text/html; charset=utf-8")
                elif u.path == "/api/state":
                    self._send(200, json.dumps(bridge.get_state(), ensure_ascii=False))
                elif u.path == "/api/dirs":
                    qs = urllib.parse.parse_qs(u.query)
                    p = (qs.get("path") or [""])[0]
                    self._send(200, json.dumps(list_dirs(p), ensure_ascii=False))
                else:
                    self._send(404, json.dumps({"error": "not found"}))

            def do_POST(self):
                u = urllib.parse.urlsplit(self.path)
                body = self._read_json()
                try:
                    if u.path == "/api/scan":
                        res = bridge.scan(body.get("path", ""))
                    elif u.path == "/api/toggle":
                        res = bridge.toggle(body)
                    elif u.path == "/api/merge_group":
                        res = bridge.merge_group(body.get("iid", ""))
                    elif u.path == "/api/settings":
                        res = bridge.update_settings(body)
                    elif u.path == "/api/control":
                        res = bridge.control(body.get("action", ""))
                    elif u.path == "/api/schedule":
                        res = bridge.schedule_action(body)
                    else:
                        self._send(404, json.dumps({"error": "not found"}))
                        return
                    self._send(200, json.dumps(res, ensure_ascii=False))
                except Exception as ex:
                    self._send(500, json.dumps({"error": str(ex)}, ensure_ascii=False))

            def log_message(self, *_):
                pass

        self._srv = ThreadingHTTPServer((self.host, self.port), Handler)
        self.port = self._srv.server_address[1]
        self.urls = detect_access_urls(self.port)
        self._thread = threading.Thread(target=self._srv.serve_forever, daemon=True)
        self._thread.start()

    def stop(self):
        if self._srv is None:
            return
        try:
            self._srv.shutdown()
            self._srv.server_close()
        except Exception:
            pass
        self._srv = None
        self._thread = None
        self.urls = []

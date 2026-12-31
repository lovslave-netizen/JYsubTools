# JY_Encoder 합치기 3종 · 포켓 시간표 PC UI · 폰 전용 원격 웹 구현 계획

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `JY_Encoder`에 합치기 3종(원본 해상도 유지·MKV / 가장 큰 해상도 맞춤 / 단순 합치기), 파일별 재생시간 열, 예약 시작 기준 예상 완료 시각, 포켓 시간표(`Timetable Rack`) PC 단순화 UI 및 내장 폰 원격 웹 서버를 구현한다.

**Architecture:** 기존 단일 파일 `tools/encoder/인코딩도구.pyw`에 합치기 3종 엔진·예상 완료 계산·포켓 시간표 Tkinter UI를 통합하고, 폰 원격 웹 서버와 모바일 웹 화면은 외부 패키지 없는 표준 라이브러리 모듈 `tools/encoder/remote_web.py`로 분리한다. `scripts/build.py`의 PyInstaller `--paths`에 툴 폴더를 추가해 배포 빌드에서도 `remote_web`이 정상 포함되게 한다.

**Tech Stack:** Python 3, Tkinter/ttk, ffmpeg/ffprobe, `http.server.ThreadingHTTPServer`, HTML/CSS/JS (인라인 단일 페이지, 외부 의존성 없음)

**Spec:** `docs/superpowers/specs/2027-01-01-encoder-merge-ui-remote-design.md` 및 `.impeccable/mocks/decision/enc-rack.html` (Timetable Rack, `seed:1b29ff49f8850201`)

## Global Constraints
- 사용자에게 노출되는 모든 문구·버튼·오류 메시지는 쉬운 한국어로 작성한다.
- 외부 파이썬 패키지 추가 없이 파이썬 표준 라이브러리와 Tkinter만 사용한다.
- 기존 PC 기능(JYPlayer 나란히 비교, 폴더 열기, 캐시, 합치기 기록, 줄어든 원본 삭제, 잘못된 인코딩 결과 삭제, 자동 업데이트)을 유지한다.
- `UI_FONT = 12` 큰 글자 기준을 유지한다.
- 작업 중 git commit/push/배포는 하지 않는다 (사용자가 "올려"라고 할 때만).
- 편집 후 파일 크기가 0바이트가 아닌지 항상 확인한다.

## Review Focus
1. **원본 해상도 유지 합치기(`keep_res`) 중 중지/실패**: 임시 조각 `.mkv` 파일들과 concat 목록 텍스트 파일이 폴더에 남지 않고 모두 정리되어야 한다.
2. **단순 합치기(`copy`)의 원본/결과 보호**: 결과가 원본 합계보다 1~2% 커도 자동 삭제되면 안 되고, `줄어든 원본 삭제` 버튼으로 원본이 지워져서도 안 되며, 다음 스캔 시 `합침_` 결과 파일 처리와 충돌하지 않아야 한다.
3. **경로에 작은따옴표(`'`)나 한글·공백이 있는 파일 합치기**: ffmpeg concat demuxer 목록 파일(`list.txt`)에서 작은따옴표 이스케이프(`'\''`)와 UTF-8 경로가 깨지지 않아야 한다.
4. **폰 웹 서버와 Tkinter 메인 스레드 동시 접근**: 웹 API 요청 스레드가 Tk 위젯을 직접 건드리면 크래시가 나므로, 모든 UI 상태 읽기/쓰기는 `app.after(0, ...)` 기반 스레드 안전 브리지를 통해 메인 스레드에서 실행되어야 한다.
5. **예약 시작 시각 기준 예상 완료 시각**: 대기 중인 `인코딩 시작` 예약이 1회 예약과 즐겨찾기 반복 예약에 모두 있을 때 가장 빠른 미래 시각을 선택하고, 예약이 없거나 이미 인코딩 중이면 현재 시각 기준으로 계산해야 한다.

---

### Task 1: 합치기 3종 엔진 (`keep_res` · `max_res` · `copy`) 및 ffmpeg 실제 검증

**Files:**
- Modify: `tools/encoder/인코딩도구.pyw`
- Create: `tests/test_encoder_merge_and_remote.py`

**Interfaces:**
- Produces:
  - `MERGE_MODES = {"keep_res": "원본 해상도 유지 · MKV", "max_res": "가장 큰 해상도 맞춤", "copy": "단순 합치기 (재인코딩 없음)"}`
  - `write_concat_list(paths: list[str], list_path: str) -> None`
  - `check_copy_compat(items: list[tuple[str, dict]]) -> list[str]` (불일치 경고 문구 목록, 모두 호환이면 `[]`)
  - `build_copy_merge_cmd(list_path: str, dst: str) -> list[str]`
  - `build_keep_res_seg_cmd(src: str, dst: str, enc: str, q: int, preset: str, info: dict, any_audio: bool, hmax: int = 0) -> list[str]`
  - `build_merge_cmd(items: list[tuple[str, dict]], dst: str, enc: str, q: int, preset: str, hmax: int = 0) -> list[str]` (최대 픽셀 해상도 기준)
  - `App.merge_path(its, mode="keep_res") -> str` (`keep_res`는 `h265_합침_...mkv`, `max_res`는 `h265_합침_...mp4|mkv`, `copy`는 `합침_...<원본확장자>`)

- [ ] **Step 1: 합치기 3종 테스트 작성 (`tests/test_encoder_merge_and_remote.py`)**
  - `test_write_concat_list_escapes_quotes`: 한글·공백·작은따옴표 경로 이스케이프 검증.
  - `test_check_copy_compat`: 코덱/해상도/음성/10bit 일치 시 `[]`, 불일치 시 한국어 경고 문구 반환 검증.
  - `test_merge_path_modes`: `keep_res` → `.mkv` + `h265_합침_`, `copy` → `합침_` + 원본 확장자.
  - `test_real_ffmpeg_three_merge_modes`: 임시 폴더에 `640x360`(2초) + `1280x720`(2초) 합성 MP4 2개와 동일 해상도 `640x360`(2초) 2개를 ffmpeg로 생성한 뒤:
    - `keep_res`: 각 조각 인코딩 → concat MKV 생성, `ffprobe`로 코덱 `hevc`, 총 길이 3.5~4.5초, 임시 파일 0개 확인.
    - `max_res`: 결과 해상도가 작은 첫 영상(`640x360`)이 아니라 큰 영상(`1280x720`)인지 `ffprobe`로 확인.
    - `copy`: 동일 해상도 2개 무손실 합치기 후 원본 코덱 유지 및 총 길이 3.5~4.5초 확인.

- [ ] **Step 2: 테스트 실행해 실패 확인**
  - Run: `python -m unittest tests.test_encoder_merge_and_remote -v`
  - Expected: `ImportError` 또는 `AttributeError`로 실패.

- [ ] **Step 3: `tools/encoder/인코딩도구.pyw`에 합치기 3종 구현**
  - `MERGE_MODES`, `write_concat_list`, `check_copy_compat`, `build_copy_merge_cmd`, `build_keep_res_seg_cmd` 추가.
  - `build_merge_cmd`에서 기준 해상도를 `items[0]` 대신 픽셀 수 최대 영상(`max(items, key=lambda x: pixels(x[1]["res"]))`)으로 변경.
  - `App.merge_path(its, mode)` 업데이트 및 `self.merge_mode` 설정 저장/복원(기본값 `"keep_res"`).
  - `App.start()` 합치기 확인 창에 현재 `merge_mode` 설명과 경고 표시 (`copy` 불일치 경고, `keep_res` PC 플레이어·MKV 안내, `max_res` 최대 해상도 안내).
  - `App._do_job()`에서 `merge_mode` 분기:
    - `keep_res`: 임시 폴더/파일(`.part_seg_N.mkv`, `.part_list.txt`)로 각 조각 순차 인코딩(전체 길이 대비 누적 진행률 갱신) → `-f concat -safe 0 -i list -c copy` 결합 → `finally`에서 임시 파일 전부 삭제.
    - `copy`: `write_concat_list` + `build_copy_merge_cmd` 실행, 자동 삭제(`new >= orig_size`) 건너뛰기, `mout`에 `copy=True` 표시해 `delete_originals()` 대상에서 제외, 상태 `"단순 합침 완료"`.
    - `max_res`: 기존 단일 ffmpeg 실행(최대 해상도 기준).

- [ ] **Step 4: 테스트 실행해 통과 확인**
  - Run: `python -m unittest tests.test_encoder_merge_and_remote -v`
  - Expected: 모든 합치기 테스트 PASS.

---

### Task 2: `재생시간` 열 추가 및 예약 시작 시각 기준 예상 완료 시각 계산

**Files:**
- Modify: `tools/encoder/인코딩도구.pyw`
- Modify: `tests/test_encoder_merge_and_remote.py`

**Interfaces:**
- Produces:
  - `next_start_schedule(sched: list[dict], favs: list[dict], now_ts: float | None = None) -> float | None`
  - `calc_eta(selected_items: list[dict], speed_px_per_sec: float | None, par: int, start_ts: float | None = None, now_ts: float | None = None) -> dict`
    - 반환: `{"count": int, "total_dur": float, "est_sec": float | None, "start_ts": float, "end_ts": float | None, "from_sched": bool, "headline": str, "detail": str}`

- [ ] **Step 1: `calc_eta` 및 `next_start_schedule` 테스트 추가**
  - `test_next_start_schedule_picks_earliest`: 1회 예약 + 켜진 즐겨찾기 예약 중 가장 빠른 미래 `인코딩 시작` 시각 반환, 꺼진 즐겨찾기/완료 예약 무시.
  - `test_calc_eta_with_schedule`: 예약 시작 시각(20:00)이 있으면 `from_sched=True`, `end_ts = start_ts + est_sec`, `headline`에 `20:00 시작 → ...` 포함 확인.
  - `test_calc_eta_without_speed`: 측정 속도 없을 때 `est_sec=None`, 안내 문구 반환.

- [ ] **Step 2: 테스트 실행해 실패 확인**
  - Run: `python -m unittest tests.test_encoder_merge_and_remote -v`

- [ ] **Step 3: `tools/encoder/인코딩도구.pyw`에 `next_start_schedule`, `calc_eta`, `재생시간` 열 구현**
  - `Treeview` 열 목록에 `"dur"` (`재생시간`, 폭 92, 우측/가운데 정렬) 추가, `_row_values`에 `fmt_len(i["duration"])` 반환, `sort_by`에 `"dur": i["duration"]` 추가.
  - `update_summary()`가 `calc_eta()`를 사용해 상단 반전 완료 시각 플레이트와 요약 라벨을 함께 갱신하도록 연결.

- [ ] **Step 4: 테스트 실행해 통과 확인**
  - Run: `python -m unittest tests.test_encoder_merge_and_remote -v`

---

### Task 3: 포켓 시간표 (`Timetable Rack`) PC 화면 단순화

**Files:**
- Modify: `tools/encoder/인코딩도구.pyw`

**Interfaces:**
- Consumes: `MERGE_MODES`, `calc_eta`, `next_start_schedule`
- Produces:
  - `THEME` 색상 토큰 상수 (`SLATE="#1b2024"`, `IVORY="#f4efe2"`, `IVORY_ALT="#e8e1cf"`, `SEL_ROW="#e4dbc4"`, `VERMILION="#d94e28"`, `GREEN="#227a56"`, `INK="#1b2024"`, `MUTED="#5a6268"`)
  - `App.open_settings()` — 인코딩 설정 팝업 창(인코더 드롭다운, 품질, 해상도, 속도, 동시 작업, 합치기 방식 3종, 커지면 자동 삭제, 폰 원격 웹 켜기/끄기·포트·접속 주소)
  - `App._toggle_ov_panel()` — `▸ 줄마다 따로 설정` 접기/펼치기 토글
  - `App._upd_cfg_summary()` — 2행 도구 띠의 현재 설정 한 줄 요약 갱신

- [ ] **Step 1: 포켓 시간표 색상 토큰 및 ttk 스타일 구성 (`_big_fonts`)**
  - `clam` 테마 기반으로 `Treeview`(아이보리 바탕 `#f4efe2`, 진한 헤더, 선택 행 `#e4dbc4`, 체크 행 음영, 오류 버밀리온 `#d94e28`, 완료 보틀그린 `#227a56`), 진행 막대(보틀그린), 슬레이트 헤더 바, 버밀리온 시작 버튼을 `enc-rack.html` 시안 그대로 구현.
  - `UI_FONT = 12` 유지.

- [ ] **Step 2: 상단 레이아웃 단순화 (`_ui`)**
  - **1행 — 슬레이트 헤더 (`#1b2024`, 하단 버밀리온 구분선 `#d94e28`)**:
    - 좌측: `JY_Encoder` 제목 + **아이보리 반전 예상 완료 시각 플레이트**(`self.eta_plate`, 예 `20:00 → 내일 08:15`) + 선택 개수·총 재생시간 요약(`self.sumlbl`)
    - 우측: `[예약]` `[⚙ 설정]` `[인코딩 시작]` (버밀리온 강조 버튼)
  - **2행 — 압축 도구 띠 (`#e8e1cf`)**:
    - 좌측: `[폴더]` `[파일]` `[비우기]` `[선택 ▾]`(드롭다운: 전체 선택 / 전체 해제 / H.265 아닌 것만 / 인코딩 안 한 것만) `[정리 ▾]`(드롭다운: 줄어든 원본 삭제 / 잘못된 인코딩 결과 삭제)
    - 우측: 현재 설정 요약 라벨(`self.cfg_lbl`) + `[▸ 따로 설정]` 접기/펼치기 버튼
  - **접히는 패널**: 평소 숨김, 토글 시 `줄마다 따로 설정` 줄 표시.
  - **가운데 — 넓은 아이보리 파일 표 (`재생시간` 열 포함)**
  - **하단 — 슬레이트 제어 바 (`#1b2024`)**: 진행 막대 + 상태 메시지/폰 접속 주소/예약 표시 + `[대기 제거]` `[일시정지]` `[중지]`

- [ ] **Step 3: 설정 팝업(`open_settings`)과 단순화 예약 창(`open_schedule`) 구현**
  - `open_settings()`: 인코더 드롭다운, 품질, 해상도, 속도, 동시 작업, 합치기 방식(3종 + 한 줄 설명), "원본보다 커지면 결과 자동 삭제", 폰 원격 웹 주소 표시 및 켜기/끄기. 변경 즉시 `_upd_cfg_summary()`와 `_save_settings()` 반영.
  - `open_schedule()`: 맨 위에 큰 `인코딩 끝나면 컴퓨터 끄기` 스위치와 `자주 쓰는 예약 (큰 켜기/끄기 버튼)`을 우선 배치하고, `한 번만 예약`은 아래에 간결하게 정리.

- [ ] **Step 4: 문법 검사 및 PC 창 실행 스모크 테스트**
  - Run: `python -m py_compile tools\encoder\인코딩도구.pyw`
  - Expected: 종료코드 0, 파일 크기 > 0.

---

### Task 4: 폰 전용 원격 웹 서버 내장 (`remote_web.py`) 및 빌드 경로 업데이트

**Files:**
- Create: `tools/encoder/remote_web.py`
- Modify: `tools/encoder/인코딩도구.pyw`
- Modify: `scripts/build.py`
- Modify: `tests/test_encoder_merge_and_remote.py`

**Interfaces:**
- Consumes: `App`의 상태/명령 콜백 딕셔너리 또는 브리지 메서드(`run_on_ui(fn)`)
- Produces:
  - `tools/encoder/remote_web.py`:
    - `detect_access_urls(port: int) -> list[str]` (Tailscale `100.x.x.x` 우선 + 로컬 IP)
    - `list_dirs(path: str | None = None) -> dict` (드라이브 목록 또는 하위 폴더 + 영상 파일 개수)
    - `RemoteWebServer(app_bridge, host="0.0.0.0", port=8780)` — `.start()`, `.stop()`, `.port`, `.urls`
    - HTTP API:
      - `GET /` — 포켓 시간표(`Timetable Rack`) 폰 전용 웹 UI (390px 최적화, 큰 터치 버튼, 상단 반전 완료 시각 고정, 목록/설정/예약 3탭)
      - `GET /api/state` — 항목 목록(재생시간·코덱·해상도·크기·체크·합치기·상태), ETA(`calc_eta`), 설정, 예약 목록, 진행률, 인코딩/일시정지 상태
      - `GET /api/dirs?path=...` — 폴더 탐색기
      - `POST /api/scan` — `{"path": "..."}` 폴더 스캔
      - `POST /api/toggle` — `{"iid": "..."}` 체크 토글 / `{"action": "all"|"none"|"not_encoded"|"non_hevc"|"clear"}`
      - `POST /api/merge_group` — `{"iid": "..."}` 합치기 번호 순환
      - `POST /api/settings` — 인코더·품질·해상도·속도·동시작업·합치기 방식·자동삭제 변경
      - `POST /api/control` — `{"action": "start"|"pause"|"resume"|"stop"}`
      - `POST /api/schedule` — `{"action": "toggle_off_after"|"toggle_fav"|"add_one"|"del_one", ...}`

- [ ] **Step 1: 원격 웹 API 및 폴더 탐색기 테스트 추가 (`tests/test_encoder_merge_and_remote.py`)**
  - `test_list_dirs_and_remote_api`: 임시 포트(`port=0`)로 `RemoteWebServer`를 가짜 브리지로 띄워 `GET /`, `GET /api/state`, `GET /api/dirs`, `POST /api/toggle`, `POST /api/settings`, `POST /api/schedule` 응답 코드 200 및 JSON 필드 검증 후 `.stop()`.

- [ ] **Step 2: 테스트 실행해 실패 확인**
  - Run: `python -m unittest tests.test_encoder_merge_and_remote -v`

- [ ] **Step 3: `tools/encoder/remote_web.py` 구현**
  - 포켓 시간표(`Timetable Rack`) 모바일 웹 화면(`enc-rack.html`의 우측 폰 시안 그대로: 슬레이트 헤더 `#1b2024`, 버밀리온 구분선 `#d94e28`, 아이보리 반전 완료 시각 플레이트 `#f4efe2`, 큰 터치 체크 행, 재생시간 우측 고정폭 표시, 보틀그린 `끝나면 컴퓨터 끄기` 스위치, 버밀리온 시작 버튼, 하단 3탭 `목록 / 설정 / 예약`, 폴더 탐색 모달, 2초 주기 자동 새로고침).
  - `craft-floor.md` 기준 준수: 고대비 ≥4.5:1, 포커스 링, 커스텀 스크롤바/선택색, `tabular-nums`, 빈/로딩/오류 상태 처리, SVG 아이콘(유니코드 이모지 대체 금지).

- [ ] **Step 4: `tools/encoder/인코딩도구.pyw` 연동 및 `scripts/build.py` `--paths` 추가**
  - `App`에 스레드 안전 `run_on_ui(fn)` 메서드와 원격 서버 시작/종료(`remote_enabled` 설정 기본 `True`, `remote_port` 기본 `8780`) 연동. 창 종료 시 서버 정리.
  - `scripts/build.py`의 `build_tools()`에 `"--paths", os.path.dirname(os.path.join(ROOT, t["entry"]))` 추가.

- [ ] **Step 5: 테스트 실행해 통과 확인**
  - Run: `python -m unittest tests.test_encoder_merge_and_remote -v`
  - Expected: 전체 테스트 PASS.

---

### Task 5: 전체 검증, Finish Review 및 `DESIGN.md` 기록

**Files:**
- Create: `DESIGN.md` (또는 `docs/encoder-DESIGN.md` — JYsubTools에 아직 DESIGN.md가 없으므로 루트 `DESIGN.md`에 JY_Encoder 포켓 시간표 시스템 기록)
- Verify: `tools/encoder/인코딩도구.pyw`, `tools/encoder/remote_web.py`, `scripts/build.py`

- [ ] **Step 1: 전체 단위/통합 테스트 및 문법 검사 실행**
  - Run: `python -m py_compile tools\encoder\인코딩도구.pyw tools\encoder\remote_web.py scripts\build.py`
  - Run: `python -m unittest tests.test_encoder_merge_and_remote -v`

- [ ] **Step 2: 모바일 원격 웹 실제 렌더링 확인 (헤드리스 Edge 스크린샷)**
  - 임시 서버로 모바일 웹(`390x844`)을 렌더링해 스크린샷을 찍어 `read_file`로 직접 눈으로 확인하고, 잘림·대비·겹침 이슈가 있으면 수정.

- [ ] **Step 3: `DESIGN.md` 작성 및 사용자 화면 테스트 안내**
  - `DESIGN.md`에 확정된 포켓 시간표(`Timetable Rack`) 색상 토큰·타이포·상태 마크·레이아웃 규율 기록.
  - 사용자에게 PC 앱 실행 명령과 폰 원격 접속 주소를 전체 경로로 안내하고 테스트 요청.

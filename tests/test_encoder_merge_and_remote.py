import importlib.machinery
import importlib.util
import os
import subprocess
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ENC_PATH = os.path.join(REPO, "tools", "encoder", "인코딩도구.pyw")


def load_encoder_module():
    loader = importlib.machinery.SourceFileLoader("jy_encoder_mod", ENC_PATH)
    spec = importlib.util.spec_from_loader("jy_encoder_mod", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def make_clip(ffmpeg, path, size="640x360", dur=2, color="navy", freq=440):
    cmd = [
        ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
        "-f", "lavfi", "-i", f"color=c={color}:s={size}:r=24:d={dur}",
        "-f", "lavfi", "-i", f"sine=frequency={freq}:sample_rate=48000:duration={dur}",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k",
        path,
    ]
    subprocess.run(cmd, check=True)


class TestMergeModes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = load_encoder_module()

    def test_write_concat_list_escapes_quotes(self):
        with tempfile.TemporaryDirectory() as td:
            lp = os.path.join(td, "list.txt")
            paths = [
                os.path.join(td, "한글 영상 1.mp4"),
                os.path.join(td, "it's a test.mp4"),
            ]
            self.mod.write_concat_list(paths, lp)
            with open(lp, encoding="utf-8") as f:
                txt = f.read()
            self.assertIn("한글 영상 1.mp4", txt)
            self.assertIn(r"it'\''s a test.mp4", txt)

    def test_check_copy_compat(self):
        a = ("a.mp4", {"codec": "h264", "res": "1920x1080", "audio": True, "tenbit": False})
        b = ("b.mp4", {"codec": "h264", "res": "1920x1080", "audio": True, "tenbit": False})
        c = ("c.mp4", {"codec": "hevc", "res": "1280x720", "audio": False, "tenbit": True})
        self.assertEqual(self.mod.check_copy_compat([a, b]), [])
        warns = self.mod.check_copy_compat([a, c])
        self.assertTrue(len(warns) >= 3)
        joined = " ".join(warns)
        self.assertIn("코덱", joined)
        self.assertIn("해상도", joined)

    def test_merge_path_modes(self):
        dummy = self.mod.App.__new__(self.mod.App)
        its = [{"path": r"C:\vid\clip1.mp4"}, {"path": r"C:\vid\clip2.mp4"}]
        self.assertEqual(
            os.path.basename(dummy.merge_path(its, "keep_res")),
            "h265_합침_clip1_외1개.mkv",
        )
        self.assertEqual(
            os.path.basename(dummy.merge_path(its, "max_res")),
            "h265_합침_clip1_외1개.mp4",
        )
        self.assertEqual(
            os.path.basename(dummy.merge_path(its, "copy")),
            "합침_clip1_외1개.mp4",
        )

    def test_real_ffmpeg_three_merge_modes(self):
        ffmpeg = self.mod.FFMPEG
        with tempfile.TemporaryDirectory() as td:
            c_small1 = os.path.join(td, "small1.mp4")
            c_small2 = os.path.join(td, "small2.mp4")
            c_big = os.path.join(td, "big.mp4")
            make_clip(ffmpeg, c_small1, "640x360", 2, "navy", 440)
            make_clip(ffmpeg, c_small2, "640x360", 2, "darkgreen", 520)
            make_clip(ffmpeg, c_big, "1280x720", 2, "maroon", 660)

            i_s1 = self.mod.probe(c_small1)
            i_s2 = self.mod.probe(c_small2)
            i_big = self.mod.probe(c_big)
            self.assertIsNotNone(i_s1)
            self.assertIsNotNone(i_big)

            # 1) copy: 동일 해상도 2개 무손실 단순 합치기
            lp = os.path.join(td, "copy_list.txt")
            out_copy = os.path.join(td, "out_copy.mp4")
            self.mod.write_concat_list([c_small1, c_small2], lp)
            cmd_copy = self.mod.build_copy_merge_cmd(lp, out_copy)
            subprocess.run(cmd_copy, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            oi_copy = self.mod.probe(out_copy)
            self.assertEqual(oi_copy["codec"], "h264")
            self.assertGreater(oi_copy["duration"], 3.5)
            self.assertLess(oi_copy["duration"], 4.5)

            # 2) max_res: 작은 영상이 먼저 와도 가장 큰 해상도(1280x720)로 합쳐야 함
            out_max = os.path.join(td, "out_max.mp4")
            cmd_max = self.mod.build_merge_cmd(
                [(c_small1, i_s1), (c_big, i_big)], out_max, "cpu", 28, "fast", 0
            )
            subprocess.run(cmd_max, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            oi_max = self.mod.probe(out_max)
            self.assertEqual(oi_max["codec"], "hevc")
            self.assertEqual(oi_max["res"], "1280x720")
            self.assertGreater(oi_max["duration"], 3.5)

            # 3) keep_res: 각 조각 원본 해상도 그대로 HEVC 인코딩 후 MKV concat
            seg1 = os.path.join(td, "seg1.mkv")
            seg2 = os.path.join(td, "seg2.mkv")
            cmd1 = self.mod.build_keep_res_seg_cmd(c_small1, seg1, "cpu", 28, "fast", i_s1, True, 0)
            cmd2 = self.mod.build_keep_res_seg_cmd(c_big, seg2, "cpu", 28, "fast", i_big, True, 0)
            subprocess.run(cmd1, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            subprocess.run(cmd2, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            self.assertEqual(self.mod.probe(seg1)["res"], "640x360")
            self.assertEqual(self.mod.probe(seg2)["res"], "1280x720")

            lp_k = os.path.join(td, "keep_list.txt")
            out_keep = os.path.join(td, "out_keep.mkv")
            self.mod.write_concat_list([seg1, seg2], lp_k)
            cmd_cat = self.mod.build_copy_merge_cmd(lp_k, out_keep)
            subprocess.run(cmd_cat, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            oi_keep = self.mod.probe(out_keep)
            self.assertEqual(oi_keep["codec"], "hevc")
            self.assertGreater(oi_keep["duration"], 3.5)
            self.assertLess(oi_keep["duration"], 4.5)
            # 길이만 맞고 두 번째 조각이 소리만 나오는 일이 없게, 끝까지 화면이 풀리는지 본다
            r = subprocess.run([ffmpeg, "-hide_banner", "-v", "error", "-i", out_keep, "-an", "-f", "null", "-"],
                               capture_output=True, text=True, encoding="utf-8", errors="replace")
            bad = [x for x in r.stderr.splitlines() if x.startswith("[hevc")]  # 시간표시 경고([null])는 뺀다
            self.assertEqual(bad[:3], [], "합친 영상에 풀리지 않는 화면이 있음")
            # 두 번째 조각의 가운데 픽셀이 실제로 maroon(빨강 계열)인지
            px = subprocess.run([ffmpeg, "-v", "error", "-ss", "3", "-i", out_keep, "-an", "-frames:v", "1",
                                 "-vf", "scale=1:1", "-pix_fmt", "rgb24", "-f", "rawvideo", "-"],
                                capture_output=True).stdout
            self.assertEqual(len(px), 3)
            self.assertGreater(px[0], 90)
            self.assertLess(px[2], 40)


class TestScheduleEta(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = load_encoder_module()

    def test_next_start_schedule_picks_earliest(self):
        now = 1_700_000_000.0
        sched = [
            {"at": now - 60, "act": self.mod.ACT_START, "done": False},
            {"at": now + 7200, "act": self.mod.ACT_START, "done": False},
            {"at": now + 1800, "act": self.mod.ACT_OFF, "done": False},
            {"at": now + 3600, "act": self.mod.ACT_START, "done": True},
        ]
        favs = [
            {"time": "20:00", "act": self.mod.ACT_START, "on": False, "next": now + 1000},
            {"time": "21:00", "act": self.mod.ACT_START, "on": True, "next": now + 5400},
        ]
        got = self.mod.next_start_schedule(sched, favs, now_ts=now)
        self.assertEqual(got, now + 5400)

    def test_calc_eta_with_schedule(self):
        import datetime
        base = datetime.datetime(2027, 1, 1, 18, 0, 0).timestamp()
        sched_start = datetime.datetime(2027, 1, 1, 20, 0, 0).timestamp()
        sel = [{"info": {"duration": 3600, "res": "1920x1080"}, "pct": 0}]
        # work = 3600 * (1920*1080). speed = work / 44100 -> est_sec = 44100 (12시간 15분) -> 다음날 08:15
        speed = (3600 * 1920 * 1080) / 44100.0
        eta = self.mod.calc_eta(sel, speed, par=1, start_ts=sched_start, now_ts=base)
        self.assertTrue(eta["from_sched"])
        self.assertEqual(eta["count"], 1)
        self.assertAlmostEqual(eta["est_sec"], 44100.0, delta=1.0)
        self.assertIn("20:00", eta["headline"])
        self.assertIn("08:15", eta["headline"])

    def test_calc_eta_without_speed(self):
        sel = [{"info": {"duration": 600, "res": "1920x1080"}, "pct": 0}]
        eta = self.mod.calc_eta(sel, None, par=1)
        self.assertIsNone(eta["est_sec"])
        self.assertIn("첫 인코딩", eta["detail"])


class TestRemoteWeb(unittest.TestCase):
    def test_list_dirs_and_remote_api(self):
        import json
        import sys
        import urllib.request

        enc_dir = os.path.join(REPO, "tools", "encoder")
        if enc_dir not in sys.path:
            sys.path.insert(0, enc_dir)
        import remote_web

        with tempfile.TemporaryDirectory() as td:
            sub = os.path.join(td, "여행영상")
            os.makedirs(sub)
            with open(os.path.join(sub, "a.mp4"), "wb") as f:
                f.write(b"0" * 10)
            listing = remote_web.list_dirs(td)
            self.assertEqual(listing["path"], os.path.abspath(td))
            self.assertEqual(listing["dirs"][0]["name"], "여행영상")
            self.assertEqual(listing["dirs"][0]["videos"], 1)

        state = {
            "encoding": False,
            "paused": False,
            "busy": False,
            "progress": 0,
            "msg": "대기",
            "eta": {"count": 1, "total_dur": 600, "est_sec": 300, "from_sched": False,
                    "headline": "지금 → 20:05", "detail": "선택 1개"},
            "settings": {"enc": "cpu", "q": 23, "res": "원본", "preset": "medium",
                         "par": 1, "merge_mode": "keep_res", "auto_del": True},
            "encoders": {"cpu": "CPU (libx265)"},
            "merge_modes": {"keep_res": "원본 해상도 유지 · MKV", "max_res": "가장 큰 해상도 맞춤", "copy": "단순 합치기 (재인코딩 없음)"},
            "res_options": ["원본", "FHD"],
            "presets": ["slow", "medium", "fast"],
            "items": [{"iid": "I1", "label": "clip.mp4", "dur": "10:00", "codec": "h264",
                       "res": "1920x1080", "size": "1.0 GB", "outsize": "", "ratio": "",
                       "status": "", "checked": True, "merge": 0, "bad": False}],
            "schedule": {"off_after": False, "sched": [], "favs": [], "acts": ["인코딩 시작", "컴퓨터 끄기"]},
        }
        calls = []

        class DummyBridge:
            def get_state(self):
                return state
            def scan(self, path):
                calls.append(("scan", path))
                return {"ok": True}
            def toggle(self, body):
                calls.append(("toggle", body))
                return {"ok": True}
            def merge_group(self, iid):
                calls.append(("merge_group", iid))
                return {"ok": True}
            def update_settings(self, body):
                calls.append(("settings", body))
                return {"ok": True}
            def control(self, action):
                calls.append(("control", action))
                return {"ok": True}
            def schedule_action(self, body):
                calls.append(("schedule", body))
                return {"ok": True}

        srv = remote_web.RemoteWebServer(DummyBridge(), host="127.0.0.1", port=0)
        srv.start()
        try:
            base = f"http://127.0.0.1:{srv.port}"
            html = urllib.request.urlopen(base + "/").read().decode("utf-8")
            self.assertIn("JY_Encoder", html)
            self.assertIn("끝나면 컴퓨터 끄기", html)

            st_resp = json.loads(urllib.request.urlopen(base + "/api/state").read().decode("utf-8"))
            self.assertEqual(st_resp["items"][0]["label"], "clip.mp4")

            req = urllib.request.Request(
                base + "/api/toggle",
                data=json.dumps({"iid": "I1"}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            r = json.loads(urllib.request.urlopen(req).read().decode("utf-8"))
            self.assertTrue(r["ok"])
            self.assertEqual(calls[-1], ("toggle", {"iid": "I1"}))
        finally:
            srv.stop()


if __name__ == "__main__":
    unittest.main()

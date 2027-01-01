"""목록 조작: 범위 선택(Shift), 끌어다 넣기/붙여넣기, 인코딩 중 선택 메뉴, 우클릭 실행."""
import os
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.test_encoder_merge_and_remote import load_encoder_module  # noqa: E402


def info(codec="h264"):
    return {"codec": codec, "res": "1280x720", "duration": 5.0, "vdur": 5.0, "bitrate": 1e6,
            "size": 100, "tenbit": False, "audio": True}


class ListOps(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.dir = os.path.normpath(self.td.name)
        self.mod = load_encoder_module()
        self.mod.SETTINGS = os.path.join(self.dir, "s.json")  # 사용자 설정·캐시를 건드리지 않는다
        self.mod.CACHE = os.path.join(self.dir, "c.json")
        self.mod.remote_web = None
        self.app = self.mod.App()
        self.tree = self.app.tree
        self.pump(0.3)

    def tearDown(self):
        self.app.destroy()
        self.td.cleanup()

    def pump(self, sec):
        end = time.time() + sec
        while time.time() < end:
            self.app.update()
            time.sleep(0.01)

    def add(self, n, codec="h264"):
        for k in range(n):
            self.app.q.put(("add", os.path.join(self.dir, f"f{k:02d}.mp4"), info(codec), None, None))
        self.pump(0.4)
        return list(self.tree.get_children())

    def click(self, iid, col, state=0):
        x, y, w, h = self.tree.bbox(iid, col)
        self.tree.event_generate("<ButtonPress-1>", x=x + w // 2, y=y + h // 2, state=state)
        self.tree.event_generate("<ButtonRelease-1>", x=x + w // 2, y=y + h // 2, state=state)
        self.app.update()

    def key(self, seq):
        self.tree.focus_force()
        self.app.update()
        self.tree.event_generate(seq)
        self.app.update()

    def sel(self):
        ids = list(self.tree.get_children())
        return [ids.index(i) for i in self.tree.selection()]

    # ---- 범위 선택
    def test_shift_click_on_any_column(self):
        ids = self.add(6)
        for col in ("name", "sel", "merge"):
            self.click(ids[1], col)
            before = [self.app.items[i]["checked"] for i in ids]
            self.click(ids[4], col, state=0x0001)
            self.assertEqual(self.sel(), [1, 2, 3, 4], col)
            self.assertEqual([self.app.items[i]["checked"] for i in ids], before, "Shift+클릭은 체크를 바꾸지 않는다")

    def test_shift_keys(self):
        ids = self.add(6)
        self.click(ids[2], "name")
        self.key("<Shift-End>")
        self.assertEqual(self.sel(), [2, 3, 4, 5])
        self.key("<Shift-Home>")
        self.assertEqual(self.sel(), [0, 1, 2])
        self.click(ids[2], "name")
        self.key("<Shift-Down>")
        self.key("<Shift-Down>")
        self.assertEqual(self.sel(), [2, 3, 4])
        self.key("<Shift-Up>")
        self.assertEqual(self.sel(), [2, 3])
        self.click(ids[1], "name")
        self.key("<Shift-Next>")
        self.assertEqual(self.sel(), [1, 2, 3, 4, 5])

    def test_end_home_ctrl_a_and_delete(self):
        ids = self.add(6)
        self.click(ids[0], "name")
        self.key("<End>")
        self.assertEqual(self.sel(), [5])
        self.key("<Home>")
        self.assertEqual(self.sel(), [0])
        self.click(ids[3], "sel")       # 선택 칸을 눌러도 이어서 Shift+End → Delete 가 된다
        self.key("<Shift-End>")
        self.key("<Delete>")
        self.assertEqual(list(self.tree.get_children()), ids[:3])
        self.app.select_all_rows()
        self.key("<Delete>")
        self.assertEqual(self.app.items, {})

    # ---- 선택 메뉴
    def test_bulk_check_while_encoding_updates_queue(self):
        ids = self.add(4)
        a = self.app
        a.encoding = a.worker_alive = True
        a.cur_job = [ids[0]]
        a.items[ids[0]]["status"] = "인코딩 중 10%"
        a.queue[:] = [[ids[1]], [ids[2]], [ids[3]]]
        for i in ids[1:]:
            a.items[i]["status"] = "대기 중"
        with mock.patch.object(a, "_spawn_workers"):
            a.set_all(False)
            self.assertEqual(a.queue, [])
            self.assertEqual([a.items[i]["checked"] for i in ids], [True, False, False, False])
            a.set_all(True)
            self.assertEqual(a.queue, [[i] for i in ids[1:]])
            a.select_non_hevc()          # 대기 중인 것을 도로 빼지 않는다
            self.assertEqual(len(a.queue), 3)
            a.select_not_encoded()
            self.assertEqual(len(a.queue), 3)

    def test_bulk_check_while_encoding_leaves_merge_groups(self):
        ids = self.add(3)
        a = self.app
        a.encoding = a.worker_alive = True
        for i in ids[:2]:
            a.items[i]["merge"] = 1
        a.queue[:] = [ids[:2], [ids[2]]]
        with mock.patch.object(a, "_spawn_workers"):
            a.set_all(False)
        self.assertEqual(a.queue, [ids[:2]])

    def test_check_selected_hevc(self):
        ids = self.add(2, "hevc")
        self.tree.selection_set(ids)
        self.app.check_selected(True)
        self.assertTrue(all(self.app.items[i]["checked"] for i in ids))

    # ---- 끌어다 넣기 / 붙여넣기
    def test_drop_mixed_files_and_folder(self):
        sub = os.path.join(self.dir, "폴더 하나", "안쪽")
        os.makedirs(sub)
        one = os.path.join(self.dir, "한 {글} 파일.mp4")
        two = os.path.join(sub, "둘.MOV")
        txt = os.path.join(self.dir, "메모.txt")
        for p in (one, two, txt):
            open(p, "wb").close()
        with mock.patch.object(self.mod, "cached_probe", lambda p, c: (info(), 0)):
            # 실제 놓기와 같은 길: 창에 걸린 Drop 처리에 Tcl 목록으로 넘긴다
            self.assertTrue(self.app.drop_ready)
            self.app.tk.call("set", "jy_drop", (one, txt, os.path.join(self.dir, "폴더 하나")))
            # tkdnd 가 하는 것과 같은 방식으로 %D 를 채워 실행한다
            self.assertEqual(self.app.tk.eval(
                "uplevel #0 [string map [list %D [list $jy_drop]] [bind . <<Drop>>]]"), "copy")
            self.pump(0.5)
        self.assertEqual(sorted(i["path"] for i in self.app.items.values()), sorted([one, two]))

    def test_drop_while_scanning_is_not_lost(self):
        p = os.path.join(self.dir, "a.mp4")
        open(p, "wb").close()
        self.app.busy = True
        with mock.patch.object(self.mod, "cached_probe", lambda p, c: (info(), 0)):
            self.app.add_paths([p])
            self.assertEqual(self.app.items, {})
            self.app.q.put(("scandone", 0))
            self.pump(0.6)
        self.assertEqual([i["path"] for i in self.app.items.values()], [p])

    # ---- 실행
    def test_play_entries(self):
        ids = self.add(2)
        orig = self.app.items[ids[0]]["path"]
        self.assertEqual([x[0] for x in self.app.play_entries(ids[0])], ["원본 실행"])
        out, mout = os.path.join(self.dir, "h265_f00.mp4"), os.path.join(self.dir, "h265_합침_f00_외1개.mkv")
        for p in (out, mout):
            open(p, "wb").close()
        self.app.items[ids[0]]["out"] = {"path": out, "size": 1}
        self.app.items[ids[0]]["mout"] = {"path": mout, "size": 1, "orig_size": 2}
        self.assertEqual(self.app.play_entries(ids[0]),
                         [("원본 실행", orig), ("인코딩된 것 실행", out), ("합친 파일 실행", mout)])


if __name__ == "__main__":
    unittest.main()

"""예약 창의 시·분 버튼을 누르면 숫자 격자가 예약 창 '앞'에 뜨고, 숫자를 누르면 반영되는지."""
import ctypes
import os
import sys
import tempfile
import time
import tkinter as tk
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests.test_encoder_merge_and_remote import load_encoder_module  # noqa: E402


def walk(x):
    yield x
    for c in x.winfo_children():
        yield from walk(c)


def z_order():
    """화면에 쌓인 순서(맨 앞부터)의 최상위 창 핸들. 다른 프로그램이 위에 있어도 둘의 앞뒤를 비교할 수 있다."""
    u = ctypes.windll.user32
    u.GetTopWindow.restype = u.GetWindow.restype = ctypes.c_void_p
    u.GetWindow.argtypes = [ctypes.c_void_p, ctypes.c_uint]
    out, h = [], u.GetTopWindow(None)
    while h:
        out.append(h)
        h = u.GetWindow(h, 2)  # GW_HWNDNEXT
    return out


class TestTimePicker(unittest.TestCase):
    def setUp(self):
        # 테스트 중 다른 프로그램이 앞에 있으면 격자가 저절로 닫히므로, 포커스가 앱에 있는 것으로 둔다
        fp = mock.patch.object(tk.Toplevel, "focus_get", lambda w: w)
        fp.start()
        self.addCleanup(fp.stop)
        self.td = tempfile.TemporaryDirectory()
        mod = load_encoder_module()
        mod.SETTINGS = os.path.join(self.td.name, "s.json")  # 사용자 설정을 건드리지 않는다
        mod.remote_web = None
        self.app = mod.App()
        self.pump(0.5)
        self.app.open_schedule()
        self.pump(0.5)
        self.win = self.app._sched_win

    def tearDown(self):
        self.app.destroy()
        self.td.cleanup()

    def pump(self, sec):
        end = time.time() + sec
        while time.time() < end:
            self.app.update()
            time.sleep(0.01)

    def click(self, b):
        b.event_generate("<Enter>")
        b.event_generate("<ButtonPress-1>", x=5, y=5)
        b.event_generate("<ButtonRelease-1>", x=5, y=5)
        self.pump(0.3)

    def popups(self):
        return [t for t in walk(self.win) if isinstance(t, tk.Toplevel) and t is not self.win]

    def test_popup_is_in_front_and_pick_works(self):
        btns = [b for b in walk(self.win) if isinstance(b, tk.Button) and "▾" in b.cget("text")]
        self.assertEqual(len(btns), 4)
        for b in btns:
            self.click(b)
            pops = self.popups()
            self.assertEqual(len(pops), 1)
            num = next(c for c in walk(pops[0]) if isinstance(c, tk.Button) and c.cget("text") == "07")
            z = z_order()
            self.assertLess(z.index(int(pops[0].wm_frame(), 16)), z.index(int(self.win.wm_frame(), 16)),
                            "격자가 예약 창 뒤에 가려짐")
            self.click(num)
            self.assertTrue(b.cget("text").startswith("07 "))
            self.assertEqual(self.popups(), [])


if __name__ == "__main__":
    unittest.main()

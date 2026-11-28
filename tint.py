# -*- coding: utf-8 -*-
"""整屏染色层。

不抓屏，只在最上面铺一张全屏纯色透明窗：
- 底色：一直淡淡染着当前音符的颜色（很浅，不影响看清东西）
- 重音：同一颜色猛地冲上去，再自己退回来
- 音符类型决定颜色：Tap 红 / Hold 紫 / Flick 蓝 / Drag 琥珀 / 字幕 白

窗口是点击穿透、不抢焦点、每帧顶到最上层，所以连弹窗也一起染色。
开销极低：一次 GDI 纯色填充 + 一次透明度设置，不涉及像素搬运。
"""

import ctypes
import math
import os
import random
import threading
import time

INIT = dict(
    FPS=60,
    BASE_ALPHA=16,     # 底色浓度（0~255），16 约 6%
    PEAK_ALPHA=110,    # 重音冲上去的浓度
    DECAY=0.22,        # 重音回落时间常数（秒）
    OVER_POPUPS=True,  # 每帧顶到最上层，连弹窗一起染
)

# 颜色按 (R, G, B) 存，Windows 的 COLORREF 是 0x00BBGGRR
COLORS = {
    0: (238, 238, 238),   # 字幕：白
    1: (222, 34, 42),     # Tap 错误：红
    2: (146, 46, 210),    # Hold 通知：紫
    3: (36, 96, 226),     # Flick 信息：蓝
    4: (242, 152, 24),    # Drag 警告：琥珀
}

WS_EX_TOPMOST = 0x00000008
WS_EX_LAYERED = 0x00080000
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000
WS_POPUP = 0x80000000
SW_SHOWNA = 8
HWND_TOPMOST = -1
SWP_NOMOVE = 0x0002
SWP_NOSIZE = 0x0001
SWP_NOACTIVATE = 0x0010
LWA_ALPHA = 0x00000002
WM_CLOSE = 0x0010
WM_DESTROY = 0x0002
WM_ERASEBKGND = 0x0014
RDW_INVALIDATE = 0x0001
RDW_ERASE = 0x0004
RDW_UPDATENOW = 0x0100
GCLP_HBRBACKGROUND = -10


class WNDCLASSW(ctypes.Structure):
    _fields_ = [
        ("style", ctypes.c_uint),
        ("lpfnWndProc", ctypes.c_void_p),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", ctypes.c_void_p),
        ("hIcon", ctypes.c_void_p),
        ("hCursor", ctypes.c_void_p),
        ("hbrBackground", ctypes.c_void_p),
        ("lpszMenuName", ctypes.c_wchar_p),
        ("lpszClassName", ctypes.c_wchar_p),
    ]


LRESULT = ctypes.c_ssize_t
WNDCALL = getattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE)
WNDPROC = WNDCALL(LRESULT, ctypes.c_void_p, ctypes.c_uint,
                  ctypes.c_void_p, ctypes.c_void_p)


def _colorref(rgb):
    r, g, b = rgb
    return (b << 16) | (g << 8) | r


class DesktopTint(threading.Thread):
    def __init__(self, clock=None, say=None):
        super().__init__(daemon=True, name="desktop-tint")
        self.clock = clock or time.perf_counter
        self.say = say or (lambda m: None)
        self.ok = False
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._want = 0.0      # 想要的颜色编号
        self._peak = 0.0      # 这一下的爆发强度
        self._hwnd = None
        self._brush = None

    def pulse(self, strength=1.0, mode=None):
        with self._lock:
            if mode is not None:
                self._want = mode % 5
            self._peak = min(1.0, max(self._peak, strength))

    def stop(self):
        self._stop.set()
        hwnd = self._hwnd
        if hwnd:
            try:
                ctypes.windll.user32.PostMessageW(ctypes.c_void_p(hwnd), WM_CLOSE, 0, 0)
            except Exception:
                pass

    def run(self):
        if os.name != "nt":
            return
        try:
            self._run()
        except Exception as e:
            self.say(f"变色层没起来（{e}）")
        finally:
            self._cleanup()
            self.ok = False

    def _cleanup(self):
        user32 = ctypes.windll.user32
        gdi32 = ctypes.windll.gdi32
        hwnd, self._hwnd = self._hwnd, None
        if hwnd:
            try:
                # 先把类背景刷恢复，再销毁窗口，避免类还引用着刷子
                user32.SetClassLongPtrW.argtypes = [ctypes.c_void_p, ctypes.c_int,
                                                    ctypes.c_void_p]
                user32.SetClassLongPtrW(ctypes.c_void_p(hwnd), GCLP_HBRBACKGROUND, None)
                user32.DestroyWindow(ctypes.c_void_p(hwnd))
            except Exception:
                pass
        brush, self._brush = self._brush, None
        if brush:
            try:
                gdi32.DeleteObject(ctypes.c_void_p(brush))
            except Exception:
                pass

    def _run(self):
        cfg = INIT
        user32 = ctypes.windll.user32
        gdi32 = ctypes.windll.gdi32
        kernel32 = ctypes.windll.kernel32

        user32.CreateWindowExW.restype = ctypes.c_void_p
        user32.CreateWindowExW.argtypes = [
            ctypes.c_uint, ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint,
            ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
            ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
        user32.RegisterClassW.argtypes = [ctypes.c_void_p]
        user32.DefWindowProcW.argtypes = [ctypes.c_void_p, ctypes.c_uint,
                                          ctypes.c_void_p, ctypes.c_void_p]
        user32.DefWindowProcW.restype = LRESULT
        user32.SetLayeredWindowAttributes.argtypes = [ctypes.c_void_p, ctypes.c_uint,
                                                      ctypes.c_ubyte, ctypes.c_uint]
        user32.DestroyWindow.argtypes = [ctypes.c_void_p]
        user32.PostMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint,
                                        ctypes.c_void_p, ctypes.c_void_p]
        user32.SetWindowPos.argtypes = [ctypes.c_void_p, ctypes.c_void_p,
                                        ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                        ctypes.c_int, ctypes.c_uint]
        user32.RedrawWindow.argtypes = [ctypes.c_void_p, ctypes.c_void_p,
                                        ctypes.c_void_p, ctypes.c_uint]
        user32.ShowWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]
        user32.PeekMessageW.argtypes = [ctypes.c_void_p, ctypes.c_void_p,
                                        ctypes.c_uint, ctypes.c_uint, ctypes.c_uint]
        user32.TranslateMessage.argtypes = [ctypes.c_void_p]
        user32.DispatchMessageW.argtypes = [ctypes.c_void_p]
        user32.SetClassLongPtrW.restype = ctypes.c_void_p
        user32.SetClassLongPtrW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p]
        gdi32.CreateSolidBrush.restype = ctypes.c_void_p
        gdi32.CreateSolidBrush.argtypes = [ctypes.c_uint]
        gdi32.DeleteObject.argtypes = [ctypes.c_void_p]
        kernel32.GetModuleHandleW.restype = ctypes.c_void_p
        kernel32.GetModuleHandleW.argtypes = [ctypes.c_wchar_p]

        sw = user32.GetSystemMetrics(0)
        sh = user32.GetSystemMetrics(1)
        if sw <= 0 or sh <= 0:
            raise RuntimeError("拿不到屏幕尺寸")

        cur = [0]                     # 当前颜色编号
        brush = gdi32.CreateSolidBrush(_colorref(COLORS[0]))
        if not brush:
            raise RuntimeError("刷子建不出来")
        self._brush = brush

        cls = f"BeatTint{random.randint(1, 1 << 30)}"

        @WNDPROC
        def _proc(hwnd, msg, wp, lp):
            if msg == WM_CLOSE:
                user32.DestroyWindow(hwnd)
                return 0
            if msg == WM_DESTROY:
                self._hwnd = None
                user32.PostQuitMessage(0)
                return 0
            return user32.DefWindowProcW(hwnd, msg, wp, lp)

        self._proc_ref = _proc
        wc = WNDCLASSW()
        wc.lpfnWndProc = ctypes.cast(_proc, ctypes.c_void_p)
        wc.hInstance = kernel32.GetModuleHandleW(None)
        wc.hbrBackground = ctypes.c_void_p(brush)
        wc.lpszClassName = cls
        if not user32.RegisterClassW(ctypes.byref(wc)):
            raise RuntimeError("窗口类注册失败")

        ex = (WS_EX_TOPMOST | WS_EX_LAYERED | WS_EX_TRANSPARENT
              | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE)
        hwnd = user32.CreateWindowExW(ex, cls, "tint", WS_POPUP, 0, 0, sw, sh,
                                      None, None, wc.hInstance, None)
        if not hwnd:
            raise RuntimeError("变色窗没建出来")
        self._hwnd = hwnd
        user32.ShowWindow(ctypes.c_void_p(hwnd), SW_SHOWNA)
        user32.SetLayeredWindowAttributes(ctypes.c_void_p(hwnd), 0, 0, LWA_ALPHA)
        user32.SetWindowPos(ctypes.c_void_p(hwnd), ctypes.c_void_p(HWND_TOPMOST),
                            0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)

        if self._stop.is_set():
            return
        self.ok = True
        self.say("变色层开了，整屏跟着音符上色。")

        _msg = _make_msg()
        interval = 1.0 / max(1, cfg["FPS"])
        last = time.perf_counter()
        env = 0.0
        alpha_now = -1
        frame = 0

        while not self._stop.is_set():
            t0 = time.perf_counter()
            while user32.PeekMessageW(ctypes.byref(_msg), None, 0, 0, 1):
                user32.TranslateMessage(ctypes.byref(_msg))
                user32.DispatchMessageW(ctypes.byref(_msg))

            dt = min(0.5, t0 - last)
            last = t0

            with self._lock:
                want = self._want
                peak = self._peak
                self._peak = 0.0
            if peak > env:
                env = peak
            env *= math.exp(-dt / cfg["DECAY"])

            # 颜色换了才重刷背景，一分钟也就换几十次
            if want != cur[0]:
                old = self._brush
                new = gdi32.CreateSolidBrush(_colorref(COLORS[want]))
                if new:
                    user32.SetClassLongPtrW(ctypes.c_void_p(hwnd), GCLP_HBRBACKGROUND,
                                            ctypes.c_void_p(new))
                    self._brush = new
                    cur[0] = want
                    user32.RedrawWindow(ctypes.c_void_p(hwnd), None, None,
                                        RDW_INVALIDATE | RDW_ERASE | RDW_UPDATENOW)
                    if old:
                        try:
                            gdi32.DeleteObject(ctypes.c_void_p(old))
                        except Exception:
                            pass

            base = cfg["BASE_ALPHA"] + int(6 * math.sin(t0 * 0.9))
            alpha = int(base + cfg["PEAK_ALPHA"] * env)
            if alpha > 255:
                alpha = 255
            if abs(alpha - alpha_now) > 2:
                user32.SetLayeredWindowAttributes(ctypes.c_void_p(hwnd), 0,
                                                  alpha, LWA_ALPHA)
                alpha_now = alpha

            if cfg["OVER_POPUPS"] and frame % 2 == 0:
                user32.SetWindowPos(ctypes.c_void_p(hwnd), ctypes.c_void_p(HWND_TOPMOST),
                                    0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)

            frame += 1
            rest = interval - (time.perf_counter() - t0)
            if rest > 0.001:
                time.sleep(rest)


_MSG_TYPE = None


def _make_msg():
    global _MSG_TYPE
    if _MSG_TYPE is None:
        class _M(ctypes.Structure):
            _fields_ = [("hwnd", ctypes.c_void_p), ("message", ctypes.c_uint),
                        ("wParam", ctypes.c_void_p), ("lParam", ctypes.c_void_p),
                        ("time", ctypes.c_uint), ("pt_x", ctypes.c_long),
                        ("pt_y", ctypes.c_long)]
        _MSG_TYPE = _M
    return _MSG_TYPE()


def start(clock=None, say=None):
    if os.name != "nt":
        return None
    tint = DesktopTint(clock=clock, say=say)
    tint.start()
    timeout = time.time() + 1.2
    while time.time() < timeout and not tint.ok and tint.is_alive():
        time.sleep(0.03)
    if tint.ok:
        return tint
    try:
        tint.stop()
        tint.join(0.4)
    except Exception:
        pass
    return None

# -*- coding: utf-8 -*-
"""冲击波 + 粒子 + 暗角 特效层。

不抓屏，全靠自己画：在四分之一尺寸的小画布上画一圈扩散的环、一堆火星、
再叠一张固定的暗角，最后放大约 2 倍贴到全屏。画布是带透明通道的，
所以只有环和火星的地方才盖住桌面，其余是透明的。

跟 tint.py 配合：tint 负责整屏染色，这里负责"打出来的东西"。
"""

import ctypes
import math
import os
import random
import threading
import time

try:
    import numpy as np
except Exception:
    np = None

INIT = dict(
    FPS=60,
    DS=2,             # 抓不抓屏都无所谓，这里只是画布缩放倍数
    VIGNETTE=78,      # 暗角最深处浓度（0~255）
    RING_SPEED=1.05,  # 环扩散速度，屏幕高度的倍数/秒
    RING_WIDTH=9,     # 环的线宽（小画布像素）
    SPARKS=16,        # 每一下溅出的火星数
    OVER_POPUPS=True,
)

COLORS = {
    0: (238, 238, 238),
    1: (255, 78, 86),
    2: (176, 96, 255),
    3: (86, 148, 255),
    4: (255, 176, 56),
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
ULW_ALPHA = 2
AC_SRC_OVER = 0
AC_SRC_ALPHA = 1
WM_CLOSE = 0x0010
WM_DESTROY = 0x0002
DIB_RGB_COLORS = 0
BI_RGB = 0


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", ctypes.c_uint32), ("biWidth", ctypes.c_int32),
        ("biHeight", ctypes.c_int32), ("biPlanes", ctypes.c_uint16),
        ("biBitCount", ctypes.c_uint16), ("biCompression", ctypes.c_uint32),
        ("biSizeImage", ctypes.c_uint32), ("biXPelsPerMeter", ctypes.c_int32),
        ("biYPelsPerMeter", ctypes.c_int32), ("biClrUsed", ctypes.c_uint32),
        ("biClrImportant", ctypes.c_uint32),
    ]


class BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", BITMAPINFOHEADER),
                ("bmiColors", ctypes.c_uint32 * 3)]


class BLENDFUNCTION(ctypes.Structure):
    _fields_ = [("BlendOp", ctypes.c_ubyte), ("BlendFlags", ctypes.c_ubyte),
                ("SourceConstantAlpha", ctypes.c_ubyte),
                ("AlphaFormat", ctypes.c_ubyte)]


class WNDCLASSW(ctypes.Structure):
    _fields_ = [
        ("style", ctypes.c_uint), ("lpfnWndProc", ctypes.c_void_p),
        ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int),
        ("hInstance", ctypes.c_void_p), ("hIcon", ctypes.c_void_p),
        ("hCursor", ctypes.c_void_p), ("hbrBackground", ctypes.c_void_p),
        ("lpszMenuName", ctypes.c_wchar_p), ("lpszClassName", ctypes.c_wchar_p),
    ]


LRESULT = ctypes.c_ssize_t
WNDCALL = getattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE)
WNDPROC = WNDCALL(LRESULT, ctypes.c_void_p, ctypes.c_uint,
                  ctypes.c_void_p, ctypes.c_void_p)


def _bmi(w, h):
    bi = BITMAPINFO()
    hdr = bi.bmiHeader
    hdr.biSize = ctypes.sizeof(BITMAPINFOHEADER)
    hdr.biWidth = w
    hdr.biHeight = -h
    hdr.biPlanes = 1
    hdr.biBitCount = 32
    hdr.biCompression = BI_RGB
    return bi


class DesktopSpark(threading.Thread):
    def __init__(self, clock=None, say=None):
        super().__init__(daemon=True, name="desktop-spark")
        self.clock = clock or time.perf_counter
        self.say = say or (lambda m: None)
        self.ok = False
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._queued = []      # 待生成的事件 (强度, 颜色编号)
        self._hwnd = None
        self._dc_screen = self._dc_mem = self._dc_out = None
        self._bmp_small = self._bmp = None

    def pulse(self, strength=1.0, mode=None):
        with self._lock:
            self._queued.append((max(0.0, min(1.0, strength)), mode or 0))

    def stop(self):
        self._stop.set()
        hwnd = self._hwnd
        if hwnd:
            try:
                ctypes.windll.user32.PostMessageW(ctypes.c_void_p(hwnd), WM_CLOSE, 0, 0)
            except Exception:
                pass

    def run(self):
        if os.name != "nt" or np is None:
            return
        try:
            self._run()
        except Exception as e:
            self.say(f"粒子层没起来（{e}）")
        finally:
            self._cleanup()
            self.ok = False

    def _cleanup(self):
        user32 = ctypes.windll.user32
        gdi32 = ctypes.windll.gdi32
        hwnd, self._hwnd = self._hwnd, None
        if hwnd:
            try:
                user32.DestroyWindow(ctypes.c_void_p(hwnd))
            except Exception:
                pass
        # 位图还选在 DC 里时删不掉，所以先删 DC
        for name in ("_dc_mem", "_dc_out"):
            dc = getattr(self, name, None)
            setattr(self, name, None)
            if dc:
                try:
                    gdi32.DeleteDC(ctypes.c_void_p(dc))
                except Exception:
                    pass
        for name in ("_bmp_small", "_bmp"):
            bmp = getattr(self, name, None)
            setattr(self, name, None)
            if bmp:
                try:
                    gdi32.DeleteObject(ctypes.c_void_p(bmp))
                except Exception:
                    pass
        dc = self._dc_screen
        self._dc_screen = None
        if dc:
            try:
                user32.ReleaseDC(None, ctypes.c_void_p(dc))
            except Exception:
                pass

    def _run(self):
        cfg = INIT
        user32 = ctypes.windll.user32
        gdi32 = ctypes.windll.gdi32
        kernel32 = ctypes.windll.kernel32

        user32.GetDC.restype = ctypes.c_void_p
        user32.GetDC.argtypes = [ctypes.c_void_p]
        user32.ReleaseDC.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        user32.CreateWindowExW.restype = ctypes.c_void_p
        user32.CreateWindowExW.argtypes = [
            ctypes.c_uint, ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint,
            ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
            ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
        user32.RegisterClassW.argtypes = [ctypes.c_void_p]
        user32.DefWindowProcW.argtypes = [ctypes.c_void_p, ctypes.c_uint,
                                          ctypes.c_void_p, ctypes.c_void_p]
        user32.DefWindowProcW.restype = LRESULT
        user32.UpdateLayeredWindow.argtypes = [
            ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
            ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_uint]
        user32.DestroyWindow.argtypes = [ctypes.c_void_p]
        user32.PostMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint,
                                        ctypes.c_void_p, ctypes.c_void_p]
        user32.SetWindowPos.argtypes = [ctypes.c_void_p, ctypes.c_void_p,
                                        ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                        ctypes.c_int, ctypes.c_uint]
        user32.ShowWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]
        user32.PeekMessageW.argtypes = [ctypes.c_void_p, ctypes.c_void_p,
                                        ctypes.c_uint, ctypes.c_uint, ctypes.c_uint]
        user32.TranslateMessage.argtypes = [ctypes.c_void_p]
        user32.DispatchMessageW.argtypes = [ctypes.c_void_p]
        gdi32.CreateCompatibleDC.restype = ctypes.c_void_p
        gdi32.CreateCompatibleDC.argtypes = [ctypes.c_void_p]
        gdi32.CreateDIBSection.restype = ctypes.c_void_p
        gdi32.CreateDIBSection.argtypes = [
            ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint,
            ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint]
        gdi32.SelectObject.restype = ctypes.c_void_p
        gdi32.SelectObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        gdi32.DeleteObject.argtypes = [ctypes.c_void_p]
        gdi32.DeleteDC.argtypes = [ctypes.c_void_p]
        kernel32.GetModuleHandleW.restype = ctypes.c_void_p
        kernel32.GetModuleHandleW.argtypes = [ctypes.c_wchar_p]

        sw = user32.GetSystemMetrics(0)
        sh = user32.GetSystemMetrics(1)
        if sw <= 0 or sh <= 0:
            raise RuntimeError("拿不到屏幕尺寸")

        cls = f"BeatSpark{random.randint(1, 1 << 30)}"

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
        wc.hbrBackground = None       # 透明窗，不要背景刷
        wc.lpszClassName = cls
        if not user32.RegisterClassW(ctypes.byref(wc)):
            raise RuntimeError("窗口类注册失败")

        ex = (WS_EX_TOPMOST | WS_EX_LAYERED | WS_EX_TRANSPARENT
              | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE)
        hwnd = user32.CreateWindowExW(ex, cls, "spark", WS_POPUP, 0, 0, sw, sh,
                                      None, None, wc.hInstance, None)
        if not hwnd:
            raise RuntimeError("粒子窗没建出来")
        self._hwnd = hwnd
        user32.ShowWindow(ctypes.c_void_p(hwnd), SW_SHOWNA)
        user32.SetWindowPos(ctypes.c_void_p(hwnd), ctypes.c_void_p(HWND_TOPMOST),
                            0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)

        # 小画布（1/DS 尺寸）+ 全屏输出位图
        # 小画布宽度封在 960 左右：4K 屏也只是画 960 宽再放大，别把 CPU 拖死
        ds = max(int(cfg["DS"]), int(math.ceil(sw / 960.0)))
        cw, ch = max(8, sw // ds), max(8, sh // ds)
        self._cw, self._ch, self._ds = cw, ch, ds
        self._sw, self._sh = sw, sh

        screen_dc = user32.GetDC(None)
        if not screen_dc:
            raise RuntimeError("拿不到屏幕 DC")
        self._dc_screen = screen_dc

        cap_bmi = _bmi(cw, ch)
        cap_ptr = ctypes.c_void_p()
        small_bmp = gdi32.CreateDIBSection(screen_dc, ctypes.byref(cap_bmi),
                                           DIB_RGB_COLORS, ctypes.byref(cap_ptr), None, 0)
        if not small_bmp:
            raise RuntimeError("小画布建不出来")
        self._bmp_small = small_bmp
        small_dc = gdi32.CreateCompatibleDC(screen_dc)
        self._dc_mem = small_dc
        gdi32.SelectObject(small_dc, small_bmp)
        self.small = np.frombuffer(
            (ctypes.c_ubyte * (cw * ch * 4)).from_address(cap_ptr.value),
            dtype=np.uint8).reshape(ch, cw, 4)

        out_bmi = _bmi(sw, sh)
        out_ptr = ctypes.c_void_p()
        out_bmp = gdi32.CreateDIBSection(screen_dc, ctypes.byref(out_bmi),
                                         DIB_RGB_COLORS, ctypes.byref(out_ptr), None, 0)
        if not out_bmp:
            raise RuntimeError("输出位图建不出来")
        self._bmp = out_bmp
        out_dc = gdi32.CreateCompatibleDC(screen_dc)
        self._dc_out = out_dc
        gdi32.SelectObject(out_dc, out_bmp)
        self.big = np.frombuffer(
            (ctypes.c_ubyte * (sw * sh * 4)).from_address(out_ptr.value),
            dtype=np.uint8).reshape(sh, sw, 4)

        # 预计算：半径、暗角
        yy = np.arange(ch, dtype=np.float32)[:, None]
        xx = np.arange(cw, dtype=np.float32)[None, :]
        self._cx, self._cy = cw / 2.0, ch / 2.0
        dy = (yy - self._cy) / max(1.0, ch / 2.0)
        dx = (xx - self._cx) / max(1.0, cw / 2.0)
        r = np.sqrt(dx * dx + dy * dy)
        self._r_px = np.sqrt((xx - self._cx) ** 2 + (yy - self._cy) ** 2)
        vig = np.clip((r - 0.55) / 0.75, 0, 1) ** 1.6 * cfg["VIGNETTE"]
        self._vig = vig.astype(np.uint8)
        # 每个整数半径上都有哪些像素，建表一次，之后画环只碰这一圈
        ri = np.rint(self._r_px).astype(np.int32).ravel()
        order = np.argsort(ri, kind="stable")
        sri = ri[order]
        bounds = np.searchsorted(sri, np.arange(int(sri[-1]) + 2))
        self._lut = [order[bounds[i]:bounds[i + 1]] for i in range(len(bounds) - 1)]
        self._flat = self.small.reshape(-1, 4)

        self._rings = []     # [半径, 线宽, 颜色编号, 存活]
        self._sparks = []    # [x, y, vx, vy, 寿命, 颜色编号]
        self._rng = random.Random()

        if self._stop.is_set():
            return
        self.ok = True
        self.say("粒子层开了，鼓点上冒环和火星。")

        pt_dst = ctypes.c_int(2) * 2
        pt_dst[0], pt_dst[1] = 0, 0
        pt_src = ctypes.c_int(2) * 2
        pt_src[0], pt_src[1] = 0, 0
        size = ctypes.c_int(2) * 2
        size[0], size[1] = sw, sh
        blend = BLENDFUNCTION(AC_SRC_OVER, 0, 255, AC_SRC_ALPHA)

        msg = _make_msg()
        interval = 1.0 / max(1, cfg["FPS"])
        last = time.perf_counter()
        frame = 0
        slow_hits = 0

        while not self._stop.is_set():
            t0 = time.perf_counter()
            while user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))

            dt = min(0.2, t0 - last)
            last = t0

            # 收新事件
            with self._lock:
                todo, self._queued = self._queued, []
            for strength, cidx in todo:
                self._rings.append([1.0, cfg["RING_WIDTH"] * (0.7 + strength),
                                    cidx, 1.0])
                if len(self._rings) > 8:
                    del self._rings[0]
                n = int(cfg["SPARKS"] * (0.4 + strength))
                for _k in range(n):
                    ang = self._rng.uniform(0, math.tau)
                    sp = self._rng.uniform(0.35, 1.25) * (0.5 + strength)
                    self._sparks.append([
                        self._cx, self._cy,
                        math.cos(ang) * sp * cw, math.sin(ang) * sp * ch,
                        self._rng.uniform(0.5, 1.0), cidx])
                if len(self._sparks) > 900:
                    del self._sparks[:len(self._sparks) - 900]

            self._draw(dt, cw, ch)

            # 放大铺满
            big = self.big
            small = self.small
            # 两次 repeat：先纵向再横向
            rep = small[:, None, :, :].repeat(self._ds, axis=1).repeat(self._ds, axis=2)
            rep = rep.reshape(ch * self._ds, cw * self._ds, 4)
            hh = min(sh, rep.shape[0])
            ww = min(sw, rep.shape[1])
            big[:hh, :ww] = rep[:hh, :ww]
            if hh < sh:
                big[hh:, :ww] = rep[hh - 1:hh, :ww]
            if ww < sw:
                big[:hh, ww:] = big[:hh, ww - 1:ww]

            try:
                if not user32.UpdateLayeredWindow(
                        ctypes.c_void_p(hwnd), ctypes.c_void_p(screen_dc),
                        ctypes.byref(pt_dst), ctypes.byref(size),
                        ctypes.c_void_p(out_dc), ctypes.byref(pt_src), 0,
                        ctypes.byref(blend), ULW_ALPHA):
                    break
            except Exception:
                break

            if cfg["OVER_POPUPS"] and frame % 2 == 0:
                user32.SetWindowPos(ctypes.c_void_p(hwnd), ctypes.c_void_p(HWND_TOPMOST),
                                    0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)

            # 自己跟不上就降帧，别去抢弹窗线程的 CPU
            cost = time.perf_counter() - t0
            if cost > interval * 1.2:
                slow_hits += 1
            else:
                slow_hits = 0
            if slow_hits >= 20:
                slow_hits = 0
                if interval < 1 / 30:
                    interval = 1 / 30
                    self.say("粒子层降到 30 帧")
                elif interval < 1 / 20:
                    interval = 1 / 20
                    self.say("粒子层降到 20 帧")

            frame += 1
            rest = interval - (time.perf_counter() - t0)
            if rest > 0.001:
                time.sleep(rest)

    def _draw(self, dt, cw, ch):
        small = self.small
        small.fill(0)
        # 暗角：只写 alpha，RGB 全 0（预乘后仍然是 0）
        small[..., 3] = self._vig

        # 环
        alive = []
        flat = self._flat
        lut = self._lut
        for ring in self._rings:
            radius, width, cidx, life = ring
            radius += INIT["RING_SPEED"] * ch * dt
            life -= dt * 1.4
            width = max(1.5, width - dt * 6)
            if life <= 0 or radius > max(cw, ch) * 0.95:
                continue
            rgb = COLORS.get(cidx, COLORS[0])
            a = int(255 * life * 0.85)
            b = int(rgb[2] * a / 255)
            g = int(rgb[1] * a / 255)
            r = int(rgb[0] * a / 255)
            col = np.array((b, g, r, a), np.uint8)
            lo = max(0, int(radius - width))
            hi = min(len(lut) - 1, int(radius + width))
            for rr in range(lo, hi + 1):
                idx = lut[rr]
                if idx.size:
                    # 取最大值，别把底下的暗角盖掉（不然环淡下去时会出现一条亮弧）
                    flat[idx] = np.maximum(flat[idx], col)
            alive.append([radius, width, cidx, life])
        self._rings = alive

        # 火星
        alive = []
        for p in self._sparks:
            x, y, vx, vy, life, cidx = p
            x += vx * dt
            y += vy * dt
            vx *= 0.94
            vy = vy * 0.94 + ch * 0.25 * dt   # 一点重力
            life -= dt
            if life <= 0 or x < -4 or y < -4 or x > cw + 4 or y > ch + 4:
                continue
            rgb = COLORS.get(cidx, COLORS[0])
            a = int(235 * min(1.0, life * 1.6))
            b = int(rgb[2] * a / 255)
            g = int(rgb[1] * a / 255)
            r = int(rgb[0] * a / 255)
            ix, iy = int(x), int(y)
            if 0 <= iy < ch - 1 and 0 <= ix < cw - 1:
                blk = small[iy:iy + 2, ix:ix + 2]
                np.maximum(blk, np.array((b, g, r, a), np.uint8), out=blk)
            alive.append([x, y, vx, vy, life, cidx])
        self._sparks = alive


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
    if os.name != "nt" or np is None:
        return None
    sp = DesktopSpark(clock=clock, say=say)
    sp.start()
    timeout = time.time() + 1.5
    while time.time() < timeout and not sp.ok and sp.is_alive():
        time.sleep(0.03)
    if sp.ok:
        return sp
    try:
        sp.stop()
        sp.join(0.4)
    except Exception:
        pass
    return None

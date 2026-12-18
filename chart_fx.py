# -*- coding: utf-8 -*-
"""《ハテ》谱面段整屏滤镜层（Windows 弹窗程序用）。

跟 fx.py / tint.py / spark.py 同一套模块接口：start(clock=..., say=...) 返回带
pulse()/stop() 的对象。clock 返回音乐秒数，滤镜按《ハテ》谱面原版关键帧走：
  77.83s 暗角开始压暗 → 98.8s 背景黑幕 + 镜头畸变 + 红蓝分离 → 104.38s 第一波峰值
  → 119.7/127.33/134.94/142.57/150.18/157.8 每隔约 7.3 秒一次故障跳变
  → 159.72s 对比度 1.3 → 165.43s 对比度 1.8、噪点最亮 → 170.9s 全黑收尾
全部数值见 hate_truth/chart_timeline.py，渲染在 hate_truth/chart_gl.py（原版 shader GLSL）。

原理：全屏透明覆盖窗 + GDI 抓屏（把自己排除出抓屏）→ OpenGL 3.3 跑五个原版后处理
→ 回写 DIB → UpdateLayeredWindow。它是桌面滤镜层，垫在桌面和弹窗之间：桌面被过滤，
后来的置顶弹窗压在它上面保持清晰。点击穿透、不抢焦点，弹窗照常能点。
"""
import ctypes
import os
import random
import sys
import threading
import time

FX_FPS = 60
OVER_POPUPS = False  # False=桌面滤镜层留在弹窗下面，弹窗不被滤镜罩住

DIB_RGB_COLORS = 0
BI_RGB = 0
SRCCOPY = 0x00CC0020
CAPTUREBLT = 0x40000000
ULW_ALPHA = 2
AC_SRC_OVER = 0
WDA_EXCLUDEFROMCAPTURE = 0x11

WS_EX_TOPMOST = 0x00000008
WS_EX_LAYERED = 0x00080000
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000
WS_POPUP = 0x80000000
SW_SHOWNA = 8
HWND_TOPMOST = -1
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOACTIVATE = 0x0010
WM_CLOSE = 0x0010
WM_DESTROY = 0x0002
WM_ERASEBKGND = 0x0014


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", ctypes.c_uint32),
        ("biWidth", ctypes.c_int32),
        ("biHeight", ctypes.c_int32),
        ("biPlanes", ctypes.c_uint16),
        ("biBitCount", ctypes.c_uint16),
        ("biCompression", ctypes.c_uint32),
        ("biSizeImage", ctypes.c_uint32),
        ("biXPelsPerMeter", ctypes.c_int32),
        ("biYPelsPerMeter", ctypes.c_int32),
        ("biClrUsed", ctypes.c_uint32),
        ("biClrImportant", ctypes.c_uint32),
    ]


class BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", BITMAPINFOHEADER),
                ("bmiColors", ctypes.c_uint32 * 3)]


class BLENDFUNCTION(ctypes.Structure):
    _fields_ = [("BlendOp", ctypes.c_ubyte),
                ("BlendFlags", ctypes.c_ubyte),
                ("SourceConstantAlpha", ctypes.c_ubyte),
                ("AlphaFormat", ctypes.c_ubyte)]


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


def _bmi_bottomup(w, h):
    """32 位 BI_RGB DIB；正高度 = bottom-up（内存第 0 行是屏幕底，和 OpenGL 纹理/FBO 行序一致）。"""
    bi = BITMAPINFO()
    hdr = bi.bmiHeader
    hdr.biSize = ctypes.sizeof(BITMAPINFOHEADER)
    hdr.biWidth = int(w)
    hdr.biHeight = int(h)
    hdr.biPlanes = 1
    hdr.biBitCount = 32
    hdr.biCompression = BI_RGB
    return bi


class HateChartFX(threading.Thread):
    """全屏《ハテ》谱面滤镜覆盖层。"""

    def __init__(self, clock=None, say=None):
        super().__init__(daemon=True, name="hate-chart-fx")
        self.clock = clock or time.perf_counter
        self.say = say or (lambda m: None)
        self.ok = False
        self._stop_event = threading.Event()
        self._hwnd = None
        self._dc_screen = self._dc_cap = self._dc_out = None
        self._bmp_cap = self._bmp_out = None
        self._renderer = None
        self._frame_ms = 0.0

    # ---- 外部接口（与 tint/spark/fx 对齐）----
    def pulse(self, strength=1.0, mode=None):
        # 滤镜完全按谱面时间轴走，弹窗卡点不用额外驱动
        return

    def stop(self):
        self._stop_event.set()
        hwnd = self._hwnd
        if hwnd:
            try:
                ctypes.windll.user32.PostMessageW(ctypes.c_void_p(hwnd), WM_CLOSE, 0, 0)
            except Exception:
                pass

    # ---- 主循环 ----
    def run(self):
        if os.name != "nt":
            return
        try:
            self._run_main()
        except Exception as e:
            self.say(f"《ハテ》滤镜没起来（{e}）")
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
        for dc in (self._dc_cap, self._dc_out):
            if dc:
                try:
                    gdi32.DeleteDC(ctypes.c_void_p(dc))
                except Exception:
                    pass
        self._dc_cap = self._dc_out = None
        for bmp in (self._bmp_cap, self._bmp_out):
            if bmp:
                try:
                    gdi32.DeleteObject(ctypes.c_void_p(bmp))
                except Exception:
                    pass
        self._bmp_cap = self._bmp_out = None
        dc = self._dc_screen
        self._dc_screen = None
        if dc:
            try:
                user32.ReleaseDC(None, ctypes.c_void_p(dc))
            except Exception:
                pass
        if self._renderer is not None:
            try:
                self._renderer.close()
            except Exception:
                pass
            self._renderer = None

    def _run_main(self):
        # 本地导入，别因为 GL 初始化失败连累 popup 导入
        from hate_truth.chart_gl import ChartGLRenderer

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
        user32.DefWindowProcW.argtypes = [ctypes.c_void_p, ctypes.c_uint,
                                          ctypes.c_void_p, ctypes.c_void_p]
        user32.DefWindowProcW.restype = LRESULT
        user32.RegisterClassW.argtypes = [ctypes.c_void_p]
        user32.SetWindowDisplayAffinity.argtypes = [ctypes.c_void_p, ctypes.c_uint]
        user32.UpdateLayeredWindow.argtypes = [
            ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
            ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_uint]
        user32.PeekMessageW.argtypes = [ctypes.c_void_p, ctypes.c_void_p,
                                         ctypes.c_uint, ctypes.c_uint, ctypes.c_uint]
        user32.TranslateMessage.argtypes = [ctypes.c_void_p]
        user32.DispatchMessageW.argtypes = [ctypes.c_void_p]
        user32.ShowWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]
        user32.DestroyWindow.argtypes = [ctypes.c_void_p]
        user32.PostMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint,
                                        ctypes.c_void_p, ctypes.c_void_p]
        user32.SetWindowPos.argtypes = [ctypes.c_void_p, ctypes.c_void_p,
                                        ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                        ctypes.c_int, ctypes.c_uint]
        gdi32.GdiFlush.argtypes = []
        gdi32.CreateCompatibleDC.restype = ctypes.c_void_p
        gdi32.CreateCompatibleDC.argtypes = [ctypes.c_void_p]
        gdi32.CreateDIBSection.restype = ctypes.c_void_p
        gdi32.CreateDIBSection.argtypes = [
            ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint,
            ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint]
        gdi32.SelectObject.restype = ctypes.c_void_p
        gdi32.SelectObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        gdi32.BitBlt.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int,
                                 ctypes.c_int, ctypes.c_int, ctypes.c_void_p,
                                 ctypes.c_int, ctypes.c_int, ctypes.c_uint]
        gdi32.DeleteObject.argtypes = [ctypes.c_void_p]
        gdi32.DeleteDC.argtypes = [ctypes.c_void_p]
        kernel32.GetModuleHandleW.restype = ctypes.c_void_p
        kernel32.GetModuleHandleW.argtypes = [ctypes.c_wchar_p]

        sw = int(user32.GetSystemMetrics(0))
        sh = int(user32.GetSystemMetrics(1))
        if sw <= 0 or sh <= 0:
            raise RuntimeError("拿不到屏幕尺寸")

        cls = f"HateChartFxOverlay{random.randint(1, 1 << 30)}"

        @WNDPROC
        def _proc(hwnd, msg, wp, lp):
            if msg == WM_ERASEBKGND:
                return 1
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
        wc.style = 0
        wc.lpfnWndProc = ctypes.cast(_proc, ctypes.c_void_p)
        wc.hInstance = kernel32.GetModuleHandleW(None)
        wc.hbrBackground = None
        wc.lpszClassName = cls
        user32.RegisterClassW(ctypes.byref(wc))

        ex = (WS_EX_TOPMOST | WS_EX_LAYERED | WS_EX_TRANSPARENT
              | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE)
        hwnd = user32.CreateWindowExW(ex, cls, "hate-chart-fx", WS_POPUP, 0, 0, sw, sh,
                                      None, None, wc.hInstance, None)
        if not hwnd:
            raise RuntimeError("覆盖窗没建出来")
        self._hwnd = hwnd

        no_self = bool(user32.SetWindowDisplayAffinity(
            ctypes.c_void_p(hwnd), WDA_EXCLUDEFROMCAPTURE))
        if not no_self:
            user32.DestroyWindow(ctypes.c_void_p(hwnd))
            self._hwnd = None
            raise RuntimeError("系统不支持把窗口排除出抓屏（要 Win10 2004 以上）")

        user32.ShowWindow(ctypes.c_void_p(hwnd), SW_SHOWNA)

        screen_dc = user32.GetDC(None)
        if not screen_dc:
            raise RuntimeError("拿不到屏幕 DC")
        self._dc_screen = screen_dc

        # 抓屏缓冲（bottom-up DIB，BGRA）
        cap_bmi = _bmi_bottomup(sw, sh)
        cap_ptr = ctypes.c_void_p()
        cap_bmp = gdi32.CreateDIBSection(screen_dc, ctypes.byref(cap_bmi),
                                         DIB_RGB_COLORS, ctypes.byref(cap_ptr), None, 0)
        if not cap_bmp:
            raise RuntimeError("抓屏位图建不出来")
        self._bmp_cap = cap_bmp
        cap_dc = gdi32.CreateCompatibleDC(screen_dc)
        self._dc_cap = cap_dc
        gdi32.SelectObject(cap_dc, cap_bmp)
        # numpy 视图：row0 = 屏幕底，4 字节/像素 BGRA
        cap_buf = (ctypes.c_ubyte * (sw * sh * 4)).from_address(cap_ptr.value)
        cap_view = memoryview(cap_buf).cast("B")

        # 输出缓冲（bottom-up DIB）
        out_bmi = _bmi_bottomup(sw, sh)
        out_ptr = ctypes.c_void_p()
        out_bmp = gdi32.CreateDIBSection(screen_dc, ctypes.byref(out_bmi),
                                         DIB_RGB_COLORS, ctypes.byref(out_ptr), None, 0)
        if not out_bmp:
            raise RuntimeError("输出位图建不出来")
        self._bmp_out = out_bmp
        out_dc = gdi32.CreateCompatibleDC(screen_dc)
        self._dc_out = out_dc
        gdi32.SelectObject(out_dc, out_bmp)

        pt_dst = ctypes.c_int(2) * 2
        pt_dst[0], pt_dst[1] = 0, 0
        pt_src = ctypes.c_int(2) * 2
        pt_src[0], pt_src[1] = 0, 0
        size = ctypes.c_int(2) * 2
        size[0], size[1] = sw, sh
        blend = BLENDFUNCTION(AC_SRC_OVER, 0, 255, 0)

        # 建 GL 渲染器（独立隐藏上下文；和 hate_truth/glcore.py 同样的 moderngl standalone）
        renderer = ChartGLRenderer(sw, sh, source_bgra_bottom_up=True)
        self._renderer = renderer
        out_bytes = sw * sh * 4

        if self._stop_event.is_set():
            return
        msg = _wmsg()
        interval = 1.0 / max(1, int(FX_FPS))
        last = time.perf_counter()
        t_start = last
        self.ok = True
        self.say("《ハテ》谱面滤镜开了，整屏跟着谱面时间轴走。")

        while not self._stop_event.is_set():
            t0 = time.perf_counter()
            while user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))

            # 谱面时间（跟音乐走；拿不到就退回墙钟）
            try:
                t = float(self.clock())
                if t != t or t < 0:  # NaN / 负数
                    t = t0 - t_start
            except Exception:
                t = t0 - t_start

            try:
                ok_grab = gdi32.BitBlt(cap_dc, 0, 0, sw, sh,
                                       ctypes.c_void_p(screen_dc), 0, 0,
                                       SRCCOPY | CAPTUREBLT)
                if not ok_grab:
                    time.sleep(interval)
                    continue
                gdi32.GdiFlush()
            except Exception:
                break

            try:
                renderer.write_raw_bgra_bottomup(cap_view)
                raw = renderer.render(t)
                if len(raw) != out_bytes:
                    break
                ctypes.memmove(out_ptr.value, raw, out_bytes)
                ok = user32.UpdateLayeredWindow(
                    ctypes.c_void_p(hwnd), ctypes.c_void_p(screen_dc),
                    ctypes.byref(pt_dst), ctypes.byref(size),
                    ctypes.c_void_p(out_dc), ctypes.byref(pt_src), 0,
                    ctypes.byref(blend), ULW_ALPHA)
                if not ok:
                    break
            except Exception as e:
                self.say(f"《ハテ》滤镜渲染断了（{e}）")
                break

            if OVER_POPUPS:
                user32.SetWindowPos(ctypes.c_void_p(hwnd), ctypes.c_void_p(HWND_TOPMOST),
                                    0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)

            cost = time.perf_counter() - t0
            self._frame_ms = cost * 1000.0
            rest = interval - cost
            if rest > 0.001:
                time.sleep(rest)


_MSG = None


def _wmsg():
    global _MSG
    if _MSG is None:
        class _M(ctypes.Structure):
            _fields_ = [("hwnd", ctypes.c_void_p), ("message", ctypes.c_uint),
                        ("wParam", ctypes.c_void_p), ("lParam", ctypes.c_void_p),
                        ("time", ctypes.c_uint), ("pt_x", ctypes.c_long),
                        ("pt_y", ctypes.c_long)]
        _MSG = _M
    return _MSG()


def start(clock=None, say=None):
    """开一层《ハテ》谱面滤镜；不支持的机器/起不来返回 None。"""
    if os.name != "nt":
        return None
    obj = HateChartFX(clock=clock, say=say)
    obj.start()
    timeout = time.time() + 4.0
    while time.time() < timeout and not obj.ok and obj.is_alive():
        time.sleep(0.05)
    if obj.ok:
        return obj
    try:
        obj.stop()
        obj.join(0.8)
    except Exception:
        pass
    return None

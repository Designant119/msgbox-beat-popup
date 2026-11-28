# -*- coding: utf-8 -*-
"""整屏扭曲特效层。

原理：每隔一帧把屏幕抓下来（GDI StretchBlt 到半尺寸），用 numpy 做几何
扭曲，再把结果贴到一张全屏的透明覆盖窗上。覆盖窗是点击穿透的，所以
桌面照样能点，只是看见的是被扭过的画面。

几个要紧的地方：
- 抓屏必须把自己排除掉（SetWindowDisplayAffinity WDA_EXCLUDEFROMCAPTURE），
  不然会抓到自己 -> 无限镜厅。
- 覆盖窗只置顶一次，不每帧提权，这样后弹的原生 msgbox 还能压在它上面、
  保持清楚好点；要"连弹窗一起扭"就把 OVER_POPUPS 打开。
- 输出位图用 CreateDIBSection 直接拿到像素指针，numpy 直接写进去，
  再 UpdateLayeredWindow 提交，省掉中间一次 GetDIBits 拷贝。
"""

import ctypes
import math
import os
import random
import sys
import threading
import time

try:
    import numpy as np
except Exception:   # 没装 numpy 就整个关掉，别连累主程序
    np = None

# ============ 可调参数 ============
FX_FPS = 60          # 目标帧率，压不住会自动降
FX_SCALE = 2         # 抓屏缩小倍数，2 = 半分辨率，越大越省
FX_AMP_WAVE = 16.0   # 横向波动幅度（像素，半分辨率下）
FX_AMP_WAVE_V = 9.0  # 纵向波动幅度
FX_AMP_ZOOM = 0.10   # 呼吸缩放幅度
FX_DECAY = 0.16      # 强度衰减时间常数（秒），越小收得越快
OVER_POPUPS = False  # True = 每帧把覆盖窗提到最顶，连弹窗一起扭（弹窗就点不了了）
# ==================================

DIB_RGB_COLORS = 0
BI_RGB = 0
SRCCOPY = 0x00CC0020
CAPTUREBLT = 0x40000000
COLORONCOLOR = 3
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
# 非 Windows 上没 WINFUNCTYPE，用 CFUNCTYPE 顶一下，只为让模块能被导入/编译检查
WNDCALL = getattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE)
WNDPROC = WNDCALL(LRESULT, ctypes.c_void_p, ctypes.c_uint,
                  ctypes.c_void_p, ctypes.c_void_p)


def _bmi(w, h):
    bi = BITMAPINFO()
    hdr = bi.bmiHeader
    hdr.biSize = ctypes.sizeof(BITMAPINFOHEADER)
    hdr.biWidth = w
    hdr.biHeight = -h            # 负高度 = top-down，numpy 第 0 行就是屏幕顶
    hdr.biPlanes = 1
    hdr.biBitCount = 32
    hdr.biCompression = BI_RGB
    return bi


class DesktopFX(threading.Thread):
    """全屏扭曲层。start() 后自己跑，异常时安静退出，不打扰主程序。"""

    def __init__(self, clock=None, say=None):
        super().__init__(daemon=True, name="desktop-fx")
        self.clock = clock or time.perf_counter
        self.say = say or (lambda m: None)
        self.ok = False
        self._stop = threading.Event()
        self._env = 0.0          # 当前强度 0~1
        self._target = 0.0
        self._mode = 0
        self._lock = threading.Lock()
        self._hwnd = None
        self._dc_screen = self._dc_cap = self._dc_out = None
        self._bmp_cap = self._bmp_out = None
        self._frame_ms = 0.0

    # ---- 外部接口 ----
    def pulse(self, strength=1.0, mode=None):
        """到点就敲一下，强度会自己衰减。mode: 0 玻璃波 1 缩放/2 撕裂 3 故障。"""
        with self._lock:
            self._target = min(1.0, max(self._target, strength))
            self._env = max(self._env, strength * 0.55)
            if mode is not None:
                self._mode = mode % 4

    def stop(self):
        self._stop.set()
        hwnd = self._hwnd
        if hwnd:
            try:
                ctypes.windll.user32.PostMessageW(ctypes.c_void_p(hwnd), WM_CLOSE, 0, 0)
            except Exception:
                pass

    # ---- 主循环 ----
    def run(self):
        if os.name != "nt" or np is None:
            return
        try:
            self._run_main()
        except Exception as e:
            self.say(f"桌特效没起来（{e}）")
        finally:
            # 不管怎么出来的都在这收摊，否则一屏定格的覆盖窗会留在屏幕上关不掉
            self._cleanup()
            self.ok = False

    def _cleanup(self):
        """销毁覆盖窗、按“先 DC 后位图”的顺序释放 GDI 资源。"""
        user32 = ctypes.windll.user32
        gdi32 = ctypes.windll.gdi32
        hwnd, self._hwnd = self._hwnd, None
        if hwnd:
            try:
                user32.DestroyWindow(ctypes.c_void_p(hwnd))
            except Exception:
                pass
        # 位图还选在 DC 里时 DeleteObject 会直接失败，所以先删 DC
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

    def _run_main(self):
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
        gdi32.StretchBlt.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int,
                                     ctypes.c_int, ctypes.c_int, ctypes.c_void_p,
                                     ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                     ctypes.c_int, ctypes.c_uint]
        gdi32.SetStretchBltMode.argtypes = [ctypes.c_void_p, ctypes.c_int]
        gdi32.DeleteObject.argtypes = [ctypes.c_void_p]
        gdi32.DeleteDC.argtypes = [ctypes.c_void_p]
        kernel32.GetModuleHandleW.restype = ctypes.c_void_p
        kernel32.GetModuleHandleW.argtypes = [ctypes.c_wchar_p]

        sw = user32.GetSystemMetrics(0)
        sh = user32.GetSystemMetrics(1)
        if sw <= 0 or sh <= 0:
            raise RuntimeError("拿不到屏幕尺寸")

        # 窗口类
        # 类名带随机后缀：同进程第二次开特效时不会复用旧类（旧回调对象已回收）
        cls = f"BeatFxOverlay{random.randint(1, 1 << 30)}"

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

        self._proc_ref = _proc   # 防被 GC，钩子回调必须留引用
        wc = WNDCLASSW()
        wc.style = 0
        wc.lpfnWndProc = ctypes.cast(_proc, ctypes.c_void_p)
        wc.hInstance = ctypes.windll.kernel32.GetModuleHandleW(None)
        wc.hbrBackground = None
        wc.lpszClassName = cls
        user32.RegisterClassW(ctypes.byref(wc))

        ex = (WS_EX_TOPMOST | WS_EX_LAYERED | WS_EX_TRANSPARENT
              | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE)
        hwnd = user32.CreateWindowExW(ex, cls, "fx", WS_POPUP, 0, 0, sw, sh,
                                      None, None, wc.hInstance, None)
        if not hwnd:
            raise RuntimeError("覆盖窗没建出来")
        self._hwnd = hwnd

        # 把自己从抓屏里摘出去，否则会抓到自己，无限套娃
        no_self = bool(user32.SetWindowDisplayAffinity(
            ctypes.c_void_p(hwnd), WDA_EXCLUDEFROMCAPTURE))
        if not no_self:
            user32.DestroyWindow(hwnd)
            self._hwnd = None
            raise RuntimeError("系统不支持把窗口排除出抓屏（要 Win10 2004 以上）")

        user32.ShowWindow(ctypes.c_void_p(hwnd), SW_SHOWNA)

        screen_dc = user32.GetDC(None)
        if not screen_dc:
            raise RuntimeError("拿不到屏幕 DC")
        self._dc_screen = screen_dc

        # 抓屏缓冲（缩小后的尺寸）
        ds = max(1, int(FX_SCALE))
        cw, ch = max(8, sw // ds), max(8, sh // ds)
        cap_bmi = _bmi(cw, ch)
        cap_ptr = ctypes.c_void_p()
        cap_bmp = gdi32.CreateDIBSection(screen_dc, ctypes.byref(cap_bmi),
                                         DIB_RGB_COLORS, ctypes.byref(cap_ptr), None, 0)
        if not cap_bmp:
            raise RuntimeError("抓屏位图建不出来")
        self._bmp_cap = cap_bmp
        cap_dc = gdi32.CreateCompatibleDC(screen_dc)
        self._dc_cap = cap_dc
        gdi32.SelectObject(cap_dc, cap_bmp)
        gdi32.SetStretchBltMode(cap_dc, COLORONCOLOR)
        cap_buf = np.frombuffer(
            (ctypes.c_ubyte * (cw * ch * 4)).from_address(cap_ptr.value),
            dtype=np.uint8).reshape(ch, cw, 4)

        # 输出缓冲（全屏）
        out_bmi = _bmi(sw, sh)
        out_ptr = ctypes.c_void_p()
        out_bmp = gdi32.CreateDIBSection(screen_dc, ctypes.byref(out_bmi),
                                         DIB_RGB_COLORS, ctypes.byref(out_ptr), None, 0)
        if not out_bmp:
            raise RuntimeError("输出位图建不出来")
        self._bmp_out = out_bmp
        out_dc = gdi32.CreateCompatibleDC(screen_dc)
        self._dc_out = out_dc
        gdi32.SelectObject(out_dc, out_bmp)
        out_buf = np.frombuffer(
            (ctypes.c_ubyte * (sw * sh * 4)).from_address(out_ptr.value),
            dtype=np.uint8).reshape(sh, sw, 4)

        pt_dst = ctypes.c_int(2) * 2
        pt_dst[0], pt_dst[1] = 0, 0
        pt_src = ctypes.c_int(2) * 2
        pt_src[0], pt_src[1] = 0, 0
        size = ctypes.c_int(2) * 2
        size[0], size[1] = sw, sh
        blend = BLENDFUNCTION(AC_SRC_OVER, 0, 255, 0)

        # 扭曲要用的常量表，只算这一次
        mg = np.mgrid[0:ch, 0:cw]
        self._Y = mg[0].astype(np.int32)
        self._X = mg[1].astype(np.int32)
        self._cx, self._cy = cw / 2.0, ch / 2.0
        self._DX = (self._X - self._cx).astype(np.float32)
        self._DY = (self._Y - self._cy).astype(np.float32)
        self._rows = np.arange(ch, dtype=np.float32)
        self._cols = np.arange(cw, dtype=np.float32)
        self._flat = cap_buf.reshape(-1, 4)

        if self._stop.is_set():
            # start() 那边已经放弃等它了，别再自称开成功
            return
        self.ok = True
        self.say("桌特效开了，整屏跟着扭。")

        interval = 1.0 / max(1, FX_FPS)
        last = time.perf_counter()
        slow = 0
        fast = 0
        frame_n = 0
        msg = _msg()

        while not self._stop.is_set():
            t0 = time.perf_counter()

            # 排一下窗口消息，不然覆盖窗会变成"未响应"
            while user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))

            dt = t0 - last
            last = t0
            if dt > 0.5:
                dt = 0.5
            with self._lock:
                target = self._target
                self._target = max(0.0, self._target - dt * 3.0)
            # 跟着目标走，收的时候按指数衰减
            self._env = self._env * math.exp(-dt / FX_DECAY)
            if target > self._env:
                self._env = target

            # 抓一屏
            try:
                ok_grab = gdi32.StretchBlt(cap_dc, 0, 0, cw, ch,
                                           ctypes.c_void_p(screen_dc), 0, 0, sw, sh,
                                           SRCCOPY | CAPTUREBLT)
                if not ok_grab:
                    # 这一帧没抓到（切用户/锁屏/桌面重建），别把全零内存贴上去变黑屏
                    time.sleep(interval)
                    continue
                gdi32.GdiFlush()   # 逼 GDI 把位图真的填进内存，再让 numpy 读
            except Exception:
                break

            if self._env > 0.03:
                frame = self._warp(cap_buf, t0, self._env, self._mode)
            else:
                frame = cap_buf

            self._blit_out(frame, out_buf, sw, sh, ds)

            try:
                ok = user32.UpdateLayeredWindow(
                    ctypes.c_void_p(hwnd), ctypes.c_void_p(screen_dc),
                    ctypes.byref(pt_dst), ctypes.byref(size),
                    ctypes.c_void_p(out_dc), ctypes.byref(pt_src), 0,
                    ctypes.byref(blend), ULW_ALPHA)
                if not ok:
                    break
            except Exception:
                break

            if OVER_POPUPS and frame_n % 3 == 0:
                # 只在需要连弹窗一起扭时才提权，否则弹窗应该压在上面好点
                user32.SetWindowPos(ctypes.c_void_p(hwnd), ctypes.c_void_p(HWND_TOPMOST),
                                    0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)

            cost = time.perf_counter() - t0
            self._frame_ms = cost * 1000
            if cost > interval * 2.2:
                slow += 1
                fast = 0
            else:
                slow = 0
                fast += 1
            if slow >= 30:
                slow = 0
                if FX_FPS > 30:
                    interval = 1.0 / max(20, FX_FPS // 2)
            elif fast >= 200:
                fast = 0
                interval = 1.0 / max(1, FX_FPS)

            frame_n += 1
            rest = interval - cost
            if rest > 0.001:
                time.sleep(rest)

        # 收摊交给 run() 的 finally 里统一做

    # ---- 变形 ----
    def _warp(self, src, t, env, mode):
        """把抓到的画面按当前强度扭一下，返回 (h,w,4)。"""
        w = self._X.shape[1]
        h = self._Y.shape[0]
        amp = env

        # 呼吸缩放：整屏一胀一缩
        zoom = 1.0 + FX_AMP_ZOOM * amp * (0.35 + 0.65 * math.sin(t * 7.0))
        if mode == 1:
            zoom = 1.0 + (FX_AMP_ZOOM * 2.2) * amp

        # 横竖两个方向的波动，只在行/列上算，比逐像素便宜得多
        xo = (np.sin(self._rows * 0.045 + t * 5.0) * (FX_AMP_WAVE * amp)).astype(np.int32)
        yo = (np.sin(self._cols * 0.05 - t * 4.2) * (FX_AMP_WAVE_V * amp)).astype(np.int32)
        if mode == 2:
            # 撕裂：整行整行地错开，像信号不稳
            band = ((self._rows // 18) * 7 + int(t * 12)) % 31 - 15
            xo = (xo + band * 2.2 * amp).astype(np.int32)

        xi = (self._DX * zoom).astype(np.int32) + int(self._cx) + xo[:, None]
        yi = (self._DY * zoom).astype(np.int32) + int(self._cy) + yo[None, :]
        np.clip(xi, 0, w - 1, out=xi)
        np.clip(yi, 0, h - 1, out=yi)
        idx = yi * w + xi
        out = self._flat.take(idx.reshape(-1), axis=0).reshape(h, w, 4)

        if mode == 3 and amp > 0.25:
            # 故障块：随机几块横向错位，切完就跑
            n = int(10 * amp)
            for k in range(n):
                bh = 18 + (k * 7) % 26
                bw = 120 + (k * 31) % 240
                y0 = (k * 53 + int(t * 40) * 11) % max(1, h - bh - 1)
                x0 = (k * 97) % max(1, w - bw - 1)
                dx = 12 + (k * 9) % 28
                if x0 + bw + dx >= w:
                    continue
                out[y0:y0 + bh, x0:x0 + bw] = out[y0:y0 + bh, x0 + dx:x0 + bw + dx]

        if mode == 3 and amp > 0.5:
            # 红蓝分离
            d = int(6 + 10 * amp)
            out[:, :, 0] = np.roll(out[:, :, 0], d, axis=1)
            out[:, :, 2] = np.roll(out[:, :, 2], -d, axis=1)

        return out

    def _blit_out(self, frame, out_buf, sw, sh, ds):
        """把变形结果按整数倍放大铺满全屏。

        试过四种写法：逐像素跨步写（0::2/1::2）最慢，一帧要 9ms；np.repeat
        两次再 reshape 只要 2ms 左右，就用这个。
        """
        h, w = frame.shape[0], frame.shape[1]
        big = (frame[:, None, :, :].repeat(ds, axis=1)
               .repeat(ds, axis=2).reshape(h * ds, w * ds, 4))
        hh = min(sh, big.shape[0])
        ww = min(sw, big.shape[1])
        out_buf[:hh, :ww] = big[:hh, :ww]
        if hh < sh:
            out_buf[hh:, :ww] = big[hh - 1:hh, :ww]
        if ww < sw:
            out_buf[:hh, ww:] = out_buf[:hh, ww - 1:ww]


_MSG = None


def _msg():
    """MSG 结构，只在 Windows 上用得到。"""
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
    """开一层全屏扭曲，返回对象；不支持的机器返回 None。"""
    if os.name != "nt" or np is None:
        return None
    fx = DesktopFX(clock=clock, say=say)
    fx.start()
    # 等一下，让它有机会报"起不来"
    timeout = time.time() + 1.5
    while time.time() < timeout and not fx.ok and fx.is_alive():
        time.sleep(0.05)
    if fx.ok:
        return fx
    # 起不来或者初始化卡太久：把线程收掉，别留一张没人管的置顶覆盖窗
    try:
        fx.stop()
        fx.join(0.5)   # 等它真把窗拆了再返回，马上重开不会撞车
    except Exception:
        pass
    return None

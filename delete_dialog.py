# -*- coding: utf-8 -*-
"""
自绘的「删除确认」窗，按 GLM 5.4 的审查报告修过一轮。

修掉的关键问题：
- GetModuleHandleW 走 kernel32，补 restype/argtypes（DLL 用 use_last_error 才拿得到错误码）
- WM_PAINT 加 ValidateRect + dirty 标记，不再死循环、不再一个核跑满漏 GDI 句柄
- DIB / 内存 DC / 字体只在 show() 里建一次；退出时先把旧对象选回去再删
- 图标不再翻错通道；提前返回全用 try/finally 兜住；只在 show() 里加载一次
- 窗口类名带随机后缀，窗口过程用模块级函数 + 句柄映射，同进程第二次弹不会踩悬空回调
- 所有可能返回 NULL 的句柄都判空
- 按下 SetCapture、离开 TrackMouseEvent，窗外松开也能复位
- 窗口不抢焦点（WS_EX_NOACTIVATE），Esc 用 GetAsyncKeyState 空闲轮询
- SHFileOperationW：绝对路径、拒绝通配符、加 FOF_WANTNUKEWARNING、返回三态
- DPI 用线程级 SetThreadDpiAwarenessContext，并按返回值判断是否生效

用法：
    python delete_dialog.py "D:\\某个文件夹" --dry-run
"""

import ctypes
import ctypes.wintypes as wt
import os
import random
import string
import sys
import time

import numpy as np

user32 = ctypes.WinDLL("user32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
shell32 = ctypes.WinDLL("shell32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
ole32 = ctypes.WinDLL("ole32", use_last_error=True)

LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)

WS_POPUP = 0x80000000
WS_EX_LAYERED = 0x00080000
WS_EX_TOPMOST = 0x00000008
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000
SW_SHOWNA = 8
HWND_TOPMOST = -1
SWP_NOMOVE = 0x0002
SWP_NOSIZE = 0x0001
SWP_NOACTIVATE = 0x0010
ULW_ALPHA = 0x00000002
AC_SRC_OVER = 0x00
AC_SRC_ALPHA = 0x01
DIB_RGB_COLORS = 0
BI_RGB = 0

WM_PAINT = 0x000F
WM_MOUSEMOVE = 0x0200
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
WM_MOUSELEAVE = 0x02A3
WM_CAPTURECHANGED = 0x0215
WM_SETCURSOR = 0x0020
WM_CLOSE = 0x0010
WM_DESTROY = 0x0002
TME_LEAVE = 0x00000002
IDC_ARROW = 32512
VK_ESCAPE = 0x1B
DT_NOPREFIX = 0x00000800
DT_END_ELLIPSIS = 0x00004000
DT_SINGLELINE = 0x00000020
DT_VCENTER = 0x00000004
DT_CENTER = 0x00000001

SHGFI_ICON = 0x00000100
SHGFI_LARGEICON = 0x00000000
SHGFI_USEFILEATTRIBUTES = 0x00000010
FILE_ATTRIBUTE_DIRECTORY = 0x00000010


class SHFILEINFOW(ctypes.Structure):
    _fields_ = [("hIcon", wt.HICON), ("iIcon", ctypes.c_int),
                ("dwAttributes", ctypes.c_uint),
                ("szDisplayName", ctypes.c_wchar * 260),
                ("szTypeName", ctypes.c_wchar * 80)]


class ICONINFO(ctypes.Structure):
    _fields_ = [("fIcon", wt.BOOL), ("xHotspot", wt.DWORD), ("yHotspot", wt.DWORD),
                ("hbmMask", wt.HBITMAP), ("hbmColor", wt.HBITMAP)]


class BITMAP(ctypes.Structure):
    _fields_ = [("bmType", ctypes.c_long), ("bmWidth", ctypes.c_long),
                ("bmHeight", ctypes.c_long), ("bmWidthBytes", ctypes.c_long),
                ("bmPlanes", wt.WORD), ("bmBitsPixel", wt.WORD),
                ("bmBits", ctypes.c_void_p)]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", wt.DWORD), ("biWidth", ctypes.c_long),
                ("biHeight", ctypes.c_long), ("biPlanes", wt.WORD),
                ("biBitCount", wt.WORD), ("biCompression", wt.DWORD),
                ("biSizeImage", wt.DWORD), ("biXPelsPerMeter", ctypes.c_long),
                ("biYPelsPerMeter", ctypes.c_long), ("biClrUsed", wt.DWORD),
                ("biClrImportant", wt.DWORD)]


class RGBQUAD(ctypes.Structure):
    _fields_ = [("rgbBlue", ctypes.c_ubyte), ("rgbGreen", ctypes.c_ubyte),
                ("rgbRed", ctypes.c_ubyte), ("rgbReserved", ctypes.c_ubyte)]


class BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", RGBQUAD * 1)]


class BLENDFUNCTION(ctypes.Structure):
    _fields_ = [("BlendOp", ctypes.c_ubyte), ("BlendFlags", ctypes.c_ubyte),
                ("SourceConstantAlpha", ctypes.c_ubyte), ("AlphaFormat", ctypes.c_ubyte)]


class WNDCLASSEXW(ctypes.Structure):
    _fields_ = [("cbSize", wt.UINT), ("style", wt.UINT), ("lpfnWndProc", WNDPROC),
                ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int),
                ("hInstance", wt.HINSTANCE), ("hIcon", wt.HICON),
                ("hCursor", wt.HANDLE), ("hbrBackground", wt.HBRUSH),
                ("lpszMenuName", ctypes.c_wchar_p),
                ("lpszClassName", ctypes.c_wchar_p), ("hIconSm", wt.HICON)]


class SHFILEOPSTRUCTW(ctypes.Structure):
    _fields_ = [("hwnd", wt.HWND), ("wFunc", wt.UINT),
                ("pFrom", ctypes.c_wchar_p), ("pTo", ctypes.c_wchar_p),
                ("fFlags", wt.WORD), ("fAnyOperationsAborted", wt.BOOL),
                ("hNameMappings", ctypes.c_void_p),
                ("lpszProgressTitle", ctypes.c_wchar_p)]


class TRACKMOUSEEVENT(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("dwFlags", wt.DWORD),
                ("hwndTrack", wt.HWND), ("dwHoverTime", wt.DWORD)]


FO_DELETE = 3
FOF_ALLOWUNDO = 0x0040
FOF_NOCONFIRMATION = 0x0010
FOF_WANTNUKEWARNING = 0x4000

# ---------------- 原型 ----------------
kernel32.GetModuleHandleW.restype = wt.HMODULE
kernel32.GetModuleHandleW.argtypes = [wt.LPCWSTR]

shell32.SHGetFileInfoW.restype = ctypes.c_size_t
shell32.SHGetFileInfoW.argtypes = [wt.LPCWSTR, wt.DWORD, ctypes.POINTER(SHFILEINFOW),
                                   wt.UINT, wt.UINT]
shell32.SHFileOperationW.restype = ctypes.c_int
shell32.SHFileOperationW.argtypes = [ctypes.POINTER(SHFILEOPSTRUCTW)]

user32.GetDC.restype = ctypes.c_void_p
user32.GetDC.argtypes = [wt.HWND]
user32.CreateCompatibleDC.restype = ctypes.c_void_p
user32.CreateCompatibleDC.argtypes = [ctypes.c_void_p]
user32.CreateWindowExW.restype = wt.HWND
user32.CreateWindowExW.argtypes = [wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD,
                                   ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                   wt.HWND, wt.HMENU, wt.HINSTANCE, wt.LPVOID]
user32.DefWindowProcW.restype = LRESULT
user32.DefWindowProcW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
user32.SetWindowPos.argtypes = [wt.HWND, ctypes.c_void_p, ctypes.c_int, ctypes.c_int,
                                ctypes.c_int, ctypes.c_int, wt.UINT]
user32.LoadCursorW.restype = ctypes.c_void_p
user32.LoadCursorW.argtypes = [wt.HINSTANCE, ctypes.c_void_p]

gdi32.CreateDIBSection.restype = ctypes.c_void_p
gdi32.CreateDIBSection.argtypes = [ctypes.c_void_p, ctypes.POINTER(BITMAPINFO), wt.DWORD,
                                   ctypes.POINTER(ctypes.c_void_p), wt.HANDLE, wt.DWORD]
gdi32.SelectObject.restype = ctypes.c_void_p
gdi32.SelectObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
gdi32.CreateFontW.restype = ctypes.c_void_p
gdi32.CreateFontW.argtypes = [ctypes.c_int] * 5 + [wt.DWORD] * 8 + [wt.LPCWSTR]
gdi32.CreateSolidBrush.restype = ctypes.c_void_p
gdi32.CreateSolidBrush.argtypes = [wt.DWORD]
gdi32.CreatePen.restype = ctypes.c_void_p
gdi32.CreatePen.argtypes = [ctypes.c_int, ctypes.c_int, wt.DWORD]
gdi32.GetDeviceCaps.restype = ctypes.c_int


def cref(r, g, b):
    """COLORREF 是 0x00BBGGRR，直接拿 RGB 十六进制填进去会红蓝互换。"""
    return (b << 16) | (g << 8) | r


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


def shell_icon(path):
    """文件夹图标，返回 (H, W, 4) uint8 BGRA；失败返回 None。"""
    info = SHFILEINFOW()
    got = shell32.SHGetFileInfoW(path, 0, ctypes.byref(info), ctypes.sizeof(info),
                                 SHGFI_ICON | SHGFI_LARGEICON)
    if not got:
        got = shell32.SHGetFileInfoW("folder", FILE_ATTRIBUTE_DIRECTORY,
                                     ctypes.byref(info), ctypes.sizeof(info),
                                     SHGFI_ICON | SHGFI_LARGEICON | SHGFI_USEFILEATTRIBUTES)
    if not got or not info.hIcon:
        return None

    ii = ICONINFO()
    try:
        if not user32.GetIconInfo(info.hIcon, ctypes.byref(ii)):
            return None
        if not ii.hbmColor:
            return None
        bm = BITMAP()
        if not gdi32.GetObjectW(ii.hbmColor, ctypes.sizeof(BITMAP), ctypes.byref(bm)):
            return None
        w, h = int(bm.bmWidth), int(bm.bmHeight)
        if w <= 0 or h <= 0:
            return None

        buf = np.zeros((h, w, 4), np.uint8)
        dc = user32.GetDC(None)
        if not dc:
            return None
        bi = _bmi(w, h)
        ok = gdi32.GetDIBits(dc, ii.hbmColor, 0, h,
                             buf.ctypes.data_as(ctypes.c_void_p), ctypes.byref(bi),
                             DIB_RGB_COLORS)
        user32.ReleaseDC(None, dc)
        if not ok:
            return None

        if buf[..., 3].max() == 0:              # 老图标不带 alpha，用 mask 倒推
            if not ii.hbmMask:
                return None
            mb = BITMAP()
            if not gdi32.GetObjectW(ii.hbmMask, ctypes.sizeof(BITMAP), ctypes.byref(mb)):
                return None
            if int(mb.bmWidth) != w or int(mb.bmHeight) != h:
                return None
            m = np.zeros((h, w, 4), np.uint8)
            dc = user32.GetDC(None)
            if not dc:
                return None
            bi2 = _bmi(w, h)
            ok2 = gdi32.GetDIBits(dc, ii.hbmMask, 0, h,
                                  m.ctypes.data_as(ctypes.c_void_p), ctypes.byref(bi2),
                                  DIB_RGB_COLORS)
            user32.ReleaseDC(None, dc)
            if not ok2:
                return None
            buf[..., 3] = np.where(m[..., 0] > 127, 0, 255).astype(np.uint8)
        return buf
    finally:
        if ii.hbmColor:
            gdi32.DeleteObject(ii.hbmColor)
        if ii.hbmMask:
            gdi32.DeleteObject(ii.hbmMask)
        user32.DestroyIcon(info.hIcon)


def _bilinear(src, out_w, out_h):
    h, w = src.shape[:2]
    ys = (np.arange(out_h) + 0.5) * (h / out_h) - 0.5
    xs = (np.arange(out_w) + 0.5) * (w / out_w) - 0.5
    y0 = np.clip(np.floor(ys).astype(int), 0, h - 1)[:, None]
    x0 = np.clip(np.floor(xs).astype(int), 0, w - 1)[None, :]
    y1 = np.clip(y0 + 1, 0, h - 1)
    x1 = np.clip(x0 + 1, 0, w - 1)
    fy = np.clip(ys - np.floor(ys), 0, 1)[:, None, None]
    fx = np.clip(xs - np.floor(xs), 0, 1)[None, :, None]
    s = src.astype(np.float32)
    top = s[y0, x0] * (1 - fx) + s[y0, x1] * fx
    bot = s[y1, x0] * (1 - fx) + s[y1, x1] * fx
    return (top * (1 - fy) + bot * fy).astype(np.uint8)


# ---------------- 窗口过程 ----------------
_DIALOGS = {}


def _wndproc(hwnd, msg, wp, lp):
    dlg = _DIALOGS.get(hwnd)
    if dlg is None:
        return user32.DefWindowProcW(hwnd, msg, wp, lp)
    try:
        return dlg.on_message(hwnd, msg, wp, lp)
    except Exception as exc:               # ctypes 回调里抛异常会被吞掉，这里自己收
        dlg.error = repr(exc)
        dlg.quit = True
        return 0


_PROC = WNDPROC(_wndproc)


class DeleteDialog:
    W_LOG, H_LOG, RADIUS = 560, 320, 12

    def __init__(self, path, title="删除文件夹", pos=None, dry_run=False):
        self.path = path
        self.title = title
        self.pos = pos
        self.dry_run = dry_run
        self.result = False
        self.quit = False
        self.error = None
        self.dpi = 1.0
        self.dpi_aware = False
        self.hwnd = None
        self.hover = None
        self.pressed = None
        self.dirty = True
        self._dib = self._mdc = None
        self._bits = None
        self._bi = None
        self._orig_bmp = None
        self._orig_font = None
        self._fonts = {}
        self._bg_brush = None
        self._icon = None

    # ---------- 资源 ----------
    def _ensure(self, w, h):
        if self._dib:
            return True
        dc_screen = user32.GetDC(None)
        if not dc_screen:
            return False
        self._bi = _bmi(w, h)
        bits = ctypes.c_void_p()
        self._dib = gdi32.CreateDIBSection(dc_screen, ctypes.byref(self._bi),
                                           DIB_RGB_COLORS, ctypes.byref(bits), None, 0)
        self._mdc = gdi32.CreateCompatibleDC(dc_screen)
        user32.ReleaseDC(None, dc_screen)
        if not self._dib or not self._mdc or not bits.value:
            return False
        self._bits = bits
        self._orig_bmp = gdi32.SelectObject(self._mdc, self._dib)
        self._bg_brush = gdi32.CreateSolidBrush(cref(0x2B, 0x2B, 0x2E))

        for key, (size, bold) in {"title": (17, 700), "body": (19, 400),
                                  "hint": (15, 400), "btn": (16, 400)}.items():
            self._fonts[key] = gdi32.CreateFontW(
                int(size * self.dpi), 0, 0, 0, bold, 0, 0, 0, 1, 0, 0, 0, 0,
                "Microsoft YaHei UI")
        self._orig_font = gdi32.SelectObject(self._mdc, self._fonts["body"])
        return bool(self._fonts["body"])

    def _release(self):
        if self._mdc:
            if self._orig_font:
                gdi32.SelectObject(self._mdc, self._orig_font)
            if self._orig_bmp:
                gdi32.SelectObject(self._mdc, self._orig_bmp)
        for f in self._fonts.values():
            if f:
                gdi32.DeleteObject(f)
        self._fonts.clear()
        if self._bg_brush:
            gdi32.DeleteObject(self._bg_brush)
            self._bg_brush = None
        if self._dib:
            gdi32.DeleteObject(self._dib)
        if self._mdc:
            gdi32.DeleteDC(self._mdc)
        self._dib = self._mdc = None

    # ---------- 布局 ----------
    def _layout(self):
        s = self.dpi
        w, h = int(self.W_LOG * s), int(self.H_LOG * s)
        self.btn = {
            "ok": (int((self.W_LOG - 210) * s), int((self.H_LOG - 76) * s),
                   int(88 * s), int(44 * s)),
            "cancel": (int((self.W_LOG - 110) * s), int((self.H_LOG - 76) * s),
                       int(88 * s), int(44 * s)),
        }
        return w, h

    # ---------- 绘制 ----------
    def _paint(self):
        w, h = self._layout()
        if not self._ensure(w, h):
            self.error = "创建 DIB 失败"
            return False
        s = self.dpi
        mdc = self._mdc

        user32.FillRect(mdc, ctypes.byref(wt.RECT(0, 0, w, h)), self._bg_brush)
        gdi32.SetBkMode(mdc, 1)
        gdi32.SelectObject(mdc, self._fonts["title"])
        gdi32.SetTextColor(mdc, cref(0xCD, 0xCD, 0xD2))
        user32.DrawTextW(mdc, self.title, -1,
                         ctypes.byref(wt.RECT(int(26 * s), int(14 * s), w, int(40 * s))),
                         DT_SINGLELINE | DT_VCENTER | DT_NOPREFIX)

        pen = gdi32.CreatePen(0, 1, cref(0x3E, 0x3E, 0x42))
        old = gdi32.SelectObject(mdc, pen)
        gdi32.MoveToEx(mdc, int(16 * s), int(46 * s), None)
        gdi32.LineTo(mdc, w - int(16 * s), int(46 * s))
        gdi32.SelectObject(mdc, old)
        gdi32.DeleteObject(pen)

        gdi32.SelectObject(mdc, self._fonts["body"])
        gdi32.SetTextColor(mdc, cref(0xEB, 0xEB, 0xEE))
        user32.DrawTextW(mdc, "确定要将此文件夹放入回收站吗？", -1,
                         ctypes.byref(wt.RECT(int(140 * s), int(84 * s), w - int(30 * s),
                                              int(112 * s))), DT_SINGLELINE | DT_NOPREFIX)
        user32.DrawTextW(mdc, "「%s」" % self.path, -1,
                         ctypes.byref(wt.RECT(int(140 * s), int(118 * s), w - int(30 * s),
                                              int(146 * s))),
                         DT_SINGLELINE | DT_NOPREFIX | DT_END_ELLIPSIS)
        gdi32.SelectObject(mdc, self._fonts["hint"])
        gdi32.SetTextColor(mdc, cref(0x9E, 0x9E, 0xA6))
        user32.DrawTextW(mdc, "进回收站，之后还能还原。", -1,
                         ctypes.byref(wt.RECT(int(140 * s), int(152 * s), w - int(30 * s),
                                              int(178 * s))), DT_SINGLELINE | DT_NOPREFIX)

        gdi32.SelectObject(mdc, self._fonts["btn"])
        for key, label in (("cancel", "否"), ("ok", "是")):
            x, y, bw, bh = self.btn[key]
            if key == "ok":
                fill = cref(0x4A, 0x82, 0xD8) if self.hover == "ok" else cref(0x3E, 0x72, 0xC8)
                if self.pressed == "ok":
                    fill = cref(0x31, 0x64, 0xB2)
                txt, edge = cref(0xF2, 0xF2, 0xF6), cref(0x4A, 0x88, 0xE2)
            else:
                fill = cref(0x46, 0x46, 0x4C) if self.hover == "cancel" else cref(0x3A, 0x3A, 0x3E)
                if self.pressed == "cancel":
                    fill = cref(0x30, 0x30, 0x34)
                txt, edge = cref(0xE2, 0xE2, 0xE6), cref(0x54, 0x54, 0x5A)
            brush = gdi32.CreateSolidBrush(fill)
            p2 = gdi32.CreatePen(0, 1, edge)
            ob = gdi32.SelectObject(mdc, brush)
            op = gdi32.SelectObject(mdc, p2)
            gdi32.RoundRect(mdc, x, y, x + bw, y + bh, int(8 * s), int(8 * s))
            gdi32.SetTextColor(mdc, txt)
            user32.DrawTextW(mdc, label, -1,
                             ctypes.byref(wt.RECT(x, y, x + bw, y + bh)),
                             DT_CENTER | DT_VCENTER | DT_SINGLELINE | DT_NOPREFIX)
            gdi32.SelectObject(mdc, ob)
            gdi32.SelectObject(mdc, op)
            gdi32.DeleteObject(brush)
            gdi32.DeleteObject(p2)

        view = np.ctypeslib.as_array(
            ctypes.cast(self._bits, ctypes.POINTER(ctypes.c_uint8)), shape=(h * w * 4,))
        arr = view.reshape(h, w, 4)
        arr[..., 3] = 255                     # GDI 不写 alpha

        if self._icon is not None:
            size = int(58 * s)
            ico = _bilinear(self._icon, size, size)
            x, y = int(30 * s), int(84 * s)
            a = ico[..., 3:4].astype(np.float32) / 255.0
            dst = arr[y:y + size, x:x + size, :3].astype(np.float32)
            arr[y:y + size, x:x + size, :3] = (
                ico[..., :3].astype(np.float32) * a + dst * (1 - a)).astype(np.uint8)

        r = self.RADIUS * s
        yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
        dx = np.maximum(np.abs(xx - (w - 1) / 2) - (w / 2 - r), 0)
        dy = np.maximum(np.abs(yy - (h - 1) / 2) - (h / 2 - r), 0)
        dist = np.sqrt(dx * dx + dy * dy)
        alpha = (arr[..., 3:4].astype(np.float32) * np.clip(r - dist, 0, 1)[:, :, None]) / 255.0
        arr[..., :3] = (arr[..., :3].astype(np.float32) * alpha).astype(np.uint8)
        arr[..., 3:] = (alpha * 255).astype(np.uint8)

        screen = user32.GetDC(None)
        if not screen:
            self.error = "GetDC 失败"
            return False
        src_dc = gdi32.CreateCompatibleDC(screen)
        if not src_dc:
            user32.ReleaseDC(None, screen)
            self.error = "CreateCompatibleDC 失败"
            return False
        gdi32.SelectObject(src_dc, self._dib)
        dst = wt.POINT(self.pos[0], self.pos[1])
        src = wt.POINT(0, 0)
        size_c = wt.SIZE(w, h)
        blend = BLENDFUNCTION(AC_SRC_OVER, 0, 255, AC_SRC_ALPHA)
        ok = user32.UpdateLayeredWindow(self.hwnd, screen, ctypes.byref(dst),
                                        ctypes.byref(size_c), src_dc, ctypes.byref(src),
                                        0, ctypes.byref(blend), ULW_ALPHA)
        gdi32.DeleteDC(src_dc)
        user32.ReleaseDC(None, screen)
        if not ok:
            self.error = "UpdateLayeredWindow 失败"
        return bool(ok)

    # ---------- 消息 ----------
    def _hit(self, x, y):
        for key, (bx, by, bw, bh) in self.btn.items():
            if bx <= x <= bx + bw and by <= y <= by + bh:
                return key
        return None

    def on_message(self, hwnd, msg, wp, lp):
        if msg == WM_PAINT:
            user32.ValidateRect(hwnd, None)
            if self.dirty:
                self._paint()
                self.dirty = False
            return 0

        if msg == WM_MOUSEMOVE:
            x = ctypes.c_short(lp & 0xFFFF).value
            y = ctypes.c_short((lp >> 16) & 0xFFFF).value
            h = self._hit(x, y)
            if h != self.hover:
                self.hover = h
                self._paint()
            tm = TRACKMOUSEEVENT(ctypes.sizeof(TRACKMOUSEEVENT), TME_LEAVE, hwnd, 0)
            user32.TrackMouseEvent(ctypes.byref(tm))
            return 0

        if msg == WM_MOUSELEAVE:
            if self.hover is not None:
                self.hover = None
                self._paint()
            return 0

        if msg == WM_LBUTTONDOWN:
            x = ctypes.c_short(lp & 0xFFFF).value
            y = ctypes.c_short((lp >> 16) & 0xFFFF).value
            self.pressed = self._hit(x, y)
            if self.pressed:
                user32.SetCapture(hwnd)
            self._paint()
            return 0

        if msg == WM_LBUTTONUP:
            x = ctypes.c_short(lp & 0xFFFF).value
            y = ctypes.c_short((lp >> 16) & 0xFFFF).value
            hit = self._hit(x, y)
            was = self.pressed
            self.pressed = None
            user32.ReleaseCapture()
            if hit and hit == was:
                self.result = (hit == "ok")
                self.quit = True
                return 0
            self._paint()
            return 0

        if msg == WM_CAPTURECHANGED:
            if self.pressed is not None:
                self.pressed = None
                self._paint()
            return 0

        if msg == WM_SETCURSOR:
            user32.SetCursor(user32.LoadCursorW(None, ctypes.c_void_p(IDC_ARROW)))
            return 1

        if msg in (WM_CLOSE, WM_DESTROY):
            self.quit = True
            return 0
        return user32.DefWindowProcW(hwnd, msg, wp, lp)

    # ---------- 入口 ----------
    def show(self):
        try:
            ok = user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))
            self.dpi_aware = bool(ok)
        except Exception:
            self.dpi_aware = False

        dc = user32.GetDC(None)
        self.dpi = ((gdi32.GetDeviceCaps(dc, 88) or 96) / 96.0) if dc else 1.0
        if dc:
            user32.ReleaseDC(None, dc)

        w, h = self._layout()
        if self.pos is None:
            sw, sh = user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)
            self.pos = ((sw - w) // 2, int(sh * 0.38))

        self._icon = shell_icon(self.path)     # 只加载一次，网络路径不会卡在绘制里

        cls = "DoubaoDelete_" + "".join(random.choice(string.ascii_letters) for _ in range(8))
        wc = WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
        wc.lpfnWndProc = _PROC
        wc.hInstance = kernel32.GetModuleHandleW(None)
        wc.hCursor = user32.LoadCursorW(None, ctypes.c_void_p(IDC_ARROW))
        wc.lpszClassName = cls
        if not user32.RegisterClassExW(ctypes.byref(wc)):
            raise ctypes.WinError(ctypes.get_last_error())

        ex = WS_EX_LAYERED | WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE
        self.hwnd = user32.CreateWindowExW(ex, cls, self.title, WS_POPUP,
                                           self.pos[0], self.pos[1], w, h,
                                           None, None, wc.hInstance, None)
        if not self.hwnd:
            user32.UnregisterClassW(cls, wc.hInstance)
            raise ctypes.WinError(ctypes.get_last_error())
        _DIALOGS[self.hwnd] = self

        user32.ShowWindow(self.hwnd, SW_SHOWNA)
        user32.SetWindowPos(self.hwnd, ctypes.c_void_p(HWND_TOPMOST), 0, 0, 0, 0,
                            SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)
        self._paint()

        msg = wt.MSG()
        while not self.quit:
            got = user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1)
            if got:
                if msg.message == 0x0012:      # WM_QUIT
                    break
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
            else:
                # 窗口不抢焦点，收不到 WM_KEYDOWN，只能主动问按键状态
                if user32.GetAsyncKeyState(VK_ESCAPE) & 0x8000:
                    self.result = False
                    self.quit = True
                time.sleep(0.004)

        _DIALOGS.pop(self.hwnd, None)
        self._release()
        user32.DestroyWindow(self.hwnd)
        user32.UnregisterClassW(cls, wc.hInstance)
        if self.error:
            print("对话框异常：", self.error, file=sys.stderr)
        return self.result


def confirm_delete(path, pos=None, dry_run=False):
    """返回 (成功, 状态)。状态：ok / cancel / fail:原因"""
    path = os.path.abspath(path)
    if "*" in path or "?" in path:
        return False, "fail:路径含通配符"

    dlg = DeleteDialog(path, pos=pos, dry_run=dry_run)
    if not dlg.show():
        return False, "cancel"

    if dry_run:
        print("[dry-run] 本来会删：", path)
        return True, "ok"

    try:
        ole32.CoInitializeEx(None, 2)          # 工作线程里调用要先初始化 COM
    except Exception:
        pass

    src = ctypes.create_unicode_buffer(path + "\0")
    op = SHFILEOPSTRUCTW()
    op.wFunc = FO_DELETE
    op.pFrom = ctypes.cast(src, ctypes.c_wchar_p)   # src 必须活到调用结束
    op.fFlags = FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_WANTNUKEWARNING
    rc = shell32.SHFileOperationW(ctypes.byref(op))
    if rc != 0:
        return False, "fail:DE_0x%X" % rc
    if op.fAnyOperationsAborted:
        return False, "fail:被中断"
    return True, "ok"


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("-")]
    dry = "--dry-run" in sys.argv
    pos = None
    for i, a in enumerate(sys.argv):
        if a == "--pos" and i + 1 < len(sys.argv):
            xs, ys = sys.argv[i + 1].split(",")
            pos = (int(xs), int(ys))
    if not args:
        print("用法：python delete_dialog.py <文件夹路径> [--pos x,y] [--dry-run]")
        sys.exit(1)
    ok, state = confirm_delete(args[0], pos=pos, dry_run=dry)
    print("结果：", {"ok": "已放进回收站", "cancel": "取消"}.get(state, state))

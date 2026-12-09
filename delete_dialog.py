# -*- coding: utf-8 -*-
"""
带真实系统文件夹图标的「删除确认」窗。

- 图标不是自己画的，走 SHGetFileInfoW 从 shell 里取，跟资源管理器里看到的一模一样
- 窗口是自绘的（GDI 画到 32 位 DIB，再 UpdateLayeredWindow 贴上去），所以圆角、字号、按钮位置都能自己定
- 点了「回收站」才动手，走 SHFileOperationW + FOF_ALLOWUNDO，进回收站，还能还原
- 永久删除那条路没有实现，也不打算实现

用法（Windows）：
    python delete_dialog.py "D:\\某个文件夹"
    python delete_dialog.py "D:\\某个文件夹" --dry-run     # 只弹窗，不真删
"""

import ctypes
import ctypes.wintypes as wt
import sys
import time

import numpy as np

user32 = ctypes.windll.user32
gdi32 = ctypes.windll.gdi32
shell32 = ctypes.windll.shell32

LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)

# ---------------- 窗口样式 ----------------
WS_POPUP = 0x80000000
WS_EX_LAYERED = 0x00080000
WS_EX_TOPMOST = 0x00000008
WS_EX_TOOLWINDOW = 0x00000080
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

WM_DESTROY = 0x0002
WM_PAINT = 0x000F
WM_MOUSEMOVE = 0x0200
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
WM_KEYDOWN = 0x0100
WM_CLOSE = 0x0010
VK_ESCAPE = 0x1B

# ---------------- 取图标用 ----------------
SHGFI_ICON = 0x00000100
SHGFI_LARGEICON = 0x00000000
SHGFI_USEFILEATTRIBUTES = 0x00000010
FILE_ATTRIBUTE_NORMAL = 0x00000080


class SHFILEINFOW(ctypes.Structure):
    _fields_ = [("hIcon", wt.HICON),
                ("iIcon", ctypes.c_int),
                ("dwAttributes", ctypes.c_uint),
                ("szDisplayName", ctypes.c_wchar * 260),
                ("szTypeName", ctypes.c_wchar * 80)]


class ICONINFO(ctypes.Structure):
    _fields_ = [("fIcon", wt.BOOL),
                ("xHotspot", wt.DWORD),
                ("yHotspot", wt.DWORD),
                ("hbmMask", wt.HBITMAP),
                ("hbmColor", wt.HBITMAP)]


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


class WNDCLASSEXW(ctypes.Structure):
    _fields_ = [("cbSize", wt.UINT), ("style", wt.UINT),
                ("lpfnWndProc", WNDPROC),
                ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int),
                ("hInstance", wt.HINSTANCE), ("hIcon", wt.HICON),
                ("hCursor", wt.HANDLE), ("hbrBackground", wt.HBRUSH),
                ("lpszMenuName", ctypes.c_wchar_p),
                ("lpszClassName", ctypes.c_wchar_p),
                ("hIconSm", wt.HICON)]


class BLENDFUNCTION(ctypes.Structure):
    _fields_ = [("BlendOp", ctypes.c_ubyte), ("BlendFlags", ctypes.c_ubyte),
                ("SourceConstantAlpha", ctypes.c_ubyte), ("AlphaFormat", ctypes.c_ubyte)]


class SHFILEOPSTRUCTW(ctypes.Structure):
    _fields_ = [("hwnd", wt.HWND), ("wFunc", wt.UINT),
                ("pFrom", ctypes.c_wchar_p), ("pTo", ctypes.c_wchar_p),
                ("fFlags", wt.WORD), ("fAnyOperationsAborted", wt.BOOL),
                ("hNameMappings", ctypes.c_void_p),
                ("lpszProgressTitle", ctypes.c_wchar_p)]


FO_DELETE = 3
FOF_ALLOWUNDO = 0x40
FOF_NOCONFIRMATION = 0x10
FOF_NOERRORUI = 0x0400


def _bmi(w, h):
    bi = BITMAPINFO()
    hdr = bi.bmiHeader
    hdr.biSize = ctypes.sizeof(BITMAPINFOHEADER)
    hdr.biWidth = w
    hdr.biHeight = -h          # 负高度 = top-down
    hdr.biPlanes = 1
    hdr.biBitCount = 32
    hdr.biCompression = BI_RGB
    return bi


def load_shell_icon(path, use_attributes=False):
    """从 shell 取文件夹图标，返回 (H, W, 4) 的 uint8 BGRA（带 alpha）。"""
    info = SHFILEINFOW()
    flags = SHGFI_ICON | SHGFI_LARGEICON
    if use_attributes:
        flags |= SHGFI_USEFILEATTRIBUTES
    got = shell32.SHGetFileInfoW(ctypes.c_wchar_p(path),
                                 0 if not use_attributes else FILE_ATTRIBUTE_NORMAL,
                                 ctypes.byref(info), ctypes.sizeof(info), flags)
    if not got or not info.hIcon:
        return None

    ii = ICONINFO()
    if not user32.GetIconInfo(info.hIcon, ctypes.byref(ii)) or not ii.hbmColor:
        return None

    bm = BITMAP()
    gdi32.GetObjectW(ii.hbmColor, ctypes.sizeof(BITMAP), ctypes.byref(bm))
    w, h = int(bm.bmWidth), int(bm.bmHeight)
    if w <= 0 or h <= 0:
        return None

    bi = _bmi(w, h)
    buf = np.zeros((h, w, 4), np.uint8)
    dc = user32.GetDC(None)
    ok = gdi32.GetDIBits(dc, ii.hbmColor, 0, h,
                         buf.ctypes.data_as(ctypes.c_void_p),
                         ctypes.byref(bi), DIB_RGB_COLORS)
    user32.ReleaseDC(None, dc)

    if not ok:
        return None
    if buf[..., 3].max() == 0:          # 老式图标不带 alpha，用 mask 反推
        mb = BITMAP()
        gdi32.GetObjectW(ii.hbmMask, ctypes.sizeof(BITMAP), ctypes.byref(mb))
        mask = np.zeros((h, w, 4), np.uint8)
        dc = user32.GetDC(None)
        bi2 = _bmi(w, h)
        gdi32.GetDIBits(dc, ii.hbmMask, 0, h,
                        mask.ctypes.data_as(ctypes.c_void_p),
                        ctypes.byref(bi2), DIB_RGB_COLORS)
        user32.ReleaseDC(None, dc)
        buf[..., 3] = np.where(mask[..., 0] > 127, 0, 255).astype(np.uint8)

    gdi32.DeleteObject(ii.hbmColor)
    gdi32.DeleteObject(ii.hbmMask)
    user32.DestroyIcon(info.hIcon)
    return buf


def _bilinear(src, out_w, out_h):
    """把图标放大到目标尺寸，够用就行，不追求滤镜。"""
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


class DeleteDialog:
    """一个自绘的删除确认窗。整块不透明，圆角靠 alpha 遮罩做出来。"""

    W_LOG, H_LOG, RADIUS = 560, 320, 12

    def __init__(self, path, title="删除文件夹", body=None, dry_run=False):
        self.path = path
        self.title = title
        self.body = body or "确定要将此文件夹放入回收站吗？"
        self.dry_run = dry_run
        self.result = False
        self.dpi = 1.0
        self.hwnd = None
        self._hover = None
        self._pressed = None
        self._quit = False
        self._buf = None
        self._icon = None

    # ---------- 尺寸 ----------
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

    # ---------- 画 ----------
    def _paint(self):
        w, h = self._layout()
        s = self.dpi
        bm = BITMAP()
        bi = _bmi(w, h)
        bits = ctypes.c_void_p()
        scr = user32.GetDC(None)
        hbmp = gdi32.CreateDIBSection(scr, ctypes.byref(bi),
                                      DIB_RGB_COLORS, ctypes.byref(bits), None, 0)
        mdc = gdi32.CreateCompatibleDC(scr)
        user32.ReleaseDC(None, scr)
        gdi32.SelectObject(mdc, hbmp)

        def col(r, g, b):
            return wt.RGB(r, g, b)

        bg = col(43, 43, 46)
        brush = gdi32.CreateSolidBrush(bg)
        gdi32.FillRect(mdc, ctypes.byref(wt.RECT(0, 0, w, h)), brush)
        gdi32.DeleteObject(brush)

        # 标题栏文字 + 分隔线
        gdi32.SetBkMode(mdc, 1)
        f_title = gdi32.CreateFontW(int(17 * s), 0, 0, 0, 700, 0, 0, 0, 0, 0, 0, 0, 0,
                                    b"Microsoft YaHei")
        gdi32.SelectObject(mdc, f_title)
        gdi32.SetTextColor(mdc, col(205, 205, 210))
        gdi32.DrawTextW(mdc, self.title, -1,
                        ctypes.byref(wt.RECT(int(26 * s), int(14 * s), w, int(40 * s))),
                        0x00000004 | 0x00000020)     # DT_SINGLELINE|DT_VCENTER

        pen = gdi32.CreatePen(0, 1, col(62, 62, 66))
        gdi32.SelectObject(mdc, pen)
        gdi32.MoveToEx(mdc, int(16 * s), int(46 * s), None)
        gdi32.LineTo(mdc, w - int(16 * s), int(46 * s))

        # 正文
        f_body = gdi32.CreateFontW(int(19 * s), 0, 0, 0, 400, 0, 0, 0, 0, 0, 0, 0, 0,
                                   b"Microsoft YaHei")
        gdi32.SelectObject(mdc, f_body)
        gdi32.SetTextColor(mdc, col(235, 235, 238))
        gdi32.DrawTextW(mdc, self.body, -1,
                        ctypes.byref(wt.RECT(int(140 * s), int(88 * s), w - int(30 * s),
                                             int(120 * s))), 0x00000020)
        gdi32.SetTextColor(mdc, col(235, 235, 238))
        gdi32.DrawTextW(mdc, "「%s」" % self.path, -1,
                        ctypes.byref(wt.RECT(int(140 * s), int(122 * s), w - int(30 * s),
                                             int(148 * s))),
                        0x00000004 | 0x00000020 | 0x00001000)   # DT_END_ELLIPSIS
        f_hint = gdi32.CreateFontW(int(15 * s), 0, 0, 0, 400, 0, 0, 0, 0, 0, 0, 0, 0,
                                   b"Microsoft YaHei")
        gdi32.SelectObject(mdc, f_hint)
        gdi32.SetTextColor(mdc, col(158, 158, 166))
        gdi32.DrawTextW(mdc, "进回收站，之后还能还原。", -1,
                        ctypes.byref(wt.RECT(int(140 * s), int(156 * s), w - int(30 * s),
                                             int(180 * s))), 0x00000020)

        # 按钮
        f_btn = gdi32.CreateFontW(int(16 * s), 0, 0, 0, 400, 0, 0, 0, 0, 0, 0, 0, 0,
                                  b"Microsoft YaHei")
        gdi32.SelectObject(mdc, f_btn)
        for key, label in (("cancel", "取消"), ("ok", "回收站")):
            x, y, bw, bh = self.btn[key]
            if key == "ok":
                fill = col(48, 100, 178) if self._hover != "ok" else col(58, 116, 200)
                if self._pressed == "ok":
                    fill = col(38, 82, 148)
                txt = col(242, 242, 246)
                edge = col(74, 136, 226)
            else:
                fill = col(58, 58, 62) if self._hover != "cancel" else col(70, 70, 76)
                if self._pressed == "cancel":
                    fill = col(48, 48, 52)
                txt = col(226, 226, 230)
                edge = col(84, 84, 90)
            b2 = gdi32.CreateSolidBrush(fill)
            p2 = gdi32.CreatePen(0, 1, edge)
            gdi32.SelectObject(mdc, b2)
            gdi32.SelectObject(mdc, p2)
            gdi32.RoundRect(mdc, x, y, x + bw, y + bh, int(8 * s), int(8 * s))
            gdi32.SetTextColor(mdc, txt)
            gdi32.DrawTextW(mdc, label, -1,
                            ctypes.byref(wt.RECT(x, y, x + bw, y + bh)),
                            0x00000001 | 0x00000004 | 0x00000020)  # CENTER|VCENTER
            gdi32.DeleteObject(b2)
            gdi32.DeleteObject(p2)

        for f in (f_title, f_body, f_hint, f_btn, pen):
            gdi32.DeleteObject(f)

        # 读回像素，自己把图标和 alpha 补上（GDI 不写 alpha）
        view = np.ctypeslib.as_array(
            ctypes.cast(bits, ctypes.POINTER(ctypes.c_uint8)), shape=(h * w * 4,))
        arr = view.reshape(h, w, 4)
        arr[..., 3] = 255

        if self._icon is None:
            self._icon = load_shell_icon(self.path) or load_shell_icon(
                "folder", use_attributes=True)
        if self._icon is not None:
            size = int(58 * s)
            ico = _bilinear(self._icon, size, size)
            x, y = int(30 * s), int(84 * s)
            a = ico[..., 3:4].astype(np.float32) / 255.0
            dst = arr[y:y + size, x:x + size, :3].astype(np.float32)
            arr[y:y + size, x:x + size, :3] = (
                ico[..., 2::-1].astype(np.float32) * a + dst * (1 - a)).astype(np.uint8)

        # 圆角遮罩（抗锯齿），顺便把外部清成全透明
        r = self.RADIUS * s
        yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
        dx = np.maximum(np.abs(xx - (w - 1) / 2) - (w / 2 - r), 0)
        dy = np.maximum(np.abs(yy - (h - 1) / 2) - (h / 2 - r), 0)
        dist = np.sqrt(dx * dx + dy * dy)
        mask = np.clip(r - dist, 0, 1.0)[:, :, None]
        a = (arr[..., 3:4].astype(np.float32) * mask) / 255.0
        arr[..., :3] = (arr[..., :3].astype(np.float32) * a).astype(np.uint8)
        arr[..., 3:] = (a * 255).astype(np.uint8)

        hdc_screen = user32.GetDC(None)
        src_dc = gdi32.CreateCompatibleDC(hdc_screen)
        gdi32.SelectObject(src_dc, hbmp)
        pt_dst = wt.POINT(self.pos[0], self.pos[1])
        pt_src = wt.POINT(0, 0)
        size_c = wt.SIZE(w, h)
        blendfunc = BLENDFUNCTION(AC_SRC_OVER, 0, 255, AC_SRC_ALPHA)
        user32.UpdateLayeredWindow(self.hwnd, hdc_screen, ctypes.byref(pt_dst),
                                   ctypes.byref(size_c), src_dc, ctypes.byref(pt_src),
                                   0, ctypes.byref(blendfunc), ULW_ALPHA)
        gdi32.DeleteObject(hbmp)
        gdi32.DeleteDC(src_dc)
        gdi32.DeleteDC(mdc)
        user32.ReleaseDC(None, hdc_screen)

    # ---------- 消息 ----------
    def _hit(self, x, y):
        for key, (bx, by, bw, bh) in self.btn.items():
            if bx <= x <= bx + bw and by <= y <= by + bh:
                return key
        return None

    def _wndproc(self, hwnd, msg, wp, lp):
        if msg == WM_PAINT:
            self._paint()
            return 0
        if msg == WM_MOUSEMOVE:
            x, y = lp & 0xFFFF, (lp >> 16) & 0xFFFF
            h = self._hit(x, y)
            if h != self._hover:
                self._hover = h
                self._paint()
            return 0
        if msg == WM_LBUTTONDOWN:
            x, y = lp & 0xFFFF, (lp >> 16) & 0xFFFF
            self._pressed = self._hit(x, y)
            self._paint()
            return 0
        if msg == WM_LBUTTONUP:
            x, y = lp & 0xFFFF, (lp >> 16) & 0xFFFF
            hit = self._hit(x, y)
            if hit and hit == self._pressed:
                self.result = (hit == "ok")
                self._quit = True
            self._pressed = None
            self._paint()
            return 0
        if msg == WM_KEYDOWN and wp == VK_ESCAPE:
            self.result = False
            self._quit = True
            return 0
        if msg in (WM_CLOSE, WM_DESTROY):
            self._quit = True
            return 0
        return user32.DefWindowProcW(hwnd, msg, wp, lp)

    # ---------- 入口 ----------
    def show(self):
        try:
            user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))  # PER_MONITOR_V2
        except Exception:
            pass
        dc = user32.GetDC(None)
        self.dpi = gdi32.GetDeviceCaps(dc, 88) / 96.0 if gdi32.GetDeviceCaps(dc, 88) else 1.0
        user32.ReleaseDC(None, dc)
        w, h = self._layout()
        sw, sh = user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)
        self.pos = ((sw - w) // 2, int(sh * 0.38))

        proc = WNDPROC(self._wndproc)
        wc = WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
        wc.style = 0
        wc.lpfnWndProc = proc
        wc.hInstance = user32.GetModuleHandleW(None)
        wc.lpszClassName = "DoubaoDeleteDialog"
        user32.RegisterClassExW(ctypes.byref(wc))
        ex = WS_EX_LAYERED | WS_EX_TOPMOST | WS_EX_TOOLWINDOW
        self.hwnd = user32.CreateWindowExW(ex, "DoubaoDeleteDialog", self.title,
                                           WS_POPUP, self.pos[0], self.pos[1], w, h,
                                           None, None, wc.hInstance, None)
        user32.ShowWindow(self.hwnd, SW_SHOWNA)
        user32.SetWindowPos(self.hwnd, HWND_TOPMOST, 0, 0, 0, 0,
                            SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)
        self._paint()

        msg = wt.MSG()
        self._proc = proc                # 防止回调被回收
        while not self._quit:
            if user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
            else:
                time.sleep(0.004)
        user32.DestroyWindow(self.hwnd)
        return self.result


def confirm_delete(path, dry_run=False):
    dlg = DeleteDialog(path, dry_run=dry_run)
    ok = dlg.show()
    if not ok:
        return False
    if dry_run:
        print("[dry-run] 本来会删：", path)
        return True
    op = SHFILEOPSTRUCTW()
    op.hwnd = None
    op.wFunc = FO_DELETE
    op.pFrom = path + "\0"
    op.fFlags = FOF_ALLOWUNDO | FOF_NOCONFIRMATION
    rc = shell32.SHFileOperationW(ctypes.byref(op))
    return rc == 0


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("-")]
    dry = "--dry-run" in sys.argv
    if not args:
        print("用法：python delete_dialog.py <文件夹路径> [--dry-run]")
        sys.exit(1)
    print("结果：", "已放进回收站" if confirm_delete(args[0], dry_run=dry) else "取消")

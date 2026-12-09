# -*- coding: utf-8 -*-
"""
原生版「删除确认」窗：全部交给系统的窗口和控件来画。

和 delete_dialog.py（自绘版）的区别：
- 这里没有 GDI 绘制，没有 DIB，没有 UpdateLayeredWindow，窗口边框、按钮、焦点、Tab 切换、缩放都由 Windows 自己处理
- 图标是 STATIC 控件 + SS_ICON，塞进去的 HICON 仍然来自 SHGetFileInfoW，所以是系统那个真图标
- 位置可以随便定：构造时给 pos=(x, y)，不给就居中
- 删除走 SHFileOperationW + FOF_ALLOWUNDO，进回收站

用法（Windows）：
    python delete_dialog_native.py "D:\\某个文件夹" --pos 100,200
    python delete_dialog_native.py "D:\\某个文件夹" --dry-run
"""

import ctypes
import ctypes.wintypes as wt
import sys
import time

import numpy as np

user32 = ctypes.windll.user32
gdi32 = ctypes.windll.gdi32
shell32 = ctypes.windll.shell32
kernel32 = ctypes.windll.kernel32

LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)

WS_OVERLAPPED = 0x00000000
WS_CAPTION = 0x00C00000
WS_SYSMENU = 0x00080000
WS_VISIBLE = 0x10000000
WS_CHILD = 0x40000000
WS_TABSTOP = 0x00010000
WS_EX_DLGMODALFRAME = 0x00000001
WS_EX_TOPMOST = 0x00000008
WS_EX_TOOLWINDOW = 0x00000080
SW_SHOW = 5
SWP_NOSIZE = 0x0001
SWP_NOZORDER = 0x0004
HWND_TOPMOST = -1
WM_COMMAND = 0x0111
WM_SETFONT = 0x0030
WM_CLOSE = 0x0010
WM_DESTROY = 0x0002
WM_KEYDOWN = 0x0100
VK_ESCAPE = 0x1B
SS_ICON = 0x00000003
STM_SETICON = 0x0400 + 48
BS_PUSHBUTTON = 0
BS_DEFPUSHBUTTON = 1
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79
SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77

ID_OK = 1001
ID_CANCEL = 1002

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


class WNDCLASSEXW(ctypes.Structure):
    _fields_ = [("cbSize", wt.UINT), ("style", wt.UINT),
                ("lpfnWndProc", WNDPROC),
                ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int),
                ("hInstance", wt.HINSTANCE), ("hIcon", wt.HICON),
                ("hCursor", wt.HANDLE), ("hbrBackground", wt.HBRUSH),
                ("lpszMenuName", ctypes.c_wchar_p),
                ("lpszClassName", ctypes.c_wchar_p),
                ("hIconSm", wt.HICON)]


class SHFILEOPSTRUCTW(ctypes.Structure):
    _fields_ = [("hwnd", wt.HWND), ("wFunc", wt.UINT),
                ("pFrom", ctypes.c_wchar_p), ("pTo", ctypes.c_wchar_p),
                ("fFlags", wt.WORD), ("fAnyOperationsAborted", wt.BOOL),
                ("hNameMappings", ctypes.c_void_p),
                ("lpszProgressTitle", ctypes.c_wchar_p)]


FO_DELETE = 3
FOF_ALLOWUNDO = 0x40
FOF_NOCONFIRMATION = 0x10


def shell_icon(path, use_attributes=False):
    info = SHFILEINFOW()
    flags = SHGFI_ICON | SHGFI_LARGEICON
    if use_attributes:
        flags |= SHGFI_USEFILEATTRIBUTES
    got = shell32.SHGetFileInfoW(ctypes.c_wchar_p(path),
                                 0 if not use_attributes else FILE_ATTRIBUTE_NORMAL,
                                 ctypes.byref(info), ctypes.sizeof(info), flags)
    if not got or not info.hIcon:
        return None
    return info.hIcon


class NativeDeleteDialog:
    CLIENT_W, CLIENT_H = 560, 300

    def __init__(self, path, title="删除文件夹", pos=None, dry_run=False):
        self.path = path
        self.title = title
        self.pos = pos
        self.dry_run = dry_run
        self.result = False
        self.quit = False
        self.dpi = 1.0
        self.hwnd = None
        self._fonts = []
        self._icon = None
        self._proc = None

    # ---------- 控件小工具 ----------
    def _font(self, size, bold=False):
        f = gdi32.CreateFontW(int(size * self.dpi), 0, 0, 0,
                              700 if bold else 400, 0, 0, 0,
                              1, 0, 0, 0, 0, "Microsoft YaHei UI")
        self._fonts.append(f)
        return f

    def _static(self, text, x, y, w, h, size, gray=False, bold=False):
        hwnd = user32.CreateWindowExW(
            0, "STATIC", text, WS_CHILD | WS_VISIBLE,
            int(x * self.dpi), int(y * self.dpi), int(w * self.dpi), int(h * self.dpi),
            self.hwnd, None, None, None)
        user32.SendMessageW(hwnd, WM_SETFONT, self._font(size, bold), 1)
        return hwnd

    def _button(self, text, x, y, w, h, cid, default=False):
        style = WS_CHILD | WS_VISIBLE | WS_TABSTOP | (BS_DEFPUSHBUTTON if default else BS_PUSHBUTTON)
        hwnd = user32.CreateWindowExW(
            0, "BUTTON", text, style,
            int(x * self.dpi), int(y * self.dpi), int(w * self.dpi), int(h * self.dpi),
            self.hwnd, ctypes.c_void_p(cid), None, None)
        user32.SendMessageW(hwnd, WM_SETFONT, self._font(15), 1)
        return hwnd

    # ---------- 消息 ----------
    def _wndproc(self, hwnd, msg, wp, lp):
        if msg == WM_COMMAND:
            cid = wp & 0xFFFF
            if cid == ID_OK:
                self.result = True
                self.quit = True
                return 0
            if cid == ID_CANCEL:
                self.result = False
                self.quit = True
                return 0
        if msg == WM_KEYDOWN and wp == VK_ESCAPE:
            self.result = False
            self.quit = True
            return 0
        if msg in (WM_CLOSE, WM_DESTROY):
            self.quit = True
            return 0
        return user32.DefWindowProcW(hwnd, msg, wp, lp)

    # ---------- 入口 ----------
    def show(self):
        dc = user32.GetDC(None)
        self.dpi = (gdi32.GetDeviceCaps(dc, 88) or 96) / 96.0
        user32.ReleaseDC(None, dc)

        style = WS_OVERLAPPED | WS_CAPTION | WS_SYSMENU | WS_VISIBLE
        ex = WS_EX_DLGMODALFRAME | WS_EX_TOPMOST | WS_EX_TOOLWINDOW

        rc = wt.RECT(0, 0, int(self.CLIENT_W * self.dpi), int(self.CLIENT_H * self.dpi))
        user32.AdjustWindowRectEx(ctypes.byref(rc), style, False, ex)
        win_w, win_h = rc.right - rc.left, rc.bottom - rc.top

        if self.pos is not None:
            x, y = int(self.pos[0]), int(self.pos[1])
        else:                                    # 不指定就摆在主屏中间偏上
            vx = user32.GetSystemMetrics(SM_XVIRTUALSCREEN)
            vy = user32.GetSystemMetrics(SM_YVIRTUALSCREEN)
            vw = user32.GetSystemMetrics(SM_CXVIRTUALSCREEN)
            vh = user32.GetSystemMetrics(SM_CYVIRTUALSCREEN)
            x = vx + (vw - win_w) // 2
            y = vy + int(vh * 0.32)

        proc = WNDPROC(self._wndproc)
        wc = WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
        wc.lpfnWndProc = proc
        wc.hInstance = kernel32.GetModuleHandleW(None)
        wc.hbrBackground = gdi32.CreateSolidBrush(0xFFFFFF)
        wc.lpszClassName = "DoubaoDeleteNative"
        if not user32.RegisterClassExW(ctypes.byref(wc)):
            raise ctypes.WinError()

        self.hwnd = user32.CreateWindowExW(ex, "DoubaoDeleteNative", self.title,
                                           style, x, y, win_w, win_h,
                                           None, None, wc.hInstance, None)
        if not self.hwnd:
            raise ctypes.WinError()
        self._proc = proc               # 保住回调，否则被 GC 回收直接崩

        # 图标：STATIC + SS_ICON
        self._icon = shell_icon(self.path) or shell_icon("folder", True)
        ic = user32.CreateWindowExW(0, "STATIC", "", WS_CHILD | WS_VISIBLE | SS_ICON,
                                    int(24 * self.dpi), int(24 * self.dpi),
                                    int(64 * self.dpi), int(64 * self.dpi),
                                    self.hwnd, None, None, None)
        if self._icon:
            user32.SendMessageW(ic, STM_SETICON, self._icon, 0)

        self._static("确定要将此文件夹放入回收站吗？", 108, 26, 430, 28, 19, bold=True)
        self._static("「%s」" % self.path, 108, 58, 430, 24, 15)
        self._static("进回收站，之后还能还原。", 108, 86, 430, 22, 13, gray=True)

        self._button("否", self.CLIENT_W - 200, self.CLIENT_H - 60, 88, 34, ID_CANCEL)
        self._button("是", self.CLIENT_W - 100, self.CLIENT_H - 60, 88, 34, ID_OK, default=True)

        user32.SetForegroundWindow(self.hwnd)
        user32.SetWindowPos(self.hwnd, ctypes.c_void_p(HWND_TOPMOST), 0, 0, 0, 0, SWP_NOSIZE)

        msg = wt.MSG()
        while not self.quit:
            if user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):
                if msg.message == 0x0012:      # WM_QUIT
                    break
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
            else:
                time.sleep(0.005)

        for f in self._fonts:
            gdi32.DeleteObject(f)
        if self._icon:
            user32.DestroyIcon(self._icon)
        user32.DestroyWindow(self.hwnd)
        return self.result


def confirm_delete(path, pos=None, dry_run=False):
    dlg = NativeDeleteDialog(path, pos=pos, dry_run=dry_run)
    if not dlg.show():
        return False
    if dry_run:
        print("[dry-run] 本来会删：", path)
        return True
    op = SHFILEOPSTRUCTW()
    op.wFunc = FO_DELETE
    op.pFrom = path + "\0"
    op.fFlags = FOF_ALLOWUNDO | FOF_NOCONFIRMATION
    rc = shell32.SHFileOperationW(ctypes.byref(op))
    if rc != 0:
        print("删除失败，返回码：", rc)
        return False
    if op.fAnyOperationsAborted:
        print("操作被中断")
        return False
    return True


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("-")]
    dry = "--dry-run" in sys.argv
    pos = None
    for i, a in enumerate(sys.argv):
        if a == "--pos" and i + 1 < len(sys.argv):
            xs, ys = sys.argv[i + 1].split(",")
            pos = (int(xs), int(ys))
    if not args:
        print("用法：python delete_dialog_native.py <文件夹路径> [--pos x,y] [--dry-run]")
        sys.exit(1)
    ok = confirm_delete(args[0], pos=pos, dry_run=dry)
    print("结果：", "已放进回收站" if ok else "取消")

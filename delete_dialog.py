# -*- coding: utf-8 -*-
"""
删除确认窗。两种形态：

1. 不动的时候走系统的 TaskDialog（comctl32 v6）：字号、颜色、按钮、内边距全是系统的。
   这台是 Win7 就长 Win7 的样子，Win11 就长 Win11 的样子，我一个颜色都不设。
2. 要它动的时候（给 start / end / speed），TaskDialog 用不了，因为它的位置由系统接管、
   从外面挪不动。这时改用自己建的窗：窗口类、边框、标题栏、按钮、字体仍然全由系统绘制
   （背景用系统的 COLOR_3DFACE 刷子，控件用默认系统字体），只是位置由我的定时器算，
   所以能指定起点、终点、速度，还能像那个弹窗一样来回弹。

移动是纯算坐标，跟窗口无关：motion_pos(t) 就是「过了 t 秒，窗口该在哪」。

用法（Windows）：
    python delete_dialog.py "D:\\某个文件夹"                          # 系统对话框，不动
    python delete_dialog.py "D:\\某个文件夹" --from 100,100 --to 900,500 --speed 300
    python delete_dialog.py "D:\\某个文件夹" --from 0,0 --to 1200,0 --speed 200 --bounce
    python delete_dialog.py "D:\\某个文件夹" --dry-run
"""

import ctypes
import ctypes.wintypes as wt
import os
import sys
import tempfile
import time

user32 = ctypes.WinDLL("user32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
shell32 = ctypes.WinDLL("shell32", use_last_error=True)
ole32 = ctypes.WinDLL("ole32", use_last_error=True)
try:
    comctl32 = ctypes.WinDLL("comctl32", use_last_error=True)
except OSError:
    comctl32 = None

user32.GetSysColorBrush.restype = ctypes.c_void_p
user32.GetSysColorBrush.argtypes = [ctypes.c_int]
user32.GetSysColor.restype = wt.DWORD
user32.SetTimer.restype = ctypes.c_size_t
user32.SetTimer.argtypes = [wt.HWND, ctypes.c_size_t, wt.UINT, ctypes.c_void_p]
user32.KillTimer.argtypes = [wt.HWND, ctypes.c_size_t]
user32.SetFocus.argtypes = [wt.HWND]
user32.GetDlgItem.restype = wt.HWND
user32.GetDlgItem.argtypes = [wt.HWND, ctypes.c_int]
user32.GetWindowRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
user32.AdjustWindowRectEx.argtypes = [ctypes.POINTER(wt.RECT), wt.DWORD, wt.BOOL, wt.DWORD]

LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)


class WNDCLASSEXW(ctypes.Structure):
    _fields_ = [("cbSize", wt.UINT), ("style", wt.UINT), ("lpfnWndProc", WNDPROC),
                ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int),
                ("hInstance", wt.HINSTANCE), ("hIcon", wt.HICON),
                ("hCursor", wt.HANDLE), ("hbrBackground", wt.HBRUSH),
                ("lpszMenuName", ctypes.c_wchar_p),
                ("lpszClassName", ctypes.c_wchar_p), ("hIconSm", wt.HICON)]

# ---------------- 主题 ----------------
MANIFEST = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<assembly xmlns="urn:schemas-microsoft-com:asm.v1" manifestVersion="1.0">
  <assemblyIdentity type="win32" name="Doubao.NativeDeleteDialog" version="1.0.0.0"
                    processorArchitecture="*"/>
  <dependency>
    <dependentAssembly>
      <assemblyIdentity type="win32" name="Microsoft.Windows.Common-Controls"
                        version="6.0.0.0" processorArchitecture="*"
                        publicKeyToken="6595b64144ccf1df" language="*"/>
    </dependentAssembly>
  </dependency>
</assembly>
"""

ACTCTX_FLAG_ASSEMBLY_DIRECTORY_VALID = 0x00000004
_ACTIVATED = []


class ACTCTXW(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("dwFlags", wt.DWORD),
                ("lpSource", ctypes.c_wchar_p), ("wProcessorArchitecture", wt.WORD),
                ("wLangId", wt.WORD), ("lpAssemblyDirectory", ctypes.c_wchar_p),
                ("lpResourceName", ctypes.c_wchar_p),
                ("lpApplicationName", ctypes.c_wchar_p), ("hModule", wt.HMODULE)]


def activate_theme():
    if _ACTIVATED:
        return True
    fd, path = tempfile.mkstemp(suffix=".manifest")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(MANIFEST)
        ctx = ACTCTXW()
        ctx.cbSize = ctypes.sizeof(ACTCTXW)
        ctx.dwFlags = ACTCTX_FLAG_ASSEMBLY_DIRECTORY_VALID
        ctx.lpSource = path
        ctx.lpAssemblyDirectory = os.path.dirname(path)
        kernel32.CreateActCtxW.restype = ctypes.c_void_p
        handle = kernel32.CreateActCtxW(ctypes.byref(ctx))
        if not handle or handle == ctypes.c_void_p(-1).value:
            return False
        cookie = ctypes.c_ulonglong(0)
        if not kernel32.ActivateActCtx(ctypes.c_void_p(handle), ctypes.byref(cookie)):
            kernel32.ReleaseActCtx(ctypes.c_void_p(handle))
            return False
        _ACTIVATED.append((handle, cookie, path))
        return True
    except Exception:
        try:
            os.unlink(path)
        except OSError:
            pass
        return False


# ---------------- 移动轨迹（纯算术，跟窗口无关，能单独测） ----------------
def motion_pos(start, end, speed, bounce, elapsed):
    """过了 elapsed 秒，窗口左上角该在哪。speed 单位是像素/秒。

    bounce=False：从 start 匀速走到 end，到了就停。
    bounce=True：在 start 和 end 之间来回弹，永远不停，直到用户点按钮。
    """
    sx, sy = start
    ex, ey = end
    dist = ((ex - sx) ** 2 + (ey - sy) ** 2) ** 0.5
    if dist <= 0 or speed <= 0:
        return sx, sy
    dur = dist / speed
    if bounce:
        cycle = 2 * dur
        phase = (elapsed % cycle) / dur          # 0..2
        p = phase if phase <= 1 else 2 - phase   # 三角波，1 处折返
    else:
        p = min(1.0, elapsed / dur)
    return sx + (ex - sx) * p, sy + (ey - sy) * p


# ---------------- TaskDialog（不动的形态） ----------------
TDF_ALLOW_DIALOG_CANCELLATION = 0x0008
TDF_USE_HICON_MAIN = 0x0002
TDCBF_YES_BUTTON = 0x0002
TDCBF_NO_BUTTON = 0x0004
IDYES = 6
IDNO = 7


class TASKDIALOG_BUTTON(ctypes.Structure):
    _fields_ = [("nButtonID", ctypes.c_int), ("pszButtonText", ctypes.c_wchar_p)]


class TASKDIALOGCONFIG(ctypes.Structure):
    # 字段顺序照 commctrl.h 原样抄，一个不能少（少抄后半截，偏移全错，cbSize 也对不上）
    _fields_ = [("cbSize", wt.UINT), ("hwndParent", wt.HWND), ("hInstance", wt.HINSTANCE),
                ("dwFlags", wt.DWORD), ("dwCommonButtons", wt.DWORD),
                ("pszWindowTitle", ctypes.c_wchar_p),
                ("hMainIcon", wt.HICON),                # 与 pszMainIcon 共用一格
                ("pszMainInstruction", ctypes.c_wchar_p),
                ("pszContent", ctypes.c_wchar_p),
                ("cButtons", wt.UINT),
                ("pButtons", ctypes.POINTER(TASKDIALOG_BUTTON)),
                ("nDefaultButton", ctypes.c_int),
                ("cRadioButtons", wt.UINT),
                ("pRadioButtons", ctypes.c_void_p),
                ("nDefaultRadioButton", ctypes.c_int),
                ("pszVerificationText", ctypes.c_wchar_p),
                ("pszExpandedInformation", ctypes.c_wchar_p),
                ("pszExpandedControlText", ctypes.c_wchar_p),
                ("pszCollapsedControlText", ctypes.c_wchar_p),
                ("hFooterIcon", wt.HICON),              # 与 pszFooterIcon 共用一格
                ("pszFooter", ctypes.c_wchar_p),
                ("pfCallback", ctypes.c_void_p),
                ("lpCallbackData", wt.LPARAM),
                ("cxWidth", wt.UINT)]


SHGFI_ICON = 0x00000100
SHGFI_LARGEICON = 0x00000000
SHGFI_USEFILEATTRIBUTES = 0x00000010
FILE_ATTRIBUTE_DIRECTORY = 0x00000010


class SHFILEINFOW(ctypes.Structure):
    _fields_ = [("hIcon", wt.HICON), ("iIcon", ctypes.c_int),
                ("dwAttributes", ctypes.c_uint),
                ("szDisplayName", ctypes.c_wchar * 260),
                ("szTypeName", ctypes.c_wchar * 80)]


shell32.SHGetFileInfoW.restype = ctypes.c_size_t
shell32.SHGetFileInfoW.argtypes = [wt.LPCWSTR, wt.DWORD, ctypes.POINTER(SHFILEINFOW),
                                   wt.UINT, wt.UINT]


def shell_icon(path):
    info = SHFILEINFOW()
    got = shell32.SHGetFileInfoW(path, 0, ctypes.byref(info), ctypes.sizeof(info),
                                 SHGFI_ICON | SHGFI_LARGEICON)
    if not got:
        got = shell32.SHGetFileInfoW("folder", FILE_ATTRIBUTE_DIRECTORY,
                                      ctypes.byref(info), ctypes.sizeof(info),
                                      SHGFI_ICON | SHGFI_LARGEICON | SHGFI_USEFILEATTRIBUTES)
    return info.hIcon if got else None


def task_dialog(path):
    if comctl32 is None:
        return None
    try:
        fn = comctl32.TaskDialogIndirect
    except AttributeError:
        return None

    icon = shell_icon(path)
    try:
        if not icon:
            return None
        cfg = TASKDIALOGCONFIG()
        cfg.cbSize = ctypes.sizeof(TASKDIALOGCONFIG)
        cfg.dwFlags = TDF_ALLOW_DIALOG_CANCELLATION | TDF_USE_HICON_MAIN
        cfg.dwCommonButtons = TDCBF_YES_BUTTON | TDCBF_NO_BUTTON
        cfg.pszWindowTitle = "删除文件夹"
        cfg.hMainIcon = icon
        cfg.pszMainInstruction = "确定要将此文件夹放入回收站吗？"
        cfg.pszContent = "「%s」\n\n进回收站，之后还能还原。" % path
        cfg.cButtons = 0
        cfg.pButtons = None
        cfg.nDefaultButton = IDNO

        fn.argtypes = [ctypes.POINTER(TASKDIALOGCONFIG), ctypes.POINTER(ctypes.c_int),
                       ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_int)]
        fn.restype = ctypes.c_long
        pressed = ctypes.c_int(0)
        hr = fn(ctypes.byref(cfg), ctypes.byref(pressed), None, None)
        if hr != 0:
            return None
        return pressed.value == IDYES
    finally:
        if icon:
            user32.DestroyIcon(icon)


def message_box(path):
    text = "确定要将此文件夹放入回收站吗？\n\n「%s」\n\n进回收站，之后还能还原。" % path
    flags = 0x4 | 0x30 | 0x100 | 0x4000 | 0x10000
    # MB_YESNO | MB_ICONWARNING | MB_DEFBUTTON2 | MB_TOPMOST | MB_SETFOREGROUND
    return user32.MessageBoxW(None, text, "删除文件夹", flags) == IDYES


# ---------------- 会移动的原生窗 ----------------
WS_POPUP = 0x80000000
WS_CAPTION = 0x00C00000
WS_SYSMENU = 0x00080000
WS_CHILD = 0x40000000
WS_VISIBLE = 0x10000000
WS_TABSTOP = 0x00010000
SS_ICON = 0x00000003
SS_LEFT = 0x00000000
BS_PUSHBUTTON = 0x00000000
BS_DEFPUSHBUTTON = 0x00000001
WS_EX_TOPMOST = 0x00000008
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_DLGMODALFRAME = 0x00000001
SW_SHOW = 5
SWP_NOSIZE = 0x0001
SWP_NOACTIVATE = 0x0010
HWND_TOPMOST = -1
STM_SETICON = 0x0170
WM_SETTEXT = 0x000C
WM_TIMER = 0x0113
WM_COMMAND = 0x0111
WM_CLOSE = 0x0010
WM_DESTROY = 0x0002
WM_KEYDOWN = 0x0100
WM_CTLCOLORSTATIC = 0x0138
WM_ENTERSIZEMOVE = 0x0231
WM_EXITSIZEMOVE = 0x0232
VK_ESCAPE = 0x1B
VK_RETURN = 0x0D
COLOR_3DFACE = 15
ID_YES = 1001
ID_NO = 1002
TIMER_ID = 1
FRAME_MS = 16

_DIALOGS = {}


def _wndproc(hwnd, msg, wp, lp):
    dlg = _DIALOGS.get(hwnd)
    if dlg is None:
        return user32.DefWindowProcW(hwnd, msg, wp, lp)
    try:
        return dlg.on_message(hwnd, msg, wp, lp)
    except Exception as exc:
        dlg.error = repr(exc)
        dlg.quit = True
        return 0


_PROC = WNDPROC(_wndproc)


class MovingDialog:
    """窗口外观全交给系统：背景是 COLOR_3DFACE 刷子，标题栏框是系统的，控件是系统的
    BUTTON/STATIC，字体也没指定。这里只负责算位置和搬窗口。"""

    W, H = 460, 190

    def __init__(self, path, motion, title="删除文件夹"):
        self.path = path
        self.title = title
        self.motion = motion
        self.result = False
        self.quit = False
        self.error = None
        self.hwnd = None
        self.dpi = 1.0
        self._icon = None
        self.t0 = None
        self.paused = False

    def _px(self, v):
        return int(v * self.dpi)

    def show(self):
        try:
            user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))   # 每显示器 DPI 感知
        except Exception:
            try:
                user32.SetProcessDPIAware()
            except Exception:
                pass
        dc = user32.GetDC(None)
        self.dpi = ((gdi32.GetDeviceCaps(dc, 88) or 96) / 96.0) if dc else 1.0
        if dc:
            user32.ReleaseDC(None, dc)

        w, h = self._px(self.W), self._px(self.H)
        start = self.motion.get("start") or (0, 0)

        cls = "DoubaoMoveDlg_%d" % id(self)
        wc = WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
        wc.lpfnWndProc = _PROC
        wc.hInstance = kernel32.GetModuleHandleW(None)
        wc.hbrBackground = user32.GetSysColorBrush(COLOR_3DFACE)   # 系统的灰底，不是我调的颜色
        wc.lpszClassName = cls
        wc.hCursor = user32.LoadCursorW(None, ctypes.c_void_p(32512))
        if not user32.RegisterClassExW(ctypes.byref(wc)):
            raise ctypes.WinError(ctypes.get_last_error())

        ex = WS_EX_DLGMODALFRAME | WS_EX_TOPMOST | WS_EX_TOOLWINDOW
        style = (WS_POPUP | WS_CAPTION | WS_SYSMENU)

        # 上面给的 W/H 是客户区大小，带标题栏和边框的整窗要比它大一圈，交给系统算
        r = wt.RECT(0, 0, w, h)
        user32.AdjustWindowRectEx(ctypes.byref(r), style, False, ex)
        ow, oh = r.right - r.left, r.bottom - r.top

        self.hwnd = user32.CreateWindowExW(ex, cls, self.title, style,
                                           self._px(start[0]), self._px(start[1]), ow, oh,
                                           None, None, wc.hInstance, None)
        if not self.hwnd:
            user32.UnregisterClassW(cls, wc.hInstance)
            raise ctypes.WinError(ctypes.get_last_error())
        _DIALOGS[self.hwnd] = self

        self._icon = shell_icon(self.path)
        self._build_children()
        user32.ShowWindow(self.hwnd, SW_SHOW)
        user32.SetWindowPos(self.hwnd, ctypes.c_void_p(HWND_TOPMOST), 0, 0, 0, 0,
                            SWP_NOSIZE | SWP_NOACTIVATE)
        user32.SetFocus(user32.GetDlgItem(self.hwnd, ID_NO))

        self.t0 = time.monotonic()
        if not user32.SetTimer(self.hwnd, TIMER_ID, FRAME_MS, None):
            self.error = "SetTimer 失败，窗口不会动"

        msg = wt.MSG()
        while not self.quit and user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))

        _DIALOGS.pop(self.hwnd, None)
        user32.KillTimer(self.hwnd, TIMER_ID)
        if self._icon:
            user32.DestroyIcon(self._icon)
            self._icon = None
        user32.DestroyWindow(self.hwnd)
        user32.UnregisterClassW(cls, wc.hInstance)
        if self.error:
            print("窗口异常：", self.error, file=sys.stderr)
        return self.result

    def _child(self, cls, text, x, y, w, h, style=0, cid=0):
        return user32.CreateWindowExW(0, cls, text, WS_CHILD | WS_VISIBLE | style,
                                      self._px(x), self._px(y), self._px(w), self._px(h),
                                      self.hwnd, ctypes.c_void_p(cid), None, None)

    def _build_children(self):
        icon = self._child("STATIC", "", 18, 22, 48, 48, SS_ICON)
        if self._icon:
            user32.SendMessageW(icon, STM_SETICON, self._icon, 0)

        self._child("STATIC", "确定要将此文件夹放入回收站吗？", 82, 20, 355, 22, SS_LEFT)
        shown = self.path if len(self.path) <= 34 else self.path[:32] + "…"
        self._child("STATIC", "「%s」" % shown, 82, 48, 355, 22, SS_LEFT)
        self._child("STATIC", "进回收站，之后还能还原。", 82, 76, 355, 22, SS_LEFT)

        self._child("BUTTON", "是", 250, 132, 88, 30, WS_TABSTOP | BS_PUSHBUTTON, ID_YES)
        self._child("BUTTON", "否", 350, 132, 88, 30, WS_TABSTOP | BS_DEFPUSHBUTTON, ID_NO)

    def _pause(self):
        user32.KillTimer(self.hwnd, TIMER_ID)
        self.paused = True

    def _resume_from_here(self):
        r = wt.RECT()
        if user32.GetWindowRect(self.hwnd, ctypes.byref(r)):
            self.motion = dict(self.motion)
            self.motion["start"] = (r.left, r.top)  # 从被拖到的地方接着走
        self.t0 = time.monotonic()
        self.paused = False
        user32.SetTimer(self.hwnd, TIMER_ID, FRAME_MS, None)

    def on_message(self, hwnd, msg, wp, lp):
        if msg == WM_ENTERSIZEMOVE:                 # 开始拖标题栏
            self._pause()
            return 0
        if msg == WM_EXITSIZEMOVE:                  # 松手
            self._resume_from_here()
            return 0
        if msg == WM_TIMER and wp == TIMER_ID:
            if self.paused:                     # 拖动期间队列里可能还留着旧定时器消息
                return 0
            x, y = motion_pos(self.motion["start"], self.motion["end"],
                              self.motion["speed"], self.motion.get("bounce", False),
                              time.monotonic() - self.t0)
            user32.SetWindowPos(hwnd, ctypes.c_void_p(HWND_TOPMOST),
                                self._px(x), self._px(y), 0, 0,
                                SWP_NOSIZE | SWP_NOACTIVATE)
            return 0

        if msg == WM_COMMAND:
            cid = wp & 0xFFFF
            if cid in (ID_YES, ID_NO):
                self.result = (cid == ID_YES)
                self.quit = True
                return 0

        if msg == WM_KEYDOWN:
            if wp in (VK_ESCAPE, VK_RETURN):
                self.result = False           # 回车当取消，绝不因为手滑删东西
                self.quit = True
                return 0

        if msg == WM_CTLCOLORSTATIC:
            hdc = wp
            gdi32.SetBkMode(hdc, 1)           # 透明，直接透出系统的灰底
            gdi32.SetTextColor(hdc, user32.GetSysColor(8))   # COLOR_WINDOWTEXT
            return user32.GetSysColorBrush(COLOR_3DFACE)

        if msg in (WM_CLOSE, WM_DESTROY):
            self.quit = True
            return 0
        return user32.DefWindowProcW(hwnd, msg, wp, lp)


# ---------------- 删除 ----------------
FO_DELETE = 3
FOF_ALLOWUNDO = 0x0040
FOF_NOCONFIRMATION = 0x0010
FOF_WANTNUKEWARNING = 0x4000
FOF_NOERRORUI = 0x0400


class SHFILEOPSTRUCTW(ctypes.Structure):
    _fields_ = [("hwnd", wt.HWND), ("wFunc", wt.UINT),
                ("pFrom", ctypes.c_wchar_p), ("pTo", ctypes.c_wchar_p),
                ("fFlags", wt.WORD), ("fAnyOperationsAborted", wt.BOOL),
                ("hNameMappings", ctypes.c_void_p),
                ("lpszProgressTitle", ctypes.c_wchar_p)]


shell32.SHFileOperationW.restype = ctypes.c_int
shell32.SHFileOperationW.argtypes = [ctypes.POINTER(SHFILEOPSTRUCTW)]


def _to_recycle_bin(path):
    try:
        ole32.CoInitializeEx(None, 2)
    except Exception:
        pass
    src = ctypes.create_unicode_buffer(os.path.abspath(path) + "\0")
    op = SHFILEOPSTRUCTW()
    op.wFunc = FO_DELETE
    op.pFrom = ctypes.cast(src, ctypes.c_wchar_p)
    op.fFlags = FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_WANTNUKEWARNING | FOF_NOERRORUI
    rc = shell32.SHFileOperationW(ctypes.byref(op))
    if rc != 0:
        return False, "fail:SHFileOperation 返回 0x%X" % rc
    if op.fAnyOperationsAborted:
        return False, "fail:操作被中断"
    return True, "ok"


def confirm_delete(path, motion=None, dry_run=False):
    """返回 (成功, 状态)。状态：ok / cancel / fail:原因"""
    path = os.path.abspath(path)
    if "*" in path or "?" in path:
        return False, "fail:路径含通配符"

    activate_theme()
    if motion:
        ok = MovingDialog(path, motion).show()
    else:
        ok = task_dialog(path)
        if ok is None:
            ok = message_box(path)
    if not ok:
        return False, "cancel"
    if dry_run:
        print("[dry-run] 本来会删：", path)
        return True, "ok"
    return _to_recycle_bin(path)


def _parse_xy(s):
    xs, ys = s.split(",")
    return int(xs), int(ys)


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("-")]
    dry = "--dry-run" in sys.argv
    motion = None
    speed = 240
    bounce = "--bounce" in sys.argv
    start = end = None
    for i, a in enumerate(sys.argv):
        if a == "--from" and i + 1 < len(sys.argv):
            start = _parse_xy(sys.argv[i + 1])
        if a == "--to" and i + 1 < len(sys.argv):
            end = _parse_xy(sys.argv[i + 1])
        if a == "--speed" and i + 1 < len(sys.argv):
            speed = float(sys.argv[i + 1])
    if start and end:
        motion = {"start": start, "end": end, "speed": speed, "bounce": bounce}
    if not args:
        print("用法：python delete_dialog.py <文件夹路径> [--from x,y --to x,y --speed 像素/秒 --bounce] [--dry-run]")
        sys.exit(1)
    ok, state = confirm_delete(args[0], motion=motion, dry_run=dry)
    print("结果：", {"ok": "已放进回收站", "cancel": "取消"}.get(state, state))

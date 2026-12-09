# -*- coding: utf-8 -*-
"""
删除确认窗，全部交给系统画。

这里一个颜色都不设，一个像素都不自己画：

1. 优先走 TaskDialog（comctl32 v6）。它就是系统自己的任务对话框，Win7 / Win10 / Win11
   各自按自己的视觉风格渲染，字体、颜色、按钮、内边距全是系统的，我只给文字和图标。
   图标还是从 shell 里取的真文件夹图标，跟资源管理器里看到的一致。
2. TaskDialog 调不动（老系统、没挂上主题）就退到 MessageBoxW + MB_YESNO，
   连按钮文字都交给系统，是/否由系统的本地化决定。
3. 位置由系统决定（居中于屏幕或属主窗口）。要自己摆位置，就不叫原生了。

删除走 SHFileOperationW + FOF_ALLOWUNDO，进回收站，之后能还原。

用法（Windows）：
    python delete_dialog.py "D:\\某个文件夹"
    python delete_dialog.py "D:\\某个文件夹" --dry-run     # 只弹窗，不真删
"""

import ctypes
import ctypes.wintypes as wt
import os
import sys
import tempfile

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
shell32 = ctypes.WinDLL("shell32", use_last_error=True)
ole32 = ctypes.WinDLL("ole32", use_last_error=True)
try:
    comctl32 = ctypes.WinDLL("comctl32", use_last_error=True)
except OSError:                          # 极老系统没有 v6 导出
    comctl32 = None

# ---------------- 主题上下文 ----------------
# 没这份 manifest，进程里的控件会退回 Win95 的灰方块；挂上之后走系统主题。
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
    """挂上 comctl32 v6。失败返回 False，调用方自己降级，不硬撑。"""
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


# ---------------- TaskDialog ----------------
TDF_ALLOW_DIALOG_CANCELLATION = 0x0008
TDF_USE_HICON_MAIN = 0x0002      # 不设这个，hMainIcon 会被当字符串指针读，直接崩


class TASKDIALOG_BUTTON(ctypes.Structure):
    _fields_ = [("nButtonID", ctypes.c_int), ("pszButtonText", ctypes.c_wchar_p)]


class TASKDIALOGCONFIG(ctypes.Structure):
    # 字段顺序照 commctrl.h 原样抄，一个不能少：
    # 少抄 cRadioButtons / pRadioButtons / nDefaultRadioButton 那几段，
    # 后面 pszFooter、pfCallback 的偏移就全错，cbSize 也对不上，TaskDialog 直接拒收。
    _fields_ = [("cbSize", wt.UINT), ("hwndParent", wt.HWND), ("hInstance", wt.HINSTANCE),
                ("dwFlags", wt.DWORD), ("dwCommonButtons", wt.DWORD),
                ("pszWindowTitle", ctypes.c_wchar_p),
                ("hMainIcon", wt.HICON),                    # 与 pszMainIcon 共用一格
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
                ("hFooterIcon", wt.HICON),                  # 与 pszFooterIcon 共用一格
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
    """返回 True / False / None（None 表示这台系统上没法用）。"""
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

        buttons = (TASKDIALOG_BUTTON * 2)()
        buttons[0].nButtonID = 1001
        buttons[0].pszButtonText = "是"
        buttons[1].nButtonID = 1002
        buttons[1].pszButtonText = "否"

        cfg = TASKDIALOGCONFIG()
        cfg.cbSize = ctypes.sizeof(TASKDIALOGCONFIG)
        cfg.hwndParent = None
        cfg.hInstance = None
        cfg.dwFlags = TDF_ALLOW_DIALOG_CANCELLATION | TDF_USE_HICON_MAIN
        cfg.dwCommonButtons = 0
        cfg.pszWindowTitle = "删除文件夹"
        cfg.hMainIcon = icon
        cfg.pszMainInstruction = "确定要将此文件夹放入回收站吗？"
        cfg.pszContent = "「%s」\n\n进回收站，之后还能还原。" % path
        cfg.cButtons = 2
        cfg.pButtons = ctypes.cast(buttons, ctypes.POINTER(TASKDIALOG_BUTTON))
        cfg.nDefaultButton = 1002          # 默认停在「否」，回车不会误删

        fn.argtypes = [ctypes.POINTER(TASKDIALOGCONFIG), ctypes.POINTER(ctypes.c_int),
                       ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_int)]
        fn.restype = ctypes.c_long
        pressed = ctypes.c_int(0)
        hr = fn(ctypes.byref(cfg), ctypes.byref(pressed), None, None)
        if hr != 0:
            return None
        return pressed.value == 1001
    finally:
        if icon:
            user32.DestroyIcon(icon)


def message_box(path):
    """兜底：连按钮文字都交给系统（MB_YESNO 用系统的本地化「是/否」）。"""
    text = "确定要将此文件夹放入回收站吗？\n\n「%s」\n\n进回收站，之后还能还原。" % path
    flags = 0x4 | 0x30 | 0x100 | 0x4000 | 0x10000
    # MB_YESNO | MB_ICONWARNING | MB_DEFBUTTON2 | MB_TOPMOST | MB_SETFOREGROUND
    r = user32.MessageBoxW(None, text, "删除文件夹", flags)
    return r == 6                       # IDYES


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
        ole32.CoInitializeEx(None, 2)     # 工作线程里调用前必须初始化 COM
    except Exception:
        pass
    src = ctypes.create_unicode_buffer(os.path.abspath(path) + "\0")
    op = SHFILEOPSTRUCTW()
    op.wFunc = FO_DELETE
    op.pFrom = ctypes.cast(src, ctypes.c_wchar_p)   # src 要活到调用结束
    op.fFlags = FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_WANTNUKEWARNING | FOF_NOERRORUI
    rc = shell32.SHFileOperationW(ctypes.byref(op))
    if rc != 0:
        return False, "fail:SHFileOperation 返回 0x%X" % rc
    if op.fAnyOperationsAborted:
        return False, "fail:操作被中断"
    return True, "ok"


def confirm_delete(path, dry_run=False):
    """返回 (成功, 状态)。状态：ok / cancel / fail:原因"""
    path = os.path.abspath(path)
    if "*" in path or "?" in path:
        return False, "fail:路径含通配符"

    activate_theme()                     # 挂上主题，TaskDialog 才走得起来
    ok = task_dialog(path)
    if ok is None:
        ok = message_box(path)
    if not ok:
        return False, "cancel"
    if dry_run:
        print("[dry-run] 本来会删：", path)
        return True, "ok"
    return _to_recycle_bin(path)


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("-")]
    dry = "--dry-run" in sys.argv
    if not args:
        print("用法：python delete_dialog.py <文件夹路径> [--dry-run]")
        sys.exit(1)
    ok, state = confirm_delete(args[0], dry_run=dry)
    print("结果：", {"ok": "已放进回收站", "cancel": "取消"}.get(state, state))

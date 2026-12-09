# -*- coding: utf-8 -*-
"""
跟着系统走样式的删除确认：在哪台系统上就长那台系统该有的样子。

两条保证：

1. 运行时先激活一份 comctl32 v6 的 manifest（`CreateActCtxW` + `ActivateActCtx`）。
   没有它，进程里的 BUTTON 控件会被画成 Windows 95 那种灰方块；有了它，控件走系统主题。
   这样 Win7 / Win10 / Win11 各自按自己的视觉风格渲染，不会出现 Win11 上蹦出 95 按钮。

2. 能用 TaskDialog 就用 TaskDialog（`comctl32.TaskDialogIndirect`）。
   它不是「长得像系统对话框」，它本身就走系统的任务对话框 UI，Vista 之后每个版本的样式
   都是那台系统自己的。图标可以塞自定义 HICON，所以文件夹图标照样真。

TaskDialog 的位置由系统定（居中于属主），要自由定位就走 `pos=` 那条分支，
落到带主题的原生窗口（复用 delete_dialog_native 里的实现）。

用法：
    python delete_dialog_system.py "D:\\某个文件夹"
    python delete_dialog_system.py "D:\\某个文件夹" --pos 100,200
"""

import ctypes
import ctypes.wintypes as wt
import os
import sys
import tempfile

user32 = ctypes.windll.user32
gdi32 = ctypes.windll.gdi32
kernel32 = ctypes.windll.kernel32
shell32 = ctypes.windll.shell32
try:
    comctl32 = ctypes.windll.comctl32
except Exception:                      # 极老系统没有 v6 导出，后面会回退
    comctl32 = None

MANIFEST = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<assembly xmlns="urn:schemas-microsoft-com:asm.v1" manifestVersion="1.0">
  <assemblyIdentity type="win32" name="Doubao.SystemDialog" version="1.0.0.0"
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


class ACTCTXW(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("dwFlags", wt.DWORD),
                ("lpSource", ctypes.c_wchar_p), ("wProcessorArchitecture", wt.WORD),
                ("wLangId", wt.WORD), ("lpAssemblyDirectory", ctypes.c_wchar_p),
                ("lpResourceName", ctypes.c_wchar_p), ("lpApplicationName", ctypes.c_wchar_p),
                ("hModule", wt.HMODULE)]


_ACTIVATED = []


def activate_theme():
    """给当前进程挂上 comctl32 v6 的激活上下文。没成功就返回 False，调用方自己降级。"""
    if _ACTIVATED:
        return True
    try:
        fd, path = tempfile.mkstemp(suffix=".manifest")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(MANIFEST)
        ctx = ACTCTXW()
        ctx.cbSize = ctypes.sizeof(ACTCTXW)
        ctx.dwFlags = ACTCTX_FLAG_ASSEMBLY_DIRECTORY_VALID
        ctx.lpSource = path
        ctx.lpAssemblyDirectory = os.path.dirname(path)
        handle = kernel32.CreateActCtxW(ctypes.byref(ctx))
        if handle in (None, ctypes.c_void_p(-1).value):
            return False
        cookie = ctypes.c_ulonglong(0)
        if not kernel32.ActivateActCtx(handle, ctypes.byref(cookie)):
            return False
        _ACTIVATED.append((handle, cookie, path))
        return True
    except Exception:
        return False


# ---------------- TaskDialog ----------------
TDF_ALLOW_DIALOG_CANCELLATION = 0x0008
TDF_USE_HICON_MAIN = 0x0002      # 不设这个，hMainIcon 会被当成字符串指针去读，直接崩


class TASKDIALOG_BUTTON(ctypes.Structure):
    _fields_ = [("nButtonID", ctypes.c_int), ("pszButtonText", ctypes.c_wchar_p)]


class TASKDIALOGCONFIG(ctypes.Structure):
    _fields_ = [("cbSize", wt.UINT), ("hwndParent", wt.HWND), ("hInstance", wt.HINSTANCE),
                ("dwFlags", wt.DWORD), ("dwCommonButtons", wt.DWORD),
                ("pszWindowTitle", ctypes.c_wchar_p),
                ("hMainIcon", wt.HICON),
                ("pszMainInstruction", ctypes.c_wchar_p),
                ("pszContent", ctypes.c_wchar_p),
                ("dwButtonCount", wt.DWORD),
                ("pButtons", ctypes.POINTER(TASKDIALOG_BUTTON)),
                ("dwDefaultButton", wt.DWORD),
                ("pszFooter", ctypes.c_wchar_p),
                ("pfCallback", ctypes.c_void_p),
                ("lpCallbackData", wt.LPARAM),
                ("cxWidth", wt.UINT)]


SHGFI_ICON = 0x00000100
SHGFI_LARGEICON = 0x00000000
SHGFI_USEFILEATTRIBUTES = 0x00000010
FILE_ATTRIBUTE_NORMAL = 0x00000080


class SHFILEINFOW(ctypes.Structure):
    _fields_ = [("hIcon", wt.HICON), ("iIcon", ctypes.c_int),
                ("dwAttributes", ctypes.c_uint),
                ("szDisplayName", ctypes.c_wchar * 260),
                ("szTypeName", ctypes.c_wchar * 80)]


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


def task_dialog(path):
    """返回 True/False/None（None = 这台系统上没这个能力）。"""
    if comctl32 is None or not hasattr(comctl32, "TaskDialogIndirect"):
        return None
    icon = shell_icon(path) or shell_icon("folder", True)
    if not icon:
        return None

    buttons = (TASKDIALOG_BUTTON * 2)()
    buttons[0].nButtonID = 1001
    buttons[0].pszButtonText = "回收站"
    buttons[1].nButtonID = 1002
    buttons[1].pszButtonText = "取消"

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
    cfg.dwButtonCount = 2
    cfg.pButtons = ctypes.cast(buttons, ctypes.POINTER(TASKDIALOG_BUTTON))
    cfg.dwDefaultButton = 1002          # 默认落在「取消」上，回车不会误删
    cfg.pszFooter = None
    cfg.pfCallback = None
    cfg.lpCallbackData = 0
    cfg.cxWidth = 0

    pressed = ctypes.c_int(0)
    comctl32.TaskDialogIndirect.argtypes = [
        ctypes.POINTER(TASKDIALOGCONFIG),
        ctypes.POINTER(ctypes.c_int),
        ctypes.POINTER(ctypes.c_int),
        ctypes.POINTER(ctypes.c_int)]
    hres = comctl32.TaskDialogIndirect(ctypes.byref(cfg), ctypes.byref(pressed),
                                       None, None)

    if icon:
        user32.DestroyIcon(icon)
    if hres != 0:
        return None                      # 调用失败就交给别的路径
    return pressed.value == 1001


def confirm_delete(path, pos=None, dry_run=False):
    activate_theme()                    # 先把主题挂上，回退路径也受益

    from delete_dialog_native import NativeDeleteDialog

    ok = None
    if pos is None:
        ok = task_dialog(path)
    if ok is None:                      # 老系统 / 指定了位置 / 调用失败
        ok = NativeDeleteDialog(path, pos=pos).show()

    if not ok:
        return False
    if dry_run:
        print("[dry-run] 本来会删：", path)
        return True

    from delete_dialog_native import SHFILEOPSTRUCTW, FO_DELETE, FOF_ALLOWUNDO, FOF_NOCONFIRMATION
    op = SHFILEOPSTRUCTW()
    op.wFunc = FO_DELETE
    op.pFrom = path + "\0"
    op.fFlags = FOF_ALLOWUNDO | FOF_NOCONFIRMATION
    rc = shell32.SHFileOperationW(ctypes.byref(op))
    if rc != 0 or op.fAnyOperationsAborted:
        print("删除失败，返回码：", rc)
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
        print("用法：python delete_dialog_system.py <文件夹路径> [--pos x,y] [--dry-run]")
        sys.exit(1)
    print("主题上下文：", "已激活" if activate_theme() else "没挂上，控件会是老样式")
    print("结果：", "已放进回收站" if confirm_delete(args[0], pos=pos, dry_run=dry) else "取消")

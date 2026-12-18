# -*- coding: utf-8 -*-
"""
背景音乐卡点 · 弹窗 + 系统通知

弹窗默认是自绘的 Win11 风格卡片（win11_dialog.py，跟随系统深浅色和强调色），
把 DIALOG_MODE 改回 "native" 就退回原来的系统 MessageBoxW。

节奏点从 beats.py 读（由 extract_beats.py 从谱面扒出来的），
当前用的是《ハテ》AT 官方谱面（1397 音符 -> 1132 个卡点）和游戏原版音频；
音乐走系统 MCI 直接播 wav/mp3。
每个弹窗单独开一个线程，所以能排着一起弹，不会卡在第一个上。
位置随机铺开，弹出来就一直留着，点按钮才走。

通知类走 Windows 真 Toast（右下角那种），需要先 pip install winsdk，
没装的话自动退回成问号弹窗，不会崩。
"""

import ctypes
import ctypes.wintypes
import os
import random
import sys
import threading
import time
from xml.sax.saxutils import escape as xml_escape

# ========================= 配置区 =========================
MUSIC = r"hate_music.wav"  # 音乐文件：现在是《ハテ》游戏原版音频（PUS 的 audio.mp3 还留着）
LOOP_MUSIC = False        # 播完要不要从头再来
USE_TOAST = True          # 通知类用真系统通知（要装 winsdk）
STYLE_MODE = "type"       # "type" = 图标跟音符类型走；"all" = 全轮换
SUBTITLE_FILE = "subtitles.txt"   # 有这份就按它弹字幕，没有就退回 beats.py
SKIP_INTRO = False        # False = 音乐从头放；True = 跳到第一个时间点前 2 秒
MAX_WINDOWS = 0           # 0 = 不设死上限，完全跟着运行速度自己涨自己降
QUIET = True              # True = 控制台一句不吭，安静放完；想调试再设 False
FADE_SECS = 2.5           # 曲终谢幕：全屏暗下来的时长（秒）
FADE_HOLD = 1.2           # 黑屏停留多久再收场（秒）
START_WINDOWS = 60        # 起手先开这么多，后面跑顺了自动往上加
WIN_W, WIN_H = 640, 360   # 预估弹窗尺寸，只用来算位置别出屏
DESKTOP_FX = True         # True = 开整屏特效层
FX_MODE = "hate"          # "hate"《ハテ》谱面原版滤镜（默认）/"full" 染色+粒子/"tint" 只染色/"spark" 只粒子/"warp" 整屏扭曲
FX_FPS = 60               # 特效目标帧率
FX_OVER_POPUPS = False    # 桌面滤镜层在弹窗下面：False=只过滤桌面、弹窗保持清晰；True=连弹窗一起罩进滤镜
DIALOG_MODE = "win11"     # "win11" = 自绘 Win11 风格弹窗（跟系统深浅色/强调色）；"native" = 系统 MessageBoxW
GLOBAL_QUIT_KEY = "Ctrl+Alt+Q"  # 全局退出热键：焦点在桌面/弹窗上都管用；改 "" 关闭
# ==========================================================


def say(msg):
    """状态类提示默认闭嘴，别让控制台刷屏毁氛围。"""
    if not QUIET:
        print(msg)


# 打包成 exe 后，优先读 exe 同目录下的 beats.py，方便随时换节奏
if getattr(sys, "frozen", False):
    BASE_DIR = os.path.dirname(sys.executable)
    sys.path.insert(0, BASE_DIR)
else:
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))

try:
    from beats import BEATS, TYPES
except ImportError:
    try:
        from beats import BEATS
        TYPES = [1] * len(BEATS)
    except Exception:
        BEATS = [1.2, 2.4, 3.1, 4.05, 5.3, 6.2]
        TYPES = [1] * len(BEATS)
        say("没找到 beats.py，先用默认的 6 个节奏点。")

# 整屏特效层：默认 "hate"《ハテ》谱面原版滤镜（抓屏+OpenGL）；"tint"/"spark" 不抓屏开销低；"warp" 整屏扭曲（要 numpy）
_fx_mods = []
if DESKTOP_FX:
    if FX_MODE in ("tint", "full"):
        try:
            import tint
            _fx_mods.append(tint)
        except Exception:
            pass
    if FX_MODE in ("spark", "full"):
        try:
            import spark
            _fx_mods.append(spark)
        except Exception:
            pass
    if FX_MODE == "warp":
        try:
            import fx
            _fx_mods.append(fx)
        except Exception:
            pass
    if FX_MODE == "hate":
        try:
            import chart_fx
            _fx_mods.append(chart_fx)
        except Exception:
            pass

# 系统通知，装了 winsdk 才可用
HAS_TOAST = False
if USE_TOAST:
    try:
        from winsdk.windows.ui.notifications import ToastNotificationManager, ToastNotification
        from winsdk.windows.data.xml.dom import XmlDocument
        HAS_TOAST = True
    except Exception:
        say("没装 winsdk，通知类会退回成问号弹窗。想用真通知：pip install winsdk")

user32   = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32
winmm    = ctypes.windll.winmm

WH_CBT, HCBT_ACTIVATE = 5, 5
SWP_NOSIZE, SWP_NOZORDER = 0x0001, 0x0004

# 图标
ICON_ERR, ICON_ASK, ICON_WARN, ICON_INFO = 0x10, 0x20, 0x30, 0x40
# 按钮组合
MB_OK, MB_OKCANCEL, MB_ABORTRETRYIGNORE = 0x0, 0x1, 0x2
MB_YESNOCANCEL, MB_YESNO, MB_RETRYCANCEL = 0x3, 0x4, 0x5
# 其它
MB_TOPMOST, MB_SETFOREGROUND = 0x40000, 0x10000

ICONS  = [ICON_INFO, ICON_WARN, ICON_ERR, ICON_ASK]
BUTTONS = [MB_OK, MB_OKCANCEL, MB_YESNO, MB_YESNOCANCEL,
           MB_RETRYCANCEL, MB_ABORTRETRYIGNORE]

# 图标 -> (窗口标题, 正文池)，正文从池里随机抽一条
TEXTS = {
    ICON_INFO: ("信息", [
        "操作已成功完成。",
        "更改已成功应用。",
        "所请求的操作已完成。",
        "文件已成功保存。",
    ]),
    ICON_WARN: ("警告", [
        "磁盘空间不足。\n请释放一些空间后重试。",
        "该文件正被另一个程序使用。\n请关闭该文件后重试。",
        "此更新不适用于你的计算机。",
        "某些设置需要重启系统后才能生效。",
        "继续操作可能导致数据丢失。",
    ]),
    ICON_ERR: ("错误", [
        "拒绝访问。",
        "系统找不到指定的文件。",
        "系统找不到指定的路径。",
        "磁盘已满。",
        "该进程无法访问该文件，因为它正被另一个进程使用。",
        "由于 I/O 设备错误，无法运行此项请求。",
        "找不到网络路径。\n请确认网络路径正确，且目标计算机未关闭。",
        "应用程序无法正常启动 (0xc000007b)。",
        "该程序已遇到严重问题，必须立即关闭。",
        "数据无效。",
        "无法创建该目录或文件。",
    ]),
    ICON_ASK: ("通知", [
        "此操作需要你的确认。",
        "系统有一条新的通知。",
        "请确认是否继续。",
        "有可用的更新等待安装。",
    ]),
}
TYPE_ICON = {1: ICON_ERR, 2: ICON_ASK, 3: ICON_INFO, 4: ICON_WARN}
# 音符类型 -> 整屏扭曲的形态：1 故障块 2 缩放 3 玻璃波 4 撕裂
TYPE_FX = {1: 3, 2: 1, 3: 0, 4: 2}

HOOKPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int,
                              ctypes.c_void_p, ctypes.c_void_p)

user32.SetWindowsHookExW.argtypes    = [ctypes.c_int, HOOKPROC, ctypes.c_void_p, ctypes.c_uint]
user32.SetWindowsHookExW.restype     = ctypes.c_void_p
user32.UnhookWindowsHookEx.argtypes  = [ctypes.c_void_p]
user32.CallNextHookEx.argtypes       = [ctypes.c_void_p, ctypes.c_int,
                                        ctypes.c_void_p, ctypes.c_void_p]
user32.CallNextHookEx.restype        = ctypes.c_ssize_t
user32.GetClassNameW.argtypes        = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int]
user32.FindWindowW.argtypes          = [ctypes.c_wchar_p, ctypes.c_wchar_p]
user32.FindWindowW.restype           = ctypes.c_void_p
user32.SetWindowPos.argtypes         = [ctypes.c_void_p, ctypes.c_void_p,
                                        ctypes.c_int, ctypes.c_int,
                                        ctypes.c_int, ctypes.c_int, ctypes.c_uint]
user32.MessageBoxW.argtypes          = [ctypes.c_void_p, ctypes.c_wchar_p,
                                        ctypes.c_wchar_p, ctypes.c_uint]
user32.PostMessageW.argtypes         = [ctypes.c_void_p, ctypes.c_uint,
                                        ctypes.c_void_p, ctypes.c_void_p]
user32.GetGuiResources.argtypes      = [ctypes.c_void_p, ctypes.c_uint]
user32.GetGuiResources.restype       = ctypes.c_uint
user32.IsWindow.argtypes             = [ctypes.c_void_p]
user32.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)]
kernel32.GetCurrentProcess.restype   = ctypes.c_void_p
kernel32.GetModuleHandleW.argtypes   = [ctypes.c_wchar_p]
kernel32.GetModuleHandleW.restype    = ctypes.c_void_p
user32.GetSystemMetrics.argtypes     = [ctypes.c_int]
user32.GetSystemMetrics.restype      = ctypes.c_int
user32.RegisterClassW.argtypes       = [ctypes.c_void_p]
user32.RegisterClassW.restype        = ctypes.c_uint
user32.RegisterHotKey.argtypes       = [ctypes.c_void_p, ctypes.c_int,
                                        ctypes.c_uint, ctypes.c_uint]
user32.RegisterHotKey.restype        = ctypes.c_int
user32.UnregisterHotKey.argtypes     = [ctypes.c_void_p, ctypes.c_int]
user32.UnregisterHotKey.restype      = ctypes.c_int
user32.GetMessageW.argtypes          = [ctypes.c_void_p, ctypes.c_void_p,
                                        ctypes.c_uint, ctypes.c_uint]
user32.GetMessageW.restype           = ctypes.c_int
user32.CreateWindowExW.argtypes      = [ctypes.c_uint, ctypes.c_wchar_p,
                                        ctypes.c_wchar_p, ctypes.c_uint,
                                        ctypes.c_int, ctypes.c_int,
                                        ctypes.c_int, ctypes.c_int,
                                        ctypes.c_void_p, ctypes.c_void_p,
                                        ctypes.c_void_p, ctypes.c_void_p]
user32.CreateWindowExW.restype       = ctypes.c_void_p
user32.SetLayeredWindowAttributes.argtypes = [ctypes.c_void_p, ctypes.c_uint,
                                        ctypes.c_uint, ctypes.c_uint]
user32.RedrawWindow.argtypes         = [ctypes.c_void_p, ctypes.c_void_p,
                                        ctypes.c_void_p, ctypes.c_uint]
user32.DestroyWindow.argtypes        = [ctypes.c_void_p]
user32.DefWindowProcW.argtypes       = [ctypes.c_void_p, ctypes.c_uint,
                                        ctypes.c_void_p, ctypes.c_void_p]
user32.DefWindowProcW.restype        = ctypes.c_ssize_t
user32.PeekMessageW.argtypes         = [ctypes.c_void_p, ctypes.c_void_p,
                                        ctypes.c_uint, ctypes.c_uint, ctypes.c_uint]
user32.TranslateMessage.argtypes     = [ctypes.c_void_p]
user32.DispatchMessageW.argtypes     = [ctypes.c_void_p]
user32.DispatchMessageW.restype      = ctypes.c_ssize_t
ctypes.windll.gdi32.CreateSolidBrush.argtypes = [ctypes.c_uint]
ctypes.windll.gdi32.CreateSolidBrush.restype  = ctypes.c_void_p
kernel32.GetCurrentThreadId.restype  = ctypes.c_uint
winmm.mciSendStringW.argtypes        = [ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint, ctypes.c_void_p]
winmm.timeBeginPeriod.argtypes       = [ctypes.c_uint]
winmm.mciSendStringW.restype         = ctypes.c_uint


# ---------- 系统通知 ----------
APP_ID = "Doubao.MsgboxBeatPopup"
_notifier = None


def ensure_aumid():
    """给通知挂个应用名，不然有的系统会不弹。"""
    try:
        import winreg
        key = winreg.CreateKey(winreg.HKEY_CURRENT_USER,
                               r"Software\Classes\AppUserModelId" + "\\" + APP_ID)
        winreg.SetValueEx(key, "DisplayName", 0, winreg.REG_SZ, "卡点弹窗")
        winreg.CloseKey(key)
    except Exception:
        pass


def get_notifier():
    global _notifier
    if _notifier is None:
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
        except Exception:
            pass
        ensure_aumid()
        _notifier = ToastNotificationManager.create_toast_notifier(APP_ID)
    return _notifier


def toast_xml(title, text):
    one_line = text.replace("\n", " ")
    return (
        '<toast duration="short">'
        '<visual><binding template="ToastGeneric">'
        f'<text>{xml_escape(title)}</text>'
        f'<text>{xml_escape(one_line)}</text>'
        '</binding></visual>'
        '<audio silent="true"/>'
        '</toast>'
    )


def pop_toast(title, text):
    """右下角系统通知，弹不成就退回问号弹窗。"""
    try:
        ctypes.windll.ole32.CoInitializeEx(None, 0x2)
    except Exception:
        pass
    try:
        doc = XmlDocument()
        doc.load_xml(toast_xml(title, text))
        get_notifier().show(ToastNotification(doc))
    except Exception:
        x, y = pick_pos()
        pop(text, title, MB_OK | ICON_ASK, x, y)


# ---------- MCI 播放 ----------
def mci(cmd):
    buf = ctypes.create_unicode_buffer(256)
    err = winmm.mciSendStringW(cmd, buf, 256, None)
    return err, buf.value


def music_open(path):
    ext = os.path.splitext(path)[1].lower()
    kind = "waveaudio" if ext == ".wav" else "mpegvideo"
    mci('close bgm')
    err, _ = mci(f'open "{path}" type {kind} alias bgm')
    if err:
        print(f"音乐打不开（错误码 {err}）：{path}")
        sys.exit(1)
    mci('set bgm time format milliseconds')
    mci('set bgm seek exactly on')


def music_seek(sec):
    mci(f'seek bgm to {int(max(0, sec) * 1000)}')


def music_length():
    err, val = mci('status bgm length')
    if err or not val.strip().isdigit():
        return 0.0
    return int(val) / 1000.0


def music_play():
    mci('play bgm repeat' if LOOP_MUSIC else 'play bgm')


DEBUG_LAG = os.environ.get("BEAT_DEBUG") == "1"

_sync_pos = 0.0
_sync_base = time.perf_counter()
_sync_check = 0.0


def music_resync_start():
    """以音频此刻的真实位置作为起点。"""
    global _sync_pos, _sync_base, _sync_check
    now = time.perf_counter()
    err, val = mci('status bgm position')
    _sync_pos = int(val) / 1000.0 if (not err and val.strip().isdigit()) else 0.0
    _sync_base = now
    _sync_check = now


def music_pos():
    """位置靠本地高精度计时器往前推，MCI 只每 0.2 秒校准一次。

    原来每帧都去问 MCI，它刷新位置的粒度有二三十毫秒，问得再勤也白问，
    位置就一顿一顿地跳，弹窗自然跟着拖后。
    """
    global _sync_pos, _sync_base, _sync_check
    now = time.perf_counter()
    p = _sync_pos + (now - _sync_base)
    if now - _sync_check >= 0.2:
        _sync_check = now
        err, val = mci('status bgm position')
        if not err and val.strip().isdigit():
            real = int(val) / 1000.0
            if abs(real - p) > 0.030:
                _sync_pos, _sync_base = real, now
                p = real
    return p


# ---------- 桌面壁纸 ----------
SPI_GETDESKWALLPAPER = 0x0073
SPI_SETDESKWALLPAPER = 0x0014
SPIF_UPDATEINIFILE = 0x01
SPIF_SENDCHANGE = 0x02

WALLPAPER = "artwork/hate_illustration.png"   # 跑的时候换成这张（ハテ 曲绘），退出还原；None = 不碰桌面
_orig_wp = None
_orig_style = None
_wp_armed = False   # 只有真换过壁纸才需要还原，原桌面是纯色也得还原


def _asset_path(rel):
    bases = []
    b = globals().get("BASE_DIR")
    if b:
        bases.append(b)
    mp = getattr(sys, "_MEIPASS", None)
    if mp:
        bases.append(mp)
    bases.append(os.path.dirname(os.path.abspath(__file__)))
    for base in bases:
        p = os.path.join(base, rel)
        if os.path.exists(p):
            return p
    return None


def _wp_style_read():
    try:
        import winreg
        k = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Control Panel\Desktop")
        style = winreg.QueryValueEx(k, "WallpaperStyle")[0]
        tile = winreg.QueryValueEx(k, "TileWallpaper")[0]
        winreg.CloseKey(k)
        return str(style), str(tile)
    except Exception:
        return None


def _wp_style_write(style, tile):
    try:
        import winreg
        k = winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                           r"Control Panel\Desktop", 0, winreg.KEY_SET_VALUE)
        winreg.SetValueEx(k, "WallpaperStyle", 0, winreg.REG_SZ, str(style))
        winreg.SetValueEx(k, "TileWallpaper", 0, winreg.REG_SZ, str(tile))
        winreg.CloseKey(k)
    except Exception:
        pass


def wallpaper_take():
    """开跑前把桌面换成曲绘，原来那张和填充方式先记下来。"""
    global _orig_wp, _orig_style, _wp_armed
    if not WALLPAPER:
        return
    path = _asset_path(WALLPAPER)
    if not path:
        return
    try:
        buf = ctypes.create_unicode_buffer(1024)
        user32.SystemParametersInfoW(SPI_GETDESKWALLPAPER, 1024,
                                     ctypes.byref(buf), 0)
        _orig_wp = buf.value or ""   # 原来没壁纸（纯色桌面）时是空串，也得记
        _orig_style = _wp_style_read()
        _wp_armed = True
        _wp_style_write(10, 0)   # 10 = 填充，铺满不留边
        user32.SystemParametersInfoW(SPI_SETDESKWALLPAPER, 0,
                                     ctypes.c_wchar_p(path),
                                     SPIF_UPDATEINIFILE | SPIF_SENDCHANGE)
    except Exception:
        pass


def wallpaper_give_back():
    """退出时把原来那张和摆放方式还回去；原来没壁纸就恢复成纯色。"""
    global _wp_armed
    if not _wp_armed:
        return
    _wp_armed = False
    try:
        if _orig_style:
            _wp_style_write(*_orig_style)
        user32.SystemParametersInfoW(SPI_SETDESKWALLPAPER, 0,
                                     ctypes.c_wchar_p(_orig_wp or ""),
                                     SPIF_UPDATEINIFILE | SPIF_SENDCHANGE)
    except Exception:
        pass


# ---------- 全局退出热键 ----------
_quit_lock = threading.Lock()
_hotkey_id = 0x4851   # 'HQ'


def quit_everything():
    """不管是 Ctrl+C 还是全局热键，统一走这里：还壁纸、停音乐、立刻清掉所有窗口/线程。"""
    with _quit_lock:
        try:
            wallpaper_give_back()
        except Exception:
            pass
        try:
            mci('close bgm')
        except Exception:
            pass
        os._exit(0)


def start_global_quit():
    """装一个系统级退出热键，焦点在弹窗、桌面滤镜或别的程序上也能按。"""
    if os.name != "nt" or not GLOBAL_QUIT_KEY:
        return
    try:
        from quit_key import parse_hotkey, MOD_NOREPEAT
        parsed = parse_hotkey(GLOBAL_QUIT_KEY)
    except Exception:
        parsed = None
    if not parsed:
        return
    mods, vk = parsed

    def _runner():
        # 拼图程序刚交接时可能还占着热键，等它 1.5 秒退掉再抢
        registered = False
        for _ in range(48):
            if user32.RegisterHotKey(None, _hotkey_id, mods | MOD_NOREPEAT, vk):
                registered = True
                break
            time.sleep(0.25)
        if not registered:
            say("全局退出热键被别的程序占了，没装上")
            return
        msg = ctypes.wintypes.MSG()
        pmsg = ctypes.cast(ctypes.byref(msg), ctypes.c_void_p)
        try:
            while user32.GetMessageW(pmsg, None, 0, 0) > 0:
                if msg.message == 0x0312 and int(msg.wParam) == _hotkey_id:
                    quit_everything()
                    return
                user32.TranslateMessage(pmsg)
                user32.DispatchMessageW(pmsg)
        finally:
            try:
                user32.UnregisterHotKey(None, _hotkey_id)
            except Exception:
                pass

    threading.Thread(target=_runner, daemon=True, name="global-quit-hotkey").start()


# ---------- 曲终黑幕 ----------
WS_EX_TOPMOST = 0x00000008
WS_EX_LAYERED = 0x00080000
WS_POPUP = 0x80000000
WS_VISIBLE = 0x10000000
LWA_ALPHA = 0x00000002
HWND_TOPMOST = -1
SWP_SHOWWINDOW = 0x0040
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOACTIVATE = 0x0010
RDW_INVALIDATE = 0x0001
RDW_ERASE = 0x0004
RDW_UPDATENOW = 0x0100
PM_REMOVE = 0x0001

LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_void_p, ctypes.c_uint,
                             ctypes.c_void_p, ctypes.c_void_p)


class WNDCLASSW(ctypes.Structure):
    _fields_ = [
        ("style", ctypes.c_uint),
        ("lpfnWndProc", WNDPROC),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", ctypes.c_void_p),
        ("hIcon", ctypes.c_void_p),
        ("hCursor", ctypes.c_void_p),
        ("hbrBackground", ctypes.c_void_p),
        ("lpszMenuName", ctypes.c_wchar_p),
        ("lpszClassName", ctypes.c_wchar_p),
    ]


def _pump():
    msg = ctypes.wintypes.MSG()
    while user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, PM_REMOVE):
        user32.TranslateMessage(ctypes.byref(msg))
        user32.DispatchMessageW(ctypes.byref(msg))


def fade_to_black(duration=FADE_SECS, hold=FADE_HOLD, after=None):
    """曲终谢幕：一层全屏黑幕从全透明慢慢压到纯黑，黑住了再干活，停一下收场。"""
    try:
        gdi32 = ctypes.windll.gdi32
        sw = user32.GetSystemMetrics(0)
        sh = user32.GetSystemMetrics(1)
        cls = f"FadeBlack{random.randint(1, 1 << 30)}"
        brush = gdi32.CreateSolidBrush(0x000000)

        @WNDPROC
        def _proc(hwnd, msg, wp, lp):
            return user32.DefWindowProcW(hwnd, msg, wp, lp)

        wc = WNDCLASSW()
        wc.lpfnWndProc = _proc
        wc.hInstance = kernel32.GetModuleHandleW(None)
        wc.hbrBackground = brush
        wc.lpszClassName = cls
        user32.RegisterClassW(ctypes.byref(wc))

        hwnd = user32.CreateWindowExW(
            WS_EX_TOPMOST | WS_EX_LAYERED, cls, "fade", WS_POPUP,
            0, 0, sw, sh, None, None, wc.hInstance, None)
        if not hwnd:
            # 黑幕建不出来也别卡死，还原壁纸直接收场
            if after:
                try:
                    after()
                except Exception:
                    pass
            os._exit(0)
        user32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, sw, sh, SWP_SHOWWINDOW)
        user32.SetLayeredWindowAttributes(hwnd, 0, 0, LWA_ALPHA)
        user32.RedrawWindow(hwnd, None, None,
                            RDW_INVALIDATE | RDW_ERASE | RDW_UPDATENOW)

        steps = 75
        for k in range(1, steps + 1):
            # 每帧重新提权一次，免得刚上屏的弹窗压到黑幕上面
            user32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0,
                                SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)
            user32.SetLayeredWindowAttributes(hwnd, 0, int(255 * k / steps), LWA_ALPHA)
            user32.RedrawWindow(hwnd, None, None,
                                RDW_INVALIDATE | RDW_ERASE | RDW_UPDATENOW)
            _pump()
            time.sleep(duration / steps)

        if after:
            # 全黑之后才还原壁纸，黑幕一撤桌面已经是原样，中间不会有闪
            try:
                after()
            except Exception:
                pass

        time.sleep(hold)
        user32.DestroyWindow(hwnd)
    except Exception:
        if after:
            try:
                after()
            except Exception:
                pass
    os._exit(0)


# ---------- 屏幕区域 & 随机位置 ----------
_rect = ctypes.wintypes.RECT()
user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(_rect), 0)
AREA_X, AREA_Y = _rect.left, _rect.top
AREA_W = _rect.right - _rect.left
AREA_H = _rect.bottom - _rect.top

_used = []
_lock = threading.Lock()

# 当前屏幕上的窗口，超过上限就随机挑一个关掉
_live = []
_live_lock = threading.Lock()
WM_CLOSE = 0x0010
_dyn_limit = MAX_WINDOWS if MAX_WINDOWS else START_WINDOWS


def gdi_objects():
    """查当前进程占了多少 GDI / USER 对象，取大的那个，快到上限就别再涨了。"""
    try:
        proc = kernel32.GetCurrentProcess()
        return max(user32.GetGuiResources(proc, 0),
                   user32.GetGuiResources(proc, 1))
    except Exception:
        return 0


def _close_one():
    """随机关一个，先确认窗口还在、而且确实是本进程的，别打偏到别人的窗口。"""
    if not _live:
        return False
    hw = _live.pop(random.randrange(len(_live)))
    pid = ctypes.c_ulong()
    user32.GetWindowThreadProcessId(hw, ctypes.byref(pid))
    if not user32.IsWindow(hw) or pid.value != os.getpid():
        return False
    user32.PostMessageW(hw, WM_CLOSE, 0, 0)
    return True


def close_excess():
    with _live_lock:
        while _dyn_limit and len(_live) > _dyn_limit:
            _close_one()


def register_window(hwnd):
    with _live_lock:
        _live.append(hwnd)
        while _dyn_limit and len(_live) > _dyn_limit:
            _close_one()


def unregister_window(hwnd):
    """弹窗关闭后从名单里划掉（点按钮自己关、被随机关，都走这里）。"""
    with _live_lock:
        try:
            _live.remove(hwnd)
        except ValueError:
            pass


def shrink(reason="检测到运行变慢"):
    """系统开始卡了就砍掉一截窗口上限，并立刻关掉多余的那部分。"""
    global _dyn_limit
    old = _dyn_limit
    floor = min(40, _dyn_limit)   # 配置本来就小于 40 时，别把上限越降越高
    _dyn_limit = max(floor, int(_dyn_limit * 0.75))
    if _dyn_limit != old:
        close_excess()
        say(f"{reason}，窗口上限 {old} -> {_dyn_limit}")


def grow():
    """顺了一段时间就往上加；不设死上限，但句柄快满了就停手。"""
    global _dyn_limit
    if gdi_objects() > 7000:
        shrink()
        return
    if MAX_WINDOWS and _dyn_limit >= MAX_WINDOWS:
        return
    _dyn_limit += 5


def pick_pos():
    max_x = max(0, AREA_W - WIN_W)
    max_y = max(0, AREA_H - WIN_H)
    with _lock:
        for _ in range(200):
            x = random.randint(0, max_x)
            y = random.randint(0, max_y)
            if all(abs(x - ux) >= WIN_W or abs(y - uy) >= WIN_H for ux, uy in _used):
                _used.append((x, y))
                # 位置表只留最近一批，太长了每次挑位置都要扫好几万次
                if len(_used) > 400:
                    del _used[:200]
                return AREA_X + x, AREA_Y + y
        return AREA_X + random.randint(0, max_x), AREA_Y + random.randint(0, max_y)


# ---------- 字幕表 ----------
def load_subtitles(path):
    """读 时间|正文 格式的 txt，返回 [(秒, 正文), ...]，文件不存在返回 None。"""
    if not os.path.exists(path):
        return None
    items = []
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "|" not in line:
                    continue
                t, text = line.split("|", 1)
                try:
                    ts = float(t.strip())
                except ValueError:
                    continue
                items.append((ts, text.replace("\\n", "\n")))
    except Exception as e:
        print(f"字幕文件读不了：{e}")
        return None
    items.sort(key=lambda x: x[0])
    return items or None


# ---------- 样式分配 ----------
# 洗牌袋：把候选项打乱后依次取，取空再重新打乱。
# 效果是一轮之内几种轮着来、不重复，先后顺序又是随机的。
_bags = {}
_last = {}
_bag_lock = threading.Lock()


def take(key, seq):
    with _bag_lock:
        bag = _bags.get(key)
        if not bag:
            bag = list(seq)
            random.shuffle(bag)
            _bags[key] = bag
        v = bag.pop()
        # 刚抽到的和上一条一样，就从袋里随机换一个，避免连着两条重复
        if v == _last.get(key) and bag:
            bag.append(v)
            v = bag.pop(random.randrange(len(bag) - 1))
        _last[key] = v
        return v


def make_style(index, ntype):
    """挑一个图标和按钮，返回 (标题, 正文, 完整 flag, 图标)。"""
    if STYLE_MODE == "type":
        icon = TYPE_ICON.get(ntype, ICON_ERR)
    else:
        icon = take("icon", ICONS)

    btn = take("btn", BUTTONS)
    title, pool = TEXTS[icon]
    text = take(f"text-{icon}", pool)
    return title, text, btn | icon, icon


# ---------- 弹窗 ----------
def _correct_later(holder, x, y):
    time.sleep(0.15)
    if holder and user32.IsWindow(holder[0]):
        user32.SetWindowPos(holder[0], 0, x, y, 0, 0, SWP_NOSIZE | SWP_NOZORDER)


def pop(txt, title, flag, x, y):
    # Win11 风格自绘弹窗：不再是系统 MessageBoxW，主题跟系统走
    if DIALOG_MODE == "win11":
        try:
            import win11_dialog
            win11_dialog.show(title, txt, flag, x, y,
                              on_created=register_window,
                              on_destroyed=unregister_window)
            return
        except Exception as e:
            say(f"自绘弹窗没起来（{e}），这条退回系统弹窗")

    holder = []

    def cb(nCode, wParam, lParam):
        if nCode == HCBT_ACTIVATE and not holder:
            buf = ctypes.create_unicode_buffer(64)
            user32.GetClassNameW(wParam, buf, 64)
            if buf.value == "#32770":
                holder.append(wParam)
                register_window(wParam)
                user32.SetWindowPos(wParam, 0, x, y, 0, 0, SWP_NOSIZE | SWP_NOZORDER)
        return user32.CallNextHookEx(None, nCode, wParam, lParam)

    proc = HOOKPROC(cb)
    hook = user32.SetWindowsHookExW(WH_CBT, proc, None, kernel32.GetCurrentThreadId())

    try:
        threading.Thread(target=_correct_later, args=(holder, x, y), daemon=True).start()
    except Exception:
        pass   # 这个只负责二次摆位置，开不出来不影响框本身
    user32.MessageBoxW(0, txt, title, flag | MB_TOPMOST | MB_SETFOREGROUND)

    # 框没了就从名单里划掉，不然名单只涨不减，随机关窗迟早打偏
    if holder:
        with _live_lock:
            try:
                _live.remove(holder[0])
            except ValueError:
                pass

    if hook:
        user32.UnhookWindowsHookEx(hook)


def main():
    path = MUSIC if os.path.isabs(MUSIC) else os.path.join(BASE_DIR, MUSIC)
    if not os.path.exists(path):
        # 打包成 exe 后素材解在 _MEIPASS 里，回退去找一遍；别再乱抓别的歌顶替
        hit = _asset_path(MUSIC)
        if hit:
            path = hit
    if not os.path.exists(path):
        print(f"找不到音乐：{path}")
        sys.exit(1)

    start_global_quit()

    subs = load_subtitles(os.path.join(BASE_DIR, SUBTITLE_FILE))

    # 第三个数字记住这个点在 BEATS 里的原始位置，后面取音符类型要用
    cues = [(b, None, k) for k, b in enumerate(BEATS)]
    if subs:
        # 旁白那几十秒让出来，别让节奏点和字幕挤在一起
        s0 = subs[0][0] - 1
        s1 = subs[-1][0] + 2
        cues = [c for c in cues if not (s0 <= c[0] <= s1)]
        timeline = sorted(cues + [(t, txt, -1) for t, txt in subs],
                          key=lambda x: x[0])
        say(f"节奏点 {len(cues)} 个 + 旁白 {len(subs)} 句，全曲连续弹。")
    else:
        timeline = cues
        say(f"节奏点 {len(BEATS)} 个，正文按文案池抽。")

    music_open(path)
    wallpaper_take()   # 音乐先确认能开，再动桌面，免得打不开还留下曲绘

    if timeline and SKIP_INTRO:
        lead = max(0, timeline[0][0] - 2)
        if lead > 0:
            music_seek(lead)
            say(f"从第 {lead:.0f} 秒开始播，跳过前奏。")

    try:
        winmm.timeBeginPeriod(1)   # 把 sleep 精度拉到 1ms，别再被系统 15ms 拖着
    except Exception:
        pass
    music_play()
    # 等音频真正跑起来再对基准，不然开头会整体偏早
    time.sleep(0.12)
    music_resync_start()
    say("开始了。点弹窗按钮关掉，Ctrl+C 全清。")

    # 整屏特效层：染色 + 冲击波粒子，跟音乐一起开
    desktop_fx = []
    for _m in _fx_mods:
        try:
            if hasattr(_m, "INIT"):
                _m.INIT["FPS"] = FX_FPS
                _m.INIT["OVER_POPUPS"] = FX_OVER_POPUPS
            else:
                _m.FX_FPS = FX_FPS
                _m.OVER_POPUPS = FX_OVER_POPUPS
            _obj = _m.start(clock=music_pos, say=say)
            if _obj:
                desktop_fx.append(_obj)
        except Exception as e:
            say(f"桌特效没起来（{e}）")

    # 拼图交接过来时，父进程正在用离场黑帧挡着等这个标记；起好再让它撤窗
    _ready = os.environ.get("HATE_SONG_READY")
    if _ready:
        try:
            with open(_ready, "w", encoding="utf-8") as _rf:
                _rf.write("1")
        except Exception:
            pass

    i = 0
    fallback_start = time.time()
    slow_hits = 0
    fast_hits = 0
    while True:
        t_frame = time.perf_counter()
        pos = music_pos()
        if pos < 0:
            pos = time.time() - fallback_start

        # 已经到点的音符一次补齐，别让它们排在队里一个一个慢慢追
        burst = 0
        while i < len(timeline) and pos >= timeline[i][0] and burst < 12:
            if DEBUG_LAG:
                print(f"#{i + 1} 晚 {(pos - timeline[i][0]) * 1000:.1f} ms")
            _, custom, oidx = timeline[i]
            if oidx < 0:
                # 字幕模式：正文只放旁白，标题固定，不带编号也不带时间
                title, text, flag, icon = "字幕", custom, MB_OK | ICON_INFO, ICON_INFO
                caption = title
                for _f in desktop_fx:
                    _f.pulse(0.55, 0)
            else:
                ntype = TYPES[oidx] if 0 <= oidx < len(TYPES) else 1
                title, text, flag, icon = make_style(i, ntype)
                caption = f"{title} ({i + 1})"

            if icon == ICON_ASK and HAS_TOAST:
                try:
                    threading.Thread(target=pop_toast, args=(title, text),
                                     daemon=False).start()
                except Exception as e:
                    say(f"通知开不出来（{e}），跳过这一条")
            else:
                x, y = pick_pos()
                try:
                    threading.Thread(
                        target=pop,
                        args=(text, caption, flag, x, y),
                        daemon=False,
                    ).start()
                except Exception as e:
                    # 线程都开不出来，多半是资源见底了，先降档别让整个程序倒
                    say(f"窗口开不出来（{e}）")
                    shrink("线程开不出来")
                # 每个音符都敲一下整屏：染色/粒子按音符颜色，扭曲按音符形态
                mode = TYPE_FX.get(ntype, 3) if FX_MODE == "warp" else ntype
                for _f in desktop_fx:
                    _f.pulse(0.9, mode)
            i += 1
            burst += 1

        if i >= len(timeline) and not LOOP_MUSIC:
            break
        time.sleep(0.002)

        # 主循环本来是 5ms 一跑，一帧明显变长就说明系统被窗口拖慢了
        dt = time.perf_counter() - t_frame
        if dt > 0.040:
            slow_hits += 1
            fast_hits = 0
        else:
            slow_hits = 0
            fast_hits += 1
        if slow_hits >= 10:
            shrink()
            slow_hits = 0
        elif fast_hits >= 250:
            grow()
            fast_hits = 0

    # 最后一拍弹完就跳出来了，歌往往还剩一截，等它放完再谢幕
    total = music_length()
    if total > 0:
        left = total - music_pos()
        if 0 < left < 30:
            time.sleep(left + 0.2)
    # 特效层得先收，不然黑幕会压在它下面，看着像没黑
    for _f in desktop_fx:
        try:
            _f.stop()
        except Exception:
            pass
    if desktop_fx:
        time.sleep(0.25)
    time.sleep(0.35)   # 让最后一批弹窗先上屏，别被黑幕拦在半路
    fade_to_black(FADE_SECS, FADE_HOLD, after=wallpaper_give_back)   # 先黑，再还原，最后收场
    # 万一黑幕没建起来，退回原来的等待
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        quit_everything()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        quit_everything()

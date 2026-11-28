# -*- coding: utf-8 -*-
"""
背景音乐卡点 · Windows 原生 msgbox 弹窗

节奏点从 beats.py 读（由 extract_beats.py 从谱面扒出来的），
音乐走系统 MCI 直接播 mp3，不用转 wav。
每个弹窗单独开一个线程，所以能排着一起弹，不会卡在第一个上。
位置随机铺开，弹出来就一直留着，点"确定"才走。
"""

import ctypes
import ctypes.wintypes
import os
import random
import sys
import threading
import time

# ========================= 配置区 =========================
MUSIC = r"audio.mp3"      # 音乐文件，mp3 可以直接用，路径写绝对路径更稳
LOOP_MUSIC = False        # 播完要不要从头再来
WIN_W, WIN_H = 420, 260   # 预估弹窗尺寸，只用来算位置别出屏
# ==========================================================

try:
    from beats import BEATS, TYPES
except ImportError:
    try:
        from beats import BEATS
        TYPES = [1] * len(BEATS)
    except Exception:
        BEATS = [1.2, 2.4, 3.1, 4.05, 5.3, 6.2]
        TYPES = [1] * len(BEATS)
        print("没找到 beats.py，先用默认的 6 个节奏点。")

user32   = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32
winmm    = ctypes.windll.winmm

WH_CBT, HCBT_ACTIVATE = 5, 5
ICON_INFO, ICON_WARN, ICON_ERR, ICON_ASK = 0x40, 0x30, 0x10, 0x20
MB_TOPMOST, MB_SETFOREGROUND = 0x40000, 0x10000
SWP_NOSIZE, SWP_NOZORDER = 0x0001, 0x0004
MB_OK, MB_YESNO, MB_RETRYCANCEL = 0x0, 0x4, 0x5

# 音符类型 -> 弹窗长相（图标 + 按钮）
STYLES = {
    1: {"name": "点击", "text": "咚！",   "flag": MB_OK | ICON_INFO},
    2: {"name": "长按", "text": "按住了", "flag": MB_OK | ICON_WARN},
    3: {"name": "滑动", "text": "滑！",   "flag": MB_YESNO | ICON_ASK},
    4: {"name": "拖拽", "text": "拖走",   "flag": MB_RETRYCANCEL | ICON_ERR},
}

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
kernel32.GetCurrentThreadId.restype  = ctypes.c_uint
winmm.mciSendStringW.argtypes        = [ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint, ctypes.c_void_p]
winmm.mciSendStringW.restype         = ctypes.c_uint


# ---------- MCI 播放 ----------
def mci(cmd):
    buf = ctypes.create_unicode_buffer(256)
    err = winmm.mciSendStringW(cmd, buf, 256, None)
    return err, buf.value


def music_open(path):
    ext = os.path.splitext(path)[1].lower()
    kind = "waveaudio" if ext == ".wav" else "mpegvideo"
    err, _ = mci(f'close bgm')
    err, msg = mci(f'open "{path}" type {kind} alias bgm')
    if err:
        print(f"音乐打不开（错误码 {err}）：{path}")
        sys.exit(1)
    mci('set bgm time format milliseconds')
    mci('set bgm seek exactly on')


def music_seek(sec):
    """跳到第几秒开始播，单位秒。"""
    mci(f'seek bgm to {int(max(0, sec) * 1000)}')


def music_play():
    mci('play bgm repeat' if LOOP_MUSIC else 'play bgm')


def music_pos():
    """当前播放到第几秒，查不到就返回 -1。"""
    err, val = mci('status bgm position')
    if err or not val.strip().isdigit():
        return -1.0
    return int(val) / 1000.0


# ---------- 屏幕区域 & 随机位置 ----------
_rect = ctypes.wintypes.RECT()
user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(_rect), 0)
AREA_X, AREA_Y = _rect.left, _rect.top
AREA_W = _rect.right - _rect.left
AREA_H = _rect.bottom - _rect.top

_used = []
_lock = threading.Lock()


def pick_pos():
    max_x = max(0, AREA_W - WIN_W)
    max_y = max(0, AREA_H - WIN_H)
    with _lock:
        for _ in range(200):
            x = random.randint(0, max_x)
            y = random.randint(0, max_y)
            if all(abs(x - ux) >= WIN_W or abs(y - uy) >= WIN_H for ux, uy in _used):
                _used.append((x, y))
                return AREA_X + x, AREA_Y + y
        return AREA_X + random.randint(0, max_x), AREA_Y + random.randint(0, max_y)


# ---------- 弹窗 ----------
def _correct_later(title, x, y):
    time.sleep(0.15)
    hwnd = user32.FindWindowW("#32770", title)
    if hwnd:
        user32.SetWindowPos(hwnd, 0, x, y, 0, 0, SWP_NOSIZE | SWP_NOZORDER)


def pop(txt, title, icon, x, y):
    def cb(nCode, wParam, lParam):
        if nCode == HCBT_ACTIVATE:
            buf = ctypes.create_unicode_buffer(64)
            user32.GetClassNameW(wParam, buf, 64)
            if buf.value == "#32770":
                user32.SetWindowPos(wParam, 0, x, y, 0, 0, SWP_NOSIZE | SWP_NOZORDER)
        return user32.CallNextHookEx(None, nCode, wParam, lParam)

    proc = HOOKPROC(cb)
    hook = user32.SetWindowsHookExW(WH_CBT, proc, None, kernel32.GetCurrentThreadId())

    threading.Thread(target=_correct_later, args=(title, x, y), daemon=True).start()
    user32.MessageBoxW(0, txt, title, icon | MB_TOPMOST | MB_SETFOREGROUND)

    if hook:
        user32.UnhookWindowsHookEx(hook)


def main():
    path = MUSIC if os.path.isabs(MUSIC) else os.path.join(os.path.dirname(os.path.abspath(__file__)), MUSIC)
    if not os.path.exists(path):
        print(f"找不到音乐：{path}")
        sys.exit(1)

    music_open(path)

    # 直接跳到第一个节奏点前的 2 秒开始播，不用干等前奏
    if BEATS:
        lead = max(0, BEATS[0] - 2)
        if lead > 0:
            music_seek(lead)
            print(f"从第 {lead:.0f} 秒开始播，不用等前奏。")

    music_play()

    print(f"节奏点 {len(BEATS)} 个，开始卡点。点弹窗的确定关掉，Ctrl+C 全清。")

    i = 0
    fallback_start = time.time()
    while True:
        pos = music_pos()
        if pos < 0:
            pos = time.time() - fallback_start

        if i < len(BEATS) and pos >= BEATS[i]:
            x, y = pick_pos()
            ntype = TYPES[i] if i < len(TYPES) else 1
            style = STYLES.get(ntype, STYLES[1])
            threading.Thread(
                target=pop,
                args=(style["text"], f"{style['name']} 第{i + 1}击", style["flag"], x, y),
                daemon=False,
            ).start()
            i += 1

        if i >= len(BEATS) and not LOOP_MUSIC:
            break
        time.sleep(0.005)

    print("节奏点放完了，弹窗留在屏幕上，一个个点确定关。Ctrl+C 可以一次全清。")
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        mci('close bgm')
        os._exit(0)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        mci('close bgm')
        os._exit(0)

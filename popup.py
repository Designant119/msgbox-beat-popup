# -*- coding: utf-8 -*-
"""
背景音乐卡点 · Windows 原生 msgbox 弹窗

做法：用系统 API 直接弹原生 MessageBox，每个弹窗单独开一个线程，
所以它们能同时并排出现，不会被第一个卡住。
位置由自己指定（先装一个钩子，在窗口还没画出来时就摆好坐标），
弹出来之后就一直留着，点"确定"才消失。

只支持 wav 音乐（系统自带的 winsound 的限制）。
"""

import ctypes
import ctypes.wintypes
import os
import random
import threading
import time
import winsound

# ========================= 配置区（改这里就行） =========================
MUSIC   = r"C:\cardpoint.wav"        # 背景音乐，必须是 wav 格式
BEATS   = [1.2, 2.4, 3.1, 4.05, 5.3, 6.2]   # 鼓点在音乐的第几秒
TEXT    = "咚！"                      # 弹窗里的字
TITLE   = "高能预警"                  # 弹窗标题前缀，会自动加"第N击"
ICONS   = [0x40, 0x30, 0x10, 0x20]   # 信息 / 警告 / 错误 / 问号，轮流换
WIN_W, WIN_H = 420, 260              # 预估窗口尺寸，只用来算位置别出屏
LOOP_MUSIC = True                    # 音乐循环播放
# =======================================================================


user32   = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32

WH_CBT, HCBT_ACTIVATE = 5, 5
MB_ICON_INFO, MB_ICON_WARN, MB_ICON_ERR, MB_ICON_ASK = 0x40, 0x30, 0x10, 0x20
MB_TOPMOST, MB_SETFOREGROUND = 0x40000, 0x10000
SWP_NOSIZE, SWP_NOZORDER = 0x0001, 0x0004

HOOKPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int,
                              ctypes.c_void_p, ctypes.c_void_p)

user32.SetWindowsHookExW.argtypes   = [ctypes.c_int, HOOKPROC, ctypes.c_void_p, ctypes.c_uint]
user32.SetWindowsHookExW.restype    = ctypes.c_void_p
user32.UnhookWindowsHookEx.argtypes = [ctypes.c_void_p]
user32.CallNextHookEx.argtypes      = [ctypes.c_void_p, ctypes.c_int,
                                       ctypes.c_void_p, ctypes.c_void_p]
user32.CallNextHookEx.restype       = ctypes.c_ssize_t
user32.GetClassNameW.argtypes       = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int]
user32.FindWindowW.argtypes         = [ctypes.c_wchar_p, ctypes.c_wchar_p]
user32.FindWindowW.restype          = ctypes.c_void_p
user32.SetWindowPos.argtypes        = [ctypes.c_void_p, ctypes.c_void_p,
                                       ctypes.c_int, ctypes.c_int,
                                       ctypes.c_int, ctypes.c_int, ctypes.c_uint]
user32.MessageBoxW.argtypes         = [ctypes.c_void_p, ctypes.c_wchar_p,
                                       ctypes.c_wchar_p, ctypes.c_uint]
kernel32.GetCurrentThreadId.restype = ctypes.c_uint


# 取任务栏以外的可用桌面区域，别让弹窗钻到任务栏底下
_rect = ctypes.wintypes.RECT()
user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(_rect), 0)
AREA_X, AREA_Y = _rect.left, _rect.top
AREA_W = _rect.right - _rect.left
AREA_H = _rect.bottom - _rect.top

_used = []          # 已经用过的位置，避免两个弹窗叠一起
_lock = threading.Lock()


def pick_pos():
    """随机挑一个空位，挑不到就随便给一个。"""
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


def _correct_later(title, x, y):
    """兜底：个别系统版本还会偷偷居中一次，过一会再校正一次坐标。"""
    time.sleep(0.15)
    hwnd = user32.FindWindowW("#32770", title)
    if hwnd:
        user32.SetWindowPos(hwnd, 0, x, y, 0, 0, SWP_NOSIZE | SWP_NOZORDER)


def pop(txt, title, icon, x, y):
    """在一个线程里弹原生 msgbox，并把它挪到指定位置。"""

    def cb(nCode, wParam, lParam):
        # 窗口被激活、还没上屏的那一瞬间，直接改成想要的位置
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
    if not os.path.exists(MUSIC):
        print(f"找不到音乐文件：{MUSIC}")
        print("winsound 只认 wav，先用工具把歌转成 wav。")
        return

    flag = winsound.SND_FILENAME | winsound.SND_ASYNC
    if LOOP_MUSIC:
        flag |= winsound.SND_LOOP
    winsound.PlaySound(MUSIC, flag)

    start = time.time()
    for i, beat in enumerate(BEATS, start=1):
        while time.time() - start < beat:
            time.sleep(0.005)
        x, y = pick_pos()
        icon = ICONS[(i - 1) % len(ICONS)]
        threading.Thread(
            target=pop,
            args=(TEXT, f"{TITLE} 第{i}击", icon, x, y),
            daemon=False,
        ).start()

    print("鼓点放完了，弹窗会一直留在屏幕上，点确定一个个关掉。")
    print("想一次全清：Ctrl+C，或者任务管理器结束 python 进程。")
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        os._exit(0)


if __name__ == "__main__":
    main()

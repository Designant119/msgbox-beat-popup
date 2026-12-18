# -*- coding: utf-8 -*-
"""ハテ Chapter9「拼图解锁」入口 —— 真值复刻版。

画面、动画、交互全部来自 hate_truth（level35 + IL2CPP 反汇编还原）：
  hate_truth/glcore.py  场景节点 + 5 个原版 shader 的 GL 渲染
  hate_truth/post.py    后处理链（GlitchDog / Bloom / LensDistortion / Vignette / Levels）
  hate_truth/game.py    拖拽 / 吸附 / 弹回 / ShowCharacter / 落位闪光 / 完成过渡

本文件只负责：窗口呈现、鼠标输入、音效、--preview 导帧、--selftest 自测。
点门后的确认弹窗（PopupCanvas）和确认后的离场故障段也由 hate_truth/popup.py + post.py 真值驱动。
"""
import os
import sys
import time
import math
import ctypes
import struct
import shutil
import subprocess

import numpy as np
from PIL import Image

HERE = getattr(sys, "_MEIPASS", None) or os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from hate_truth.game import PuzzleGame
from hate_truth import glcore

CANVAS_W, CANVAS_H = 1280, 576
FPS = 60
AUDIO_DIR = os.path.join(HERE, "assets", "hate", "audio")

SE_SELECT = "拼图单击选择图块.wav"
SE_PLACE = "拼图拼单个图块.wav"
SE_LAST = "拼图拼最后一个图块.wav"
SE_POPUP = "拼图弹出确认窗口音效.wav"
SE_GLITCH = "拼图点击继续故障音.wav"
SE_AMBIENT = "bgm_loop.wav"
GLOBAL_QUIT_KEY = "Ctrl+Alt+Q"   # 全局退出热键：拼图进行中在哪都能按，按下直接退出、不再启动 popup.py


# ---------------------------------------------------------------- 音效
class _Audio:
    """Windows 走 MCI（多条音轨同时响）；别的系统退回 ffplay/aplay。"""

    def __init__(self):
        self.winmm = ctypes.windll.winmm if sys.platform == "win32" else None
        self.seq = 0
        self.live = {}
        self.procs = []

    def _mci(self, cmd):
        buf = ctypes.create_unicode_buffer(256)
        return self.winmm.mciSendStringW(cmd, buf, 255, None)

    def play(self, name, path, loop=False):
        if not os.path.exists(path):
            return
        if self.winmm is not None:
            self.stop(name)
            self.seq += 1
            al = "se%d" % self.seq
            if self._mci('open "%s" type waveaudio alias %s' % (os.path.abspath(path), al)) != 0:
                return
            self.live.setdefault(name, []).append(al)
            self._mci("play %s%s" % (al, " repeat" if loop else ""))
            return
        exe = "ffplay" if shutil.which("ffplay") else ("aplay" if shutil.which("aplay") else "")
        if not exe:
            return
        try:
            if exe == "ffplay":
                cmd = ["ffplay", "-nodisp", "-autoexit", "-loglevel", "quiet"]
                if loop:
                    cmd += ["-stream_loop", "-1"]
                cmd.append(path)
            else:
                cmd = ["aplay", "-q", path]
            self.procs.append(subprocess.Popen(cmd, stdout=subprocess.DEVNULL,
                                               stderr=subprocess.DEVNULL))
        except Exception:
            pass

    def stop(self, name):
        if self.winmm is not None:
            for al in self.live.pop(name, []):
                self._mci("stop %s" % al)
                self._mci("close %s" % al)
        else:
            if name == "__all__":
                for p in self.procs:
                    try:
                        p.terminate()
                    except Exception:
                        pass
                self.procs = []
            self.live.pop(name, None)

    def stop_all(self):
        if self.winmm is not None:
            for name in list(self.live):
                self.stop(name)
        else:
            self.stop("__all__")


_AUDIO = None
_MUTE = False
_CUES = []
_VT = 0.0


def _audio():
    global _AUDIO
    if _AUDIO is None:
        _AUDIO = _Audio()
    return _AUDIO


def play_se(name, loop=False):
    if not name:
        return
    if _MUTE:
        _CUES.append((round(_VT, 3), name, loop))
        return
    _audio().play(name, os.path.join(AUDIO_DIR, name), loop=loop)


def stop_se(name=None):
    if _MUTE:
        _CUES.append((round(_VT, 3), "__stop__" + (name or "*"), False))
        return
    a = _audio()
    if name is None:
        a.stop_all()
    else:
        a.stop(name)


def _wav_duration(name):
    """取音效时长（秒），用于复现 PlayScheduled 的 dspTime + clip.length。"""
    try:
        import wave
        with wave.open(os.path.join(AUDIO_DIR, name), "rb") as w:
            return w.getnframes() / float(w.getframerate())
    except Exception:
        return 10.286


# ---------------------------------------------------------------- 应用层
class App:
    """把真值状态机、音效、弹窗绑在一起。输入坐标都是窗口像素（左上原点）。"""

    def __init__(self, width=CANVAS_W, height=CANVAS_H):
        self.width, self.height = width, height
        self.game = PuzzleGame(width, height)
        self.mode = "puzzle"        # puzzle / popup / done
        self.done = False
        self._cue_i = 0
        self._pending = []          # 未来时刻的 cue（如弹窗音效 +0.8s）
        # 原版 OnPieceCompleted 用 PlayScheduled 把 completeAmbient 排在
        # placeLastPieceSE 播完之后（dspTime + clip.length ≈ 10.286s）；
        # 提前点确认还会把两路音量都置 0，所以正常流程里根本听不到环境音。
        self._ambient_due = None
        self._ambient_playing = False

    # ---- 音效 cue
    def _play_cue_now(self, name):
        if name == "select":
            play_se(SE_SELECT)
        elif name == "place":
            play_se(SE_PLACE)
        elif name == "place_last":
            play_se(SE_LAST)
        elif name == "complete_ambient":
            self._ambient_due = self.game.time + _wav_duration(SE_LAST)
        elif name == "popup_show":
            play_se(SE_POPUP)
        elif name == "confirm_glitch":
            play_se(SE_GLITCH)
        elif name == "stop_ambient":
            self._ambient_due = None
            self._ambient_playing = False
            stop_se(SE_AMBIENT)
        elif name == "stop_last":
            stop_se(SE_LAST)

    def _drain_cues(self):
        g = self.game
        while self._cue_i < len(g.cues):
            name, t = g.cues[self._cue_i]
            self._cue_i += 1
            if t > g.time + 1e-6:
                self._pending.append((t, name))
            else:
                self._play_cue_now(name)
        self._pending.sort()
        while self._pending and self._pending[0][0] <= g.time + 1e-6:
            _t, name = self._pending.pop(0)
            self._play_cue_now(name)

    def update(self, dt):
        self.game.update(dt)
        self._drain_cues()
        if (self._ambient_due is not None and not self._ambient_playing
                and self.game.time >= self._ambient_due and not self.game.popup.confirmed):
            self._ambient_due = None
            self._ambient_playing = True
            play_se(SE_AMBIENT, loop=True)
        if self.game.popup.done:
            self.mode = "done"
            self.done = True
        elif self.game.popup.visible:
            self.mode = "popup"
        else:
            self.mode = "puzzle"

    def render_image(self):
        raw = self.game.render()
        a = (np.clip(raw[..., :4], 0.0, 1.0) * 255.0 + 0.5).astype(np.uint8)
        return Image.fromarray(a, "RGBA")

    # ---- 输入
    def on_down(self, px, py):
        self.game.pointer_down(px, py)

    def on_move(self, px, py):
        self.game.pointer_move(px, py)

    def on_up(self, px, py):
        self.game.pointer_up(px, py)


# ---------------------------------------------------------------- 窗口（Win32）
class Win32Shell:
    WS_POPUP = 0x80000000
    WS_EX_LAYERED, WS_EX_TOOLWINDOW, WS_EX_TOPMOST = 0x00080000, 0x00000080, 0x00000008
    ULW_ALPHA, BI_RGB, DIB_RGB_COLORS = 2, 0, 0
    WM_DESTROY, WM_MOUSEMOVE, WM_LBUTTONDOWN, WM_LBUTTONUP = 0x0002, 0x0200, 0x0201, 0x0202
    WM_KEYDOWN, WM_TIMER, WM_HOTKEY = 0x0100, 0x0113, 0x0312

    def __init__(self, app):
        self.app = app
        self.u = ctypes.WinDLL("user32", use_last_error=True)
        self.g = ctypes.WinDLL("gdi32", use_last_error=True)
        self.k = ctypes.WinDLL("kernel32", use_last_error=True)
        self._proto()
        try:
            self.u.SetProcessDPIAware()
        except Exception:
            pass
        self._x = self._y = 0
        self.hwnd = None
        self._done_at = None
        self._hotkey_id = 0x4852
        self._hotkey_ok = False

    def _proto(self):
        u, g, k = self.u, self.g, self.k
        u.RegisterHotKey.restype = ctypes.c_int
        u.RegisterHotKey.argtypes = [ctypes.c_void_p, ctypes.c_int,
                                     ctypes.c_uint, ctypes.c_uint]
        u.UnregisterHotKey.restype = ctypes.c_int
        u.UnregisterHotKey.argtypes = [ctypes.c_void_p, ctypes.c_int]
        u.CreateWindowExW.restype = ctypes.c_void_p
        u.CreateWindowExW.argtypes = [ctypes.c_uint, ctypes.c_wchar_p, ctypes.c_wchar_p,
                                      ctypes.c_uint, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                      ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p,
                                      ctypes.c_void_p, ctypes.c_void_p]
        u.DefWindowProcW.restype = ctypes.c_ssize_t
        u.DefWindowProcW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t,
                                     ctypes.c_ssize_t]
        u.UpdateLayeredWindow.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                                          ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                                          ctypes.c_uint32, ctypes.c_void_p, ctypes.c_uint32]
        u.GetDC.restype = ctypes.c_void_p
        u.GetDC.argtypes = [ctypes.c_void_p]
        u.ReleaseDC.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        g.CreateCompatibleDC.restype = ctypes.c_void_p
        g.CreateCompatibleDC.argtypes = [ctypes.c_void_p]
        g.CreateDIBSection.restype = ctypes.c_void_p
        g.CreateDIBSection.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint,
                                       ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p,
                                       ctypes.c_uint32]
        g.SelectObject.restype = ctypes.c_void_p
        g.SelectObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        g.DeleteObject.argtypes = [ctypes.c_void_p]
        g.DeleteDC.argtypes = [ctypes.c_void_p]
        k.GetModuleHandleW.restype = ctypes.c_void_p

    def _free_surf(self):
        s = getattr(self, "_surf", None)
        if not s:
            return
        _, _, hdc, hbmp, _, old = s
        try:
            self.g.SelectObject(hdc, old)
            self.g.DeleteObject(hbmp)
            self.g.DeleteDC(hdc)
        except Exception:
            pass
        self._surf = None

    def _present(self, img):
        w, h = img.size
        bgra = img.convert("RGBA").tobytes("raw", "BGRA")
        s = getattr(self, "_surf", None)
        if not s or s[0] != w or s[1] != h:
            self._free_surf()
            screen = self.u.GetDC(None)
            hdc = self.g.CreateCompatibleDC(screen)
            bmi = struct.pack("IiiHHIIiiII", 40, w, h, 1, 32, 0, w * h * 4, 0, 0, 0, 0)
            bits = ctypes.c_void_p()
            hbmp = self.g.CreateDIBSection(hdc, bmi, self.DIB_RGB_COLORS,
                                           ctypes.byref(bits), None, 0)
            old = self.g.SelectObject(hdc, hbmp)
            self.u.ReleaseDC(None, screen)
            s = self._surf = (w, h, hdc, hbmp, bits, old)
        ctypes.memmove(s[4], bgra, len(bgra))
        blend = struct.pack("BBBB", 1, 0, 0, 0)
        self.u.UpdateLayeredWindow(self.hwnd, None, struct.pack("ii", self._x, self._y),
                                   struct.pack("ii", w, h), s[2], struct.pack("ii", 0, 0),
                                   0, blend, self.ULW_ALPHA)

    def run(self):
        app = self.app
        w0, h0 = app.width, app.height
        sw, sh = self.u.GetSystemMetrics(0), self.u.GetSystemMetrics(1)
        self._x, self._y = (sw - w0) // 2, (sh - h0) // 2

        WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_void_p, ctypes.c_uint,
                                     ctypes.c_size_t, ctypes.c_ssize_t)

        def proc(hwnd, msg, wp, lp):
            if msg == self.WM_MOUSEMOVE:
                app.on_move(ctypes.c_short(lp & 0xFFFF).value,
                            ctypes.c_short((lp >> 16) & 0xFFFF).value)
            elif msg == self.WM_LBUTTONDOWN:
                app.on_down(ctypes.c_short(lp & 0xFFFF).value,
                            ctypes.c_short((lp >> 16) & 0xFFFF).value)
            elif msg == self.WM_LBUTTONUP:
                app.on_up(ctypes.c_short(lp & 0xFFFF).value,
                          ctypes.c_short((lp >> 16) & 0xFFFF).value)
            elif msg == self.WM_KEYDOWN and wp == 0x1B:
                self.u.DestroyWindow(hwnd)
            elif msg == self.WM_HOTKEY and int(wp) == self._hotkey_id:
                global _quit_requested
                _quit_requested = True
                self.u.DestroyWindow(hwnd)
                return 0
            elif msg == self.WM_TIMER:
                now = time.perf_counter()
                if app.done:
                    # 最后一帧已经是黑屏：先把 popup 子进程拉起来，等它发“已就绪”
                    # 标记（壁纸/音乐/滤镜都起好了）再撤窗，绝不靠猜时间露桌面空档。
                    if self._done_at is None:
                        self._done_at = now
                        launch_song()
                    waited = now - self._done_at
                    if (_song_ready() and waited >= 0.25) or waited >= HANDOFF_TIMEOUT:
                        _clear_song_ready_marker()
                        self.u.DestroyWindow(hwnd)
                    return 0
                dt = min(0.1, now - self._last)
                self._last = now
                app.update(dt)
                self._present(app.render_image())
                if app.done:
                    self._done_at = time.perf_counter()
                    launch_song()
                    return 0
                cost = (time.perf_counter() - now) * 1000.0
                want = int(max(1000.0 / FPS, min(66.6, cost + 2)))
                if abs(want - self._interval) >= 3:
                    self._interval = want
                    self.u.KillTimer(hwnd, 1)
                    self.u.SetTimer(hwnd, 1, want, None)
            elif msg == self.WM_DESTROY:
                if self._hotkey_ok:
                    try:
                        self.u.UnregisterHotKey(ctypes.c_void_p(hwnd), self._hotkey_id)
                    except Exception:
                        pass
                    self._hotkey_ok = False
                self._free_surf()
                self.u.PostQuitMessage(0)
            return self.u.DefWindowProcW(hwnd, msg, wp, lp)

        self._proc = WNDPROC(proc)

        class WNDCLASSEXW(ctypes.Structure):
            _fields_ = [("cbSize", ctypes.c_uint), ("style", ctypes.c_uint),
                        ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int),
                        ("cbWndExtra", ctypes.c_int), ("hInstance", ctypes.c_void_p),
                        ("hIcon", ctypes.c_void_p), ("hCursor", ctypes.c_void_p),
                        ("hbrBackground", ctypes.c_void_p), ("lpszMenuName", ctypes.c_wchar_p),
                        ("lpszClassName", ctypes.c_wchar_p), ("hIconSm", ctypes.c_void_p)]

        wcx = WNDCLASSEXW()
        wcx.cbSize = ctypes.sizeof(WNDCLASSEXW)
        wcx.lpfnWndProc = self._proc
        wcx.hInstance = self.k.GetModuleHandleW(None)
        wcx.hCursor = self.u.LoadCursorW(None, 32512)
        wcx.lpszClassName = "HatePuzzleWindow"
        self.u.RegisterClassExW(ctypes.byref(wcx))

        self.hwnd = self.u.CreateWindowExW(
            self.WS_EX_LAYERED | self.WS_EX_TOOLWINDOW | self.WS_EX_TOPMOST, "HatePuzzleWindow",
            "ハテ", self.WS_POPUP, self._x, self._y, w0, h0, None, None,
            self.k.GetModuleHandleW(None), None)
        if not self.hwnd:
            raise OSError("窗口创建失败")
        self.u.ShowWindow(self.hwnd, 5)
        if GLOBAL_QUIT_KEY:
            try:
                from quit_key import parse_hotkey, MOD_NOREPEAT
                parsed = parse_hotkey(GLOBAL_QUIT_KEY)
                if parsed:
                    mods, vk = parsed
                    self._hotkey_ok = bool(self.u.RegisterHotKey(
                        ctypes.c_void_p(self.hwnd), self._hotkey_id,
                        mods | MOD_NOREPEAT, vk))
            except Exception:
                self._hotkey_ok = False
        self._present(app.render_image())
        self._last = time.perf_counter()
        self._interval = int(1000 / FPS)
        self.u.SetTimer(self.hwnd, 1, self._interval, None)
        msg = ctypes.create_string_buffer(64)
        while self.u.GetMessageW(msg, None, 0, 0) > 0:
            self.u.TranslateMessage(msg)
            self.u.DispatchMessageW(msg)


# ---------------------------------------------------------------- 窗口（tk）
class TkShell:
    def __init__(self, app):
        self.app = app
        self.root = None

    @staticmethod
    def _ppm(img):
        img = img.convert("RGB")
        return b"P6\n%d %d\n255\n" % (img.width, img.height) + img.tobytes()

    def run(self):
        import tkinter as tk
        app = self.app
        root = tk.Tk()
        self.root = root
        root.title("ハテ")
        root.overrideredirect(True)
        root.geometry(f"{app.width}x{app.height}+60+60")
        root.configure(bg="#08090c")
        try:
            root.attributes("-topmost", True)
        except Exception:
            pass
        canvas = tk.Canvas(root, width=app.width, height=app.height, highlightthickness=0,
                           bd=0, bg="#08090c")
        canvas.pack(fill="both", expand=True)
        item = canvas.create_image(0, 0, anchor="nw")
        self._photo = None
        canvas.bind("<Motion>", lambda e: app.on_move(e.x, e.y))
        canvas.bind("<ButtonPress-1>", lambda e: app.on_down(e.x, e.y))
        canvas.bind("<ButtonRelease-1>", lambda e: app.on_up(e.x, e.y))
        root.bind("<Escape>", lambda e: root.destroy())
        canvas.focus_set()
        last = [time.perf_counter()]

        def tick():
            if not root.winfo_exists():
                return
            now = time.perf_counter()
            dt = min(0.1, now - last[0])
            last[0] = now
            app.update(dt)
            if app.done:
                root.destroy()
                return
            img = app.render_image()
            self._photo = tk.PhotoImage(data=self._ppm(img), format="PPM")
            canvas.itemconfig(item, image=self._photo)
            cost = (time.perf_counter() - now) * 1000.0
            root.after(int(max(1000.0 / FPS, min(66.6, cost + 2))), tick)

        tick()
        root.mainloop()


# ---------------------------------------------------------------- 预览
def preview(out_dir, fps=12, seconds=17.0, start=None, end=None,
            width=CANVAS_W, height=CANVAS_H, click_gate=False, click_yes=None):
    """按固定时刻表模拟拖拽并导帧；音效时间轴打到 stdout。"""
    global _MUTE, _VT
    os.makedirs(out_dir, exist_ok=True)
    app = App(width, height)
    g = app.game
    _MUTE = True
    # (碎片编号, 开始拖, 松手) —— 只用于预览；真窗口里完全由玩家鼠标驱动
    plan = [(1, 1.2, 2.6), (6, 4.6, 6.2), (5, 6.8, 8.2), (4, 8.6, 10.2),
            (2, 10.6, 11.8), (3, 12.0, 13.0)]
    last_release = plan[-1][2]
    gate_click_t = last_release + 3.65

    def piece_center_scr(idx):
        p = g.pieces[idx]
        lx, ly = glcore.xform(p.matrix(), p.node.w * 0.5, p.node.h * 0.5)
        return g.logical_to_visible_px(lx, ly)

    def target_center_scr(idx):
        p = g.pieces[idx]
        tg = p.target_node
        lx, ly = glcore.xform(tg.m, tg.w * 0.5, tg.h * 0.5)
        return g.logical_to_visible_px(lx, ly)

    def gate_center_scr():
        ng = g.r.by_path[g.FINAL_GATE_PATH]
        lx, ly = glcore.xform(ng.m, ng.w * 0.5, ng.h * 0.5)
        return g.logical_to_visible_px(lx, ly)

    f0 = 0 if start is None else max(0, int(round(start * fps)))
    f1 = int(round((seconds if end is None else min(seconds, end)) * fps))
    dragging = None
    gate_clicked = False
    yes_clicked = False
    for f in range(f1):
        now = f / fps
        _VT = now
        for idx, t0, t1 in plan:
            if t0 <= now < t1:
                sx, sy = piece_center_scr(idx)
                tx, ty = target_center_scr(idx)
                u = (now - t0) / max(1e-6, t1 - t0)
                # 前慢后快（只影响预览里鼠标轨迹）
                k = min(1.0, u * u * 1.05)
                mx, my = sx + (tx - sx) * k, sy + (ty - sy) * k
                if dragging != idx:
                    app.on_down(sx, sy)
                    dragging = idx
                app.on_move(mx, my)
            elif dragging == idx and now >= t1:
                tx, ty = target_center_scr(idx)
                app.on_move(tx, ty)
                app.on_up(tx, ty)
                dragging = None
        if click_gate and (not gate_clicked) and now >= gate_click_t and app.mode == "puzzle":
            gx, gy = gate_center_scr()
            app.on_down(gx, gy)
            app.on_up(gx, gy)
            gate_clicked = True
        # 可选：弹窗打开 2.5s 按钮可点后，自动点「是」
        if (click_yes is not None and not yes_clicked and now >= click_yes
                and g.popup.state == "show" and g.popup.window_blocks):
            yn = g.popup.yes_node
            yx, yy = glcore.xform(yn.m, yn.w * 0.5, yn.h * 0.5)
            ysx, ysy = g.logical_to_visible_px(yx, yy)
            app.on_move(ysx, ysy)
            app.on_down(ysx, ysy)
            app.on_up(ysx, ysy)
            yes_clicked = True
        app.update(1.0 / fps)
        if f >= f0:
            app.render_image().save(os.path.join(out_dir, f"f{f:05d}.png"))
    print("帧数", f1)
    for name, t in g.cues:
        print("CUE %.3f %s" % (t, name))
    for c in _CUES:
        print("AUDIO %.3f %s %s" % (c[0], c[1], "loop" if c[2] else ""))
    import json as _json
    with open(os.path.join(out_dir, "cues.json"), "w", encoding="utf-8") as _f:
        _json.dump({"game_cues": [[float(t), n] for n, t in g.cues],
                    "audio_cues": [[float(c[0]), c[1], bool(c[2])] for c in _CUES]},
                   _f, ensure_ascii=False, indent=1)


# ---------------------------------------------------------------- 自测
def selftest():
    g = PuzzleGame(640, 288)
    log = []
    ok = True

    def check(name, cond, extra=""):
        nonlocal ok
        ok = ok and bool(cond)
        log.append(("PASS" if cond else "FAIL") + "  " + name + ("  " + extra if extra else ""))

    # 0. 门完成阶段 shader 的流动向量必须是真值 vec3，不能被当 vec4 上传失败变成全 0
    _pr = g.r.program(36)
    g.r.bind_material(_pr, 3, start_unit=1)
    _nd = tuple(round(float(x), 3) for x in _pr["_NormalMoveDir"].value)
    _td = tuple(round(float(x), 3) for x in _pr["_TransMoveDir"].value)
    check("DoorFinished 流动方向真值", _nd == (0.5, 0.5, 0.0) and _td == (-0.5, -0.5, 0.0),
          f"n={_nd} t={_td}")
    _pg = g.r.program(40)
    g.r.bind_material(_pg, 4, start_unit=1)
    _gnd = tuple(round(float(x), 3) for x in _pg["_NormalMoveDir"].value)
    _gtd = tuple(round(float(x), 3) for x in _pg["_TransMoveDir"].value)
    check("GateHL 流动方向真值", _gnd == (0.5, 0.5, 0.0) and _gtd == (-0.5, -0.5, 0.0),
          f"n={_gnd} t={_gtd}")
    _uvn = tuple(round(float(x), 4) for x in g.r.sprite_uv(50))
    _uvy = tuple(round(float(x), 4) for x in g.r.sprite_uv(51))
    check("按钮 L/R 精灵子矩形", _uvn == (0.0, 0.0, 0.5, 1.0) and _uvy == (0.5, 0.0, 1.0, 1.0),
          f"L={_uvn} R={_uvy}")

    def scr(lx, ly):
        # 模拟玩家点“肉眼看到的位置”：先经镜头畸变正向映射到输出屏幕，
        # 再交给 pointer_down 走原版 ScreenToSource 反算，坐标应回到 (lx,ly)。
        return g.logical_to_visible_px(lx, ly)

    # 0.1 镜头畸变射线补偿（LensDistortionGraphicRaycaster.ScreenToSource）
    from hate_truth.game import (lens_output_to_source_px, lens_source_to_output_px)
    _sx, _sy = lens_output_to_source_px(128.0, 288.0, 1280, 576)
    check("屏幕左/右 10% 处反畸变约 40.5px", abs((_sx - 128.0) - 40.52) < 0.2,
          f"shift={_sx - 128.0:.2f}")
    _rt = lens_source_to_output_px(320.0, 144.0, 1280, 576)
    _back = lens_output_to_source_px(_rt[0], _rt[1], 1280, 576)
    check("畸变坐标正反算往返一致", abs(_back[0] - 320.0) < 1e-3 and abs(_back[1] - 144.0) < 1e-3)

    def piece_center(idx):
        p = g.pieces[idx]
        lx, ly = glcore.xform(p.matrix(), p.node.w * 0.5, p.node.h * 0.5)
        return scr(lx, ly)

    def target_center(idx):
        p = g.pieces[idx]
        tg = p.target_node
        lx, ly = glcore.xform(tg.m, tg.w * 0.5, tg.h * 0.5)
        return scr(lx, ly)

    # 1. 放错位置：拖出去松手 → state=2 弹回初始位置
    p1 = g.pieces[1]
    cx, cy = piece_center(1)
    g.pointer_down(cx, cy)
    g.pointer_move(cx + 140, cy - 90)
    g.pointer_up(cx + 140, cy - 90)
    for _ in range(40):
        g.update(1 / 60)
    check("放错不吸附", p1.state == 0 and not p1.completed())
    check("放错弹回原位", abs(p1.ap[0] - p1.initial_pos[0]) < 0.5
          and abs(p1.ap[1] - p1.initial_pos[1]) < 0.5)

    # 2. 逐块拖到槽位
    for i in range(1, 7):
        if i == 1:
            p = g.pieces[1]
            # 第 1 块刚才已经弹回，直接重拖
        cx, cy = piece_center(i)
        tx, ty = target_center(i)
        g.pointer_down(cx, cy)
        for k in range(1, 11):
            g.pointer_move(cx + (tx - cx) * k / 10.0, cy + (ty - cy) * k / 10.0)
        g.pointer_up(tx, ty)
        for _ in range(20):
            g.update(1 / 60)
        p = g.pieces[i]
        check(f"第{i}块吸附", p.completed())
        check(f"第{i}块位置对齐",
              abs(p.ap[0] - p.target_ap[0]) < 0.5 and abs(p.ap[1] - p.target_ap[1]) < 0.5)
        if i < 6:
            # 没拼完时点门不该有反应
            ng = g.r.by_path[g.FINAL_GATE_PATH]
            gx, gy = glcore.xform(ng.m, ng.w * 0.5, ng.h * 0.5)
            n0 = len(g.cues)
            g.pointer_down(*scr(gx, gy))
            check(f"第{i}块后点门无效", len(g.cues) == n0)

    check("六块齐进入完成阶段", g.phase == "complete")
    check("播最后一块/环境音", any(c[0] == "place_last" for c in g.cues)
          and any(c[0] == "complete_ambient" for c in g.cues))
    for _ in range(int(3.8 * 60)):
        g.update(1 / 60)
    check("3.5 秒后门可点", g.final_blocks)
    check("Final 层淡入完成", abs(g.final_alpha - 1.0) < 1e-4)
    check("后处理过渡完成", abs(g.glitch_brightness - 1.0) < 1e-3
          and abs(g.vig_radius - 0.35) < 1e-3 and g.bloom_brightness < 1e-3)
    ng = g.r.by_path[g.FINAL_GATE_PATH]
    gx, gy = glcore.xform(ng.m, ng.w * 0.5, ng.h * 0.5)
    g.pointer_down(*scr(gx, gy))
    check("点门发 gate_click", any(c[0] == "gate_click" for c in g.cues))
    pop = g.popup
    check("点门后弹窗开始显示", pop.visible and pop.state == "show")
    # PopupShow 真值曲线：BG 0..0.5s，Window 1..1.5s，ButtonBGLine 2..2.5s
    for _ in range(31):
        g.update(1 / 60)
    check("PopupShow 0.5s：BG alpha 到 1", abs(pop.bg_alpha - 1.0) < 0.02, f"bg={pop.bg_alpha:.3f}")
    check("PopupShow 0.5s：Window 仍为 0", abs(pop.win_alpha) < 0.02, f"win={pop.win_alpha:.3f}")
    for _ in range(60):
        g.update(1 / 60)
    check("PopupShow 1.5s：Window alpha 到 1", abs(pop.win_alpha - 1.0) < 0.02, f"win={pop.win_alpha:.3f}")
    check("PopupShow 1.5s：按钮线仍为 0", abs(pop.line_alpha) < 0.02, f"line={pop.line_alpha:.3f}")
    check("PopupShow 1.5s：按钮尚不可点", not pop.window_blocks)
    for _ in range(60):
        g.update(1 / 60)
    check("PopupShow 2.5s：按钮线到 1", abs(pop.line_alpha - 1.0) < 0.02, f"line={pop.line_alpha:.3f}")
    check("PopupShow 2.5s：按钮可点", pop.window_blocks)
    # Selectable ColorTint fadeDuration=0.1s：highlighted/pressed 从当前色线性过渡
    def btn_center(node):
        lx, ly = glcore.xform(node.m, node.w * 0.5, node.h * 0.5)
        return lx, ly
    nx, ny = btn_center(pop.no_node)
    pop.handle_move(nx, ny)
    check("鼠标移上按钮 → 目标 highlighted", abs(pop._btn["no"]["to"][0] - 0.960784) < 1e-4)
    for _ in range(3):
        g.update(1 / 60)
    mid = pop._btn["no"]["cur"][0]
    check("ColorTint 0.1s 中途在线性过渡", 0.960784 < mid < 1.0, f"mid={mid:.4f}")
    for _ in range(5):
        g.update(1 / 60)
    check("ColorTint 0.1s 到达 highlighted", abs(pop._btn["no"]["cur"][0] - 0.960784) < 1e-4)
    pop.handle_down(nx, ny)
    for _ in range(4):
        g.update(1 / 60)
    midp = pop._btn["no"]["cur"][0]
    check("ColorTint 按下中途过渡", 0.784314 < midp < 0.960784, f"midp={midp:.4f}")
    for _ in range(4):
        g.update(1 / 60)
    check("ColorTint 到 pressed", abs(pop._btn["no"]["cur"][0] - 0.784314) < 1e-4)
    pop.handle_move(-100.0, -100.0)
    pop.handle_up(-100.0, -100.0)
    for _ in range(8):
        g.update(1 / 60)
    check("移出松手不触发关闭/确认", pop.state == "show" and not pop.confirmed)
    check("ColorTint 回到 normal", abs(pop._btn["no"]["cur"][0] - 1.0) < 1e-4)
    # 点「否」：0.25s 淡出，关完不锁死；再点门可以重新弹
    pop.handle_down(nx, ny)
    pop.handle_up(nx, ny)
    check("点 No 进入 closing", pop.state == "closing")
    for _ in range(17):
        g.update(1 / 60)
    check("0.25s 后弹窗关闭且门恢复可点", (not pop.visible) and g.phase == "complete"
          and g.final_blocks)
    g.pointer_down(*scr(gx, gy))
    g.pointer_up(*scr(gx, gy))
    check("取消后重点门可重新打开", pop.visible and pop.state == "show")
    pop.handle_move(nx, ny)   # 直接给逻辑坐标，不走 _to_logical
    for _ in range(31 + 60 + 60 + 8):
        g.update(1 / 60)
    check("重点门后按钮可再次就绪", pop.window_blocks and pop.line_alpha > 0.98)
    check("取消关闭再重开无残留暂停态", not pop.confirmed and g.phase == "popup")
    # TrueShadow 真值参数：Title 26 -> iter3/radius2.0175；Content 12 -> iter2/radius2.0485
    from hate_truth.popup import Popup as _Popup
    it_t, rad_t = _Popup._ts_params(26)
    it_c, rad_c = _Popup._ts_params(12)
    check("TrueShadow Title 参数(iter3,r≈2.0175)", it_t == 3 and abs(rad_t - 2.0175) < 0.002,
          f"it={it_t},r={rad_t:.4f}")
    check("TrueShadow Content 参数(iter2,r≈2.0485)", it_c == 2 and abs(rad_c - 2.0485) < 0.002,
          f"it={it_c},r={rad_c:.4f}")
    # 点「是」：确认 → 3.3s 离场 + hateParticles.Play()
    yx, yy = btn_center(pop.yes_node)
    pop.handle_move(yx, yy)
    for _ in range(8):
        g.update(1 / 60)
    check("悬停 Yes 到达 highlighted", abs(pop._btn["yes"]["cur"][0] - 0.960784) < 1e-3)
    pop.handle_down(yx, yy)
    pop.handle_up(yx, yy)
    check("点 Yes 进入 leaving", pop.state == "leaving" and pop.confirmed)
    check("确认瞬间 hateParticles.Play()", g.hate_particles.active)
    for _ in range(12):
        g.update(1 / 60)
    check("离场 0.2s 内文字尚未开始整段乱码替换", pop.replace_delay > 0 or len(pop.scrambles) == 0)
    for _ in range(48):
        g.update(1 / 60)
    check("离场 1.0s：粒子已发射并持续增加", g.hate_particles.active and len(g.hate_particles.particles) > 5,
          f"n={len(g.hate_particles.particles)}")
    check("离场 1.0s：文字替换已启动", len(pop.scrambles) > 0)
    _cols = [tuple(p[4:7]) for p in g.hate_particles.particles]
    _chans = set(p[3] for p in g.hate_particles.particles)
    _red_ok = (all(c[0] >= c[1] >= c[2] for c in _cols)
               and _chans == {0, 1, 2, 3}
               and any(p[3] == 3 and p[4] > 0.7 for p in g.hate_particles.particles)
               and any(p[3] == 2 and p[4] > 0.2 for p in g.hate_particles.particles))
    check("离场粒子沿白→黑渐变随机插值：红基色且四通道混发", _red_ok,
          "r=%.3f g=%.3f b=%.3f chans=%s" % (_cols[-1] + (sorted(_chans),)))
    # 粒子必须落在 Box 形状 m_Scale=(50.3,13) 的半个范围内（世界坐标）
    hx, hy = 50.3 / 2.0 + 1e-3, 13.0 / 2.0 + 1e-3
    inside = all(abs(p[0]) <= hx and abs(p[1]) <= hy for p in g.hate_particles.particles)
    check("粒子位置在 Box(50.3×13) 内", inside)
    for _ in range(int(2.5 * 60)):
        g.update(1 / 60)
    check("离场 3.3s：弹窗完成并退出", pop.done and g.done)
    check("离场终点 levels_out_white=0", abs(pop.levels_out_white) < 1e-6)
    check("离场 3.3s：粒子数达千级", len(g.hate_particles.particles) > 1000,
          f"n={len(g.hate_particles.particles)}")
    _late_chans = set(p[3] for p in g.hate_particles.particles)
    _late_bright = [p[4] for p in g.hate_particles.particles if p[3] == 3]
    check("RandomColor 插值覆盖 4 通道且 A 通道亮度有梯度(0.625~1)",
          _late_chans == {0, 1, 2, 3} and bool(_late_bright)
          and min(_late_bright) >= 0.624 and max(_late_bright) <= 1.0,
          f"chans={sorted(_late_chans)} A_range=({min(_late_bright):.3f},{max(_late_bright):.3f})")
    print("\n".join(log))
    print("\n结果：" + ("全部通过" if ok else "有失败项"))
    return 0 if ok else 1


_song_launched = False
_song_proc = None
_quit_requested = False
_song_ready_marker = None
HANDOFF_TIMEOUT = 8.0   # 最多拿黑帧挡这么久；等子进程把壁纸/音乐/滤镜都起好再撤


def _song_ready():
    p = _song_ready_marker
    return bool(p and os.path.exists(p))


def _clear_song_ready_marker():
    global _song_ready_marker
    p = _song_ready_marker
    _song_ready_marker = None
    if p:
        try:
            os.remove(p)
        except OSError:
            pass


def launch_song():
    """把真值拼图收尾接给卡点弹窗主程序 popup。只接一次。"""
    global _song_launched, _song_proc, _song_ready_marker
    if _song_launched or _quit_requested:
        return
    import subprocess
    import tempfile
    frozen = getattr(sys, "frozen", False)
    if frozen:
        # 单文件 exe：拉自己进 --song 模式，资源都在自己这个包里面
        cmd = [sys.executable, "--song"]
        cwd = os.path.dirname(sys.executable)
    else:
        entry = os.path.join(HERE, "popup.py")
        if not os.path.exists(entry):
            print("没找到 popup.py，拼图就停在这了")
            return
        cmd = [sys.executable, entry]
        cwd = HERE
    try:
        stop_se()   # 交接前先把拼图这边还挂着的 MCI 音轨收干净
    except Exception:
        pass
    # 子进程把音乐/壁纸/滤镜都起好后写这个标记，黑帧等它，不靠固定秒数猜
    mk = os.path.join(tempfile.gettempdir(), "hate_song_ready_%d.flag" % os.getpid())
    try:
        os.remove(mk)
    except OSError:
        pass
    _song_ready_marker = mk
    env = os.environ.copy()
    env["HATE_SONG_READY"] = mk
    try:
        _song_proc = subprocess.Popen(cmd, cwd=cwd, env=env)
        _song_launched = True
    except Exception as e:
        _clear_song_ready_marker()
        print("popup 起不来：%s" % e)


def main(argv):
    if "--song" in argv:
        # 打包后由主 exe 用 --song 拉起自己；源码模式也能单独跑这一段
        import popup as song_program
        try:
            song_program.main()
        except KeyboardInterrupt:
            song_program.quit_everything()
        return 0
    if "--selftest" in argv:
        return selftest()
    if "--preview" in argv:
        i = argv.index("--preview")
        out = argv[i + 1] if len(argv) > i + 1 else "preview_frames"
        fps = 12.0
        if "--fps" in argv:
            fps = float(argv[argv.index("--fps") + 1])
        secs = 17.0
        if "--seconds" in argv:
            secs = float(argv[argv.index("--seconds") + 1])
        st_ = en_ = None
        if "--start" in argv:
            st_ = float(argv[argv.index("--start") + 1])
        if "--end" in argv:
            en_ = float(argv[argv.index("--end") + 1])
        click_yes = None
        if "--click-yes" in argv:
            click_yes = float(argv[argv.index("--click-yes") + 1])
        preview(out, fps=fps, seconds=secs, start=st_, end=en_,
                click_gate=("--click-gate" in argv), click_yes=click_yes)
        return 0
    app = App()
    try:
        if sys.platform == "win32":
            Win32Shell(app).run()
        else:
            TkShell(app).run()
    finally:
        stop_se()
    if "--no-song" not in argv and not _quit_requested:
        launch_song()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

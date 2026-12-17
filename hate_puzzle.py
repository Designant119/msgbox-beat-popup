# -*- coding: utf-8 -*-
"""ハテ Chapter9「拼图解锁」入口 —— 真值复刻版。

画面、动画、交互全部来自 hate_truth（level35 + IL2CPP 反汇编还原）：
  hate_truth/glcore.py  场景节点 + 5 个原版 shader 的 GL 渲染
  hate_truth/post.py    后处理链（GlitchDog / Bloom / LensDistortion / Vignette / Levels）
  hate_truth/game.py    拖拽 / 吸附 / 弹回 / ShowCharacter / 落位闪光 / 完成过渡

本文件只负责：窗口呈现、鼠标输入、音效、--preview 导帧、--selftest 自测。
点门后的弹窗/故障段暂由 hate_puzzle_legacy 里的旧流程接上（其后处理仍待按真值重写）。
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

HERE = os.path.dirname(os.path.abspath(__file__))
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
    a = _audio()
    if name is None:
        a.stop_all()
    else:
        a.stop(name)


# ---------------------------------------------------------------- 应用层
class App:
    """把真值状态机、音效、弹窗交接绑在一起。输入坐标都是窗口像素（左上原点）。"""

    def __init__(self, width=CANVAS_W, height=CANVAS_H):
        self.width, self.height = width, height
        self.game = PuzzleGame(width, height)
        self.mode = "puzzle"        # puzzle / popup / done
        self.done = False
        self._cue_i = 0
        self._lg = None
        self._lst = None

    # ---- 音效 cue
    def _drain_cues(self):
        g = self.game
        while self._cue_i < len(g.cues):
            name, _t = g.cues[self._cue_i]
            self._cue_i += 1
            if name == "select":
                play_se(SE_SELECT)
            elif name == "place":
                play_se(SE_PLACE)
            elif name == "place_last":
                play_se(SE_LAST)
            elif name == "complete_ambient":
                play_se(SE_AMBIENT, loop=True)
            elif name == "gate_click":
                self._open_popup()

    def _open_popup(self):
        # 弹窗/故障段先沿用旧流程接上（弹窗不在 level35 场景里，是运行时实例化的预制体）
        import hate_puzzle_legacy as lg
        st = lg.State(lg.Assets())
        st.phase = "play"
        st.gate_ready = True
        st.auto_fired = True
        st.open_popup()
        self._lg, self._lst = lg, st
        self.mode = "popup"

    def update(self, dt):
        if self.mode == "puzzle":
            self.game.update(dt)
            self._drain_cues()
        elif self.mode == "popup":
            self._lst.update(dt)
            if self._lst.phase == "play":
                # 弹窗点「否」关掉，回到真值拼图画面
                self.mode = "puzzle"
                self._lg = self._lst = None
            elif self._lst.phase == "done":
                self.mode = "done"
                self.done = True

    def render_image(self):
        if self.mode == "popup":
            img = self._lg.render(self._lst, time.time() - self._lst.t0)
            return img.convert("RGBA")
        raw = self.game.render()
        a = (np.clip(raw[..., :4], 0.0, 1.0) * 255.0 + 0.5).astype(np.uint8)
        return Image.fromarray(a, "RGBA")

    # ---- 输入
    def on_down(self, px, py):
        if self.mode == "popup":
            self._lst.on_down(*self._lg.to_unity(px, py))
        elif self.mode == "puzzle":
            self.game.pointer_down(px, py)

    def on_move(self, px, py):
        if self.mode == "popup":
            self._lst.on_move(*self._lg.to_unity(px, py))
        elif self.mode == "puzzle":
            self.game.pointer_move(px, py)

    def on_up(self, px, py):
        if self.mode == "popup":
            self._lst.on_up(*self._lg.to_unity(px, py))
            if self._lst.phase == "play":
                self.mode = "puzzle"
                self._lg = self._lst = None
        elif self.mode == "puzzle":
            self.game.pointer_up(px, py)


# ---------------------------------------------------------------- 窗口（Win32）
class Win32Shell:
    WS_POPUP = 0x80000000
    WS_EX_LAYERED, WS_EX_TOOLWINDOW, WS_EX_TOPMOST = 0x00080000, 0x00000080, 0x00000008
    ULW_ALPHA, BI_RGB, DIB_RGB_COLORS = 2, 0, 0
    WM_DESTROY, WM_MOUSEMOVE, WM_LBUTTONDOWN, WM_LBUTTONUP = 0x0002, 0x0200, 0x0201, 0x0202
    WM_KEYDOWN, WM_TIMER = 0x0100, 0x0113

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

    def _proto(self):
        u, g, k = self.u, self.g, self.k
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
            elif msg == self.WM_TIMER:
                now = time.perf_counter()
                dt = min(0.1, now - self._last)
                self._last = now
                app.update(dt)
                self._present(app.render_image())
                if app.done:
                    self.u.DestroyWindow(hwnd)
                    return 0
                cost = (time.perf_counter() - now) * 1000.0
                want = int(max(1000.0 / FPS, min(66.6, cost + 2)))
                if abs(want - self._interval) >= 3:
                    self._interval = want
                    self.u.KillTimer(hwnd, 1)
                    self.u.SetTimer(hwnd, 1, want, None)
            elif msg == self.WM_DESTROY:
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
            width=CANVAS_W, height=CANVAS_H, click_gate=False):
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
        return lx * g.scale, g.h - ly * g.scale

    def target_center_scr(idx):
        p = g.pieces[idx]
        tg = p.target_node
        lx, ly = glcore.xform(tg.m, tg.w * 0.5, tg.h * 0.5)
        return lx * g.scale, g.h - ly * g.scale

    def gate_center_scr():
        ng = g.r.by_path[g.FINAL_GATE_PATH]
        lx, ly = glcore.xform(ng.m, ng.w * 0.5, ng.h * 0.5)
        return lx * g.scale, g.h - ly * g.scale

    f0 = 0 if start is None else max(0, int(round(start * fps)))
    f1 = int(round((seconds if end is None else min(seconds, end)) * fps))
    dragging = None
    gate_clicked = False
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
        app.update(1.0 / fps)
        if f >= f0:
            app.render_image().save(os.path.join(out_dir, f"f{f:05d}.png"))
    print("帧数", f1)
    for name, t in g.cues:
        print("CUE %.3f %s" % (t, name))
    for c in _CUES:
        print("AUDIO %.3f %s %s" % (c[0], c[1], "loop" if c[2] else ""))


# ---------------------------------------------------------------- 自测
def selftest():
    g = PuzzleGame(640, 288)
    log = []
    ok = True

    def check(name, cond, extra=""):
        nonlocal ok
        ok = ok and bool(cond)
        log.append(("PASS" if cond else "FAIL") + "  " + name + ("  " + extra if extra else ""))

    def scr(lx, ly):
        return lx * g.scale, g.h - ly * g.scale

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
    print("\n".join(log))
    print("\n结果：" + ("全部通过" if ok else "有失败项"))
    return 0 if ok else 1


def launch_song():
    import subprocess
    here = HERE
    entry = os.path.join(here, "popup.py")
    if not os.path.exists(entry):
        print("没找到 popup.py，拼图就停在这了")
        return
    subprocess.Popen([sys.executable, entry], cwd=here)


def main(argv):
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
        preview(out, fps=fps, seconds=secs, start=st_, end=en_,
                click_gate=("--click-gate" in argv))
        return 0
    app = App()
    try:
        if sys.platform == "win32":
            Win32Shell(app).run()
        else:
            TkShell(app).run()
    finally:
        stop_se()
    if "--no-song" not in argv:
        launch_song()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

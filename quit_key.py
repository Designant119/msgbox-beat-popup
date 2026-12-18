# -*- coding: utf-8 -*-
"""全局退出热键字符串解析（popup.py 和 hate_puzzle.py 共用）。

写法像 "Ctrl+Alt+Q"、"Ctrl+Shift+Esc"、"Alt+F4" 这种；支持 Ctrl/Alt/Shift/Win、
A-Z、0-9、F1-F24、Esc/Space/Enter/Tab/Backspace/Delete/Home/End/PageUp/PageDown。
返回 (modifiers, vk) 或 None。
"""
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000

_MODS = {"ctrl": MOD_CONTROL, "control": MOD_CONTROL,
         "alt": MOD_ALT, "shift": MOD_SHIFT,
         "win": MOD_WIN, "windows": MOD_WIN}
_KEYS = {"esc": 0x1B, "escape": 0x1B, "space": 0x20, "enter": 0x0D, "return": 0x0D,
         "tab": 0x09, "backspace": 0x08, "delete": 0x2E, "del": 0x2E,
         "home": 0x24, "end": 0x23, "pageup": 0x21, "pagedown": 0x22,
         "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27}


def parse_hotkey(spec):
    s = (spec or "").strip().replace("＋", "+").replace(" ", "")
    if not s:
        return None
    mods = 0
    vk = None
    for part in s.split("+"):
        p = part.strip().lower()
        if not p:
            continue
        if p in _MODS:
            mods |= _MODS[p]
        elif p in _KEYS:
            vk = _KEYS[p]
        elif len(p) == 1 and p.isalpha():
            vk = ord(p.upper())
        elif len(p) == 1 and p.isdigit():
            vk = ord(p)
        elif p[0] == "f" and p[1:].isdigit() and 1 <= int(p[1:]) <= 24:
            vk = 0x70 + int(p[1:]) - 1
        else:
            return None
    if vk is None:
        return None
    return mods, vk

"""Coarse Windows activity events. No input contents or window titles."""
from __future__ import annotations

import ctypes
from ctypes import wintypes as w
import hashlib
import sys

from app.proactive import Opportunity


def idle_seconds():
    class LastInput(ctypes.Structure):
        _fields_ = [("size", w.UINT), ("tick", w.DWORD)]

    user = ctypes.windll.user32
    user.OpenInputDesktop.restype = w.HANDLE
    desktop = user.OpenInputDesktop(0, False, 0x0100)
    if not desktop:
        return None
    user.CloseDesktop(w.HANDLE(desktop))
    info = LastInput(ctypes.sizeof(LastInput), 0)
    if user.GetLastInputInfo(ctypes.byref(info)):
        return ((ctypes.windll.kernel32.GetTickCount() - info.tick) & 0xffffffff) / 1000
    return None


def running(names):
    """Keep only exact matches from a transient Windows process snapshot."""
    class Entry(ctypes.Structure):
        _fields_ = [("size", w.DWORD), ("usage", w.DWORD), ("pid", w.DWORD),
                    ("heap", ctypes.c_size_t), ("module", w.DWORD), ("threads", w.DWORD),
                    ("parent", w.DWORD), ("priority", w.LONG), ("flags", w.DWORD),
                    ("name", w.WCHAR * 260)]

    kernel = ctypes.windll.kernel32
    kernel.CreateToolhelp32Snapshot.restype = w.HANDLE
    handle = kernel.CreateToolhelp32Snapshot(2, 0)
    if handle == w.HANDLE(-1).value:
        raise OSError("Process snapshot unavailable")
    found = set()
    try:
        entry = Entry()
        entry.size = ctypes.sizeof(entry)
        if not kernel.Process32FirstW(w.HANDLE(handle), ctypes.byref(entry)):
            raise OSError("Process enumeration unavailable")
        while True:
            if entry.name.casefold() in names:
                found.add(entry.name.casefold())
            if not kernel.Process32NextW(w.HANDLE(handle), ctypes.byref(entry)):
                if kernel.GetLastError() != 18:
                    raise OSError("Incomplete process snapshot")
                return found
    finally:
        kernel.CloseHandle(w.HANDLE(handle))


class ActivityTriggers:
    def __init__(self):
        self.reset()

    def reset(self):
        self.last = self.returned = None
        self.away = self.idle = False
        self.stable = {}
        self.pending = {}

    def sample(self, now, seconds, watched, active, cfg):
        if self.last is None or not 0 <= now - self.last <= 30:
            self.reset()
        self.last = now
        if seconds is None or seconds >= 300:
            self.away = seconds is not None and seconds >= 300
            self.returned = None
            self.idle = True
            self.stable.clear()
            self.pending.clear()
            return []
        events = []
        if self.away:
            self.away = False
            self.returned = now
        if self.returned is not None and now - self.returned >= 15:
            if cfg.greetings and seconds < 60:
                events.append("return")
            self.returned = None
        if seconds < 30:
            self.idle = False
        if seconds >= 120 and not self.idle:
            self.idle = True
            if cfg.idle:
                events.append("idle")
        for name in set(self.stable) - set(watched):
            self.stable.pop(name)
            self.pending.pop(name, None)
        for name, trigger in watched.items():
            present = name in active
            old = self.stable.setdefault(name, present)
            if old == present:
                self.pending.pop(name, None)
            elif now - self.pending.setdefault(name, now) >= 10:
                self.stable[name] = present
                self.pending.pop(name)
                digest = hashlib.sha256(name.encode()).hexdigest()[:16]
                events.append(f"{trigger}:{digest}:{'start' if present else 'end'}")
        return [Opportunity(key, key.split(':')[0], now, now + 90) for key in events]

    def poll(self, now, cfg):
        if sys.platform != "win32" or cfg.enabled is not True:
            self.reset()
            return []
        watched = {}
        for allowed, names, kind in ((cfg.applications, cfg.application_names, "application"),
                                     (cfg.games, cfg.game_names, "game")):
            if allowed is True:
                watched.update({name.casefold(): kind for name in names})
        if not (cfg.greetings or cfg.idle or watched):
            self.reset()
            return []
        try:
            seconds = idle_seconds()
            active = running(watched) if watched and seconds is not None and seconds < 300 else set()
            return self.sample(now, seconds, watched, active, cfg)
        except (OSError, AttributeError):
            self.reset()
            return []

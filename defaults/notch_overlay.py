#!/usr/bin/env python3
"""
Deck Notch - overlay process.

Runs with the system python3 (not Decky's bundled interpreter). Opens an ARGB X11
window on gamescope's Xwayland, marks it GAMESCOPE_EXTERNAL_OVERLAY (the same
mechanism mangoapp / MangoHud uses) and draws the notch with cairo via ctypes.

Settings arrive as JSON lines on stdin (one full settings object per line).
No third-party Python packages are needed: only libX11, libXext (optional) and libcairo.
"""
import ctypes
import ctypes.util
import glob
import json
import math
import os
import sys
import threading
import time
from collections import deque

# --------------------------------------------------------------------------- settings

DEFAULTS = {
    "enabled": True,
    "opacity": 80,            # 0..100 background opacity
    "radius": 18,             # corner radius in px (clamped to half the height)
    "scale": 100,             # 60..160 %
    "offset_y": 8,            # distance from top edge, px
    "position": "center",     # left | center | right
    "bg_color": "#0b0f17",
    "text_color": "#ffffff",
    "accent_color": "#1a9fff",
    "multicolor": True,       # per-section label colours like the reference design
    "show_fps": True,
    "show_fg": True,
    "fg_multiplier": 0,       # 0 = auto (lsfg-vk), 1 = off, 2/3/4 = frame generation factor
    "show_tdp": True,
    "show_tdp_cap": False,
    "show_battery": True,
    "show_battery_time": True,
    "show_clock": True,
    "clock_24h": True,
    "show_in_system": True,   # False -> only while a game is running
    "in_game": False,         # runtime flag from the plugin frontend, not persisted
}

settings = dict(DEFAULTS)
settings_lock = threading.Lock()
dirty = threading.Event()


def log(*a):
    print("[notch]", *a, file=sys.stderr, flush=True)


def stdin_reader():
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            data = json.loads(line)
        except ValueError:
            continue
        with settings_lock:
            settings.update({k: v for k, v in data.items() if k in DEFAULTS})
        dirty.set()
    # Parent went away -> quit.
    os._exit(0)


# --------------------------------------------------------------------------- FPS (gamescope -> mangoapp queue)

libc = ctypes.CDLL(ctypes.util.find_library("c") or "libc.so.6", use_errno=True)
libc.ftok.argtypes = [ctypes.c_char_p, ctypes.c_int]
libc.ftok.restype = ctypes.c_int
libc.msgget.argtypes = [ctypes.c_int, ctypes.c_int]
libc.msgget.restype = ctypes.c_int
libc.msgrcv.argtypes = [ctypes.c_int, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_long, ctypes.c_int]
libc.msgrcv.restype = ctypes.c_ssize_t

MSG_NOERROR = 0o10000
LEGACY_MSG_TYPE = 1   # k_uMangoappLegacyMsgType in gamescope
NO_VALUE = 0xFFFFFFFFFFFFFFFF


class FpsState:
    def __init__(self):
        self.lock = threading.Lock()
        self.samples = deque()   # (monotonic_ts, frametime_ns)
        self.fsr = False
        self.pid = 0

    def add(self, ft_ns, fsr, pid):
        now = time.monotonic()
        with self.lock:
            self.samples.append((now, ft_ns))
            self.fsr = fsr
            self.pid = pid
            while self.samples and now - self.samples[0][0] > 1.0:
                self.samples.popleft()

    def fps(self):
        now = time.monotonic()
        with self.lock:
            recent = [ft for ts, ft in self.samples if now - ts <= 1.0]
            fsr = self.fsr
        if not recent:
            return None, False
        # Average frametime -> FPS. Works even when mangoapp reads part of the
        # messages, because every message carries its own frametime.
        avg = sum(recent) / len(recent)
        return (1e9 / avg if avg > 0 else None), fsr


fps_state = FpsState()


def find_queue():
    os.chdir("/")  # gamescope calls ftok("mangoapp") relative to its cwd; normally that fails -> key -1
    keys = []
    k = libc.ftok(b"mangoapp", 65)
    keys.append(k)
    if -1 not in keys:
        keys.append(-1)
    for key in keys:
        qid = libc.msgget(key, 0)
        if qid >= 0:
            return qid
    return -1


def mangoapp_msg_types():
    """Newer gamescope gives every display its own stream and tells mangoapp via MANGOAPP_MSG_TYPE."""
    types = {LEGACY_MSG_TYPE}
    for env_path in glob.glob("/proc/[0-9]*/environ"):
        try:
            with open(env_path.replace("environ", "comm")) as f:
                if f.read().strip() != "mangoapp":
                    continue
            with open(env_path, "rb") as f:
                for kv in f.read().split(b"\0"):
                    if kv.startswith(b"MANGOAPP_MSG_TYPE="):
                        types.add(int(kv.split(b"=", 1)[1]))
        except (OSError, ValueError):
            continue
    return types


def fps_watch():
    # One blocking reader per stream; a blocked reader is needed to get a fair share next to mangoapp.
    started = set()
    while True:
        for t in mangoapp_msg_types() - started:
            log("reading mangoapp stream type", t)
            threading.Thread(target=fps_reader, args=(t,), daemon=True).start()
            started.add(t)
        time.sleep(5)


def fps_reader(msg_type):
    buf = ctypes.create_string_buffer(8 + 1024)
    while True:
        qid = find_queue()
        if qid < 0:
            time.sleep(3)
            continue
        log("mangoapp queue found, id", qid)
        while True:
            n = libc.msgrcv(qid, buf, 1024, msg_type, MSG_NOERROR)
            if n < 0:
                time.sleep(1)
                break  # queue removed or error, look it up again
            raw = buf.raw
            # packed layout: long mtype(8) | u32 version | u32 pid | u64 app_ft | u8 fsr | u8 sharp | u64 visible_ft ...
            if n < 26 or int.from_bytes(raw[8:12], "little") != 1:
                continue
            app_ft = int.from_bytes(raw[16:24], "little")
            fsr = raw[24] != 0
            if 0 < app_ft < NO_VALUE and app_ft < 2_000_000_000:
                fps_state.add(app_ft, fsr, int.from_bytes(raw[12:16], "little"))


# --------------------------------------------------------------------------- lsfg-vk (Lossless Scaling) auto-detect

class Lsfg:
    """Reads the frame-gen multiplier of the focused game from lsfg-vk's conf.toml (as written by decky-lsfg-vk)."""

    def __init__(self):
        self.pid, self.checked, self.mult = 0, 0.0, 1

    def multiplier(self, pid):
        now = time.monotonic()
        if pid != self.pid or now - self.checked > 5:
            self.pid, self.checked = pid, now
            self.mult = self._detect(pid) if pid else 1
        return self.mult

    @staticmethod
    def _detect(pid):
        try:
            with open(f"/proc/{pid}/maps") as f:
                if "lsfg-vk" not in f.read():
                    return 1  # layer not loaded -> frame generation not active
            with open(f"/proc/{pid}/environ", "rb") as f:
                env = dict(kv.split(b"=", 1) for kv in f.read().split(b"\0") if b"=" in kv)
        except OSError:
            return 1
        env = {k.decode(errors="replace"): v.decode(errors="replace") for k, v in env.items()}
        path = env.get("LSFGVK_CONFIG") or os.path.expanduser("~/.config/lsfg-vk/conf.toml")
        try:
            import tomllib
            with open(path, "rb") as f:
                profiles = tomllib.load(f).get("profile", [])
        except (OSError, ValueError, ImportError):
            return 2  # layer is active but config unreadable: lsfg-vk default
        want_name = env.get("LSFGVK_PROFILE")
        ids = {env.get(k) for k in ("SteamAppId", "SteamGameId", "STEAM_COMPAT_APP_ID")} - {None, ""}
        for p in profiles:
            if (want_name and p.get("name") == want_name) or ids & {str(a) for a in p.get("active_in", [])}:
                return max(1, int(p.get("multiplier", 2)))
        return 2


lsfg = Lsfg()


# --------------------------------------------------------------------------- battery / TDP / clock

def read(path, cast=str):
    try:
        with open(path) as f:
            return cast(f.read().strip())
    except (OSError, ValueError):
        return None


class Battery:
    def __init__(self):
        bats = sorted(glob.glob("/sys/class/power_supply/BAT*"))
        self.path = bats[0] if bats else None
        self.power_ema = None
        self.charging_last = None

    def sample(self):
        p = self.path
        if not p:
            return None
        cap = read(p + "/capacity", int)
        status = read(p + "/status") or "Unknown"
        volt = read(p + "/voltage_now", int)  # uV
        power = read(p + "/power_now", int)   # uW
        if power is None:
            cur = read(p + "/current_now", int)  # uA
            if cur is not None and volt:
                power = abs(cur) * volt / 1e6
        e_now = read(p + "/energy_now", int)
        e_full = read(p + "/energy_full", int)
        if e_now is None and volt:
            c_now = read(p + "/charge_now", int)
            c_full = read(p + "/charge_full", int)
            if c_now is not None and c_full is not None:
                e_now, e_full = c_now * volt / 1e6, c_full * volt / 1e6

        ac_online = any(read(a + "/online", int) == 1 for a in glob.glob("/sys/class/power_supply/AC*"))
        charging = status == "Charging" or (ac_online and status != "Discharging")
        if charging != self.charging_last:
            self.power_ema = None  # direction changed, restart smoothing
            self.charging_last = charging

        if power and power > 0:
            power = abs(power)
            self.power_ema = power if self.power_ema is None else self.power_ema * 0.92 + power * 0.08

        hours = None
        if self.power_ema and e_now is not None:
            if status == "Discharging":
                hours = e_now / self.power_ema
            elif status == "Charging" and e_full:
                hours = max(0.0, (e_full - e_now) / self.power_ema)
        if hours is not None and hours > 48:
            hours = None
        return {"pct": cap, "charging": charging, "full": status == "Full", "hours": hours}


class Tdp:
    def __init__(self):
        self.base = None
        for h in glob.glob("/sys/class/hwmon/hwmon*"):
            if read(h + "/name") == "amdgpu":
                self.base = h
                break
        self.ema = None
        if self.base:
            log("amdgpu hwmon:", self.base, {f: read(f"{self.base}/{f}") for f in
                ("power1_average", "power1_input", "power1_cap", "power2_cap")})
        else:
            log("amdgpu hwmon not found")

    def sample(self):
        if not self.base:
            return None, None
        uw = read(self.base + "/power1_average", int)
        if uw is None:
            uw = read(self.base + "/power1_input", int)
        cap = read(self.base + "/power1_cap", int) or read(self.base + "/power2_cap", int)
        w = uw / 1e6 if uw is not None else None
        if w is not None:
            self.ema = w if self.ema is None else self.ema * 0.6 + w * 0.4
        return self.ema, (cap / 1e6 if cap else None)


# --------------------------------------------------------------------------- X11 + cairo via ctypes

class XVisualInfo(ctypes.Structure):
    _fields_ = [("visual", ctypes.c_void_p), ("visualid", ctypes.c_ulong), ("screen", ctypes.c_int),
                ("depth", ctypes.c_int), ("c_class", ctypes.c_int), ("red_mask", ctypes.c_ulong),
                ("green_mask", ctypes.c_ulong), ("blue_mask", ctypes.c_ulong),
                ("colormap_size", ctypes.c_int), ("bits_per_rgb", ctypes.c_int)]


class XSetWindowAttributes(ctypes.Structure):
    _fields_ = [("background_pixmap", ctypes.c_ulong), ("background_pixel", ctypes.c_ulong),
                ("border_pixmap", ctypes.c_ulong), ("border_pixel", ctypes.c_ulong),
                ("bit_gravity", ctypes.c_int), ("win_gravity", ctypes.c_int),
                ("backing_store", ctypes.c_int), ("backing_planes", ctypes.c_ulong),
                ("backing_pixel", ctypes.c_ulong), ("save_under", ctypes.c_int),
                ("event_mask", ctypes.c_long), ("do_not_propagate_mask", ctypes.c_long),
                ("override_redirect", ctypes.c_int), ("colormap", ctypes.c_ulong),
                ("cursor", ctypes.c_ulong)]


class CairoTextExtents(ctypes.Structure):
    _fields_ = [(n, ctypes.c_double) for n in
                ("x_bearing", "y_bearing", "width", "height", "x_advance", "y_advance")]


def load_libs():
    x11 = ctypes.CDLL("libX11.so.6")
    cairo = ctypes.CDLL("libcairo.so.2")
    try:
        xext = ctypes.CDLL("libXext.so.6")
    except OSError:
        xext = None

    vp, ul, ci, d = ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int, ctypes.c_double
    x11.XOpenDisplay.argtypes = [ctypes.c_char_p]; x11.XOpenDisplay.restype = vp
    x11.XDefaultScreen.argtypes = [vp]; x11.XDefaultScreen.restype = ci
    x11.XRootWindow.argtypes = [vp, ci]; x11.XRootWindow.restype = ul
    x11.XDisplayWidth.argtypes = [vp, ci]; x11.XDisplayWidth.restype = ci
    x11.XDisplayHeight.argtypes = [vp, ci]; x11.XDisplayHeight.restype = ci
    x11.XMatchVisualInfo.argtypes = [vp, ci, ci, ci, ctypes.POINTER(XVisualInfo)]; x11.XMatchVisualInfo.restype = ci
    x11.XCreateColormap.argtypes = [vp, ul, vp, ci]; x11.XCreateColormap.restype = ul
    x11.XCreateWindow.argtypes = [vp, ul, ci, ci, ctypes.c_uint, ctypes.c_uint, ctypes.c_uint, ci,
                                  ctypes.c_uint, vp, ul, ctypes.POINTER(XSetWindowAttributes)]
    x11.XCreateWindow.restype = ul
    x11.XInternAtom.argtypes = [vp, ctypes.c_char_p, ci]; x11.XInternAtom.restype = ul
    x11.XChangeProperty.argtypes = [vp, ul, ul, ul, ci, ci, vp, ci]
    x11.XStoreName.argtypes = [vp, ul, ctypes.c_char_p]
    x11.XMapWindow.argtypes = [vp, ul]
    x11.XUnmapWindow.argtypes = [vp, ul]
    x11.XFlush.argtypes = [vp]
    x11.XPending.argtypes = [vp]; x11.XPending.restype = ci
    x11.XNextEvent.argtypes = [vp, vp]

    cairo.cairo_xlib_surface_create.argtypes = [vp, ul, vp, ci, ci]; cairo.cairo_xlib_surface_create.restype = vp
    cairo.cairo_create.argtypes = [vp]; cairo.cairo_create.restype = vp
    cairo.cairo_surface_flush.argtypes = [vp]
    for name, args in {
        "cairo_set_operator": [vp, ci], "cairo_paint": [vp], "cairo_fill": [vp], "cairo_stroke": [vp],
        "cairo_new_path": [vp], "cairo_close_path": [vp], "cairo_push_group": [vp],
        "cairo_pop_group_to_source": [vp], "cairo_set_source_rgba": [vp, d, d, d, d],
        "cairo_arc": [vp, d, d, d, d, d], "cairo_move_to": [vp, d, d], "cairo_line_to": [vp, d, d],
        "cairo_rectangle": [vp, d, d, d, d], "cairo_set_line_width": [vp, d],
        "cairo_select_font_face": [vp, ctypes.c_char_p, ci, ci], "cairo_set_font_size": [vp, d],
        "cairo_show_text": [vp, ctypes.c_char_p],
        "cairo_text_extents": [vp, ctypes.c_char_p, ctypes.POINTER(CairoTextExtents)],
        "cairo_reset_clip": [vp], "cairo_clip": [vp], "cairo_paint_with_alpha": [vp, d],
    }.items():
        getattr(cairo, name).argtypes = args
    if xext:
        xext.XShapeCombineRectangles.argtypes = [vp, ul, ci, ci, ci, vp, ci, ci, ci]
    return x11, cairo, xext


def candidate_displays():
    seen = []
    for dname in (os.environ.get("DISPLAY"), ":0", ":1"):
        if dname and dname not in seen:
            seen.append(dname)
    return seen


def hex_rgb(h, fallback=(1, 1, 1)):
    try:
        h = h.lstrip("#")
        return tuple(int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))
    except (ValueError, AttributeError):
        return fallback


SECTION_COLORS = {"fps": "#3ddc84", "fg": "#c38bff", "tdp": "#1a9fff", "bat": "#ffd25a", "clock": "#9fb3c8"}


class Notch:
    def __init__(self):
        self.x11, self.cairo, self.xext = load_libs()
        self.dpy = None
        for dname in candidate_displays():
            self.dpy = self.x11.XOpenDisplay(dname.encode())
            if self.dpy:
                log("connected to display", dname)
                break
        if not self.dpy:
            raise RuntimeError("cannot open X display")
        x = self.x11
        scr = x.XDefaultScreen(self.dpy)
        root = x.XRootWindow(self.dpy, scr)
        self.w, self.h = x.XDisplayWidth(self.dpy, scr), x.XDisplayHeight(self.dpy, scr)

        vinfo = XVisualInfo()
        if not x.XMatchVisualInfo(self.dpy, scr, 32, 4, ctypes.byref(vinfo)):  # 32-bit TrueColor
            raise RuntimeError("no ARGB visual")
        attrs = XSetWindowAttributes()
        attrs.colormap = x.XCreateColormap(self.dpy, root, vinfo.visual, 0)
        attrs.background_pixel = 0
        attrs.border_pixel = 0
        attrs.event_mask = 1 << 15  # ExposureMask
        mask = (1 << 1) | (1 << 3) | (1 << 11) | (1 << 13)  # BackPixel|BorderPixel|EventMask|Colormap
        self.win = x.XCreateWindow(self.dpy, root, 0, 0, self.w, self.h, 0, 32, 1,
                                   vinfo.visual, mask, ctypes.byref(attrs))
        x.XStoreName(self.dpy, self.win, b"Deck Notch overlay")

        atom = x.XInternAtom(self.dpy, b"GAMESCOPE_EXTERNAL_OVERLAY", 0)
        val = (ctypes.c_ulong * 1)(1)
        x.XChangeProperty(self.dpy, self.win, atom, 6, 32, 0, val, 1)  # XA_CARDINAL, PropModeReplace

        if self.xext:  # empty input shape: never steal touches/clicks
            try:
                self.xext.XShapeCombineRectangles(self.dpy, self.win, 2, 0, 0, None, 0, 0, 0)
            except Exception:  # noqa: BLE001
                pass

        x.XMapWindow(self.dpy, self.win)
        x.XFlush(self.dpy)
        self.mapped = True

        self.surface = self.cairo.cairo_xlib_surface_create(self.dpy, self.win, vinfo.visual, self.w, self.h)
        self.cr = self.cairo.cairo_create(self.surface)
        self.evbuf = ctypes.create_string_buffer(256)

    # ---- drawing helpers
    def rgba(self, rgb, a=1.0):
        self.cairo.cairo_set_source_rgba(self.cr, rgb[0], rgb[1], rgb[2], a)

    def font(self, size, bold):
        self.cairo.cairo_select_font_face(self.cr, b"sans-serif", 0, 1 if bold else 0)
        self.cairo.cairo_set_font_size(self.cr, size)

    def text_w(self, text, size, bold):
        self.font(size, bold)
        ext = CairoTextExtents()
        self.cairo.cairo_text_extents(self.cr, text.encode(), ctypes.byref(ext))
        return ext.x_advance

    def rounded_rect(self, x, y, w, h, r):
        c, pi = self.cairo, math.pi
        r = max(0.0, min(r, h / 2, w / 2))
        c.cairo_new_path(self.cr)
        c.cairo_arc(self.cr, x + w - r, y + r, r, -pi / 2, 0)
        c.cairo_arc(self.cr, x + w - r, y + h - r, r, 0, pi / 2)
        c.cairo_arc(self.cr, x + r, y + h - r, r, pi / 2, pi)
        c.cairo_arc(self.cr, x + r, y + r, r, pi, 3 * pi / 2)
        c.cairo_close_path(self.cr)

    def draw_battery(self, x, mid_y, s, pct, charging, color):
        c = self.cairo
        bw, bh = 22 * s, 11 * s
        top = mid_y - bh / 2
        self.rgba(color, 0.9)
        c.cairo_set_line_width(self.cr, 1.4 * s)
        self.rounded_rect(x, top, bw, bh, 2.5 * s)
        c.cairo_stroke(self.cr)
        c.cairo_rectangle(self.cr, x + bw + 0.8 * s, mid_y - 2.5 * s, 1.8 * s, 5 * s)
        c.cairo_fill(self.cr)
        if pct is not None:
            if charging:
                fill = hex_rgb("#3ddc84")
            elif pct <= 15:
                fill = hex_rgb("#ff5c5c")
            elif pct <= 30:
                fill = hex_rgb("#ffb84d")
            else:
                fill = color
            inner = (bw - 4 * s) * max(0, min(100, pct)) / 100
            self.rgba(fill, 1)
            c.cairo_rectangle(self.cr, x + 2 * s, top + 2 * s, inner, bh - 4 * s)
            c.cairo_fill(self.cr)
        if charging:  # lightning bolt on top
            cx = x + bw / 2
            pts = [(1.5, -7), (-3.5, 0.8), (-0.2, 0.8), (-1.5, 7), (3.5, -0.8), (0.2, -0.8)]
            c.cairo_new_path(self.cr)
            for i, (dx, dy) in enumerate(pts):
                (c.cairo_move_to if i == 0 else c.cairo_line_to)(self.cr, cx + dx * s, mid_y + dy * s)
            c.cairo_close_path(self.cr)
            self.rgba((1, 1, 1), 1)
            c.cairo_fill(self.cr)
        return bw + 3 * s

    # ---- main render
    def build_runs(self, st, data):
        """Returns list of sections; each section is a list of runs (kind, text_or_payload, color_key)."""
        sections = []
        fps, fsr = data["fps"]
        if st["show_fps"]:
            mult = int(st.get("fg_multiplier") or 0) or data["lsfg_mult"]
            if mult > 1 and st["show_fg"]:
                base = fps / mult if fps else None
                sections.append([("label", "FPS", "fps"), ("value", f"{base:.0f}" if base else "--", "fps"),
                                 ("label", "FG", "fg"), ("value", f"{fps:.0f}" if fps else "--", "fg"),
                                 ("unit", f"{mult}x", "fg")])
            else:
                sec = [("label", "FPS", "fps"), ("value", f"{fps:.0f}" if fps else "--", "fps")]
                if fsr:
                    sec.append(("unit", "FSR", "fps"))
                sections.append(sec)
        if st["show_tdp"]:
            w, cap = data["tdp"]
            sec = [("label", "TDP", "tdp"), ("value", f"{w:.1f}" if w is not None else "--", "tdp")]
            if st["show_tdp_cap"]:
                sec.append(("unit", f"/{cap:.0f}W" if cap else "/--W", "tdp"))
            else:
                sec.append(("unit", "W", "tdp"))
            sections.append(sec)
        bat = data["bat"]
        if st["show_battery"] and bat:
            sec = [("battery", bat, "bat"),
                   ("value", f"{bat['pct']}" if bat["pct"] is not None else "--", "bat"), ("unit", "%", "bat")]
            if st["show_battery_time"]:
                if bat["full"]:
                    sec.append(("unit", "FULL", "bat"))
                elif bat["hours"] is not None:
                    hh = int(bat["hours"]); mm = int(round((bat["hours"] - hh) * 60))
                    if mm == 60:
                        hh, mm = hh + 1, 0
                    sec += [("value", f"{hh}:{mm:02d}", "bat"), ("unit", "h", "bat")]
            sections.append(sec)
        if st["show_clock"]:
            t = time.localtime()
            if st["clock_24h"]:
                sections.append([("value", time.strftime("%H:%M", t), "clock")])
            else:
                h12 = t.tm_hour % 12 or 12
                sections.append([("value", f"{h12}:{t.tm_min:02d}", "clock"),
                                 ("unit", "AM" if t.tm_hour < 12 else "PM", "clock")])
        return sections

    def render(self, st, data):
        c, cr = self.cairo, self.cr
        s = max(0.5, min(2.0, st["scale"] / 100))
        visible = st["enabled"] and (st["show_in_system"] or st["in_game"])
        sections = self.build_runs(st, data) if visible else []

        c.cairo_push_group(cr)
        c.cairo_set_operator(cr, 0)  # CLEAR
        c.cairo_paint(cr)
        c.cairo_set_operator(cr, 2)  # OVER

        if sections:
            text_rgb = hex_rgb(st["text_color"])
            accent = hex_rgb(st["accent_color"], (0.1, 0.62, 1))
            fs_value, fs_label, fs_unit = 15 * s, 13 * s, 10 * s
            gap_run, gap_sec, pad_x, height = 5 * s, 16 * s, 16 * s, 30 * s

            def measure(run):
                kind, txt, _ = run
                if kind == "battery":
                    return 25 * s
                if kind == "label":
                    return self.text_w(txt, fs_label, True)
                if kind == "value":
                    return self.text_w(txt, fs_value, True)
                return self.text_w(txt, fs_unit, kind == "unit")

            widths = [[measure(r) for r in sec] for sec in sections]
            total = sum(sum(ws) + gap_run * (len(ws) - 1) for ws in widths) + gap_sec * (len(sections) - 1)
            pill_w = total + pad_x * 2
            margin = 10 * s
            if st["position"] == "left":
                x0 = margin
            elif st["position"] == "right":
                x0 = self.w - pill_w - margin
            else:
                x0 = (self.w - pill_w) / 2
            y0 = st["offset_y"] * s

            self.rgba(hex_rgb(st["bg_color"], (0, 0, 0)), max(0, min(100, st["opacity"])) / 100)
            self.rounded_rect(x0, y0, pill_w, height, st["radius"] * s)
            c.cairo_fill(cr)

            baseline = y0 + height / 2 + fs_value * 0.36
            mid_y = y0 + height / 2
            x = x0 + pad_x
            for sec, ws in zip(sections, widths):
                for i, (run, w) in enumerate(zip(sec, ws)):
                    kind, txt, key = run
                    col = hex_rgb(SECTION_COLORS[key]) if st["multicolor"] else accent
                    if kind == "battery":
                        self.draw_battery(x, mid_y, s, txt["pct"], txt["charging"],
                                          col if st["multicolor"] else text_rgb)
                    elif kind == "label":
                        self.font(fs_label, True); self.rgba(col)
                        c.cairo_move_to(cr, x, baseline); c.cairo_show_text(cr, txt.encode())
                    elif kind == "value":
                        self.font(fs_value, True); self.rgba(text_rgb)
                        c.cairo_move_to(cr, x, baseline); c.cairo_show_text(cr, txt.encode())
                    else:  # unit / dim: small, raised like a superscript
                        self.font(fs_unit, kind == "unit"); self.rgba(text_rgb, 0.75 if kind == "unit" else 0.6)
                        c.cairo_move_to(cr, x, baseline - (fs_value - fs_unit) * 0.55 if kind == "unit" else baseline)
                        c.cairo_show_text(cr, txt.encode())
                    x += w + (gap_run if i < len(sec) - 1 else 0)
                x += gap_sec

        c.cairo_pop_group_to_source(cr)
        c.cairo_set_operator(cr, 1)  # SOURCE
        c.cairo_paint(cr)
        c.cairo_set_operator(cr, 2)
        c.cairo_surface_flush(self.surface)
        self.x11.XFlush(self.dpy)

    def pump_events(self):
        while self.x11.XPending(self.dpy):
            self.x11.XNextEvent(self.dpy, self.evbuf)


def main():
    threading.Thread(target=stdin_reader, daemon=True).start()
    threading.Thread(target=fps_watch, daemon=True).start()

    notch = None
    while notch is None:
        try:
            notch = Notch()
        except Exception as e:  # noqa: BLE001 - X may not be ready right after boot
            log("overlay init failed:", e)
            time.sleep(5)

    battery, tdp = Battery(), Tdp()
    bat_data, last_bat = None, 0.0
    while True:
        now = time.monotonic()
        if now - last_bat >= 5 or bat_data is None:
            bat_data = battery.sample()
            last_bat = now
        with settings_lock:
            st = dict(settings)
        data = {"fps": fps_state.fps(), "tdp": tdp.sample(), "bat": bat_data,
                "lsfg_mult": lsfg.multiplier(fps_state.pid) if not st["fg_multiplier"] else 1}
        try:
            notch.pump_events()
            notch.render(st, data)
        except Exception as e:  # noqa: BLE001
            log("render error:", e)
        dirty.wait(0.5)
        dirty.clear()


if __name__ == "__main__":
    main()

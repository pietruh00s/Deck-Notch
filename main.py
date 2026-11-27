from __future__ import annotations
import asyncio
import glob
import json
import os
import shutil

import decky

DEFAULTS = {
    "enabled": True,
    "opacity": 80,
    "radius": 18,
    "scale": 100,
    "offset_y": 8,
    "position": "center",
    "bg_color": "#0b0f17",
    "text_color": "#ffffff",
    "accent_color": "#1a9fff",
    "multicolor": True,
    "show_fps": True,
    "show_fg": True,
    "fg_multiplier": 0,
    "show_tdp": True,
    "show_tdp_cap": False,
    "show_battery": True,
    "show_battery_time": True,
    "show_clock": True,
    "clock_24h": True,
    "show_in_system": True,
}

SETTINGS_FILE = os.path.join(decky.DECKY_PLUGIN_SETTINGS_DIR, "settings.json")
OVERLAY_SCRIPT = next(
    (p for p in (os.path.join(decky.DECKY_PLUGIN_DIR, "notch_overlay.py"),
                 os.path.join(decky.DECKY_PLUGIN_DIR, "defaults", "notch_overlay.py")) if os.path.exists(p)),
    os.path.join(decky.DECKY_PLUGIN_DIR, "notch_overlay.py"),
)


def find_python():
    for p in ("/usr/bin/python3", shutil.which("python3")):
        if p and os.path.exists(p):
            return p
    return None


def overlay_env():
    env = {k: v for k, v in os.environ.items() if not k.startswith(("LD_", "PYTHON"))}
    env.setdefault("DISPLAY", ":0")
    if "XAUTHORITY" not in env:
        uid = os.getuid()
        cands = glob.glob(f"/run/user/{uid}/xauth_*") + [os.path.join(decky.DECKY_USER_HOME, ".Xauthority")]
        for c in cands:
            if os.path.exists(c):
                env["XAUTHORITY"] = c
                break
    env["PYTHONUNBUFFERED"] = "1"
    return env


class Plugin:
    settings: dict = {}
    proc: asyncio.subprocess.Process | None = None
    watchdog: asyncio.Task | None = None
    stopping: bool = False
    in_game: bool = False

    # ------------------------------------------------------------ settings
    def _load(self):
        self.settings = dict(DEFAULTS)
        try:
            with open(SETTINGS_FILE) as f:
                self.settings.update({k: v for k, v in json.load(f).items() if k in DEFAULTS})
        except (OSError, ValueError):
            pass

    def _save(self):
        os.makedirs(decky.DECKY_PLUGIN_SETTINGS_DIR, exist_ok=True)
        tmp = SETTINGS_FILE + ".tmp"
        with open(tmp, "w") as f:
            json.dump(self.settings, f, indent=2)
        os.replace(tmp, SETTINGS_FILE)

    async def get_settings(self) -> dict:
        return self.settings

    async def set_settings(self, patch: dict) -> dict:
        self.settings.update({k: v for k, v in patch.items() if k in DEFAULTS})
        self._save()
        await self._push()
        return self.settings

    async def reset_settings(self) -> dict:
        self.settings = dict(DEFAULTS)
        self._save()
        await self._push()
        return self.settings

    async def set_in_game(self, in_game: bool) -> None:
        self.in_game = bool(in_game)
        await self._push()

    async def get_status(self) -> dict:
        running = self.proc is not None and self.proc.returncode is None
        return {"running": running, "python": find_python()}

    # ------------------------------------------------------------ overlay process
    async def _push(self):
        p = self.proc
        if p is None or p.returncode is not None or p.stdin is None:
            return
        try:
            p.stdin.write((json.dumps({**self.settings, "in_game": self.in_game}) + "\n").encode())
            await p.stdin.drain()
        except (BrokenPipeError, ConnectionResetError):
            pass

    async def _pipe_log(self, stream):
        while True:
            line = await stream.readline()
            if not line:
                return
            decky.logger.info(line.decode(errors="replace").rstrip())

    async def _run_overlay(self):
        py = find_python()
        if not py:
            decky.logger.error("python3 not found, overlay cannot start")
            return
        while not self.stopping:
            decky.logger.info(f"starting overlay: {py} {OVERLAY_SCRIPT}")
            self.proc = await asyncio.create_subprocess_exec(
                py, OVERLAY_SCRIPT,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.PIPE,
                env=overlay_env(),
                cwd="/",
            )
            await self._push()
            log_task = asyncio.create_task(self._pipe_log(self.proc.stderr))
            code = await self.proc.wait()
            log_task.cancel()
            if self.stopping:
                break
            decky.logger.warning(f"overlay exited with {code}, restarting in 3 s")
            await asyncio.sleep(3)

    # ------------------------------------------------------------ lifecycle
    async def _main(self):
        self._load()
        self.stopping = False
        self.watchdog = asyncio.create_task(self._run_overlay())

    async def _unload(self):
        self.stopping = True
        p = self.proc
        if p is not None and p.returncode is None:
            p.terminate()
            try:
                await asyncio.wait_for(p.wait(), 3)
            except asyncio.TimeoutError:
                p.kill()
        if self.watchdog:
            self.watchdog.cancel()

    async def _uninstall(self):
        pass

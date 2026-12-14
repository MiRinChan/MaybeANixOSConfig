#!/usr/bin/env python3
"""KDE Plasma 6 Wayland Computer Use MCP server (JSON-RPC 2.0 over stdio).

Provides screenshot capture (spectacle + Pillow), absolute/normalized mouse and
keyboard input (persistent dotool over /dev/uinput), KDE window management
(kdotool), and Wayland clipboard integration (wl-clipboard).
"""

from __future__ import annotations

import base64
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw

SERVER_NAME = "computer-use"
SERVER_VERSION = "0.1.0"
PROTOCOL_VERSION = "2024-11-05"

DEFAULT_MAX_WIDTH = 1440
DEFAULT_AFTER_MS = 350
SCREENSHOT_DIR = Path(tempfile.gettempdir()) / "computer-use-mcp"

KEY_ALIASES: dict[str, str] = {
    "return": "enter",
    "cr": "enter",
    "escape": "esc",
    "control": "ctrl",
    "ctl": "ctrl",
    "meta": "super",
    "win": "super",
    "windows": "super",
    "cmd": "super",
    "command": "super",
    "option": "alt",
    "del": "delete",
    "bs": "backspace",
    "pgup": "pageup",
    "page_up": "pageup",
    "pgdn": "pagedown",
    "pgdown": "pagedown",
    "page_down": "pagedown",
    "ins": "insert",
    "prtsc": "sysrq",
    "print": "sysrq",
    "arrowup": "up",
    "arrowdown": "down",
    "arrowleft": "left",
    "arrowright": "right",
    "plus": "equal",
    "minus": "minus",
}

VALID_BUTTONS = {"left", "right", "middle"}
VALID_DIRECTIONS = {"up", "down", "left", "right"}


@dataclass
class ScreenState:
    """Tracks the most recent fullscreen screenshot dimensions for coordinate mapping."""

    image_width: int = 1440
    image_height: int = 900
    original_width: int = 1920
    original_height: int = 1080
    last_x_norm: float | None = None
    last_y_norm: float | None = None


def normalize_key_chord(chord: str) -> str:
    """Normalize a human-friendly key chord (e.g. 'Control+Return') for dotool."""
    raw = chord.strip()
    if not raw:
        raise ValueError("key must be a non-empty string")
    parts = [p.strip() for p in raw.split("+") if p.strip()]
    if not parts:
        raise ValueError("key must contain at least one key token")
    normalized: list[str] = []
    for part in parts:
        lower = part.lower()
        if lower.startswith(("x:", "k:")):
            normalized.append(part)
        else:
            normalized.append(KEY_ALIASES.get(lower, lower))
    return "+".join(normalized)


def clamp(val: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, val))


def to_normalized_coords(
    x: float,
    y: float,
    space: str,
    state: ScreenState,
) -> tuple[float, float]:
    """Convert (x, y) in 'screenshot' or 'normalized' (0..1000) space into 0.0..1.0."""
    if space == "normalized":
        nx = float(x) / 1000.0
        ny = float(y) / 1000.0
    elif space == "screenshot":
        if state.image_width <= 0 or state.image_height <= 0:
            raise ValueError("Invalid cached screenshot dimensions")
        nx = float(x) / float(state.image_width)
        ny = float(y) / float(state.image_height)
    else:
        raise ValueError(f"Unsupported coordinate space: {space!r}")
    return clamp(nx, 0.0, 1.0), clamp(ny, 0.0, 1.0)


def is_ascii_single_line(text: str) -> bool:
    """Return True if text can be typed reliably via dotool's 'type' command."""
    return bool(text) and all(32 <= ord(ch) <= 126 for ch in text)


def draw_coordinate_grid(
    img: Image.Image,
    offset_x: int = 0,
    offset_y: int = 0,
    step: int = 200,
) -> Image.Image:
    """Overlay a subtle labeled coordinate grid in fullscreen screenshot coordinates."""
    base = img.convert("RGBA")
    overlay = Image.new("RGBA", base.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    w, h = base.size

    if w <= 500 or h <= 500:
        step = 100

    first_x = ((offset_x // step) + 1) * step if offset_x % step else offset_x
    for gx in range(first_x, offset_x + w, step):
        lx = gx - offset_x
        draw.line([(lx, 0), (lx, h)], fill=(255, 64, 64, 96), width=1)
        draw.rectangle([(lx + 2, 2), (lx + 42, 16)], fill=(0, 0, 0, 150))
        draw.text((lx + 4, 3), str(gx), fill=(255, 255, 255, 230))

    first_y = ((offset_y // step) + 1) * step if offset_y % step else offset_y
    for gy in range(first_y, offset_y + h, step):
        ly = gy - offset_y
        draw.line([(0, ly), (w, ly)], fill=(255, 64, 64, 96), width=1)
        draw.rectangle([(2, ly + 2), (42, ly + 16)], fill=(0, 0, 0, 150))
        draw.text((4, ly + 3), str(gy), fill=(255, 255, 255, 230))

    return Image.alpha_composite(base, overlay).convert("RGB")


class DotoolRunner:
    """Manages a persistent `dotool` subprocess so uinput device setup happens once."""

    def __init__(self, binary: str = "dotool", startup_delay: float = 0.15) -> None:
        self.binary = binary
        self.startup_delay = startup_delay
        self._proc: subprocess.Popen[str] | None = None

    def _ensure_started(self) -> subprocess.Popen[str]:
        if self._proc is not None and self._proc.poll() is None:
            return self._proc
        exe = shutil.which(self.binary)
        if not exe:
            raise RuntimeError(f"Required binary {self.binary!r} not found in PATH")
        self._proc = subprocess.Popen(
            [exe],
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
        )
        time.sleep(self.startup_delay)
        if self._proc.poll() is not None:
            err = (self._proc.stderr.read() if self._proc.stderr else "").strip()
            self._proc = None
            raise RuntimeError(
                f"dotool exited immediately (is /dev/uinput accessible?): {err}"
            )
        return self._proc

    def send(self, commands: list[str]) -> None:
        if not commands:
            return
        proc = self._ensure_started()
        assert proc.stdin is not None
        payload = "\n".join(commands) + "\n"
        try:
            proc.stdin.write(payload)
            proc.stdin.flush()
        except BrokenPipeError:
            self.close()
            proc = self._ensure_started()
            assert proc.stdin is not None
            proc.stdin.write(payload)
            proc.stdin.flush()

    def close(self) -> None:
        if self._proc is not None:
            try:
                if self._proc.stdin:
                    self._proc.stdin.close()
                self._proc.wait(timeout=1.0)
            except Exception:
                self._proc.kill()
            finally:
                self._proc = None


class DesktopController:
    """High-level KDE Plasma 6 Wayland desktop automation controller."""

    def __init__(
        self,
        dotool: DotoolRunner | None = None,
        *,
        osd_enabled: bool | None = None,
    ) -> None:
        self.dotool = dotool or DotoolRunner()
        self.state = ScreenState()
        if osd_enabled is None:
            self.osd_enabled = os.environ.get("COMPUTER_USE_OSD", "1").lower() not in {
                "0",
                "false",
                "no",
                "off",
            }
        else:
            self.osd_enabled = osd_enabled
        SCREENSHOT_DIR.mkdir(parents=True, exist_ok=True)

    def show_osd(self, icon: str, text: str) -> None:
        """Show a non-intrusive KDE Plasma OSD pill via org.kde.osdService.showText."""
        if not self.osd_enabled:
            return
        exe = shutil.which("dbus-send")
        if not exe:
            return
        try:
            subprocess.Popen(
                [
                    exe,
                    "--session",
                    "--type=method_call",
                    "--dest=org.kde.plasmashell",
                    "/org/kde/osdService",
                    "org.kde.osdService.showText",
                    f"string:{icon}",
                    f"string:Computer Use · {text}",
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except Exception:
            pass

    def _run_cmd(
        self,
        args: list[str],
        *,
        input_text: str | None = None,
        timeout: float = 15.0,
        check: bool = True,
    ) -> subprocess.CompletedProcess[str]:
        exe = shutil.which(args[0])
        if not exe:
            raise RuntimeError(f"Required binary {args[0]!r} not found in PATH")
        result = subprocess.run(
            [exe, *args[1:]],
            input=input_text,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        if check and result.returncode != 0:
            stderr = result.stderr.strip() or result.stdout.strip()
            raise RuntimeError(
                f"Command {' '.join(args)} failed (exit {result.returncode}): {stderr}"
            )
        return result

    def get_active_window_info(self) -> dict[str, str] | None:
        if not shutil.which("kdotool"):
            return None
        wid_res = self._run_cmd(["kdotool", "getactivewindow"], check=False, timeout=3.0)
        wid = wid_res.stdout.strip()
        if wid_res.returncode != 0 or not wid:
            return None
        name_res = self._run_cmd(["kdotool", "getwindowname", wid], check=False, timeout=3.0)
        cls_res = self._run_cmd(["kdotool", "getwindowclassname", wid], check=False, timeout=3.0)
        return {
            "id": wid,
            "title": name_res.stdout.strip(),
            "class": cls_res.stdout.strip(),
        }

    def screenshot(
        self,
        *,
        mode: str = "fullscreen",
        max_width: int = DEFAULT_MAX_WIDTH,
        region: list[int] | None = None,
        grid: bool = False,
        delay_ms: int = 0,
    ) -> tuple[bytes, dict[str, Any]]:
        if delay_ms > 0:
            time.sleep(min(delay_ms, 5000) / 1000.0)

        mode_flag = {
            "fullscreen": "-f",
            "active_window": "-a",
            "current_monitor": "-m",
        }.get(mode)
        if mode_flag is None:
            raise ValueError(f"Unsupported screenshot mode: {mode!r}")

        raw_path = SCREENSHOT_DIR / f"shot-{uuid.uuid4().hex[:10]}.png"
        try:
            self._run_cmd(["spectacle", "-b", "-n", mode_flag, "-o", str(raw_path)], timeout=15.0)
            if not raw_path.exists() or raw_path.stat().st_size == 0:
                raise RuntimeError("spectacle did not produce a screenshot file")

            with Image.open(raw_path) as opened:
                img = opened.convert("RGB")
                orig_w, orig_h = img.size

            if max_width > 0 and img.width > max_width:
                scale = max_width / float(img.width)
                new_size = (max_width, max(1, int(round(img.height * scale))))
                img = img.resize(new_size, Image.Resampling.LANCZOS)

            if mode == "fullscreen":
                self.state.image_width = img.width
                self.state.image_height = img.height
                self.state.original_width = orig_w
                self.state.original_height = orig_h

            offset_x, offset_y = 0, 0
            crop_meta: list[int] | None = None
            if region is not None:
                if len(region) != 4:
                    raise ValueError("region must be [x1, y1, x2, y2]")
                x1, y1, x2, y2 = [int(v) for v in region]
                x1 = max(0, min(img.width - 1, x1))
                y1 = max(0, min(img.height - 1, y1))
                x2 = max(x1 + 1, min(img.width, x2))
                y2 = max(y1 + 1, min(img.height, y2))
                img = img.crop((x1, y1, x2, y2))
                offset_x, offset_y = x1, y1
                crop_meta = [x1, y1, x2, y2]

            if grid:
                img = draw_coordinate_grid(img, offset_x=offset_x, offset_y=offset_y)

            buf = io.BytesIO()
            img.save(buf, format="PNG", optimize=True)
            png_bytes = buf.getvalue()

            out_path = SCREENSHOT_DIR / "latest.png"
            out_path.write_bytes(png_bytes)

            meta: dict[str, Any] = {
                "mode": mode,
                "image_width": img.width,
                "image_height": img.height,
                "fullscreen_width": self.state.image_width,
                "fullscreen_height": self.state.image_height,
                "original_width": orig_w,
                "original_height": orig_h,
                "coordinate_space": (
                    f"Use fullscreen coordinates 0..{self.state.image_width} x "
                    f"0..{self.state.image_height} (or space='normalized' 0..1000)."
                ),
                "saved_path": str(out_path),
            }
            if crop_meta is not None:
                meta["cropped_region"] = crop_meta
            active = self.get_active_window_info()
            if active:
                meta["active_window"] = active
            self.show_osd("spectacle", f"已截屏 ({img.width}×{img.height})")
            return png_bytes, meta
        finally:
            raw_path.unlink(missing_ok=True)

    def mouse_move(self, x: float, y: float, *, space: str = "screenshot") -> dict[str, Any]:
        nx, ny = to_normalized_coords(x, y, space, self.state)
        self.show_osd("input-mouse", f"移动鼠标 ({int(round(x))}, {int(round(y))})")
        self.dotool.send([f"mouseto {nx:.6f} {ny:.6f}"])
        self.state.last_x_norm = nx
        self.state.last_y_norm = ny
        return {"ok": True, "normalized": [round(nx, 6), round(ny, 6)]}

    def mouse_click(
        self,
        x: float,
        y: float,
        *,
        button: str = "left",
        clicks: int = 1,
        space: str = "screenshot",
    ) -> dict[str, Any]:
        if button not in VALID_BUTTONS:
            raise ValueError(f"Invalid button {button!r}; expected one of {sorted(VALID_BUTTONS)}")
        if not 1 <= clicks <= 3:
            raise ValueError("clicks must be between 1 and 3")
        nx, ny = to_normalized_coords(x, y, space, self.state)
        btn_label = {"left": "左键", "right": "右键", "middle": "中键"}[button]
        click_label = {1: "点击", 2: "双击", 3: "三击"}[clicks]
        self.show_osd("input-mouse", f"{btn_label}{click_label} ({int(round(x))}, {int(round(y))})")
        cmds = [f"mouseto {nx:.6f} {ny:.6f}"]
        for idx in range(clicks):
            cmds.append(f"click {button}")
            if idx + 1 < clicks:
                cmds.append("sleep 0.06")
        self.dotool.send(cmds)
        self.state.last_x_norm = nx
        self.state.last_y_norm = ny
        return {
            "ok": True,
            "button": button,
            "clicks": clicks,
            "normalized": [round(nx, 6), round(ny, 6)],
        }

    def mouse_drag(
        self,
        start_x: float,
        start_y: float,
        end_x: float,
        end_y: float,
        *,
        button: str = "left",
        steps: int = 12,
        space: str = "screenshot",
    ) -> dict[str, Any]:
        if button not in VALID_BUTTONS:
            raise ValueError(f"Invalid button {button!r}")
        steps = max(2, min(60, int(steps)))
        sx, sy = to_normalized_coords(start_x, start_y, space, self.state)
        ex, ey = to_normalized_coords(end_x, end_y, space, self.state)
        self.show_osd(
            "input-mouse",
            f"拖拽 ({int(round(start_x))}, {int(round(start_y))}) → ({int(round(end_x))}, {int(round(end_y))})",
        )

        cmds = [f"mouseto {sx:.6f} {sy:.6f}", "sleep 0.03", f"buttondown {button}"]
        for i in range(1, steps + 1):
            t = i / float(steps)
            cx = sx + (ex - sx) * t
            cy = sy + (ey - sy) * t
            cmds.append(f"mouseto {cx:.6f} {cy:.6f}")
            cmds.append("sleep 0.015")
        cmds.append(f"buttonup {button}")
        self.dotool.send(cmds)
        self.state.last_x_norm = ex
        self.state.last_y_norm = ey
        return {
            "ok": True,
            "start_normalized": [round(sx, 6), round(sy, 6)],
            "end_normalized": [round(ex, 6), round(ey, 6)],
        }

    def scroll(
        self,
        direction: str,
        *,
        amount: int = 5,
        x: float | None = None,
        y: float | None = None,
        space: str = "screenshot",
    ) -> dict[str, Any]:
        if direction not in VALID_DIRECTIONS:
            raise ValueError(f"Invalid direction {direction!r}; expected {sorted(VALID_DIRECTIONS)}")
        amount = max(1, min(100, int(amount)))
        dir_label = {"up": "向上", "down": "向下", "left": "向左", "right": "向右"}[direction]
        self.show_osd("input-mouse", f"{dir_label}滚动 ×{amount}")
        cmds: list[str] = []
        if x is not None and y is not None:
            nx, ny = to_normalized_coords(x, y, space, self.state)
            cmds.append(f"mouseto {nx:.6f} {ny:.6f}")
            self.state.last_x_norm = nx
            self.state.last_y_norm = ny

        # dotool wheel: positive = up/right, negative = down/left.
        if direction == "up":
            cmds.append(f"wheel {amount}")
        elif direction == "down":
            cmds.append(f"wheel -{amount}")
        elif direction == "right":
            cmds.append(f"hwheel {amount}")
        else:
            cmds.append(f"hwheel -{amount}")
        self.dotool.send(cmds)
        return {"ok": True, "direction": direction, "amount": amount}

    def clipboard_get(self) -> str:
        res = self._run_cmd(["wl-paste", "--no-newline"], check=False, timeout=5.0)
        return res.stdout if res.returncode == 0 else ""

    def clipboard_set(self, text: str) -> None:
        self._run_cmd(["wl-copy"], input_text=text, timeout=5.0)

    def type_text(
        self,
        text: str,
        *,
        method: str = "auto",
        paste_shortcut: str = "ctrl+v",
        submit: bool = False,
    ) -> dict[str, Any]:
        if method not in {"auto", "keystroke", "clipboard"}:
            raise ValueError(f"Invalid typing method: {method!r}")

        use_keystroke = method == "keystroke" or (
            method == "auto" and is_ascii_single_line(text)
        )
        if use_keystroke:
            if "\n" in text or "\r" in text:
                raise ValueError("keystroke method does not support newlines; use method='clipboard'")
            self.show_osd("input-keyboard", f"输入文本 ({len(text)} 字)" + (" + 回车" if submit else ""))
            cmds = [f"type {text}"]
            if submit:
                cmds.append("key enter")
            self.dotool.send(cmds)
            actual_method = "keystroke"
        else:
            self.show_osd("input-keyboard", f"粘贴文本 ({len(text)} 字)" + (" + 回车" if submit else ""))
            self.clipboard_set(text)
            chord = normalize_key_chord(paste_shortcut)
            cmds = ["sleep 0.04", f"key {chord}"]
            if submit:
                cmds.extend(["sleep 0.04", "key enter"])
            self.dotool.send(cmds)
            actual_method = "clipboard"

        return {"ok": True, "method": actual_method, "length": len(text), "submit": submit}

    def press_key(self, key: str, *, repeat: int = 1) -> dict[str, Any]:
        repeat = max(1, min(50, int(repeat)))
        chord = normalize_key_chord(key)
        suffix = f" ×{repeat}" if repeat > 1 else ""
        self.show_osd("input-keyboard", f"按键 {chord}{suffix}")
        cmds: list[str] = []
        for idx in range(repeat):
            cmds.append(f"key {chord}")
            if idx + 1 < repeat:
                cmds.append("sleep 0.03")
        self.dotool.send(cmds)
        return {"ok": True, "key": chord, "repeat": repeat}

    def list_windows(self) -> dict[str, Any]:
        active_res = self._run_cmd(["kdotool", "getactivewindow"], check=False, timeout=5.0)
        active_id = active_res.stdout.strip() if active_res.returncode == 0 else ""

        search_res = self._run_cmd(["kdotool", "search", "--name", ""], check=False, timeout=5.0)
        ids = [line.strip() for line in search_res.stdout.splitlines() if line.strip()]
        windows: list[dict[str, Any]] = []
        for wid in ids:
            name = self._run_cmd(["kdotool", "getwindowname", wid], check=False, timeout=3.0).stdout.strip()
            cls = self._run_cmd(["kdotool", "getwindowclassname", wid], check=False, timeout=3.0).stdout.strip()
            windows.append(
                {
                    "id": wid,
                    "title": name,
                    "class": cls,
                    "active": wid == active_id,
                }
            )
        return {"active_window_id": active_id, "count": len(windows), "windows": windows}

    def focus_window(self, *, window_id: str | None = None, name: str | None = None) -> dict[str, Any]:
        target_id = (window_id or "").strip()
        if not target_id:
            if not name:
                raise ValueError("Provide either window_id or name")
            res = self._run_cmd(["kdotool", "search", "--name", name], check=False, timeout=5.0)
            matches = [line.strip() for line in res.stdout.splitlines() if line.strip()]
            if not matches:
                raise RuntimeError(f"No window found matching name {name!r}")
            target_id = matches[0]
        self._run_cmd(["kdotool", "windowactivate", target_id], timeout=5.0)
        title = self._run_cmd(["kdotool", "getwindowname", target_id], check=False, timeout=3.0).stdout.strip()
        self.show_osd("preferences-system-windows", f"切换窗口: {title or target_id}")
        return {"ok": True, "window_id": target_id, "title": title}

    def health_check(self) -> dict[str, Any]:
        uinput_path = Path("/dev/uinput")
        return {
            "wayland_display": os.environ.get("WAYLAND_DISPLAY", ""),
            "xdg_runtime_dir": os.environ.get("XDG_RUNTIME_DIR", ""),
            "xdg_current_desktop": os.environ.get("XDG_CURRENT_DESKTOP", ""),
            "osd_enabled": self.osd_enabled,
            "uinput_exists": uinput_path.exists(),
            "uinput_rw": os.access(uinput_path, os.R_OK | os.W_OK),
            "binaries": {
                name: shutil.which(name)
                for name in ("spectacle", "dotool", "kdotool", "wl-copy", "wl-paste", "dbus-send")
            },
        }


TOOLS: list[dict[str, Any]] = [
    {
        "name": "screenshot",
        "description": (
            "Capture the KDE Plasma Wayland desktop via spectacle and return it as a PNG image "
            "plus coordinate metadata. Always call this first so you know the current screen state "
            "and coordinate dimensions."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "mode": {
                    "type": "string",
                    "enum": ["fullscreen", "active_window", "current_monitor"],
                    "default": "fullscreen",
                },
                "max_width": {
                    "type": "integer",
                    "default": DEFAULT_MAX_WIDTH,
                    "description": "Resize width to keep images crisp and token-efficient (0 = original).",
                },
                "region": {
                    "type": "array",
                    "items": {"type": "integer"},
                    "minItems": 4,
                    "maxItems": 4,
                    "description": "Optional [x1, y1, x2, y2] crop in fullscreen screenshot coordinates to inspect small UI elements.",
                },
                "grid": {
                    "type": "boolean",
                    "default": False,
                    "description": "Overlay a labeled fullscreen coordinate grid on the returned image.",
                },
                "delay_ms": {
                    "type": "integer",
                    "default": 0,
                    "description": "Optional wait in milliseconds before capturing (0..5000).",
                },
            },
        },
    },
    {
        "name": "mouse_click",
        "description": "Move the pointer to (x, y) and click (left/right/middle, 1-3 clicks).",
        "inputSchema": {
            "type": "object",
            "required": ["x", "y"],
            "properties": {
                "x": {"type": "number"},
                "y": {"type": "number"},
                "button": {"type": "string", "enum": ["left", "right", "middle"], "default": "left"},
                "clicks": {"type": "integer", "minimum": 1, "maximum": 3, "default": 1},
                "space": {
                    "type": "string",
                    "enum": ["screenshot", "normalized"],
                    "default": "screenshot",
                    "description": "'screenshot' uses the last fullscreen screenshot's pixel dimensions; 'normalized' uses 0..1000.",
                },
                "screenshot_after": {"type": "boolean", "default": False},
                "after_ms": {"type": "integer", "default": DEFAULT_AFTER_MS},
            },
        },
    },
    {
        "name": "mouse_move",
        "description": "Move the mouse pointer to (x, y) without clicking (useful for hover menus).",
        "inputSchema": {
            "type": "object",
            "required": ["x", "y"],
            "properties": {
                "x": {"type": "number"},
                "y": {"type": "number"},
                "space": {"type": "string", "enum": ["screenshot", "normalized"], "default": "screenshot"},
            },
        },
    },
    {
        "name": "mouse_drag",
        "description": "Press and drag from (start_x, start_y) to (end_x, end_y) smoothly.",
        "inputSchema": {
            "type": "object",
            "required": ["start_x", "start_y", "end_x", "end_y"],
            "properties": {
                "start_x": {"type": "number"},
                "start_y": {"type": "number"},
                "end_x": {"type": "number"},
                "end_y": {"type": "number"},
                "button": {"type": "string", "enum": ["left", "right", "middle"], "default": "left"},
                "steps": {"type": "integer", "default": 12},
                "space": {"type": "string", "enum": ["screenshot", "normalized"], "default": "screenshot"},
                "screenshot_after": {"type": "boolean", "default": False},
                "after_ms": {"type": "integer", "default": DEFAULT_AFTER_MS},
            },
        },
    },
    {
        "name": "scroll",
        "description": "Scroll vertically or horizontally, optionally moving the pointer to (x, y) first.",
        "inputSchema": {
            "type": "object",
            "required": ["direction"],
            "properties": {
                "direction": {"type": "string", "enum": ["up", "down", "left", "right"]},
                "amount": {"type": "integer", "default": 5, "minimum": 1, "maximum": 100},
                "x": {"type": "number"},
                "y": {"type": "number"},
                "space": {"type": "string", "enum": ["screenshot", "normalized"], "default": "screenshot"},
                "screenshot_after": {"type": "boolean", "default": False},
                "after_ms": {"type": "integer", "default": DEFAULT_AFTER_MS},
            },
        },
    },
    {
        "name": "type_text",
        "description": (
            "Type text into the focused window. Automatically uses dotool keystrokes for ASCII "
            "single-line text and Wayland clipboard paste (wl-copy + paste_shortcut) for Chinese, "
            "Unicode, or multi-line text."
        ),
        "inputSchema": {
            "type": "object",
            "required": ["text"],
            "properties": {
                "text": {"type": "string"},
                "method": {"type": "string", "enum": ["auto", "keystroke", "clipboard"], "default": "auto"},
                "paste_shortcut": {
                    "type": "string",
                    "default": "ctrl+v",
                    "description": "Shortcut used when pasting via clipboard (use 'ctrl+shift+v' in terminal apps).",
                },
                "submit": {"type": "boolean", "default": False, "description": "Press Enter after typing."},
                "screenshot_after": {"type": "boolean", "default": False},
                "after_ms": {"type": "integer", "default": DEFAULT_AFTER_MS},
            },
        },
    },
    {
        "name": "press_key",
        "description": "Press a key or chord (e.g. 'enter', 'esc', 'ctrl+c', 'ctrl+l', 'alt+tab', 'super', 'f5').",
        "inputSchema": {
            "type": "object",
            "required": ["key"],
            "properties": {
                "key": {"type": "string"},
                "repeat": {"type": "integer", "default": 1, "minimum": 1, "maximum": 50},
                "screenshot_after": {"type": "boolean", "default": False},
                "after_ms": {"type": "integer", "default": DEFAULT_AFTER_MS},
            },
        },
    },
    {
        "name": "wait",
        "description": "Pause execution for a given number of seconds, optionally capturing a screenshot afterwards.",
        "inputSchema": {
            "type": "object",
            "required": ["seconds"],
            "properties": {
                "seconds": {"type": "number", "minimum": 0.1, "maximum": 30.0},
                "screenshot_after": {"type": "boolean", "default": False},
            },
        },
    },
    {
        "name": "list_windows",
        "description": "List open KDE Plasma windows and identify the active window via kdotool.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "focus_window",
        "description": "Activate/focus a KDE window by window_id (from list_windows) or name regex.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "window_id": {"type": "string"},
                "name": {"type": "string"},
                "screenshot_after": {"type": "boolean", "default": False},
                "after_ms": {"type": "integer", "default": DEFAULT_AFTER_MS},
            },
        },
    },
    {
        "name": "clipboard",
        "description": "Read or write the Wayland clipboard using wl-paste / wl-copy.",
        "inputSchema": {
            "type": "object",
            "required": ["action"],
            "properties": {
                "action": {"type": "string", "enum": ["get", "set"]},
                "text": {"type": "string"},
            },
        },
    },
    {
        "name": "health_check",
        "description": "Check Wayland session environment, /dev/uinput permissions, and required binaries.",
        "inputSchema": {"type": "object", "properties": {}},
    },
]


class McpServer:
    """Minimal, spec-compliant MCP stdio JSON-RPC 2.0 server."""

    def __init__(self, controller: DesktopController) -> None:
        self.controller = controller

    def _with_optional_screenshot(
        self,
        payload: dict[str, Any],
        args: dict[str, Any],
    ) -> list[dict[str, Any]]:
        content: list[dict[str, Any]] = [
            {"type": "text", "text": json.dumps(payload, ensure_ascii=False)}
        ]
        if args.get("screenshot_after"):
            after_ms = int(args.get("after_ms", DEFAULT_AFTER_MS))
            png_bytes, meta = self.controller.screenshot(delay_ms=after_ms)
            content.append(
                {
                    "type": "image",
                    "data": base64.b64encode(png_bytes).decode("ascii"),
                    "mimeType": "image/png",
                }
            )
            content.append(
                {"type": "text", "text": json.dumps({"screenshot": meta}, ensure_ascii=False)}
            )
        return content

    def call_tool(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        try:
            if name == "screenshot":
                png_bytes, meta = self.controller.screenshot(
                    mode=str(args.get("mode", "fullscreen")),
                    max_width=int(args.get("max_width", DEFAULT_MAX_WIDTH)),
                    region=args.get("region"),
                    grid=bool(args.get("grid", False)),
                    delay_ms=int(args.get("delay_ms", 0)),
                )
                return {
                    "content": [
                        {
                            "type": "image",
                            "data": base64.b64encode(png_bytes).decode("ascii"),
                            "mimeType": "image/png",
                        },
                        {"type": "text", "text": json.dumps(meta, ensure_ascii=False)},
                    ],
                    "isError": False,
                }
            if name == "mouse_click":
                res = self.controller.mouse_click(
                    float(args["x"]),
                    float(args["y"]),
                    button=str(args.get("button", "left")),
                    clicks=int(args.get("clicks", 1)),
                    space=str(args.get("space", "screenshot")),
                )
                return {"content": self._with_optional_screenshot(res, args), "isError": False}
            if name == "mouse_move":
                res = self.controller.mouse_move(
                    float(args["x"]),
                    float(args["y"]),
                    space=str(args.get("space", "screenshot")),
                )
                return {
                    "content": [{"type": "text", "text": json.dumps(res, ensure_ascii=False)}],
                    "isError": False,
                }
            if name == "mouse_drag":
                res = self.controller.mouse_drag(
                    float(args["start_x"]),
                    float(args["start_y"]),
                    float(args["end_x"]),
                    float(args["end_y"]),
                    button=str(args.get("button", "left")),
                    steps=int(args.get("steps", 12)),
                    space=str(args.get("space", "screenshot")),
                )
                return {"content": self._with_optional_screenshot(res, args), "isError": False}
            if name == "scroll":
                res = self.controller.scroll(
                    str(args["direction"]),
                    amount=int(args.get("amount", 5)),
                    x=float(args["x"]) if "x" in args and args["x"] is not None else None,
                    y=float(args["y"]) if "y" in args and args["y"] is not None else None,
                    space=str(args.get("space", "screenshot")),
                )
                return {"content": self._with_optional_screenshot(res, args), "isError": False}
            if name == "type_text":
                res = self.controller.type_text(
                    str(args["text"]),
                    method=str(args.get("method", "auto")),
                    paste_shortcut=str(args.get("paste_shortcut", "ctrl+v")),
                    submit=bool(args.get("submit", False)),
                )
                return {"content": self._with_optional_screenshot(res, args), "isError": False}
            if name == "press_key":
                res = self.controller.press_key(
                    str(args["key"]),
                    repeat=int(args.get("repeat", 1)),
                )
                return {"content": self._with_optional_screenshot(res, args), "isError": False}
            if name == "wait":
                seconds = clamp(float(args["seconds"]), 0.1, 30.0)
                time.sleep(seconds)
                res = {"ok": True, "waited_seconds": seconds}
                return {
                    "content": self._with_optional_screenshot(res, {**args, "after_ms": 0}),
                    "isError": False,
                }
            if name == "list_windows":
                res = self.controller.list_windows()
                return {
                    "content": [{"type": "text", "text": json.dumps(res, ensure_ascii=False)}],
                    "isError": False,
                }
            if name == "focus_window":
                res = self.controller.focus_window(
                    window_id=args.get("window_id"),
                    name=args.get("name"),
                )
                return {"content": self._with_optional_screenshot(res, args), "isError": False}
            if name == "clipboard":
                action = str(args["action"])
                if action == "get":
                    res = {"ok": True, "text": self.controller.clipboard_get()}
                elif action == "set":
                    self.controller.clipboard_set(str(args.get("text", "")))
                    res = {"ok": True}
                else:
                    raise ValueError(f"Invalid clipboard action: {action!r}")
                return {
                    "content": [{"type": "text", "text": json.dumps(res, ensure_ascii=False)}],
                    "isError": False,
                }
            if name == "health_check":
                res = self.controller.health_check()
                return {
                    "content": [{"type": "text", "text": json.dumps(res, ensure_ascii=False)}],
                    "isError": False,
                }
            return {
                "content": [{"type": "text", "text": f"Unknown tool: {name}"}],
                "isError": True,
            }
        except Exception as exc:
            return {
                "content": [{"type": "text", "text": f"Error in {name}: {exc}"}],
                "isError": True,
            }

    def handle_request(self, req: dict[str, Any]) -> dict[str, Any] | None:
        method = req.get("method")
        req_id = req.get("id")
        params = req.get("params") or {}

        if method == "notifications/initialized":
            return None
        if method == "ping":
            return {"jsonrpc": "2.0", "id": req_id, "result": {}}
        if method == "initialize":
            client_version = params.get("protocolVersion") or PROTOCOL_VERSION
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": client_version,
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
                },
            }
        if method == "tools/list":
            return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOLS}}
        if method == "tools/call":
            tool_name = str(params.get("name", ""))
            tool_args = params.get("arguments") or {}
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": self.call_tool(tool_name, tool_args),
            }
        if req_id is None:
            return None
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32601, "message": f"Method not found: {method}"},
        }

    def serve_stdio(self) -> None:
        try:
            for raw_line in sys.stdin:
                line = raw_line.strip()
                if not line:
                    continue
                try:
                    req = json.loads(line)
                except json.JSONDecodeError as exc:
                    err = {
                        "jsonrpc": "2.0",
                        "id": None,
                        "error": {"code": -32700, "message": f"Parse error: {exc}"},
                    }
                    sys.stdout.write(json.dumps(err) + "\n")
                    sys.stdout.flush()
                    continue
                resp = self.handle_request(req)
                if resp is not None:
                    sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
                    sys.stdout.flush()
        finally:
            self.controller.dotool.close()


def main() -> int:
    server = McpServer(DesktopController())
    server.serve_stdio()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

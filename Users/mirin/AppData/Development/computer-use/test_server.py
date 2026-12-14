#!/usr/bin/env python3
"""Unit tests for the KDE Plasma 6 Wayland Computer Use MCP server."""

from __future__ import annotations

import base64
import importlib.util
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

SERVER_PATH = Path(__file__).with_name("server.py")
SPEC = importlib.util.spec_from_file_location("computer_use_server", SERVER_PATH)
assert SPEC is not None and SPEC.loader is not None
server = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = server
SPEC.loader.exec_module(server)


class FakeDotool:
    def __init__(self) -> None:
        self.history: list[list[str]] = []
        self.closed = False

    def send(self, commands: list[str]) -> None:
        self.history.append(list(commands))

    def close(self) -> None:
        self.closed = True


class HelperTests(unittest.TestCase):
    def test_normalize_key_chord(self) -> None:
        self.assertEqual(server.normalize_key_chord("Control+Return"), "ctrl+enter")
        self.assertEqual(server.normalize_key_chord("Cmd+Shift+Escape"), "super+shift+esc")
        self.assertEqual(server.normalize_key_chord("alt+tab"), "alt+tab")
        self.assertEqual(server.normalize_key_chord("x:Return"), "x:Return")
        with self.assertRaises(ValueError):
            server.normalize_key_chord("   ")

    def test_to_normalized_coords(self) -> None:
        state = server.ScreenState(image_width=1440, image_height=900)
        self.assertEqual(server.to_normalized_coords(720, 450, "screenshot", state), (0.5, 0.5))
        self.assertEqual(server.to_normalized_coords(250, 750, "normalized", state), (0.25, 0.75))
        self.assertEqual(server.to_normalized_coords(-50, 9999, "screenshot", state), (0.0, 1.0))

    def test_is_ascii_single_line(self) -> None:
        self.assertTrue(server.is_ascii_single_line("hello world 123!"))
        self.assertFalse(server.is_ascii_single_line("你好世界"))
        self.assertFalse(server.is_ascii_single_line("line1\nline2"))
        self.assertFalse(server.is_ascii_single_line(""))


class ControllerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.fake_dotool = FakeDotool()
        self.ctrl = server.DesktopController(dotool=self.fake_dotool, osd_enabled=False)
        self.ctrl.state = server.ScreenState(image_width=1000, image_height=500)

    def test_mouse_click_and_double_click(self) -> None:
        res = self.ctrl.mouse_click(500, 250, button="left", clicks=2)
        self.assertTrue(res["ok"])
        self.assertEqual(
            self.fake_dotool.history[-1],
            ["mouseto 0.500000 0.500000", "click left", "sleep 0.06", "click left"],
        )

    def test_scroll_directions(self) -> None:
        self.ctrl.scroll("down", amount=4, x=100, y=250)
        self.assertEqual(
            self.fake_dotool.history[-1],
            ["mouseto 0.100000 0.500000", "wheel -4"],
        )
        self.ctrl.scroll("up", amount=3)
        self.assertEqual(self.fake_dotool.history[-1], ["wheel 3"])
        self.ctrl.scroll("left", amount=2)
        self.assertEqual(self.fake_dotool.history[-1], ["hwheel -2"])

    def test_type_text_ascii_vs_unicode(self) -> None:
        res_ascii = self.ctrl.type_text("ls -la", submit=True)
        self.assertEqual(res_ascii["method"], "keystroke")
        self.assertEqual(self.fake_dotool.history[-1], ["type ls -la", "key enter"])

        with mock.patch.object(self.ctrl, "clipboard_set") as mock_clip:
            res_cn = self.ctrl.type_text("你好", paste_shortcut="ctrl+shift+v", submit=True)
        self.assertEqual(res_cn["method"], "clipboard")
        mock_clip.assert_called_once_with("你好")
        self.assertEqual(
            self.fake_dotool.history[-1],
            ["sleep 0.04", "key ctrl+shift+v", "sleep 0.04", "key enter"],
        )

    def test_screenshot_resize_crop_and_grid(self) -> None:
        def fake_run(args: list[str], **kwargs: object) -> mock.MagicMock:
            if args[0] == "spectacle":
                out_idx = args.index("-o") + 1
                Image.new("RGB", (2880, 1800), color=(40, 80, 120)).save(args[out_idx])
                return mock.MagicMock(returncode=0, stdout="", stderr="")
            return mock.MagicMock(returncode=1, stdout="", stderr="")

        with mock.patch.object(self.ctrl, "_run_cmd", side_effect=fake_run):
            png_bytes, meta = self.ctrl.screenshot(
                mode="fullscreen",
                max_width=1440,
                region=[100, 100, 500, 400],
                grid=True,
            )

        self.assertEqual(meta["original_width"], 2880)
        self.assertEqual(meta["fullscreen_width"], 1440)
        self.assertEqual(meta["fullscreen_height"], 900)
        self.assertEqual(meta["image_width"], 400)
        self.assertEqual(meta["image_height"], 300)
        self.assertEqual(meta["cropped_region"], [100, 100, 500, 400])
        self.assertTrue(png_bytes.startswith(b"\x89PNG\r\n\x1a\n"))

    def test_osd_invokes_dbus_send(self) -> None:
        ctrl = server.DesktopController(dotool=self.fake_dotool, osd_enabled=True)
        with (
            mock.patch.object(server.shutil, "which", return_value="/run/current-system/sw/bin/dbus-send"),
            mock.patch.object(server.subprocess, "Popen") as mock_popen,
        ):
            ctrl.mouse_click(500, 250)
        mock_popen.assert_called_once()
        cmd = mock_popen.call_args[0][0]
        self.assertIn("org.kde.osdService.showText", cmd)
        self.assertIn("string:input-mouse", cmd)
        self.assertTrue(any("Computer Use · 左键点击" in arg for arg in cmd))


class McpProtocolTests(unittest.TestCase):
    def setUp(self) -> None:
        self.fake_dotool = FakeDotool()
        self.ctrl = server.DesktopController(dotool=self.fake_dotool)
        self.mcp = server.McpServer(self.ctrl)

    def test_initialize_and_tools_list(self) -> None:
        init = self.mcp.handle_request(
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}}
        )
        assert init is not None
        self.assertEqual(init["result"]["protocolVersion"], "2025-03-26")
        self.assertEqual(init["result"]["serverInfo"]["name"], "computer-use")

        self.assertIsNone(self.mcp.handle_request({"jsonrpc": "2.0", "method": "notifications/initialized"}))

        listed = self.mcp.handle_request({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        assert listed is not None
        names = {t["name"] for t in listed["result"]["tools"]}
        self.assertIn("screenshot", names)
        self.assertIn("mouse_click", names)
        self.assertIn("type_text", names)
        self.assertIn("health_check", names)

    def test_tool_call_screenshot_returns_image_block(self) -> None:
        fake_png = b"\x89PNG\r\n\x1a\nfake"
        with mock.patch.object(
            self.ctrl,
            "screenshot",
            return_value=(fake_png, {"image_width": 1440, "image_height": 900}),
        ):
            resp = self.mcp.handle_request(
                {
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "tools/call",
                    "params": {"name": "screenshot", "arguments": {}},
                }
            )
        assert resp is not None
        result = resp["result"]
        self.assertFalse(result["isError"])
        self.assertEqual(result["content"][0]["type"], "image")
        self.assertEqual(base64.b64decode(result["content"][0]["data"]), fake_png)
        meta = json.loads(result["content"][1]["text"])
        self.assertEqual(meta["image_width"], 1440)


if __name__ == "__main__":
    unittest.main()

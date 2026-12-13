---
name: computer-use
description: >-
  Control and observe the user's live KDE Plasma 6 Wayland desktop through the
  local `computer-use` MCP server (screenshots, mouse clicks/drags/scrolls,
  keyboard shortcuts, Chinese/Unicode text input, window switching, and
  clipboard). Use when the user asks you to operate desktop GUI apps, inspect
  what is on their screen, or automate native Linux software outside a web
  browser.
---

# Computer Use (KDE Plasma 6 Wayland)

Use the `computer-use` MCP server whenever a task requires seeing or controlling
native GUI applications on the user's desktop. For ordinary web pages or web
apps, prefer the built-in `browser` subagent unless the user specifically wants
to operate their own desktop browser window.

## Core Loop

1. **Observe first**: Call `screenshot` (default `mode="fullscreen"`) or
   `list_windows` before clicking anything.
   - `screenshot` returns a PNG image plus `image_width` / `image_height`.
   - Pass `(x, y)` directly in that fullscreen screenshot's pixel coordinates
     (default `space="screenshot"`), or use `space="normalized"` (`0..1000`).
     The server maps coordinates proportionally to `dotool`'s `0.0..1.0`
     absolute space, so HiDPI scaling is handled automatically.
2. **Zoom when precision matters**: For small buttons, dense toolbars, or tiny
   text, call `screenshot(region=[x1, y1, x2, y2], grid=true)`. The grid labels
   remain in **fullscreen** coordinates, so you can pass them directly to
   `mouse_click`.
3. **Act efficiently**:
   - Prefer keyboard shortcuts (`press_key`) and `focus_window` over hunting
     with the mouse when a reliable shortcut exists.
   - Use `type_text` for text entry: ASCII single-line text uses `dotool type`,
     while Chinese, Unicode, or multi-line text automatically pastes via
     `wl-copy` + `paste_shortcut` (default `ctrl+v`; pass
     `paste_shortcut="ctrl+shift+v"` in terminals like Konsole or Kitty).
   - Pass `screenshot_after=true` on clicks, key presses, scrolls, or typing to
     verify the result in one round-trip.
4. **Verify**: After important state changes, confirm the UI actually updated
   before moving to the next step.

## Safety & Hygiene

- You are operating the user's **live physical desktop**; avoid unnecessary
  rapid mouse movements while the user might be interacting.
- **Stop and ask the user** before irreversible or sensitive actions: payments,
  deleting files, sending messages/emails, modifying system security settings,
  or entering passwords/2FA codes.
- Never bypass CAPTCHAs or authentication prompts; ask the user to complete
  them directly.
- If a tool reports a permission or binary error, run `health_check` to inspect
  `WAYLAND_DISPLAY`, `/dev/uinput`, `spectacle`, `dotool`, `kdotool`, and
  `wl-clipboard`.

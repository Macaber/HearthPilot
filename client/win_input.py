"""Native Windows Win32 window discovery and SendInput mouse driver."""
from __future__ import annotations

import argparse
import ctypes
import math
import sys
import time
from dataclasses import dataclass

if __package__:
    from .hs_layout import ClientRect, HearthstoneLayout
else:
    from hs_layout import ClientRect, HearthstoneLayout


INPUT_MOUSE = 0
MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_ABSOLUTE = 0x8000
MOUSEEVENTF_VIRTUALDESK = 0x4000

SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79


class InputDriverError(RuntimeError):
    """Raised when the OS refuses or fails to deliver simulated input."""


class UserInterruptError(RuntimeError):
    """Raised when the user moves the physical mouse during automated input."""


@dataclass(frozen=True)
class WindowInfo:
    hwnd: int
    title: str
    rect: ClientRect
    is_foreground: bool
    is_minimized: bool


class _POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_int32), ("y", ctypes.c_int32)]


class _RECT(ctypes.Structure):
    _fields_ = [
        ("left", ctypes.c_int32),
        ("top", ctypes.c_int32),
        ("right", ctypes.c_int32),
        ("bottom", ctypes.c_int32),
    ]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", ctypes.c_int32),
        ("dy", ctypes.c_int32),
        ("mouseData", ctypes.c_uint32),
        ("dwFlags", ctypes.c_uint32),
        ("time", ctypes.c_uint32),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", ctypes.c_uint16),
        ("wScan", ctypes.c_uint16),
        ("dwFlags", ctypes.c_uint32),
        ("time", ctypes.c_uint32),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", ctypes.c_uint32),
        ("wParamL", ctypes.c_uint16),
        ("wParamH", ctypes.c_uint16),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [
        ("mi", MOUSEINPUT),
        ("ki", KEYBDINPUT),
        ("hi", HARDWAREINPUT),
    ]


class INPUT(ctypes.Structure):
    _anonymous_ = ("_union",)
    _fields_ = [
        ("type", ctypes.c_uint32),
        ("_union", _INPUT_UNION),
    ]


def normalize_virtual_coords(x: int, y: int, vx: int, vy: int, vw: int, vh: int) -> tuple[int, int]:
    """Map physical desktop coordinates onto Win32 0..65535 virtual-desktop space."""
    width = max(1, int(vw))
    height = max(1, int(vh))
    nx = int(round(((float(x) - float(vx)) + 0.5) * 65535.0 / float(width)))
    ny = int(round(((float(y) - float(vy)) + 0.5) * 65535.0 / float(height)))
    return max(0, min(65535, nx)), max(0, min(65535, ny))


def interpolate_path(x0: int, y0: int, x1: int, y1: int, steps: int) -> list[tuple[int, int]]:
    """Generate a smooth ease-out cursor path with a slight perpendicular curve."""
    count = max(1, int(steps))
    if count == 1 or (x0 == x1 and y0 == y1):
        return [(int(round(x1)), int(round(y1)))]
    dx = float(x1 - x0)
    dy = float(y1 - y0)
    dist = math.hypot(dx, dy)
    arc = min(14.0, dist * 0.04) if dist >= 40.0 else 0.0
    perp_x = -dy / dist if dist > 0 else 0.0
    perp_y = dx / dist if dist > 0 else 0.0
    points: list[tuple[int, int]] = []
    for idx in range(1, count + 1):
        t = idx / count
        eased = 1.0 - (1.0 - t) ** 3
        bow = math.sin(math.pi * t) * arc
        px = int(round(x0 + dx * eased + perp_x * bow))
        py = int(round(y0 + dy * eased + perp_y * bow))
        points.append((px, py))
    points[-1] = (int(round(x1)), int(round(y1)))
    return points


def _enable_dpi_awareness() -> None:
    if sys.platform != "win32":
        return
    try:
        fn = ctypes.windll.user32.SetProcessDpiAwarenessContext
        fn.argtypes = (ctypes.c_void_p,)
        fn.restype = ctypes.c_int
        if fn(-4):
            return
    except (AttributeError, OSError):
        pass
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except (AttributeError, OSError):
        pass


class Win32InputDriver:
    """Direct Win32 window query and SendInput mouse driver (Windows only)."""

    def __init__(self, sleep_fn=time.sleep):
        self._sleep = sleep_fn
        self._user32 = None
        self._enum_proc_type = None
        if sys.platform == "win32":
            self._init_user32()

    def _init_user32(self) -> None:
        from ctypes import wintypes

        u32 = ctypes.WinDLL("user32", use_last_error=True)
        self._enum_proc_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        u32.EnumWindows.argtypes = (self._enum_proc_type, wintypes.LPARAM)
        u32.EnumWindows.restype = wintypes.BOOL
        u32.IsWindowVisible.argtypes = (wintypes.HWND,)
        u32.IsWindowVisible.restype = wintypes.BOOL
        u32.IsIconic.argtypes = (wintypes.HWND,)
        u32.IsIconic.restype = wintypes.BOOL
        u32.GetForegroundWindow.argtypes = ()
        u32.GetForegroundWindow.restype = wintypes.HWND
        u32.SetForegroundWindow.argtypes = (wintypes.HWND,)
        u32.SetForegroundWindow.restype = wintypes.BOOL
        u32.GetWindowTextLengthW.argtypes = (wintypes.HWND,)
        u32.GetWindowTextLengthW.restype = ctypes.c_int
        u32.GetWindowTextW.argtypes = (wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
        u32.GetWindowTextW.restype = ctypes.c_int
        u32.GetClassNameW.argtypes = (wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
        u32.GetClassNameW.restype = ctypes.c_int
        u32.GetClientRect.argtypes = (wintypes.HWND, ctypes.POINTER(_RECT))
        u32.GetClientRect.restype = wintypes.BOOL
        u32.ClientToScreen.argtypes = (wintypes.HWND, ctypes.POINTER(_POINT))
        u32.ClientToScreen.restype = wintypes.BOOL
        u32.GetCursorPos.argtypes = (ctypes.POINTER(_POINT),)
        u32.GetCursorPos.restype = wintypes.BOOL
        u32.GetSystemMetrics.argtypes = (ctypes.c_int,)
        u32.GetSystemMetrics.restype = ctypes.c_int
        u32.SendInput.argtypes = (ctypes.c_uint, ctypes.POINTER(INPUT), ctypes.c_int)
        u32.SendInput.restype = ctypes.c_uint
        self._user32 = u32

    def _require_windows(self):
        if self._user32 is None:
            raise InputDriverError("Win32InputDriver 仅支持 Windows 系统")
        return self._user32

    def find_window(self, titles=("Hearthstone", "炉石传说")) -> WindowInfo | None:
        if self._user32 is None:
            return None
        u32 = self._user32
        wanted = {t.strip().lower() for t in (titles or ()) if t and t.strip()}
        if not wanted:
            wanted = {"hearthstone", "炉石传说"}
        matches: list[tuple[int, int, str]] = []

        def callback(hwnd, _lparam):
            if not u32.IsWindowVisible(hwnd):
                return True
            length = u32.GetWindowTextLengthW(hwnd)
            if length <= 0:
                return True
            buf = ctypes.create_unicode_buffer(length + 1)
            u32.GetWindowTextW(hwnd, buf, length + 1)
            title = buf.value.strip()
            if title.lower() not in wanted:
                return True
            cls_buf = ctypes.create_unicode_buffer(128)
            u32.GetClassNameW(hwnd, cls_buf, 128)
            priority = 0 if cls_buf.value == "UnityWndClass" else 1
            matches.append((priority, int(hwnd), title))
            return True

        proc = self._enum_proc_type(callback)
        u32.EnumWindows(proc, 0)
        if not matches:
            return None
        matches.sort(key=lambda item: item[0])
        _, hwnd, title = matches[0]
        rect_raw = _RECT()
        if not u32.GetClientRect(hwnd, ctypes.byref(rect_raw)):
            return None
        pt = _POINT(rect_raw.left, rect_raw.top)
        if not u32.ClientToScreen(hwnd, ctypes.byref(pt)):
            return None
        client_rect = ClientRect(
            left=int(pt.x),
            top=int(pt.y),
            width=int(rect_raw.right - rect_raw.left),
            height=int(rect_raw.bottom - rect_raw.top),
        )
        return WindowInfo(
            hwnd=hwnd,
            title=title,
            rect=client_rect,
            is_foreground=(int(u32.GetForegroundWindow()) == hwnd),
            is_minimized=bool(u32.IsIconic(hwnd)),
        )

    def focus_window(self, hwnd: int) -> bool:
        if self._user32 is None or not hwnd:
            return False
        return bool(self._user32.SetForegroundWindow(hwnd))

    def get_cursor_pos(self) -> tuple[int, int]:
        u32 = self._require_windows()
        pt = _POINT()
        if not u32.GetCursorPos(ctypes.byref(pt)):
            return 0, 0
        return int(pt.x), int(pt.y)

    def _virtual_desktop_bounds(self) -> tuple[int, int, int, int]:
        u32 = self._require_windows()
        vx = u32.GetSystemMetrics(SM_XVIRTUALSCREEN)
        vy = u32.GetSystemMetrics(SM_YVIRTUALSCREEN)
        vw = u32.GetSystemMetrics(SM_CXVIRTUALSCREEN)
        vh = u32.GetSystemMetrics(SM_CYVIRTUALSCREEN)
        return int(vx), int(vy), max(1, int(vw)), max(1, int(vh))

    def _send_mouse(self, flags: int, x: int | None = None, y: int | None = None) -> None:
        u32 = self._require_windows()
        dx, dy = 0, 0
        final_flags = flags
        if x is not None and y is not None:
            vx, vy, vw, vh = self._virtual_desktop_bounds()
            dx, dy = normalize_virtual_coords(x, y, vx, vy, vw, vh)
            final_flags |= MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK
        inp = INPUT(type=INPUT_MOUSE)
        inp.mi = MOUSEINPUT(dx=dx, dy=dy, mouseData=0, dwFlags=final_flags, time=0, dwExtraInfo=0)
        ctypes.set_last_error(0)
        sent = u32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))
        if sent != 1:
            err = ctypes.get_last_error()
            raise InputDriverError(
                f"SendInput 被系统拒绝（错误码 {err}；若炉石以管理员身份运行，请以管理员身份启动本程序）"
            )

    @staticmethod
    def _check_cancel(cancel_check) -> None:
        if cancel_check is not None and cancel_check():
            raise InputDriverError("自动操作已被中止")

    def move_to(self, x: int, y: int, duration: float = 0.18, cancel_check=None, interrupt_px: int = 0) -> None:
        self._check_cancel(cancel_check)
        cur_x, cur_y = self.get_cursor_pos()
        dist = math.hypot(x - cur_x, y - cur_y)
        if duration <= 0 or dist < 3.0:
            self._send_mouse(0, x, y)
            return
        steps = max(6, min(24, int(round(duration / 0.014))))
        path = interpolate_path(cur_x, cur_y, x, y, steps)
        step_sleep = duration / len(path)
        expected_x, expected_y = cur_x, cur_y
        for idx, (px, py) in enumerate(path):
            self._check_cancel(cancel_check)
            if interrupt_px > 0 and idx > 0:
                actual_x, actual_y = self.get_cursor_pos()
                if math.hypot(actual_x - expected_x, actual_y - expected_y) > interrupt_px:
                    raise UserInterruptError("检测到手动移动鼠标")
            self._send_mouse(0, px, py)
            expected_x, expected_y = px, py
            if idx + 1 < len(path):
                self._sleep(step_sleep)

    def click(
        self,
        x: int,
        y: int,
        button: str = "left",
        duration: float = 0.16,
        hold: float = 0.04,
        cancel_check=None,
        interrupt_px: int = 0,
    ) -> None:
        self.move_to(x, y, duration=duration, cancel_check=cancel_check, interrupt_px=interrupt_px)
        self._sleep(0.03)
        self._check_cancel(cancel_check)
        if button == "right":
            down_flag, up_flag = MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP
        else:
            down_flag, up_flag = MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP
        self._send_mouse(down_flag, x, y)
        try:
            if hold > 0:
                self._sleep(hold)
        finally:
            self._send_mouse(up_flag, x, y)

    def right_click(
        self,
        x: int,
        y: int,
        duration: float = 0.10,
        cancel_check=None,
        interrupt_px: int = 0,
    ) -> None:
        self.click(
            x,
            y,
            button="right",
            duration=duration,
            hold=0.03,
            cancel_check=cancel_check,
            interrupt_px=interrupt_px,
        )

    def drag(
        self,
        x1: int,
        y1: int,
        x2: int,
        y2: int,
        move_duration: float = 0.16,
        drag_duration: float = 0.22,
        pre_hold: float = 0.07,
        post_hold: float = 0.07,
        cancel_check=None,
        interrupt_px: int = 0,
    ) -> None:
        self.move_to(x1, y1, duration=move_duration, cancel_check=cancel_check, interrupt_px=interrupt_px)
        if pre_hold > 0:
            self._sleep(pre_hold)
        self._check_cancel(cancel_check)
        self._send_mouse(MOUSEEVENTF_LEFTDOWN, x1, y1)
        try:
            self._sleep(0.06)
            self.move_to(x2, y2, duration=drag_duration, cancel_check=cancel_check, interrupt_px=interrupt_px)
            if post_hold > 0:
                self._sleep(post_hold)
        finally:
            self._send_mouse(MOUSEEVENTF_LEFTUP, x2, y2)


class DryRunInputDriver:
    """In-memory input driver that logs simulated mouse actions without moving the OS cursor."""

    def __init__(self, window: WindowInfo | None = None):
        self.actions: list[tuple] = []
        self._custom_window = window
        self._win32 = Win32InputDriver() if sys.platform == "win32" else None
        self._cursor = (0, 0)

    def find_window(self, titles=("Hearthstone", "炉石传说")) -> WindowInfo | None:
        if self._custom_window is not None:
            return self._custom_window
        if self._win32 is not None:
            found = self._win32.find_window(titles)
            if found is not None:
                return found
        return WindowInfo(
            hwnd=0,
            title="Hearthstone (DryRun)",
            rect=ClientRect(0, 0, 1920, 1080),
            is_foreground=True,
            is_minimized=False,
        )

    def focus_window(self, hwnd: int) -> bool:
        self.actions.append(("focus_window", hwnd))
        return True

    def get_cursor_pos(self) -> tuple[int, int]:
        return self._cursor

    def move_to(self, x: int, y: int, duration: float = 0.18, cancel_check=None, interrupt_px: int = 0) -> None:
        if cancel_check is not None and cancel_check():
            raise InputDriverError("自动操作已被中止")
        self._cursor = (x, y)
        self.actions.append(("move_to", x, y))

    def click(
        self,
        x: int,
        y: int,
        button: str = "left",
        duration: float = 0.16,
        hold: float = 0.04,
        cancel_check=None,
        interrupt_px: int = 0,
    ) -> None:
        if cancel_check is not None and cancel_check():
            raise InputDriverError("自动操作已被中止")
        self._cursor = (x, y)
        self.actions.append(("click", button, x, y))

    def right_click(
        self,
        x: int,
        y: int,
        duration: float = 0.10,
        cancel_check=None,
        interrupt_px: int = 0,
    ) -> None:
        self.click(x, y, button="right", duration=duration, cancel_check=cancel_check, interrupt_px=interrupt_px)

    def drag(
        self,
        x1: int,
        y1: int,
        x2: int,
        y2: int,
        move_duration: float = 0.16,
        drag_duration: float = 0.22,
        pre_hold: float = 0.07,
        post_hold: float = 0.07,
        cancel_check=None,
        interrupt_px: int = 0,
    ) -> None:
        if cancel_check is not None and cancel_check():
            raise InputDriverError("自动操作已被中止")
        self._cursor = (x2, y2)
        self.actions.append(("drag", x1, y1, x2, y2))


def _run_check() -> int:
    _enable_dpi_awareness()
    driver = Win32InputDriver() if sys.platform == "win32" else DryRunInputDriver()
    win = driver.find_window()
    if win is None:
        print("Hearthstone window not found (expected title 'Hearthstone' or '炉石传说').")
        return 1
    print(f"Window: title={win.title!r} hwnd={win.hwnd} foreground={win.is_foreground} minimized={win.is_minimized}")
    print(f"ClientRect: left={win.rect.left} top={win.rect.top} width={win.rect.width} height={win.rect.height}")
    if not win.rect.valid:
        print("ClientRect is invalid (window may be minimized).")
        return 1
    layout = HearthstoneLayout(win.rect)
    print(f"Virtual 4:3 Playfield: origin=({layout.origin_x:.1f}, {layout.origin_y:.1f}) size={layout.play_w:.1f}x{layout.play_h:.1f}")
    samples = {
        "own_hero": layout.own_hero(),
        "enemy_hero": layout.enemy_hero(),
        "own_hero_power": layout.own_hero_power(),
        "end_turn": layout.end_turn(),
        "own_deck": layout.own_deck(),
        "mulligan_confirm": layout.mulligan_confirm(),
        "menu_hub_play": layout.menu_hub_play(),
        "menu_tournament_play": layout.menu_tournament_play(),
        "hand_5": [layout.hand_card(i, 5) for i in range(5)],
    }
    for name, pt in samples.items():
        print(f"  {name}: {pt}")
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="HearthPilot Windows input & layout diagnostics")
    parser.add_argument("--check", action="store_true", help="Detect Hearthstone window and print layout coordinates")
    args = parser.parse_args(argv)
    if args.check:
        return _run_check()
    parser.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())

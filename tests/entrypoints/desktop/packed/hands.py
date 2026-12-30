"""The mouse and the keyboard of this machine, moved as a person does.

Context: a WebDriver gives the page the events it is asked for. What the system does before the page
hears of it — taking what is dragged, answering a shortcut — happens only with the real ones.
"""

import ctypes
import sys
import time
from typing import Any

Point = tuple[float, float]
"""A place of the screen, from its corner."""
CONTROL = 0x11
"""The key as Windows numbers it."""


class _OfWindows:
    def __init__(self) -> None:
        self.user: Any = getattr(ctypes, "windll").user32

    def move(self, x: int, y: int, is_held: bool) -> None:
        self.user.SetCursorPos(x, y)
        self.user.mouse_event(0x0001, 0, 0, 0, 0)

    def button(self, x: int, y: int, is_down: bool) -> None:
        self.user.mouse_event(0x0002 if is_down else 0x0004, 0, 0, 0, 0)

    def zoom_out(self) -> None:
        minus = 0xBD
        for key, is_released in ((CONTROL, 0), (minus, 0), (minus, 2), (CONTROL, 2)):
            self.user.keybd_event(key, 0, is_released, 0)


class _OfMacOS:
    def __init__(self) -> None:
        class Place(ctypes.Structure):
            _fields_ = [("x", ctypes.c_double), ("y", ctypes.c_double)]

        services = "/System/Library/Frameworks/ApplicationServices.framework"
        self.place = Place
        self.graphics: Any = ctypes.CDLL(f"{services}/ApplicationServices")
        event, number = ctypes.c_void_p, ctypes.c_uint32
        self.graphics.CGEventCreateMouseEvent.restype = event
        self.graphics.CGEventCreateMouseEvent.argtypes = [event, number, Place, number]
        self.graphics.CGEventCreateKeyboardEvent.restype = event
        self.graphics.CGEventCreateKeyboardEvent.argtypes = [
            event,
            ctypes.c_uint16,
            ctypes.c_bool,
        ]
        self.graphics.CGEventSetFlags.argtypes = [event, ctypes.c_uint64]
        self.graphics.CGEventPost.argtypes = [number, event]

    def _mouse(self, kind: int, x: int, y: int) -> None:
        event = self.graphics.CGEventCreateMouseEvent(None, kind, self.place(x, y), 0)
        self.graphics.CGEventPost(0, event)

    def move(self, x: int, y: int, is_held: bool) -> None:
        self._mouse(6 if is_held else 5, x, y)

    def button(self, x: int, y: int, is_down: bool) -> None:
        self._mouse(1 if is_down else 2, x, y)

    def zoom_out(self) -> None:
        minus, command = 27, 0x100000
        for is_down in (True, False):
            event = self.graphics.CGEventCreateKeyboardEvent(None, minus, is_down)
            self.graphics.CGEventSetFlags(event, command)
            self.graphics.CGEventPost(0, event)


class _OfLinux:
    def __init__(self) -> None:
        self.x11: Any = ctypes.CDLL("libX11.so.6")
        self.test: Any = ctypes.CDLL("libXtst.so.6")
        self.x11.XOpenDisplay.restype = ctypes.c_void_p
        self.display = ctypes.c_void_p(self.x11.XOpenDisplay(None))

    def move(self, x: int, y: int, is_held: bool) -> None:
        self.test.XTestFakeMotionEvent(self.display, -1, x, y, 0)
        self.x11.XFlush(self.display)

    def button(self, x: int, y: int, is_down: bool) -> None:
        self.test.XTestFakeButtonEvent(self.display, 1, is_down, 0)
        self.x11.XFlush(self.display)

    def zoom_out(self) -> None:
        control, minus = (
            self.x11.XKeysymToKeycode(self.display, symbol) for symbol in (0xFFE3, 0x2D)
        )
        for key, is_down in ((control, 1), (minus, 1), (minus, 0), (control, 0)):
            self.test.XTestFakeKeyEvent(self.display, key, is_down, 0)
        self.x11.XFlush(self.display)


OF_EACH_SYSTEM = {"win32": _OfWindows, "darwin": _OfMacOS, "linux": _OfLinux}


class Hands:
    """What a person does with them on the window that is in front.

    hands = Hands()
    hands.drag((185, 200), (500, 230))
    hands.zoom_out()
    """

    def __init__(self) -> None:
        self.system = OF_EACH_SYSTEM[sys.platform]()
        self.at: Point = (0, 0)

    def move(self, to: Point, is_held: bool = False, steps: int = 25) -> None:
        """Go there little by little: a drag begins with the second or third step of the mouse."""
        begins = self.at
        for step in range(1, steps + 1):
            part = step / steps
            x, y = (
                int(old + (new - old) * part) for old, new in zip(begins, to, strict=True)
            )
            self.system.move(x, y, is_held)
            time.sleep(0.015)
        self.at = to

    def drag(self, start: Point, end: Point) -> None:
        """Take what is at `start` and leave it at `end`."""
        self.move(start)
        self.system.button(int(start[0]), int(start[1]), True)
        time.sleep(0.15)
        self.move(end, is_held=True)
        time.sleep(0.5)  # the system asks what is under it before it lets it go
        self.system.button(int(end[0]), int(end[1]), False)

    def zoom_out(self) -> None:
        """Control — Command on macOS — with the minus."""
        self.system.zoom_out()

"""A plain X11 window for gpu_tool.platform.present_window, through the system's libX11."""

from __future__ import annotations

import ctypes
import ctypes.util

from gpu_tool.platform.present_window import PresentWindowUnavailable

_CLIENT_MESSAGE = 33
_Display = ctypes.c_void_p
_XID = ctypes.c_ulong
_SIGNATURES = {
    "XOpenDisplay": (_Display, [ctypes.c_char_p]),
    "XDefaultRootWindow": (_XID, [_Display]),
    "XCreateSimpleWindow": (_XID, [_Display, _XID, ctypes.c_int, ctypes.c_int, ctypes.c_uint, ctypes.c_uint, ctypes.c_uint,
                                   ctypes.c_ulong, ctypes.c_ulong]),
    "XStoreName": (ctypes.c_int, [_Display, _XID, ctypes.c_char_p]),
    "XInternAtom": (ctypes.c_ulong, [_Display, ctypes.c_char_p, ctypes.c_int]),
    "XSetWMProtocols": (ctypes.c_int, [_Display, _XID, ctypes.POINTER(ctypes.c_ulong), ctypes.c_int]),
    "XMapWindow": (ctypes.c_int, [_Display, _XID]),
    "XSync": (ctypes.c_int, [_Display, ctypes.c_int]),
    "XPending": (ctypes.c_int, [_Display]),
    "XNextEvent": (ctypes.c_int, [_Display, ctypes.c_void_p]),
    "XDestroyWindow": (ctypes.c_int, [_Display, _XID]),
    "XCloseDisplay": (ctypes.c_int, [_Display]),
}


def _library() -> ctypes.CDLL:
    name = ctypes.util.find_library("X11")
    if not name:
        raise PresentWindowUnavailable("This host has no libX11")
    library = ctypes.CDLL(name)
    library.XInitThreads()  # The graphics driver uses the same connection from its own threads.
    for function, (result, arguments) in _SIGNATURES.items():
        entry = getattr(library, function)
        entry.restype, entry.argtypes = result, arguments
    return library


class X11Window:
    system = "xlib"

    def __init__(self, title: str, width: int, height: int) -> None:
        self._x11 = _library()
        display = self._x11.XOpenDisplay(None)
        if not display:
            raise PresentWindowUnavailable("No X display is reachable; DISPLAY is unset or refuses the connection")
        self.display = int(display)
        self.window = int(self._x11.XCreateSimpleWindow(display, self._x11.XDefaultRootWindow(display), 0, 0, width, height, 0, 0, 0))
        self._x11.XStoreName(display, self.window, title.encode("utf-8"))
        # Without this protocol the window manager ends the whole process when the user closes the window.
        self._closed_atom = self._x11.XInternAtom(display, b"WM_DELETE_WINDOW", 0)
        self._x11.XSetWMProtocols(display, self.window, ctypes.byref(ctypes.c_ulong(self._closed_atom)), 1)
        self._x11.XMapWindow(display, self.window)
        self._x11.XSync(display, 0)

    def open(self) -> bool:
        event = (ctypes.c_long * 24)()  # XEvent is a union padded to 24 longs.
        while self._x11.XPending(self.display):
            self._x11.XNextEvent(self.display, ctypes.byref(event))
            message = ctypes.cast(event, ctypes.POINTER(_ClientMessage)).contents
            if message.type == _CLIENT_MESSAGE and message.data[0] == self._closed_atom:
                return False
        return True

    def close(self) -> None:
        self._x11.XDestroyWindow(self.display, self.window)
        self._x11.XCloseDisplay(self.display)


class _ClientMessage(ctypes.Structure):
    _fields_ = [("type", ctypes.c_int), ("serial", ctypes.c_ulong), ("send_event", ctypes.c_int), ("display", _Display),
                ("window", _XID), ("message_type", ctypes.c_ulong), ("format", ctypes.c_int), ("data", ctypes.c_long * 5)]

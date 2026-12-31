"""A plain native window to present into, for work that must show frames to an external profiler.

Unlike a preview window it follows no session and reports no geometry; it only
has to exist, stay responsive and tell when the user closed it.
"""

from __future__ import annotations

from typing import Protocol

from gpu_tool.platform import host


class PresentWindow(Protocol):
    system: str  # "win32" or "xlib": how a graphics API addresses the window
    display: int  # the X display connection; 0 on Windows
    window: int

    def open(self) -> bool:
        """Handle pending window events; False once the user closed the window."""

    def close(self) -> None: ...


class PresentWindowUnavailable(RuntimeError):
    """This process cannot reach a desktop to open a window on."""


def open_present_window(title: str, width: int, height: int) -> PresentWindow:
    if host.IS_WINDOWS:
        from gpu_tool.platform._windows_preview import PlainWindow

        return PlainWindow(title, width, height)
    from gpu_tool.platform._x11_window import X11Window

    return X11Window(title, width, height)

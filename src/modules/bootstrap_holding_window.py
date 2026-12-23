"""Small native Windows window shown while Bootstrap restores the Qt it needs.

Bootstrap runs in pythonw, so before PySide6 is installed (a fresh copy, or an env folder that had to be
recreated) nothing at all was visible for the minutes the download takes. This window needs only Windows
itself: GDI+ draws it in the look of the setup window that follows, with its icon, name, clock, step and bar.

One thread owns the window and its message loop; other threads only change the step and the percent.
"""
from __future__ import annotations

import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
NOTE = "First start: getting the setup window, about 260 MB."


def _format_elapsed(seconds: float) -> str:
    seconds = max(0, int(seconds))
    return f"{seconds // 60}:{seconds % 60:02d}"


class HoldingWindow:
    """Shows itself on start(); close() removes it. Every failure leaves setup running."""

    WIDTH, HEIGHT = 500, 156
    TICK_SECONDS = .04

    def __init__(self, palette: dict[str, str], *, title: str = "MCU Flasher", icon: Path | None = None,
                 accent: str = ""):
        self._colors, self._title, self._icon = palette, title, icon
        self._accent = accent or palette["T_CYAN"]
        self._status = "Starting"
        self._percent: float | None = None
        self._started = time.monotonic()
        self._stop = threading.Event()
        self._ready = threading.Event()
        self._thread: threading.Thread | None = None
        self.shown = False

    def start(self, timeout: float = 5.0) -> bool:
        if sys.platform != "win32":
            return False
        self._thread = threading.Thread(target=self._run, name="BootstrapHoldingWindow", daemon=True)
        self._thread.start()
        self._ready.wait(timeout)
        return self.shown

    def set_status(self, text: str) -> None:
        self._status = str(text or "").strip()

    def set_progress(self, percent: float | None) -> None:
        self._percent = None if percent is None else max(0.0, min(100.0, float(percent)))

    def caption(self) -> str:
        """The window's name in the taskbar and for a screen reader, which cannot read a picture."""
        return f"{self._title} setup: {self._status}" + ("" if self._percent is None else f" {int(self._percent)}%")

    def close(self) -> None:
        self._stop.set()
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(2.0)

    def _run(self) -> None:
        try:
            self._loop()
        except Exception:  # pylint: disable=broad-except
            pass  # Setup continues without it; the durable log has every line.
        finally:
            self.shown = False
            self._ready.set()

    def _loop(self) -> None:
        import ctypes
        from ctypes import byref, wintypes

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
        handle = ctypes.c_void_p
        for call in (user32.CreateWindowExW, user32.GetDC, user32.LoadImageW, user32.SendMessageW,
                     gdi32.CreateCompatibleDC, gdi32.SelectObject):
            call.restype = handle
        user32.SetThreadDpiAwarenessContext.restype = handle
        user32.SetThreadDpiAwarenessContext(handle(-2))  # Sharp text; only this thread draws it.
        scale = user32.GetDpiForSystem() / 96
        width, height = round(self.WIDTH * scale), round(self.HEIGHT * scale)

        # A bare dialog window ("#32770") has no title bar or buttons and needs no window procedure of ours,
        # so only Bootstrap ends it. WS_EX_LAYERED: its own picture gives it its shape, with smooth corners.
        WS_EX_LAYERED_APPWINDOW, WS_POPUP = 0x000C0000, 0x80000000
        WM_SETICON, WM_LBUTTONDOWN, WM_NCLBUTTONDOWN, HTCAPTION = 0x0080, 0x0201, 0x00A1, 2
        left = max(0, (user32.GetSystemMetrics(0) - width) // 2)
        top = max(0, (user32.GetSystemMetrics(1) - height) // 3)
        frame = handle(user32.CreateWindowExW(WS_EX_LAYERED_APPWINDOW, "#32770", self.caption(),
                                              wintypes.DWORD(WS_POPUP), left, top, width, height,
                                              None, None, None, None))
        if not frame:
            return
        icon = None
        try:
            if self._icon is not None:
                icon = handle(user32.LoadImageW(None, str(self._icon), 1, 0, 0, 0x0010))  # IMAGE_ICON, from a file.
                user32.SendMessageW(frame, WM_SETICON, handle(0), icon)
                user32.SendMessageW(frame, WM_SETICON, handle(1), icon)
            moving = wintypes.BOOL(True)
            user32.SystemParametersInfoW(0x1042, 0, byref(moving), 0)  # SPI_GETCLIENTAREAANIMATION
            with _Painter(self._colors, self._accent, self._title, self._icon, scale) as painter:
                message, shown, caption = wintypes.MSG(), None, self.caption()
                while not self._stop.is_set():
                    while user32.PeekMessageW(byref(message), None, 0, 0, 1):
                        if message.message == WM_LBUTTONDOWN:  # Any part of the window moves it, as a title bar does.
                            user32.ReleaseCapture()
                            user32.SendMessageW(frame, WM_NCLBUTTONDOWN, handle(HTCAPTION), None)
                            continue
                        user32.TranslateMessage(byref(message))
                        user32.DispatchMessageW(byref(message))
                    elapsed = time.monotonic() - self._started
                    sweep = elapsed / 1.6 % 1 if self._percent is None and moving else None
                    state = (self._status, self._percent, _format_elapsed(elapsed), sweep)
                    if state != shown:
                        painter.show(user32, gdi32, frame, width, height, *state)
                        if shown is None:
                            user32.ShowWindow(frame, 1)
                            self.shown = True
                            self._ready.set()
                        shown = state
                    if caption != self.caption():
                        caption = self.caption()
                        user32.SetWindowTextW(frame, caption)
                    time.sleep(self.TICK_SECONDS)
        finally:
            user32.DestroyWindow(frame)
            if icon:
                user32.DestroyIcon(icon)


class _Painter:
    """The window's picture, drawn with GDI+: every Windows has it, and it draws smooth edges and text."""

    def __init__(self, colors, accent, title, icon, scale):
        import ctypes
        self.c, self.plus = ctypes, ctypes.WinDLL("gdiplus")
        self.colors, self.accent, self.title, self.icon, self.scale = colors, accent, title, icon, scale

    def __enter__(self):
        c = self.c

        class Startup(c.Structure):
            _fields_ = [("version", c.c_uint32), ("callback", c.c_void_p), ("no_thread", c.c_int), ("no_codecs", c.c_int)]
        self.token = c.c_size_t()
        self.call("GdiplusStartup", c.byref(self.token), c.byref(Startup(1)), None)
        self.logo = self.make("GdipLoadImageFromFile", str(self.icon.with_suffix(".png"))) if self.icon else None
        self.fonts = self.make("GdipNewPrivateFontCollection")
        for weight in ("Medium", "SemiBold"):
            path = ROOT / f"src/fonts/Montserrat/static/Montserrat-{weight}.ttf"
            if path.is_file():
                self.plus.GdipPrivateAddFontFile(self.fonts, str(path))
        self.big, self.normal, self.small = (self.font(*font) for font in
                                             (("Montserrat SemiBold", 18), ("Montserrat Medium", 13), ("Montserrat Medium", 11.5)))
        self.lines = [self.make("GdipCreateStringFormat", 0x1000, 0) for _side in range(3)]  # One line each.
        for side, line in enumerate(self.lines):  # left, centered, right
            self.call("GdipSetStringFormatAlign", line, side)
            self.call("GdipSetStringFormatLineAlign", line, 1)
            self.call("GdipSetStringFormatTrimming", line, 3)  # an ellipsis
        return self

    def __exit__(self, *_error):
        self.plus.GdiplusShutdown(self.token)  # GDI+ frees what it made with it.

    def call(self, name, *arguments):
        code = getattr(self.plus, name)(*(self.c.c_float(value) if isinstance(value, float) else value
                                          for value in arguments))
        if code:
            raise OSError(f"{name}: GDI+ status {code}")

    def make(self, name, *arguments):
        made = self.c.c_void_p()
        self.call(name, *arguments, self.c.byref(made))
        return made

    def font(self, family, size):
        made = self.c.c_void_p()
        if self.plus.GdipCreateFontFamilyFromName(family, self.fonts, self.c.byref(made)):
            made = self.make("GdipCreateFontFamilyFromName", "Segoe UI", None)
        return self.make("GdipCreateFont", made, float(size), 0, 2)

    def argb(self, color, alpha=255):
        return self.c.c_uint32(alpha << 24 | int(color[1:7], 16))

    def shape(self, g, x, y, width, height, radius, fill, until=None, rim=None):
        """A rounded rectangle, in one color or fading down to a second one."""
        path, side = self.make("GdipCreatePath", 0), 2.0 * radius
        for left, top, start in ((x, y, 180.0), (x + width - side, y, 270.0),
                                 (x + width - side, y + height - side, 0.0), (x, y + height - side, 90.0)):
            self.call("GdipAddPathArc", path, float(left), float(top), side, side, start, 90.0)
        self.call("GdipClosePathFigure", path)
        if until is None:
            brush = self.make("GdipCreateSolidFill", self.argb(fill))
        else:
            ends = (self.c.c_float * 4)(0, y - 1, 0, y + height + 1)
            brush = self.make("GdipCreateLineBrush", self.c.byref(ends), self.c.byref(ends, 8), self.argb(fill),
                              self.argb(until), 0)
        self.call("GdipFillPath", g, brush, path)
        self.plus.GdipDeleteBrush(brush)
        if rim is not None:
            pen = self.make("GdipCreatePen1", self.argb(rim), 1.0, 0)
            self.call("GdipDrawPath", g, pen, path)
            self.plus.GdipDeletePen(pen)
        self.plus.GdipDeletePath(path)

    def text(self, g, text, font, color, x, y, width, height, side=0):
        brush = self.make("GdipCreateSolidFill", self.argb(color))
        box = (self.c.c_float * 4)(x, y, width, height)
        self.call("GdipDrawString", g, str(text), -1, font, self.c.byref(box), self.lines[side], brush)
        self.plus.GdipDeleteBrush(brush)

    def draw(self, g, status, percent, clock, sweep):
        colors, wide = self.colors, HoldingWindow.WIDTH - 48
        self.shape(g, .5, .5, HoldingWindow.WIDTH - 1, HoldingWindow.HEIGHT - 1, 18, colors["T_BG_MID"], colors["T_BG_DARK"],
                   colors["T_BORDER"])
        if self.logo:
            self.call("GdipDrawImageRect", g, self.logo, 24.0, 22.0, 44.0, 44.0)
        self.text(g, self.title, self.big, colors["T_TEXT_BRIGHT"], 78, 20, 300, 26)
        self.text(g, NOTE, self.small, colors["T_TEXT_DIM"], 79, 46, 398, 20)
        self.shape(g, HoldingWindow.WIDTH - 80.5, 20.5, 56, 24, 8, colors["T_BG_LIGHT"], rim=colors["T_BORDER"])
        self.text(g, clock, self.small, colors["T_TEXT"], HoldingWindow.WIDTH - 80, 21, 56, 24, 1)
        self.text(g, status, self.normal, colors["T_TEXT"], 21, 84, wide - 54, 24)
        if percent is not None:
            self.text(g, f"{int(percent)}%", self.normal, colors["T_TEXT"], wide - 29, 84, 56, 24, 2)
        self.shape(g, 24, 118, wide, 8, 4, colors["T_BG_LIGHT"], rim=colors["T_BORDER"])
        start, end = (0, percent / 100) if percent is not None else (sweep * 1.3 - .3, sweep * 1.3) if sweep is not None else (0, 0)
        start, end = max(0, start), min(1, end)
        if end > start:
            self.shape(g, 24 + start * wide, 118, max(8, (end - start) * wide), 8, 4, self.accent)

    def show(self, user32, gdi32, frame, width, height, *state):
        c = self.c
        picture = self.make("GdipCreateBitmapFromScan0", width, height, 0, 0x000E200B, None)  # with its own alpha
        g = self.make("GdipGetImageGraphicsContext", picture)
        try:
            for name, value in (("GdipSetSmoothingMode", 4), ("GdipSetTextRenderingHint", 3), ("GdipSetInterpolationMode", 7)):
                self.call(name, g, value)
            self.call("GdipScaleWorldTransform", g, float(self.scale), float(self.scale), 0)
            self.draw(g, *state)
            bitmap = self.make_bitmap(picture)
        finally:
            self.plus.GdipDeleteGraphics(g)
            self.plus.GdipDisposeImage(picture)
        screen = c.c_void_p(user32.GetDC(None))
        source = c.c_void_p(gdi32.CreateCompatibleDC(screen))
        before = c.c_void_p(gdi32.SelectObject(source, bitmap))
        size, start = (c.c_long * 2)(width, height), (c.c_long * 2)(0, 0)
        blend = c.c_uint32(0x01FF0000)  # BLENDFUNCTION: over, fully opaque, with the picture's own alpha.
        user32.UpdateLayeredWindow(frame, screen, None, c.byref(size), source, c.byref(start), 0, c.byref(blend), 2)
        gdi32.SelectObject(source, before)
        gdi32.DeleteObject(bitmap)
        gdi32.DeleteDC(source)
        user32.ReleaseDC(None, screen)

    def make_bitmap(self, picture):
        made = self.c.c_void_p()
        self.call("GdipCreateHBITMAPFromBitmap", picture, self.c.byref(made), 0)
        return made


__all__ = ["HoldingWindow"]

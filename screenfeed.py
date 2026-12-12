"""The screen's picture on a Wayland session.

Under XWayland the X root window holds no picture, so `QScreen.grabWindow`
gives black frames and neither the mortar sight nor the compass can be
read. The compositor's screen cast (PipeWire, asked through the desktop
portal) has the picture. The desktop asks the player which screen to share,
once per launch.
"""

import os

from PyQt6.QtCore import QObject

# Qt's choice of screen capture; through XWayland it would grab the X server.
BACKEND_ENV = "QT_SCREEN_CAPTURE_BACKEND"


def is_wayland(environ):
    """Whether `environ` is that of a Wayland session."""
    return bool(environ.get("WAYLAND_DISPLAY"))


def prefer_pipewire(environ=None):
    """Make Qt capture through PipeWire on a Wayland session.

    Call before the first capture. A backend the user chose is kept.
    `environ` is changed in place (`os.environ` by default).
    """
    environ = os.environ if environ is None else environ

    if is_wayland(environ):
        environ.setdefault(BACKEND_ENV, "pipewire")


def screen_feed(platform, environ=None, parent=None):
    """A `ScreenFeed` where `QScreen.grabWindow` has no picture, else None.

    `platform` is Qt's platform name; "offscreen" has no desktop to share.
    """
    environ = os.environ if environ is None else environ

    if platform == "offscreen" or not is_wayland(environ):
        return None

    return ScreenFeed(parent=parent)


def portal_capture(on_frame, on_error):
    """Start a screen cast; returns the function that stops it.

    `on_frame(QVideoFrame)` gets every frame, `on_error(text)` why the cast
    failed (the player refused it, for one). Raises ImportError where Qt
    Multimedia cannot be loaded.
    """
    from PyQt6.QtMultimedia import QMediaCaptureSession, QScreenCapture, QVideoSink

    capture = QScreenCapture()
    session = QMediaCaptureSession()
    sink = QVideoSink()
    session.setScreenCapture(capture)
    session.setVideoSink(sink)
    sink.videoFrameChanged.connect(on_frame)
    capture.errorOccurred.connect(lambda _error, text: on_error(text))
    capture.start()

    # The session is named here so that it lives as long as the cast
    def stop(_session=session):
        sink.videoFrameChanged.disconnect()
        capture.stop()

    return stop


class ScreenFeed(QObject):
    """The latest frame of a screen cast, started when first asked for.

    `open_capture(on_frame, on_error)` starts the cast and returns the
    function that stops it (`portal_capture`).
    """

    def __init__(self, open_capture=portal_capture, parent=None):
        super().__init__(parent)

        self.open_capture = open_capture
        self.stop_capture = None
        self.frame = None
        self.image = None
        self.failed = False

    def latest(self):
        """The screen as a QImage, or None.

        None before the first frame, and after the cast failed or was
        refused: it is not asked for again until `stop`, so the desktop's
        dialog does not come back on every read.
        """
        if not self.failed and self.stop_capture is None:
            try:
                self.stop_capture = self.open_capture(self.on_frame, self.on_error)
            except ImportError as error:
                self.on_error(str(error))

        if self.failed:
            return None

        # A frame is converted once, however often it is read
        if self.image is None and self.frame is not None:
            image = self.frame.toImage()

            if not image.isNull():
                self.image = image

        return self.image

    def on_frame(self, frame):
        """Keep the newest frame of the cast."""
        self.frame = frame
        self.image = None

    def on_error(self, text):
        """Note that the cast failed and why."""
        self.failed = True
        self.frame = self.image = None

        print(f"Screen capture failed: {text}", flush=True)

    def stop(self):
        """End the cast; the next `latest` starts a new one."""
        if self.stop_capture is not None:
            self.stop_capture()

        self.stop_capture = None
        self.frame = self.image = None
        self.failed = False

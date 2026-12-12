"""The Wayland screen cast the sight and compass are read from."""

import sys
import types

import pytest
from PyQt6.QtCore import QRect
from PyQt6.QtGui import QImage, QPixmap

import screenfeed
import sightlay
from compassimage import draw_compass
from sightimage import draw_sight
from sightreader import LabelTemplates
from test_sightlay import AlignedOverlay, ImageScreen

WAYLAND = {"WAYLAND_DISPLAY": "wayland-0", "DISPLAY": ":0"}
X11 = {"DISPLAY": ":0"}


class Frame:
    def __init__(self, image):
        self.image = image
        self.conversions = 0

    def toImage(self):
        self.conversions += 1
        return self.image


class Cast:
    """A screen cast the test drives: `open` stands for `portal_capture`."""

    def __init__(self):
        self.opened = 0
        self.stopped = 0

    def open(self, on_frame, on_error):
        self.opened += 1
        self.on_frame, self.on_error = on_frame, on_error
        return self.stop

    def stop(self):
        self.stopped += 1


class BlackRootScreen(ImageScreen):
    """A screen under XWayland: the right size, but `grabWindow` is black."""

    def geometry(self):
        return QRect(0, 0, self.image.width(), self.image.height())

    def grabWindow(self, _window, x, y, width, height):
        black = QImage(width, height, QImage.Format.Format_RGB32)
        black.fill(0)
        return QPixmap.fromImage(black)


def black_screen(width=1920, height=1080):
    image = QImage(width, height, QImage.Format.Format_RGB32)
    image.fill(0)
    return BlackRootScreen(image)


def feed_showing(image):
    cast = Cast()
    feed = screenfeed.ScreenFeed(cast.open)
    feed.latest()
    cast.on_frame(Frame(image))
    return feed


def test_pipewire_is_chosen_on_a_wayland_session_only():
    wayland, x11 = dict(WAYLAND), dict(X11)

    screenfeed.prefer_pipewire(wayland)
    screenfeed.prefer_pipewire(x11)

    assert wayland[screenfeed.BACKEND_ENV] == "pipewire"
    assert screenfeed.BACKEND_ENV not in x11


def test_a_capture_backend_the_user_chose_is_kept():
    environ = dict(WAYLAND, **{screenfeed.BACKEND_ENV: "x11"})

    screenfeed.prefer_pipewire(environ)

    assert environ[screenfeed.BACKEND_ENV] == "x11"


@pytest.mark.parametrize("platform, environ, casts", [
    ("xcb", WAYLAND, True),
    ("wayland", WAYLAND, True),
    ("xcb", X11, False),
    ("offscreen", WAYLAND, False),
])
def test_only_a_wayland_session_needs_the_cast(qapp, platform, environ, casts):
    assert (screenfeed.screen_feed(platform, environ) is not None) is casts


def test_the_cast_starts_when_first_asked_and_gives_the_latest_frame(qapp):
    cast = Cast()
    feed = screenfeed.ScreenFeed(cast.open)

    assert cast.opened == 0
    assert feed.latest() is None and cast.opened == 1

    first = Frame(draw_sight(1000.0, 640, 360))
    cast.on_frame(first)

    assert feed.latest() is feed.latest()
    assert first.conversions == 1

    cast.on_frame(Frame(draw_sight(900.0, 320, 180)))

    assert feed.latest().width() == 320 and cast.opened == 1


def test_a_refused_cast_gives_nothing_and_is_not_asked_again(qapp, capsys):
    cast = Cast()
    feed = screenfeed.ScreenFeed(cast.open)
    feed.latest()
    cast.on_frame(Frame(draw_sight(1000.0, 640, 360)))

    cast.on_error("cancelled by the user")

    assert feed.latest() is None and feed.latest() is None
    assert cast.opened == 1
    assert "cancelled by the user" in capsys.readouterr().out


def test_a_cast_that_cannot_be_loaded_gives_nothing(qapp):
    def missing(_on_frame, _on_error):
        raise ImportError("libpulse.so.0: cannot open shared object file")

    feed = screenfeed.ScreenFeed(missing)

    assert feed.latest() is None and feed.latest() is None


def test_a_stopped_cast_is_released_and_started_again_when_asked(qapp):
    cast = Cast()
    feed = screenfeed.ScreenFeed(cast.open)
    feed.latest()
    cast.on_frame(Frame(draw_sight(1000.0, 640, 360)))

    feed.stop()
    feed.stop()

    assert cast.stopped == 1
    assert feed.latest() is None and cast.opened == 2


def test_the_portal_cast_wires_qt_capture_to_the_callbacks(monkeypatch):
    calls = []

    class Signal:
        def connect(self, slot):
            self.slot = slot

        def disconnect(self):
            self.slot = None

    class Capture:
        def __init__(self):
            self.errorOccurred = Signal()
            calls.append(self)

        def start(self):
            self.running = True

        def stop(self):
            self.running = False

    class Sink:
        def __init__(self):
            self.videoFrameChanged = Signal()
            calls.append(self)

    class Session:
        def setScreenCapture(self, capture):
            self.capture = capture

        def setVideoSink(self, sink):
            self.sink = sink

    fake = types.ModuleType("PyQt6.QtMultimedia")
    fake.QScreenCapture, fake.QVideoSink, fake.QMediaCaptureSession = Capture, Sink, Session
    monkeypatch.setitem(sys.modules, "PyQt6.QtMultimedia", fake)
    frames, errors = [], []

    stop = screenfeed.portal_capture(frames.append, errors.append)
    capture, sink = calls
    sink.videoFrameChanged.slot("frame")
    capture.errorOccurred.slot(1, "denied")

    assert (frames, errors, capture.running) == (["frame"], ["denied"], True)

    stop()

    assert capture.running is False and sink.videoFrameChanged.slot is None


def test_the_sight_is_read_from_the_cast_when_the_screen_grab_is_black(qapp):
    screen = black_screen()
    overlay = AlignedOverlay(screen, 0, 0)

    assert sightlay.read_sight(sightlay.ScreenSight(overlay).grab(), LabelTemplates()) is None

    sight = sightlay.ScreenSight(overlay, feed_showing(draw_sight(1043.4, 1920, 1080)))
    reading = sightlay.read_sight(sight.grab(), LabelTemplates())

    assert reading is not None
    assert reading.mils == pytest.approx(1043.4, abs=sightlay.TOLERANCE)


def test_the_compass_is_read_from_the_cast(qapp):
    sight = sightlay.ScreenSight(
        AlignedOverlay(black_screen(), 0, 0), feed_showing(draw_compass(211.4, 1920, 1080))
    )
    left, top, right, bottom = sight.compass_region()

    grab = sight.grab_compass()

    assert (grab.image.width, grab.image.height) == (right - left, bottom - top)
    assert grab.centre_x == pytest.approx(960 - left)


def test_a_scaled_desktop_is_cropped_in_the_frames_pixels(qapp):
    overlay = AlignedOverlay(black_screen(960, 540), 0, 0)
    sight = sightlay.ScreenSight(overlay, feed_showing(draw_sight(900.0, 1920, 1080)))
    left, _top, right, _bottom = sight.region()

    grab = sight.grab()

    assert grab.image.width == 2 * (right - left)
    assert grab.scale == pytest.approx(1.0)


def test_the_overlays_place_on_the_screen_moves_the_crop(qapp):
    frame = QImage(1920, 1080, QImage.Format.Format_RGB32)
    frame.fill(0)
    frame.setPixel(110, 60, 0xFFFFFFFF)
    sight = sightlay.ScreenSight(AlignedOverlay(black_screen(), 0, 0), feed_showing(frame))

    image = sight.grab_pixels(black_screen(), 100, 50, 20, 20)

    assert image.pixel(10, 10) == 0xFFFFFFFF


def test_a_frame_of_another_shaped_screen_is_not_read(qapp):
    sight = sightlay.ScreenSight(
        AlignedOverlay(black_screen(), 0, 0), feed_showing(draw_sight(900.0, 1920, 1200))
    )

    assert sight.grab() is None and sight.grab_compass() is None


def test_nothing_is_read_before_the_first_frame(qapp):
    sight = sightlay.ScreenSight(
        AlignedOverlay(black_screen(), 0, 0), screenfeed.ScreenFeed(Cast().open)
    )

    assert sight.grab_image() is None and sight.grab_compass() is None

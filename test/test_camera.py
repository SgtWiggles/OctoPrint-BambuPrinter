import queue
import threading
from unittest.mock import MagicMock, patch

import pytest
from pybambu import BambuClient
from pybambu.const import Features
from tornado.testing import AsyncHTTPTestCase
from tornado.web import Application, HTTPError

from octoprint_bambu_printer import camera
from octoprint_bambu_printer.bambu_print_plugin import BambuPrintPlugin
from octoprint_bambu_printer.camera import Camera, CameraUnavailable
from octoprint_bambu_printer.camera_http import CameraHandler
from octoprint_bambu_printer.printer.bambu_virtual_printer import BambuVirtualPrinter


JPEG = b"\xff\xd8\xff\xe0image\xff\xd9"


class Reader(threading.Thread):
    def __init__(self, client):
        super().__init__()
        self.client = client
        self.stopped = threading.Event()

    def run(self):
        self.client.on_jpeg_received(bytearray(JPEG))
        self.stopped.wait()

    def stop(self):
        self.stopped.set()


@pytest.fixture
def readers(monkeypatch):
    started = queue.Queue()

    class ObservableReader(Reader):
        def run(self):
            started.put(self)
            super().run()

    monkeypatch.setattr(camera, "ChamberImageThread", ObservableReader)
    return started


@pytest.fixture
def webcam(readers):
    webcam = Camera()
    webcam.configure("on_demand", "P1S", "localhost", "test")
    yield webcam
    webcam.configure("disabled")


def test_one_connection_for_viewers_and_snapshots(webcam, readers):
    assert readers.empty()
    with webcam.subscribe() as first:
        with webcam.subscribe() as second:
            assert webcam.snapshot(timeout=2) == JPEG
            reader = readers.get(timeout=2)
            assert webcam.latest(first) is webcam.latest(second)
            assert readers.empty()
        assert not reader.stopped.is_set()
        updated = bytearray(JPEG + b"changed")
        reader.client.on_jpeg_received(updated)
        updated.clear()
        assert webcam.latest(first) == JPEG + b"changed"
    assert reader.stopped.wait(2)


def test_settings_change_invalidates_stream_and_cached_frames(webcam, readers):
    with webcam.subscribe() as old:
        reader = readers.get(timeout=2)
        webcam.configure("always", "P1S", "another-printer", "test")
        other = readers.get(timeout=2)
        assert not reader.is_alive()
        assert other.client.host == "another-printer"
        reader.client.on_jpeg_received(b"old")
        with pytest.raises(CameraUnavailable):
            webcam.latest(old)
        assert webcam.snapshot(2) == JPEG
    assert not other.stopped.is_set()
    webcam.configure("on_demand", "P1S", "another-printer", "test")
    assert other.stopped.wait(2)


def test_stale_frame_times_out_and_releases_reader(webcam, readers, monkeypatch):
    monkeypatch.setattr(camera, "FRESH_FOR", -1)
    with pytest.raises(CameraUnavailable):
        webcam.snapshot(timeout=0.2)
    assert readers.get(timeout=2).stopped.wait(2)


def test_unchanged_settings_do_not_interrupt_reader(webcam, readers):
    with webcam.subscribe() as source:
        assert webcam.snapshot(2) == JPEG
        webcam.configure("always", "P1S", "localhost", "test")
        assert webcam.latest(source) == JPEG
    reader = readers.get(timeout=2)
    assert not reader.stopped.is_set()
    webcam.configure("disabled")
    assert reader.stopped.wait(2)
    assert readers.empty()


@pytest.mark.parametrize("mode,model,host,code", [
    ("disabled", "P1S", "localhost", "test"),
    ("invalid", "P1S", "localhost", "test"),
    ("always", "X1C", "localhost", "test"),
    ("always", "P1S", "", "test"),
    ("on_demand", "P1S", "localhost", ""),
])
def test_unavailable_camera_never_connects(webcam, readers, mode, model, host, code):
    webcam.configure(mode, model, host, code)
    with pytest.raises(CameraUnavailable):
        webcam.snapshot(0)
    assert not webcam.enabled and readers.empty()


def test_virtual_printer_mqtt_reconnect_never_starts_a_second_camera(tmp_path):
    settings = MagicMock()
    settings.get.side_effect = lambda path: {
        "device_type": "P1S", "host": "localhost", "serial": "test",
        "username": "bblp", "access_code": "test",
    }.get(path[0], "")
    with (
        patch.object(BambuClient, "connect") as connect,
        patch.object(BambuClient, "subscribe_and_request_info") as subscribe,
        patch("pybambu.bambu_client.WatchdogThread") as watchdog,
        patch("pybambu.bambu_client.ChamberImageThread") as duplicate,
    ):
        printer = BambuVirtualPrinter(settings, MagicMock(), tmp_path)
        try:
            client = printer.bambu_client
            for _ in range(2):
                client._on_connect()
                assert client.get_device().supports_feature(Features.AMS)
                client._on_disconnect()
            assert subscribe.call_count == watchdog.return_value.start.call_count == 2
            duplicate.assert_not_called()
        finally:
            printer.close()
        connect.assert_called_once()


def test_provider_configuration_and_shutdown(readers):
    plugin = BambuPrintPlugin()
    assert plugin.get_webcam_configurations() == []
    plugin._camera.configure("always", "P1S", "localhost", "test")
    webcam, = plugin.get_webcam_configurations()
    assert webcam.canSnapshot
    assert webcam.compat.stream == "/plugin/bambu_printer/stream"
    assert webcam.compat.snapshot == "/plugin/bambu_printer/snapshot"
    assert b"".join(plugin.take_webcam_snapshot(webcam.name)) == JPEG
    plugin.on_shutdown()
    assert readers.get(timeout=2).stopped.wait(2)


class TestCameraRoutes(AsyncHTTPTestCase):
    def get_app(self):
        self.camera = Camera()
        self.camera.configure("on_demand", "P1S", "localhost", "test")
        self.validator = MagicMock()
        return Application([
            (r"/(stream|snapshot)", CameraHandler,
             {"camera": self.camera, "validate": self.validator}),
        ])

    def test_access_is_checked_before_opening_camera(self):
        self.validator.side_effect = HTTPError(403)
        with patch.object(self.camera, "subscribe") as subscribe:
            for path in ("/stream", "/snapshot"):
                assert self.fetch(path).code == 403
            subscribe.assert_not_called()

    def test_snapshot(self):
        with patch.object(camera, "ChamberImageThread", Reader):
            response = self.fetch("/snapshot")
            assert response.code == 200
            assert response.headers["Content-Type"] == "image/jpeg"
            assert "no-store" in response.headers["Cache-Control"]
            assert response.body == JPEG

    def test_stream_framing_and_shutdown(self):
        chunks = []

        def collect(chunk):
            chunks.append(chunk)
            if JPEG in b"".join(chunks):
                self.camera.configure("disabled")

        with patch.object(camera, "ChamberImageThread", Reader):
            response = self.fetch("/stream", streaming_callback=collect)
            assert response.headers["Content-Type"] == "multipart/x-mixed-replace; boundary=frame"
            assert b"".join(chunks) == (
                b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: %d\r\n\r\n" % len(JPEG)
                + JPEG + b"\r\n--frame--\r\n"
            )

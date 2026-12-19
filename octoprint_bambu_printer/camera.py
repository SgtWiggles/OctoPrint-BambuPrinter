"""Share one pybambu chamber reader between HTTP viewers and timelapse captures."""

import threading
from contextlib import contextmanager
from functools import partial
from time import monotonic
from types import SimpleNamespace

from pybambu.bambu_client import ChamberImageThread
from pybambu.const import Features


MODELS = ("P1P", "P1S", "A1", "A1MINI")
FRAME_TIMEOUT = 12
FRESH_FOR = 5


def disable_automatic_camera(client):
    # pybambu 1.0.1 checks this in _on_connect, including on MQTT reconnect.
    # Mask only the camera on this instance, leaving all other features intact.
    device = client.get_device()
    supports = device.supports_feature
    device.supports_feature = lambda feature: (
        feature != Features.CAMERA_IMAGE and supports(feature)
    )


class CameraUnavailable(Exception):
    pass


class Camera:
    def __init__(self):
        self._changed = threading.Condition()
        self._source = None
        self._always_on = False
        self._viewers = 0
        self._worker = None
        self._frame = None
        self._received = 0

    @property
    def enabled(self):
        return self._source is not None

    def configure(self, mode, model=None, host=None, access_code=None):
        source = None
        if mode in ("on_demand", "always") and model in MODELS and host and access_code:
            source = (model, host, access_code)
        with self._changed:
            if source != self._source:
                self._source = source
                self._viewers = 0
                self._frame = None
            self._always_on = mode == "always"
            self._update()

    def _wanted(self):
        return self.enabled and (self._always_on or self._viewers > 0)

    def _update(self):
        if not self._wanted():
            self._frame = None
        elif self._worker is None:
            self._worker = threading.Thread(
                target=self._run, name="bambu_printer.camera", daemon=True
            )
            self._worker.start()
        self._changed.notify_all()

    @contextmanager
    def subscribe(self):
        with self._changed:
            if not self.enabled:
                raise CameraUnavailable()
            source = self._source
            self._viewers += 1
            self._update()
        try:
            yield source
        finally:
            with self._changed:
                if self._source is source:
                    self._viewers -= 1
                    self._update()

    def latest(self, source):
        with self._changed:
            if source is not self._source:
                raise CameraUnavailable()
            if monotonic() - self._received <= FRESH_FOR:
                return self._frame

    def snapshot(self, timeout=FRAME_TIMEOUT):
        with self.subscribe() as source, self._changed:
            frame = self._changed.wait_for(lambda: self.latest(source), timeout)
            if not frame:
                raise CameraUnavailable()
            return frame

    def _publish(self, source, image):
        with self._changed:
            if self._source is source and self._wanted():
                self._frame = bytes(image)
                self._received = monotonic()
                self._changed.notify_all()

    def _run(self):
        # Only this worker creates readers. Join off the HTTP and MQTT threads
        # before reopening, even if a new viewer arrives during shutdown.
        while True:
            with self._changed:
                if not self._wanted():
                    self._worker = None
                    return
                source = self._source
                model, host, code = source
                # ChamberImageThread only needs these fields from its client.
                # Keep the camera independent of the virtual serial connection.
                client = SimpleNamespace(
                    host=host,
                    _access_code=code,
                    _device=SimpleNamespace(info=SimpleNamespace(device_type=model)),
                    on_jpeg_received=partial(self._publish, source),
                )
                reader = ChamberImageThread(client)
                reader.start()
                started = monotonic()
                while self._source is source and self._wanted() and reader.is_alive():
                    if monotonic() - max(started, self._received) > FRAME_TIMEOUT:
                        break
                    self._changed.wait(1)
                reader.stop()
            reader.join()
            with self._changed:
                if self._source is source and self._wanted():
                    self._changed.wait_for(
                        lambda: self._source is not source or not self._wanted(), 2
                    )

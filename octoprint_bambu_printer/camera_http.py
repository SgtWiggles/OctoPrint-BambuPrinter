"""Tornado routes for non-buffered, permission-checked webcam responses."""

import asyncio
from time import monotonic

import octoprint.server
from octoprint.access.permissions import Permissions
from octoprint.server.util.flask import no_firstrun_access, permission_validator
from octoprint.server.util.tornado import access_validation_factory, validation_chain
from tornado.iostream import StreamClosedError
from tornado.web import HTTPError, RequestHandler

from .camera import CameraUnavailable, FRAME_TIMEOUT


def camera_routes(camera, plugin_manager):
    app = octoprint.server.app
    validators = [
        access_validation_factory(
            app, no_firstrun_access(permission_validator), Permissions.WEBCAM
        )
    ]
    for hook in plugin_manager.get_hooks("octoprint.server.http.access_validator").values():
        validators.append(access_validation_factory(app, hook))
    return [
        (r"/(stream|snapshot)", CameraHandler, {
            "camera": camera,
            "validate": validation_chain(*validators),
        })
    ]


class CameraHandler(RequestHandler):
    def initialize(self, camera, validate):
        self.camera = camera
        self.validate = validate
        self.closed = False

    def on_connection_close(self):
        self.closed = True

    async def get(self, action):
        self.validate(self.request)
        self.set_header("Cache-Control", "private, no-store")
        self.set_header("Cross-Origin-Resource-Policy", "same-origin")
        self.set_header("X-Accel-Buffering", "no")
        self.set_header("X-Content-Type-Options", "nosniff")
        if not self.camera.enabled:
            raise HTTPError(503, reason="Camera disabled or unconfigured")

        previous = None
        deadline = monotonic() + FRAME_TIMEOUT
        try:
            with self.camera.subscribe() as source:
                while not self.closed:
                    frame = self.camera.latest(source)
                    if frame is None or frame is previous:
                        if monotonic() >= deadline:
                            raise CameraUnavailable()
                        # Never block OctoPrint's event loop or queue old frames.
                        await asyncio.sleep(0.1)
                        continue
                    if action == "snapshot":
                        self.set_header("Content-Type", "image/jpeg")
                        self.write(frame)
                        return
                    if previous is None:
                        self.set_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
                    self.write(b"--frame\r\nContent-Type: image/jpeg\r\n")
                    self.write(b"Content-Length: %d\r\n\r\n" % len(frame))
                    self.write(frame)
                    self.write(b"\r\n")
                    await asyncio.wait_for(self.flush(), FRAME_TIMEOUT)
                    previous = frame
                    deadline = monotonic() + FRAME_TIMEOUT
        except CameraUnavailable:
            if previous is None:
                raise HTTPError(503, reason="Camera unavailable")
            self.write(b"--frame--\r\n")
        except (StreamClosedError, asyncio.TimeoutError):
            return

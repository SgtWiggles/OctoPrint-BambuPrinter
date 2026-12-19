# Development

- Use the repo's .venv for OctoPrint and pytest. Install OctoPrint before installing this plugin with --no-build-isolation -e . because setup.py imports octoprint_setuptools.
- With OctoPrint 1.10.3, use limits>=3.13,<4. Newer releases removed the fixed-window-elastic-expiry strategy.
- pybambu 1.0.1 starts ChamberImageThread on every MQTT connect and has no enable_camera keyword. Keep its automatic reader masked per client and share the plugin reader across snapshots and viewers.
- OctoPrint buffers Flask responses. Use Tornado for MJPEG and bind the webcam view model to the first child of its tab so visibility changes release the camera.
- Run tests and start OctoPrint to verify changes. Keep validation output under build/ and report blockers separately.

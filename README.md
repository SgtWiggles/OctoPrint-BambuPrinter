# OctoPrint-BambuPrinter

This plugin is an attempt to connect BambuLab printers to OctoPrint. It's still a work in progress, and there may be bugs/quirks that you will have to work around while using the plugin and during development. 

## System Requirements

* Python 3.9 or higher (OctoPi 1.0.0)

## Setup

Install this build from a local ZIP in **Settings → Plugin Manager → Get More → From file**.
Restart OctoPrint when the printer is idle. The upstream release does not include these camera changes.

## Chamber camera

1. In **Settings → Bambu Printer**, select P1S, P1P, A1 or A1 mini and enter the printer's local address and LAN access code. X1-series RTSP cameras use a different protocol and are not supported here.
2. Set **Chamber camera** to **On demand** (default), **Always on** or **Disabled**. Save and reload the OctoPrint page after first enabling the camera.
3. With webcams enabled in OctoPrint, open **Control → Bambu Camera**. Users need the Webcam permission. For OctoPrint timelapses, select **Bambu Camera** as the snapshot camera under **Webcam & Timelapse**.

On demand opens the printer camera for the first viewer or snapshot. Switching tabs or closing the last viewer releases it after any pending capture. Always on keeps the reader active even with no viewers. Disabled stops the reader. The camera works independently of the virtual serial connection.

Multiple OctoPrint viewers share one connection. OrcaSlicer, Bambu Handy and other clients can still compete for camera access. Close those viewers before retrying a failed stream. If you previously edited the installed pybambu package, restore stock pybambu 1.0.1. No external streamer or additional Docker port is required. The container needs outbound TCP 6000 to the printer.

OctoPrint serves authenticated MJPEG at `/plugin/bambu_printer/stream` and JPEG snapshots at `/plugin/bambu_printer/snapshot`. Use your OctoPrint session or an authorized API key. Reverse proxies should disable buffering for the stream. No printer credentials belong in the URL.

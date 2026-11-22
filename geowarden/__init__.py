"""GeoWarden: keeps AI services reachable only from the location you choose (Ubuntu and macOS)."""

import os
import sys

__version__ = "1.3.0"

IS_MAC = sys.platform == "darwin"

APP_ID = "io.github.geowarden.GeoWarden"

if IS_MAC:
    _SUPPORT = "/Library/Application Support/GeoWarden"
    _DEFAULT_SOCKET = "/var/run/geowarden/geowarden.sock"
    CONFIG_PATH = f"{_SUPPORT}/config.json"
    STATE_DIR = f"{_SUPPORT}/state"
else:
    _DEFAULT_SOCKET = "/run/geowarden/geowarden.sock"
    CONFIG_PATH = "/etc/geowarden/config.json"
    STATE_DIR = "/var/lib/geowarden"

SOCKET_PATH = os.environ.get("GEOWARDEN_SOCKET", _DEFAULT_SOCKET)

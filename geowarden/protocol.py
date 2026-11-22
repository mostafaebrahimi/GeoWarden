"""Line-delimited JSON over a Unix socket between the GUI/CLI and the root service."""

from __future__ import annotations

import json
import socket

from . import SOCKET_PATH


class ServiceUnavailable(Exception):
    pass


class RequestFailed(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def call(command: str, timeout: float = 5.0, path: str = SOCKET_PATH, **params) -> dict:
    payload = json.dumps({"command": command, "params": params}) + "\n"
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(timeout)
            sock.connect(path)
            sock.sendall(payload.encode("utf-8"))
            buf = b""
            while not buf.endswith(b"\n"):
                chunk = sock.recv(65536)
                if not chunk:
                    break
                buf += chunk
    except (FileNotFoundError, ConnectionRefusedError, socket.timeout, OSError) as exc:
        raise ServiceUnavailable(str(exc)) from exc
    try:
        reply = json.loads(buf.decode("utf-8"))
    except json.JSONDecodeError as exc:
        raise ServiceUnavailable("malformed reply") from exc
    if not reply.get("ok"):
        raise RequestFailed(reply.get("code", "error"), reply.get("error", "unknown error"))
    return reply.get("result", {})

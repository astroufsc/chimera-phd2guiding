# SPDX-FileCopyrightText: 2026-present William Schoenell <wschoenell@gmail.com>
# SPDX-License-Identifier: GPL-2.0-or-later
"""Minimal JSON-RPC client for the PHD2/OpenPHD2 event server.

PHD2 listens on TCP port 4400 (first instance) and speaks
newline-delimited JSON: asynchronous event notifications (objects with an
"Event" key) interleaved with JSON-RPC 2.0 responses to client requests.

See https://github.com/OpenPHDGuiding/phd2/wiki/EventMonitoring
"""

import json
import socket
import threading
from collections.abc import Callable
from typing import Any


class PHD2Error(Exception):
    """Raised when PHD2 returns a JSON-RPC error or the connection fails."""


class PHD2Client:
    """Threaded client for the PHD2 event server.

    A background thread reads the socket and dispatches PHD2 events to
    ``event_callback(event_name, payload)`` while routing JSON-RPC
    responses back to the caller of :meth:`call`.
    """

    def __init__(
        self,
        host: str = "127.0.0.1",
        port: int = 4400,
        event_callback: Callable[[str, dict[str, Any]], None] | None = None,
        timeout: float = 10.0,
    ) -> None:
        self.host = host
        self.port = port
        self.timeout = timeout
        self.event_callback = event_callback

        self._socket: socket.socket | None = None
        self._reader: threading.Thread | None = None
        self._send_lock = threading.Lock()
        self._pending_lock = threading.Lock()
        self._pending: dict[int, dict[str, Any]] = {}
        self._next_id = 0
        self._connected = threading.Event()

    def connect(self) -> None:
        """Connect to the PHD2 event server and start the reader thread."""
        if self.is_connected():
            return

        try:
            self._socket = socket.create_connection(
                (self.host, self.port), timeout=self.timeout
            )
        except OSError as e:
            self._socket = None
            raise PHD2Error(
                f"Could not connect to PHD2 at {self.host}:{self.port}: {e}"
            ) from e

        self._socket.settimeout(None)
        self._connected.set()
        self._reader = threading.Thread(
            target=self._read_loop, name="PHD2Client reader", daemon=True
        )
        self._reader.start()

    def disconnect(self) -> None:
        """Close the connection and stop the reader thread."""
        self._connected.clear()
        if self._socket is not None:
            try:
                self._socket.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                self._socket.close()
            except OSError:
                pass
            self._socket = None
        self._fail_pending("connection closed")

    def is_connected(self) -> bool:
        return self._connected.is_set()

    def call(
        self, method: str, params: Any = None, timeout: float | None = None
    ) -> Any:
        """Invoke a PHD2 JSON-RPC method and return its result.

        Raises:
            PHD2Error: If not connected, the request times out or PHD2
                returns an error response.
        """
        if not self.is_connected():
            raise PHD2Error("Not connected to PHD2.")

        with self._pending_lock:
            self._next_id += 1
            request_id = self._next_id
            pending: dict[str, Any] = {"done": threading.Event()}
            self._pending[request_id] = pending

        request: dict[str, Any] = {"method": method, "id": request_id}
        if params is not None:
            request["params"] = params

        data = json.dumps(request).encode() + b"\r\n"

        try:
            with self._send_lock:
                assert self._socket is not None
                self._socket.sendall(data)
        except OSError as e:
            with self._pending_lock:
                self._pending.pop(request_id, None)
            raise PHD2Error(f"Failed to send request to PHD2: {e}") from e

        if not pending["done"].wait(timeout or self.timeout):
            with self._pending_lock:
                self._pending.pop(request_id, None)
            raise PHD2Error(f"Timeout waiting for PHD2 reply to '{method}'.")

        if "error" in pending:
            error = pending["error"]
            if isinstance(error, dict):
                raise PHD2Error(error.get("message", str(error)))
            raise PHD2Error(str(error))

        return pending.get("result")

    def _read_loop(self) -> None:
        assert self._socket is not None
        stream = self._socket.makefile("r", encoding="utf-8", errors="replace")
        try:
            for line in stream:
                line = line.strip()
                if not line:
                    continue
                try:
                    message = json.loads(line)
                except ValueError:
                    continue
                self._dispatch(message)
        except OSError:
            pass
        finally:
            self._connected.clear()
            self._fail_pending("connection lost")
            if self.event_callback is not None:
                try:
                    self.event_callback("__disconnected__", {})
                except Exception:
                    pass

    def _dispatch(self, message: dict[str, Any]) -> None:
        if "Event" in message:
            if self.event_callback is not None:
                try:
                    self.event_callback(message["Event"], message)
                except Exception:
                    pass
            return

        request_id = message.get("id")
        with self._pending_lock:
            pending = self._pending.pop(request_id, None)
        if pending is None:
            return
        if "error" in message:
            pending["error"] = message["error"]
        else:
            pending["result"] = message.get("result")
        pending["done"].set()

    def _fail_pending(self, reason: str) -> None:
        with self._pending_lock:
            pending, self._pending = dict(self._pending), {}
        for entry in pending.values():
            entry["error"] = reason
            entry["done"].set()

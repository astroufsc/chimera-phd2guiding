# SPDX-FileCopyrightText: 2026-present William Schoenell <wschoenell@gmail.com>
# SPDX-License-Identifier: GPL-2.0-or-later
"""Tests for the PHD2 JSON-RPC client against a fake PHD2 event server."""

import json
import socket
import socketserver
import threading

import pytest

from chimera_phd2guiding.phd2_client import PHD2Client, PHD2Error


class FakePHD2Handler(socketserver.StreamRequestHandler):
    def handle(self):
        # PHD2 greets new connections with a few events
        self.wfile.write(
            json.dumps({"Event": "Version", "PHDVersion": "2.6.14"}).encode() + b"\r\n"
        )
        self.wfile.write(
            json.dumps({"Event": "AppState", "State": "Stopped"}).encode() + b"\r\n"
        )

        for line in self.rfile:
            request = json.loads(line)
            response = {"jsonrpc": "2.0", "id": request["id"]}
            match request["method"]:
                case "get_app_state":
                    response["result"] = "Stopped"
                case "get_exposure":
                    response["result"] = 1000
                case "guide":
                    response["result"] = 0
                case _:
                    response["error"] = {"code": 1, "message": "method not found"}
            self.wfile.write(json.dumps(response).encode() + b"\r\n")


@pytest.fixture
def fake_phd2():
    server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), FakePHD2Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server.server_address
    server.shutdown()
    server.server_close()


def test_connect_and_receive_events(fake_phd2):
    host, port = fake_phd2
    events = {}
    seen = threading.Event()

    def on_event(name, payload):
        events[name] = payload
        if name == "AppState":
            seen.set()

    client = PHD2Client(host=host, port=port, event_callback=on_event)
    client.connect()
    assert client.is_connected()

    assert seen.wait(5.0)
    assert events["Version"]["PHDVersion"] == "2.6.14"
    assert events["AppState"]["State"] == "Stopped"

    client.disconnect()
    assert not client.is_connected()


def test_rpc_call(fake_phd2):
    host, port = fake_phd2
    client = PHD2Client(host=host, port=port)
    client.connect()

    assert client.call("get_app_state") == "Stopped"
    assert client.call("get_exposure") == 1000
    assert client.call("guide", {"settle": {"pixels": 1.5}}) == 0

    client.disconnect()


def test_rpc_error(fake_phd2):
    host, port = fake_phd2
    client = PHD2Client(host=host, port=port)
    client.connect()

    with pytest.raises(PHD2Error, match="method not found"):
        client.call("no_such_method")

    client.disconnect()


def test_connect_refused():
    # grab a port that is guaranteed to be closed
    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    _, port = probe.getsockname()
    probe.close()

    client = PHD2Client(host="127.0.0.1", port=port)
    with pytest.raises(PHD2Error, match="Could not connect"):
        client.connect()


def test_call_when_disconnected():
    client = PHD2Client()
    with pytest.raises(PHD2Error, match="Not connected"):
        client.call("get_app_state")

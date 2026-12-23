import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from moto import mock_aws

from invoice_sync import aws
from scripts import run_local


@pytest.fixture
def cloud(monkeypatch):
    """A clean simulated AWS for each test."""
    with mock_aws():
        monkeypatch.setenv("AWS_PROFILE", "")
        run_local.create_resources()
        aws.client.cache_clear()
        aws._secrets.clear()
        yield
    aws.client.cache_clear()


@pytest.fixture
def hubspot(monkeypatch):
    """A small HTTP server that behaves like HubSpot's upsert and association endpoints."""
    state = {"calls": [], "records": {}, "answers": []}

    class Handler(BaseHTTPRequestHandler):
        def respond(self):
            body = self.rfile.read(int(self.headers.get("content-length", 0)))
            payload = json.loads(body) if body else None
            state["calls"].append((self.command, self.path, payload, self.headers.get("authorization")))
            status, headers, answer = state["answers"].pop(0) if state["answers"] else (200, {}, None)
            if answer is None:
                answer = {}
                if payload:
                    item = payload["inputs"][0]
                    key = (self.path, item["id"])
                    state["records"].setdefault(key, {"id": str(len(state["records"]) + 100)})
                    state["records"][key]["properties"] = item["properties"]
                    answer = {"results": [{"id": state["records"][key]["id"]}]}
            self.send_response(status)
            for name, value in headers.items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(json.dumps(answer).encode())

        do_POST = do_PUT = respond

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("HUBSPOT_URL", f"http://127.0.0.1:{server.server_port}")
    yield state
    server.shutdown()

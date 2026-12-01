"""Exercise installed offline components and app RPC against a synthetic LAN API.

Runs inside a VM without a NIC. Uses a disposable app data directory and a fake
key, never the deployment user's key or actual intranet endpoint.
"""
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import socket
import subprocess
from threading import Thread
import time
import uuid


class Rpc:
    def __init__(self, data):
        endpoint = json.loads((data / "sag-service.json").read_text())
        self.socket = socket.create_connection(("127.0.0.1", endpoint["port"]), timeout=900)
        self.stream = self.socket.makefile("rwb")
        self.send({"frame": "hello", "protocol_version": endpoint["protocol_version"], "token": endpoint["token"]})
        assert self.read()["frame"] == "welcome"

    def send(self, message):
        payload = json.dumps(message, ensure_ascii=False)
        for offset in range(0, len(payload), 8000):
            block = {"data": payload[offset:offset+8000], "last": offset+8000 >= len(payload)}
            self.stream.write(json.dumps(block).encode() + b"\n")
        self.stream.flush()

    def read(self):
        chunks = []
        while True:
            raw = self.stream.readline(256 * 1024)
            if not raw:
                raise RuntimeError("Service disconnected during offline acceptance")
            block = json.loads(raw)
            chunks.append(block["data"])
            if block["last"]:
                return json.loads("".join(chunks))

    def call(self, operation, args=None):
        identity = str(uuid.uuid4())
        body = {"operation": operation}
        if args is not None:
            body["args"] = args
        self.send({"frame": "request", "id": identity, "operation": body})
        while True:
            response = self.read()
            if response.get("frame") != "response" or response["id"] != identity:
                continue
            result = response["result"]
            if "Err" in result:
                raise RuntimeError(result["Err"])
            return result["Ok"].get("data")

    def close(self):
        self.stream.close()
        self.socket.close()


class Gateway(BaseHTTPRequestHandler):
    calls = []

    def log_message(self, *_args):
        pass

    def do_GET(self):
        body = json.dumps({"data": [{"id": "deepseek"}]}).encode()
        self.send_response(200)
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        assert self.headers.get("Authorization") == "Bearer offline-acceptance-fake-key"
        payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        assert self.path == "/v1/chat/completions" and payload["model"] == "deepseek"
        self.calls.append({"stream": bool(payload.get("stream")), "tools": bool(payload.get("tools"))})
        messages = payload["messages"]
        if not payload.get("stream"):
            content = json.dumps({"queries": ["Amberfox calibration"]})
            body = json.dumps({"choices": [{"message": {"role": "assistant", "content": content},
                                           "finish_reason": "stop"}]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)
            return
        first = payload.get("tools") and not any(message.get("role") == "tool" for message in messages)
        if first:
            names = [tool["function"]["name"] for tool in payload["tools"]]
            assert "sag2_search" in names
            delta = {"tool_calls": [{"index": 0, "id": "offline-probe-search", "type": "function",
                     "function": {"name": "sag2_search", "arguments": json.dumps({"query": "Amberfox calibration", "top_k": 3})}}]}
        else:
            delta = {"content": "Amberfox calibration value is 4317."}
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        frames = [delta, {}]
        for index, item in enumerate(frames):
            frame = {"choices": [{"index": 0, "delta": item,
                     "finish_reason": None if index == 0 else ("tool_calls" if first else "stop")}]}
            self.wfile.write(b"data: " + json.dumps(frame).encode() + b"\n\n")
        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()


def verify(data, workspace):
    base = Path("/usr/lib/sag-wiki")
    metadata = json.loads((base / "build.json").read_text())
    if "offline_delivery" not in metadata:
        return
    rpc = Rpc(data)
    gateway = ThreadingHTTPServer(("127.0.0.1", 0), Gateway)
    thread = Thread(target=gateway.serve_forever, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 900
        while time.monotonic() < deadline:
            status = rpc.call("docling_status")
            assert not status.get("error"), status.get("error")
            ready = {profile["id"] for profile in status["profiles"] if profile["installed"]}
            if not status["running"] and ready == {"documents", "media"}:
                break
            time.sleep(2)
        else:
            raise AssertionError("Bundled document/media preparation did not complete")
        print("PASS: automatic offline document and media activation with real conversion probes", flush=True)
        settings = rpc.call("get_settings")
        assert settings["answer"]["model"] == "deepseek"
        assert settings["jev"]["model"] == "bge-reranker-v2-m3"
        assert settings["jev"]["url"] == "http://127.0.0.1:0/v1/systemone"
        settings["answer"]["url"] = "http://127.0.0.1:%d/v1" % gateway.server_port
        settings["timeout_secs"] = 300
        settings["retrieval"]["max_hops"] = 0
        rpc.call("save_settings", {"settings": settings, "answer_key": "offline-acceptance-fake-key",
                 "jev_key": "", "mineru_key": "", "mcp_credentials": None})
        fixture = workspace / "offline-fixture"
        fixture.mkdir()
        (fixture / "calibration.md").write_text("# Amberfox calibration\n\nThe Amberfox calibration value is 4317.\n")
        cli = base / "usr/lib/SAG Wiki/bin/sag"
        import os
        environment = dict(os.environ, SAG_DATA_DIR=str(data))
        for args in (["config", "--enable"], ["add", str(fixture), "--timeout", "900"]):
            subprocess.run([str(cli)] + args, env=environment, check=True, stdout=subprocess.DEVNULL, timeout=920)
        query = {"id": str(uuid.uuid4()), "kind": "deep_search", "question": "What is the Amberfox calibration value?",
                 "scope": [str(fixture)], "references": [], "model": "deepseek", "conversation_id": None,
                 "replace_from": None, "page": None}
        result = rpc.call("run_query", {"query": query})
        assert result["results"], "Real local BGE returned no fixture evidence"
        print("PASS: managed local BGE startup and deep retrieval of real indexed fixture", flush=True)
        query.update(id=str(uuid.uuid4()), kind="ask")
        answer = rpc.call("run_query", {"query": query})
        message = answer["conversation"]["messages"][-1]
        assert "4317" in message["answer"] and message["status"] == "complete"
        assert any(call["tools"] for call in Gateway.calls)
        assert sum(call["stream"] for call in Gateway.calls) >= 2
        print("PASS: app question answering, local retrieval tool invocation and OpenAI-compatible SSE round trip", flush=True)
        Path("/tmp/uos20-offline-acceptance.txt").write_text(
            "PASS: offline document/media activation, local BGE, deep retrieval, tool invocation and synthetic LAN-model chat\n"
            "Actual deployment endpoint and real API key were not contacted by the NIC-less VM.\n")
    finally:
        rpc.close()
        gateway.shutdown()
        gateway.server_close()

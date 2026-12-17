"""Stands in for llama-server in tests: same endpoints, scripted answers.

Run as: python fake_llama_server.py <port> <script.json> <requests.jsonl>
The script is a list of answers, used in order: {"text": ..., "tool_calls": [...], "finish": ...}
or {"error": {...}}. Every request body is appended to requests.jsonl.
"""

import json
import os
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

PORT, SCRIPT, LOG = int(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
KEY = os.environ["LLAMA_API_KEY"]
used = 0


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _json(self, status, value):
        data = json.dumps(value).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        self._json(200, {"status": "ok"})

    def do_POST(self):
        global used
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.headers.get("Authorization") != f"Bearer {KEY}":
            return self._json(401, {"error": {"code": 401, "message": "Invalid API Key", "type": "authentication_error"}})
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps({"body": body, "env": sorted(k for k in os.environ if k.startswith("LLAMA_"))}) + "\n")
        answer = json.loads(SCRIPT.read_text(encoding="utf-8"))[used]
        used += 1
        if "error" in answer:
            return self._json(400, {"error": answer["error"]})
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()

        def send(delta, finish=None):
            chunk = {"choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}
            self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())

        text = answer.get("text", "")
        for i in range(0, len(text), 7):
            send({"content": text[i : i + 7]})
        for i, call in enumerate(answer.get("tool_calls", [])):
            args = json.dumps(call["arguments"])
            send({"tool_calls": [{"index": i, "id": "x", "function": {"name": call["name"], "arguments": args[:5]}}]})
            send({"tool_calls": [{"index": i, "function": {"arguments": args[5:]}}]})
        send({}, answer.get("finish", "tool_calls" if answer.get("tool_calls") else "stop"))
        self.wfile.write(b"data: [DONE]\n\n")


HTTPServer(("127.0.0.1", PORT), Handler).serve_forever()

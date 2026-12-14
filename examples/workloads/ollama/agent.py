"""Small, single-user MoiraWeave chat runtime backed by a local Ollama model."""

import json
import os
from collections import OrderedDict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Lock
from urllib.request import Request, urlopen

MODEL = os.getenv("MODEL", "gemma4:12b")
ALLOWED = set(os.getenv("ALLOWED_CLIENTS", "127.0.0.1").split(","))
HISTORY: OrderedDict[str, list[dict[str, str]]] = OrderedDict()
LOCK = Lock()


def ollama(path, data=None):
    request = Request(
        "http://127.0.0.1:11434/api/" + path,
        data=json.dumps(data).encode() if data else None,
        headers={"Content-Type": "application/json"},
    )
    with urlopen(request, timeout=180 if data else 3) as response:
        return json.load(response)


def reply(session, text):
    user = {"role": "user", "content": text}
    messages = [*HISTORY.get(session, []), user]
    result = ollama(
        "chat",
        {
            "model": MODEL,
            "messages": messages,
            "stream": False,
            "think": False,
            "options": {"num_predict": 512, "temperature": 0.3},
        },
    )
    content = result["message"]["content"].strip()
    if not content:
        raise ValueError("No model output")
    HISTORY[session] = [*messages, {"role": "assistant", "content": content}][-12:]
    HISTORY.move_to_end(session)
    if len(HISTORY) > 32:
        HISTORY.popitem(last=False)
    return content


class Handler(BaseHTTPRequestHandler):
    def send_json(self, code, **data):
        body = json.dumps(data).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path != "/health":
            return self.send_error(404)
        try:
            available = any(m["name"] == MODEL for m in ollama("tags")["models"])
        except (OSError, ValueError, KeyError):
            available = False
        self.send_json(
            200 if available else 503,
            ok=available,
            status="healthy" if available else "unavailable",
            model=MODEL,
        )

    def do_POST(self):
        if self.path != "/message":
            return self.send_error(404)
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 65536:
                return self.send_error(413)
            data = json.loads(self.rfile.read(size))
            session, text = data["session_id"], data["message"]
            if not all(isinstance(s, str) and s.strip() for s in (session, text)):
                raise ValueError
        except (ValueError, KeyError, TypeError):
            return self.send_error(400)
        if not LOCK.acquire(blocking=False):
            return self.send_json(503, error="Model busy")
        try:
            answer = reply(session, text)
        except (OSError, ValueError, KeyError, TypeError):
            return self.send_json(502, error="Check Ollama and the configured model")
        finally:
            LOCK.release()
        self.send_json(200, accepted=True, status="succeeded", response=answer)


class LocalServer(ThreadingHTTPServer):
    def verify_request(self, request, client_address):
        request.settimeout(15)
        return client_address[0] in ALLOWED


if __name__ == "__main__":
    with LocalServer((os.getenv("BIND", "127.0.0.1"), 18765), Handler) as server:
        server.serve_forever()

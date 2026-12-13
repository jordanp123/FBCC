"""Minimal Chrome DevTools Protocol client, standard library only.

Just enough to drive one page of a headless Chromium started with
--remote-debugging-port: send commands, receive events, and react to events
from handlers (e.g. Fetch.requestPaused). No puppeteer/playwright/websocket
package needed.
"""
import base64
import json
import os
import socket
import struct
import time
import urllib.request


class WebSocket:
    """Client-side WebSocket (RFC 6455): text frames, no extensions."""

    def __init__(self, url):
        if not url.startswith("ws://"):
            raise ValueError(f"only ws:// URLs are supported: {url}")
        hostport, path = url[len("ws://"):].split("/", 1)
        host, port = hostport.rsplit(":", 1)
        self.sock = socket.create_connection((host, int(port)))
        key = base64.b64encode(os.urandom(16)).decode()
        self.sock.sendall((
            f"GET /{path} HTTP/1.1\r\nHost: {hostport}\r\nUpgrade: websocket\r\n"
            f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n\r\n").encode())
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise ConnectionError("connection closed during WebSocket handshake")
            buf += chunk
        head, self.buf = buf.split(b"\r\n\r\n", 1)
        if b" 101 " not in head.split(b"\r\n", 1)[0]:
            raise ConnectionError(f"WebSocket handshake refused: {head[:200]!r}")

    def send(self, text):
        data = text.encode()
        n = len(data)
        header = bytearray([0x81])  # FIN + text frame
        if n < 126:
            header.append(0x80 | n)
        elif n < 1 << 16:
            header.append(0x80 | 126)
            header += struct.pack(">H", n)
        else:
            header.append(0x80 | 127)
            header += struct.pack(">Q", n)
        mask = os.urandom(4)  # clients must mask every frame
        header += mask
        self.sock.sendall(bytes(header) + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))

    def _read(self, n):
        while len(self.buf) < n:
            chunk = self.sock.recv(1 << 20)
            if not chunk:
                raise ConnectionError("WebSocket closed")
            self.buf += chunk
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def recv(self, timeout=None):
        """Return the next complete text message; socket.timeout if none arrives."""
        self.sock.settimeout(timeout)
        message = b""
        while True:
            b1, b2 = self._read(2)
            opcode, n = b1 & 0x0F, b2 & 0x7F
            if n == 126:
                n = struct.unpack(">H", self._read(2))[0]
            elif n == 127:
                n = struct.unpack(">Q", self._read(8))[0]
            payload = self._read(n)
            if opcode == 0x8:
                raise ConnectionError("WebSocket closed by browser")
            if opcode in (0x9, 0xA):  # ping/pong: Chromium doesn't need answers
                continue
            message += payload
            if b1 & 0x80:  # FIN
                return message.decode()


class CDP:
    """One page target. Events go to self.events and to every handler in
    self.handlers; handlers may themselves call call()/send()."""

    def __init__(self, port):
        req = urllib.request.Request(f"http://127.0.0.1:{port}/json/new?about:blank", method="PUT")
        target = json.load(urllib.request.urlopen(req, timeout=10))
        self.target_id = target["id"]
        self.ws = WebSocket(target["webSocketDebuggerUrl"])
        self.next_id = 0
        self.responses = {}
        self.ignored = set()
        self.events = []
        self.handlers = []

    def _send(self, method, params):
        self.next_id += 1
        self.ws.send(json.dumps({"id": self.next_id, "method": method, "params": params}))
        return self.next_id

    def _dispatch(self, message):
        if "id" in message:
            if message["id"] in self.ignored:
                self.ignored.discard(message["id"])
            else:
                self.responses[message["id"]] = message
            return
        self.events.append(message)
        for handler in self.handlers:
            handler(message)

    def call(self, method, **params):
        """Send a command and wait for its result (re-entrant: safe in handlers)."""
        mid = self._send(method, params)
        while mid not in self.responses:
            self._dispatch(json.loads(self.ws.recv(timeout=60)))
        message = self.responses.pop(mid)
        if "error" in message:
            raise RuntimeError(f"{method}: {message['error']}")
        return message.get("result", {})

    def send(self, method, **params):
        """Send a command without waiting for (or checking) its result."""
        self.ignored.add(self._send(method, params))

    def pump(self, seconds):
        """Process incoming events for `seconds`."""
        deadline = time.time() + seconds
        while (left := deadline - time.time()) > 0:
            try:
                self._dispatch(json.loads(self.ws.recv(timeout=left)))
            except socket.timeout:
                break

    def wait_for(self, predicate, timeout):
        """Pump events until predicate() is true or timeout passes; return its last value."""
        deadline = time.time() + timeout
        while not (value := predicate()) and time.time() < deadline:
            self.pump(min(0.25, max(0.01, deadline - time.time())))
        return value

    def eval(self, expression):
        """Evaluate JS in the page and return its value (promises are awaited)."""
        result = self.call("Runtime.evaluate", expression=expression,
                           returnByValue=True, awaitPromise=True)
        if "exceptionDetails" in result:
            raise RuntimeError(f"JS error: {result['exceptionDetails'].get('text')} in {expression[:80]}")
        return result["result"].get("value")

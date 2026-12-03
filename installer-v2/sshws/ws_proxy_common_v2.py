#!/usr/bin/python3
import base64
import hashlib
import hmac
import re
import select
import socket
import socketserver
import struct
import threading
import time

GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
MAX_HEADER = 16384
MAX_FRAME = 1024 * 1024
MAX_MESSAGE = 4 * 1024 * 1024
MAX_CONNECTIONS = 256
IDLE_TIMEOUT = 180
BUFFER_SIZE = 16384
CLOSE_TIMEOUT = 2
FRAGMENT_TIMEOUT = 30
MAX_FRAGMENTS = 1024

class HandshakeError(ValueError):
    pass

class WebSocketError(Exception):
    pass

def response(client, status, message):
    body = message.encode("utf-8", "replace")
    data = (
        f"HTTP/1.1 {status}\r\n"
        "Connection: close\r\n"
        "Content-Type: text/plain; charset=utf-8\r\n"
        f"Content-Length: {len(body)}\r\n\r\n"
    ).encode("ascii") + body
    try:
        client.sendall(data)
    except OSError:
        pass

def recv_before_deadline(sock, count, deadline):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise socket.timeout("Read deadline exceeded")
    previous_timeout = sock.gettimeout()
    try:
        sock.settimeout(remaining)
        return sock.recv(count)
    finally:
        sock.settimeout(previous_timeout)

def read_headers(client):
    deadline = time.monotonic() + 10
    data = bytearray()
    marker = b"\r\n\r\n"
    while True:
        end = data.find(marker)
        if end >= 0:
            if end > MAX_HEADER:
                raise HandshakeError("Header too large")
            header = bytes(data[:end])
            extra = bytes(data[end + len(marker):])
            break
        if len(data) > MAX_HEADER:
            raise HandshakeError("Header too large")
        chunk = recv_before_deadline(client, 4096, deadline)
        if not chunk:
            raise ConnectionError("Client disconnected")
        data.extend(chunk)
    try:
        lines = header.decode("latin-1").split("\r\n")
    except UnicodeError:
        raise HandshakeError("Invalid HTTP header")
    parts = lines[0].split()
    if (
        len(parts) != 3
        or parts[0] != "GET"
        or parts[2] != "HTTP/1.1"
        or not parts[1].startswith("/")
    ):
        raise HandshakeError("Invalid request line")
    headers = {}
    token = re.compile(r"^[!#$%&'*+.^_`|~0-9A-Za-z-]+$")
    for line in lines[1:]:
        if not line or line[0] in " \t" or ":" not in line:
            raise HandshakeError("Invalid header")
        key, value = line.split(":", 1)
        if not token.fullmatch(key):
            raise HandshakeError("Invalid header name")
        key = key.lower()
        value = value.strip(" \t")
        if key in headers:
            raise HandshakeError("Duplicate header")
        if any(ord(ch) < 32 and ch != "\t" for ch in value):
            raise HandshakeError("Invalid header value")
        headers[key] = value
    return headers, bytearray(extra)
def validate_handshake(headers, allowed_hosts, default_host):
    if not headers.get("host"):
        raise HandshakeError("Missing Host header")

    upgrades = {
        item.strip().lower()
        for item in headers.get("upgrade", "").split(",")
    }
    connections = {
        item.strip().lower()
        for item in headers.get("connection", "").split(",")
    }

    if "websocket" not in upgrades or "upgrade" not in connections:
        raise HandshakeError("Invalid WebSocket Upgrade")

    if headers.get("sec-websocket-version") != "13":
        raise HandshakeError("Unsupported WebSocket version")

    key = headers.get("sec-websocket-key", "")
    try:
        decoded = base64.b64decode(key, validate=True)
    except Exception:
        raise HandshakeError("Invalid WebSocket key")

    if (
        len(decoded) != 16
        or base64.b64encode(decoded).decode("ascii") != key
    ):
        raise HandshakeError("Invalid WebSocket key")

    real_host = headers.get("x-real-host", default_host).strip().lower()
    allowed = {host.lower() for host in allowed_hosts}

    if real_host not in allowed:
        raise PermissionError("Host not allowed")

    digest = hashlib.sha1((key + GUID).encode("ascii")).digest()
    return base64.b64encode(digest).decode("ascii")

def read_exact(sock, count, buffer, deadline=None):
    while len(buffer) < count:
        amount = min(BUFFER_SIZE, count - len(buffer))
        if deadline is None:
            chunk = sock.recv(amount)
        else:
            chunk = recv_before_deadline(sock, amount, deadline)
        if not chunk:
            raise ConnectionError("Connection closed")
        buffer.extend(chunk)
    result = bytes(buffer[:count])
    del buffer[:count]
    return result
def send_frame(sock, opcode, payload=b""):
    length = len(payload)
    if opcode >= 8 and length > 125:
        raise WebSocketError("Control payload too large")

    first = 0x80 | opcode
    if length < 126:
        header = bytes([first, length])
    elif length <= 65535:
        header = bytes([first, 126]) + struct.pack("!H", length)
    else:
        header = bytes([first, 127]) + struct.pack("!Q", length)

    sock.sendall(header + payload)

def receive_frame(client, buffer, deadline=None):
    head = read_exact(client, 2, buffer, deadline)
    first, second = head
    fin = bool(first & 0x80)
    rsv = first & 0x70
    opcode = first & 0x0F
    masked = bool(second & 0x80)
    length = second & 0x7F
    if rsv:
        raise WebSocketError("Reserved bits are not supported")
    if opcode not in (0, 1, 2, 8, 9, 10):
        raise WebSocketError("Invalid opcode")
    if not masked:
        raise WebSocketError("Client frame must be masked")
    if length == 126:
        length = struct.unpack(
            "!H", read_exact(client, 2, buffer, deadline)
        )[0]
        if length < 126:
            raise WebSocketError("Non-minimal frame length")
    elif length == 127:
        length = struct.unpack(
            "!Q", read_exact(client, 8, buffer, deadline)
        )[0]
        if length < 65536 or length & (1 << 63):
            raise WebSocketError("Invalid frame length")
    if length > MAX_FRAME:
        raise WebSocketError("Frame too large")
    if opcode >= 8 and (not fin or length > 125):
        raise WebSocketError("Invalid control frame")
    mask = read_exact(client, 4, buffer, deadline)
    payload = bytearray(read_exact(client, length, buffer, deadline))
    for index in range(length):
        payload[index] ^= mask[index % 4]
    if opcode == 1 and fin:
        try:
            payload.decode("utf-8")
        except UnicodeDecodeError:
            raise WebSocketError("Invalid UTF-8 text")
    if opcode == 8:
        if len(payload) == 1:
            raise WebSocketError("Invalid close payload")
        if len(payload) >= 2:
            code = struct.unpack("!H", payload[:2])[0]
            if (
                code < 1000
                or code in (1004, 1005, 1006, 1015)
                or 1016 <= code < 3000
                or code >= 5000
            ):
                raise WebSocketError("Invalid close code")
            try:
                payload[2:].decode("utf-8")
            except UnicodeDecodeError:
                raise WebSocketError("Invalid close reason")
    return fin, opcode, bytes(payload)
def tunnel(client, target, initial):
    buffer = initial
    fragments = None
    fragment_opcode = None
    fragment_started = None
    fragment_count = 0
    last_activity = time.monotonic()
    client.settimeout(15)
    target.settimeout(None)

    while True:
        if (
            fragment_started is not None
            and time.monotonic() - fragment_started >= FRAGMENT_TIMEOUT
        ):
            raise WebSocketError("Fragmented message deadline exceeded")
        if buffer:
            readable = [client]
            exceptional = []
        else:
            readable, _, exceptional = select.select(
                [client, target], [], [client, target], 5
            )

        if exceptional:
            return

        if not readable:
            if time.monotonic() - last_activity > IDLE_TIMEOUT:
                return
            continue

        if client in readable:
            now = time.monotonic()
            frame_deadline = now + 15
            if fragment_started is not None:
                frame_deadline = min(
                    frame_deadline,
                    fragment_started + FRAGMENT_TIMEOUT
                )
            fin, opcode, payload = receive_frame(
                client, buffer, frame_deadline
            )
            last_activity = time.monotonic()

            if opcode == 8:
                send_frame(client, 8, payload)
                return

            if opcode == 9:
                send_frame(client, 10, payload)
                continue

            if opcode == 10:
                continue

            if opcode in (1, 2):
                if fragments is not None:
                    raise WebSocketError("Unexpected data frame")

                if len(payload) > MAX_MESSAGE:
                    raise WebSocketError("Message too large")
                if fin:
                    if opcode == 1:
                        try:
                            payload.decode("utf-8")
                        except UnicodeDecodeError:
                            raise WebSocketError("Invalid UTF-8 message")
                    if payload:
                        target.sendall(payload)
                else:
                    fragments = bytearray(payload)
                    fragment_opcode = opcode
                    fragment_started = time.monotonic()
                    fragment_count = 1

            elif opcode == 0:
                if fragments is None:
                    raise WebSocketError("Unexpected continuation")

                fragment_count += 1
                if fragment_count > MAX_FRAGMENTS:
                    raise WebSocketError("Too many fragments")

                fragments.extend(payload)
                if len(fragments) > MAX_MESSAGE:
                    raise WebSocketError("Message too large")

                if fin:
                    if fragment_opcode == 1:
                        try:
                            fragments.decode("utf-8")
                        except UnicodeDecodeError:
                            raise WebSocketError("Invalid UTF-8 message")

                    if fragments:
                        target.sendall(fragments)

                    fragments = None
                    fragment_opcode = None
                    fragment_started = None
                    fragment_count = 0

        if target in readable:
            data = target.recv(BUFFER_SIZE)
            if not data:
                return

            send_frame(client, 2, data)
            last_activity = time.monotonic()

class ProxyHandler(socketserver.BaseRequestHandler):
    def handle(self):
        client = self.request
        target = None
        upgraded = False

        try:
            headers, initial = read_headers(client)
            accept = validate_handshake(
                headers,
                self.server.allowed_hosts,
                self.server.default_host,
            )

            target = socket.create_connection(
                (self.server.backend_host, self.server.backend_port),
                timeout=10,
            )

            target.settimeout(None)

            handshake = (
                "HTTP/1.1 101 Switching Protocols\r\n"
                "Upgrade: websocket\r\n"
                "Connection: Upgrade\r\n"
                f"Sec-WebSocket-Accept: {accept}\r\n"
                "\r\n"
            ).encode("ascii")

            client.sendall(handshake)
            upgraded = True

            tunnel(client, target, initial)

        except PermissionError:
            if not upgraded:
                response(client, "403 Forbidden", "Host not allowed")

        except HandshakeError as exc:
            if not upgraded:
                response(client, "400 Bad Request", str(exc))

        except WebSocketError:
            pass

        except (ConnectionError, OSError, TimeoutError):
            if not upgraded:
                response(client, "502 Bad Gateway", "Backend unavailable")

        finally:
            if target is not None:
                try:
                    target.close()
                except OSError:
                    pass

class ProxyServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True
    block_on_close = False
    request_queue_size = 128

    def __init__(
        self,
        address,
        handler,
        backend_host,
        backend_port,
        allowed_hosts,
        default_host,
    ):
        self.backend_host = backend_host
        self.backend_port = int(backend_port)
        self.allowed_hosts = tuple(allowed_hosts)
        self.default_host = default_host
        self.connection_slots = threading.BoundedSemaphore(MAX_CONNECTIONS)
        super().__init__(address, handler)

    def process_request(self, request, client_address):
        if not self.connection_slots.acquire(blocking=False):
            request.close()
            return
        try:
            super().process_request(request, client_address)
        except Exception:
            self.connection_slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.connection_slots.release()

def serve(config):
    required = (
        "listen_host",
        "listen_port",
        "backend_host",
        "backend_port",
        "allowed_hosts",
        "default_host",
    )

    missing = [key for key in required if key not in config]
    if missing:
        raise ValueError("Missing configuration: " + ", ".join(missing))

    listen_port = int(config["listen_port"])
    backend_port = int(config["backend_port"])

    if not 1 <= listen_port <= 65535:
        raise ValueError("Invalid listen port")
    if not 1 <= backend_port <= 65535:
        raise ValueError("Invalid backend port")

    server = ProxyServer(
        (config["listen_host"], listen_port),
        ProxyHandler,
        config["backend_host"],
        backend_port,
        config["allowed_hosts"],
        config["default_host"],
    )

    try:
        server.serve_forever(poll_interval=0.5)
    finally:
        server.server_close()

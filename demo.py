"""One command, two app processes, one local test gateway. Python 3.10+, Unix."""
from contextlib import ExitStack
from hashlib import sha256
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import multiprocessing
from pathlib import Path
import secrets
import socket
from socketserver import UnixStreamServer
from tempfile import TemporaryDirectory
from threading import Thread


RUN = "/v2/proxy/demo-workflow/run"
DIGEST = "/v2/proxy/demo-digest/create"
READ = "/demo-files/read"
WRITE = "/demo-files/write"
SOURCE = "example.txt"
OUTPUT = "example.sha256"


class UnixHTTP(HTTPConnection):
    def __init__(self, path):
        super().__init__("localhost", timeout=5)
        self.path = str(path)

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self.path)


def post(connection, path, headers, payload=None):
    try:
        connection.request("POST", path, json.dumps(payload), headers)
        response = connection.getresponse()
        return response.status, json.loads(response.read())
    finally:
        connection.close()


class JSONHandler(BaseHTTPRequestHandler):
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        status, result = self.server.handle_action(self.path, self.headers, body)
        data = json.dumps(result).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


def workflow(call_gateway, route, body):
    if route != RUN:
        return 404, "unknown workflow"
    return call_gateway(DIGEST, None)


def digest(call_gateway, route, body):
    if route != DIGEST:
        return 404, "unknown action"
    status, content = call_gateway(READ, None)
    if status != 200:
        return status, content
    checksum = sha256(content.encode()).hexdigest()
    return call_gateway(WRITE, checksum)


def serve_app(action, address, port, app_key, ready):
    def handle(route, incoming, body):
        # Retain the user identity. Identify this backend separately on its next call.
        outgoing = {"X-Demo-Session": incoming["X-Demo-Session"], "X-Demo-App": app_key}

        def call_gateway(path, data):
            return post(HTTPConnection("127.0.0.1", port, timeout=5), path, outgoing, data)

        return action(call_gateway, route, body)

    with UnixStreamServer(str(address), JSONHandler) as server:
        server.handle_action = handle
        ready.set()
        server.serve_forever()


def stop_process(process):
    process.terminate()
    process.join()


def main():
    users = {secrets.token_hex(16): name for name in ("editor", "reader")}
    keys = {name: secrets.token_hex(16) for name in ("workflow", "digest")}
    # Explicit grants in this demo gateway. Both users may run both apps.
    allowed_caller = {RUN: None, DIGEST: keys["workflow"], READ: keys["digest"], WRITE: keys["digest"]}

    with ExitStack() as stack:
        folder = Path(stack.enter_context(TemporaryDirectory()))
        # Short socket paths also work under macOS's long default TMPDIR.
        sockets = Path(stack.enter_context(TemporaryDirectory(dir="/tmp")))
        routes = {RUN: sockets / "workflow.sock", DIGEST: sockets / "digest.sock"}
        (folder / SOURCE).write_text("Backend actions\n", encoding="utf-8")
        gateway = stack.enter_context(ThreadingHTTPServer(("127.0.0.1", 0), JSONHandler))
        port = gateway.server_port
        events = []

        def dispatch(route, headers, body):
            session = headers.get("X-Demo-Session")
            user = users.get(session)
            if not user:
                return 401, "unknown demo session"
            if route not in allowed_caller:
                return 404, "unknown route"
            if headers.get("X-Demo-App") != allowed_caller[route]:
                return 403, "caller has no grant for this action"
            events.append((user, route))
            if route in routes:
                return post(UnixHTTP(routes[route]), route, {"X-Demo-Session": session}, body)
            if route == READ:
                return 200, (folder / SOURCE).read_text(encoding="utf-8")
            if user != "editor":
                return 403, "read-only user"
            (folder / OUTPUT).write_text(body, encoding="ascii")
            return 200, OUTPUT

        gateway.handle_action = dispatch
        ctx = multiprocessing.get_context("spawn")
        for name, action, route in [("workflow", workflow, RUN), ("digest", digest, DIGEST)]:
            ready = ctx.Event()
            child = ctx.Process(target=serve_app, args=(action, routes[route], port, keys[name], ready))
            child.start()
            stack.callback(stop_process, child)
            if not ready.wait(8):
                raise RuntimeError(f"{name} did not start")
        worker = Thread(target=gateway.serve_forever)
        worker.start()
        stack.callback(worker.join)
        stack.callback(gateway.shutdown)

        # Run the read-only user first so an unintended write can be detected.
        for session, user in reversed(list(users.items())):
            events.clear()
            status, result = post(HTTPConnection("127.0.0.1", port, timeout=8), RUN,
                                  {"X-Demo-Session": session})
            expected = [(user, name) for name in (RUN, DIGEST, READ, WRITE)]
            if events != expected:
                raise RuntimeError(f"unexpected call sequence: {events}")
            output = folder / OUTPUT
            if user == "reader":
                valid = status == 403 and result == "read-only user" and not output.exists()
            else:
                expected_hash = sha256((folder / SOURCE).read_bytes()).hexdigest()
                valid = status == 200 and result == OUTPUT and output.read_text() == expected_hash
            if not valid:
                raise RuntimeError(f"unexpected outcome for {user}: {status} {result}")
            print(f"{user}: B -> gateway -> A -> files (read, write): {status} {result}")


if __name__ == "__main__":
    main()

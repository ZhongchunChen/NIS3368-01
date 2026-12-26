"""Run inside a disposable gateway's network namespace with loopback only."""
import http.client
import socket
import ssl
import sys
import time
from contextlib import ExitStack

path, threshold = sys.argv[1:]
limit = int(threshold)
tls = ssl.create_default_context(cafile="/certs/fullchain.pem")


def request(stack, source="127.0.0.1", hold=False):
    raw = socket.create_connection(("127.0.0.1", 443), timeout=4, source_address=(source, 0))
    conn = stack.enter_context(tls.wrap_socket(raw, server_hostname="probe.test"))
    # Nginx counts a request after it has parsed the headers. Delay the last
    # byte of each small body until we have checked the concurrent limit.
    conn.sendall((f"POST {path} HTTP/1.1\r\nHost: probe.test\r\nConnection: close\r\n"
                  "Content-Length: 2\r\n\r\na").encode())
    if not hold:
        conn.sendall(b"b")
    return conn


def expect(conn, code):
    with http.client.HTTPResponse(conn) as response:
        response.begin()
        response.read()
        if response.status != code:
            raise RuntimeError(f"expected {code}, received {response.status}")


with ExitStack() as sockets:
    held = [request(sockets, hold=True) for _ in range(limit)]
    time.sleep(0.1)
    expect(request(sockets), 429)
    expect(request(sockets, "127.0.0.2"), 200)
    for stream in held:
        stream.sendall(b"b")
        expect(stream, 200)
        stream.close()
    time.sleep(0.1)
    expect(request(sockets), 200)
    print(f"same IP: {limit} x 200, next 429; other IP 200; after release 200")

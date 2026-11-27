import socket

import pytest

from call_transcriber.core.selftest import offline_guard


def test_network_connections_are_refused_inside_the_guard():
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    port = server.getsockname()[1]
    try:
        with offline_guard():
            with pytest.raises(OSError, match="blocked"):
                socket.create_connection(("127.0.0.1", port), timeout=2)
            with pytest.raises(OSError, match="blocked"):
                socket.getaddrinfo("huggingface.co", 443)
        socket.create_connection(("127.0.0.1", port), timeout=2).close()  # restored afterwards
    finally:
        server.close()

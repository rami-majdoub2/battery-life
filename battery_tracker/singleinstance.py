"""Keep a single copy of the app running.

The first instance listens on a loopback port; a later launch finds the port
taken and sends it ``show``, so double-clicking the launcher while the tracker
is already running brings its window up instead of starting a second copy.
"""

from __future__ import annotations

import logging
import socket
import threading

log = logging.getLogger(__name__)

_SHOW = b"show"


def is_running(port: int) -> bool:
    """True when some instance answers on ``port``."""
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=1) as conn:
            conn.sendall(_SHOW)
        return True
    except OSError:
        return False


class SingleInstance:
    def __init__(self, port: int, on_show):
        self._port = port
        self._on_show = on_show
        self._server: socket.socket | None = None

    def acquire(self) -> bool:
        """Claim the port. Returns False when another instance was asked to show."""
        server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            server.bind(("127.0.0.1", self._port))
        except OSError:
            server.close()
            if is_running(self._port):
                return False
            # Something unrelated holds the port: run without the guard
            # rather than refusing to start.
            log.warning("Port %d is in use by another program; continuing", self._port)
            return True
        server.listen(5)
        self._server = server
        threading.Thread(target=self._serve, name="instance-server", daemon=True).start()
        return True

    def close(self) -> None:
        if self._server is not None:
            self._server.close()

    def _serve(self) -> None:
        while True:
            try:
                conn, _ = self._server.accept()
            except OSError:
                return  # server closed
            with conn:
                try:
                    request = conn.recv(16)
                except OSError:
                    continue
                if request.strip() == _SHOW:
                    self._on_show()

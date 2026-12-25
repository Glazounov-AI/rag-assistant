"""Process-owned lazy transports; injected clients remain caller-owned."""
import atexit
from threading import Lock

class TransportPool:
    def __init__(self):
        self._lock = Lock()
        self._clients = {}

    def get(self, name, factory):
        with self._lock:
            if name not in self._clients:
                self._clients[name] = factory()
            return self._clients[name]

    def close(self):
        # Only call after request and background workers have drained.
        with self._lock:
            clients, self._clients = self._clients, {}
        for client in clients.values():
            try:
                client.close()
            except Exception:
                # Never expose credentials from transport exceptions.
                pass

pool = TransportPool()
atexit.register(pool.close)

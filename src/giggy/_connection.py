"""Client-owned pooling and a non-billable, explicitly scoped connection lifecycle."""
import io
import threading
from urllib.error import HTTPError
from urllib.parse import urlsplit, urlunsplit

import httpx

HEARTBEAT_SECONDS = 20.0


class _Body(io.RawIOBase):
    def __init__(self, response):
        self.response = response
        self.chunks = response.iter_bytes()
        self.pending = bytearray()

    def readable(self):
        return True

    def readinto(self, target):
        while not self.pending:
            chunk = next(self.chunks, None)
            if chunk is None:
                return 0
            self.pending.extend(chunk)
        n = min(len(target), len(self.pending))
        target[:n] = self.pending[:n]
        del self.pending[:n]
        return n

    def close(self):
        try:
            self.response.close()
        finally:
            super().close()


class _Response(io.BufferedReader):
    def __init__(self, response):
        super().__init__(_Body(response))
        self.status = response.status_code
        self.headers = response.headers


class Connection:
    def __init__(self, base_url):
        parsed = urlsplit(base_url)
        self.health_url = urlunsplit((parsed.scheme, parsed.netloc, "/__ingress/health", "", ""))
        self._fallback_health_url = urlunsplit((parsed.scheme, parsed.netloc, "/api/internal/health", "", ""))
        self.client = httpx.Client(
            limits=httpx.Limits(max_connections=20, max_keepalive_connections=8, keepalive_expiry=60),
            follow_redirects=False,
        )
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._thread = None
        self._closed = False
        self.warm_failures = 0
        self.warm_checks = 0

    def open(self, request, timeout=120):
        if self._closed:
            raise RuntimeError("Giggy client is closed")
        built = self.client.build_request(request.get_method(), request.full_url,
                                          headers=dict(request.header_items()),
                                          content=request.data, timeout=timeout)
        response = self.client.send(built, stream=True)
        if not 200 <= response.status_code < 300:
            try:
                body = response.read()
                raise HTTPError(request.full_url, response.status_code, response.reason_phrase,
                                response.headers, io.BytesIO(body))
            finally:
                response.close()
        return _Response(response)

    def _ping(self):
        urls = [self.health_url]
        if self.health_url != self._fallback_health_url:
            urls.append(self._fallback_health_url)
        for index, url in enumerate(urls):
            with self.client.stream("GET", url, timeout=5) as response:
                # Drain even an unhealthy response so the connection can be reused.
                response.read()
                if response.status_code == 404 and index + 1 < len(urls):
                    continue
                response.raise_for_status()
                self.health_url = url
            self.warm_checks += 1
            return

    def connect(self):
        with self._lock:
            if self._closed:
                raise RuntimeError("Giggy client is closed")
            if self._thread is not None:
                return
            self._ping()
            self._thread = threading.Thread(target=self._heartbeat, daemon=True,
                                            name="giggy-connection")
            self._thread.start()

    def _heartbeat(self):
        while not self._stop.wait(HEARTBEAT_SECONDS):
            try:
                self._ping()
            except Exception:
                # Only this non-billable GET is retried on the next interval.
                self.warm_failures += 1

    def close(self):
        with self._lock:
            if self._closed:
                return
            self._closed = True
            self._stop.set()
            if self._thread is not None:
                self._thread.join(timeout=6)
            self.client.close()

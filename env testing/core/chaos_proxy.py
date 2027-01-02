import random
import select
import socket
import threading
import time
from typing import Optional
from urllib.parse import urlsplit


class LocalChaosProxy:
    """Pure-Python threaded HTTP/HTTPS proxy for non-rooted physical USB Android chaos.

    Routes device traffic via ``adb reverse tcp:<port> tcp:<port>`` and
    ``settings put global http_proxy 127.0.0.1:<port>`` so latency, bandwidth
    throttling, packet drop, and DNS failures actually take effect on real
    USB-connected phones without root.
    """

    def __init__(self, host: str = "127.0.0.1", port: int = 8899):
        self.host = host
        self.port = int(port)
        self.bound_port: int = 0
        self.latency_ms: int = 0
        self.bandwidth_kbps: int = 0
        self.loss_pct: int = 0
        self.dns_failure: bool = False
        self._rng = random.Random()

        self._lock = threading.Lock()
        self._running = False
        self._server_sock: Optional[socket.socket] = None
        self._thread: Optional[threading.Thread] = None

    def configure(
        self,
        latency_ms: Optional[int] = None,
        bandwidth_kbps: Optional[int] = None,
        loss_pct: Optional[int] = None,
        dns_failure: Optional[bool] = None,
        seed: Optional[int] = None,
    ) -> None:
        """Updates the active faults. `seed` restarts the packet-loss sequence, so the n-th request
        of a repeated run meets the same fate (NFR-03)."""
        with self._lock:
            if seed is not None:
                self._rng = random.Random(seed)
            if latency_ms is not None:
                self.latency_ms = max(0, int(latency_ms))
            if bandwidth_kbps is not None:
                self.bandwidth_kbps = max(0, int(bandwidth_kbps))
            if loss_pct is not None:
                self.loss_pct = max(0, min(100, int(loss_pct)))
            if dns_failure is not None:
                self.dns_failure = bool(dns_failure)

    def _snapshot(self):
        with self._lock:
            return self.latency_ms, self.bandwidth_kbps, self.loss_pct, self.dns_failure

    def _should_drop(self, loss_pct: int) -> bool:
        with self._lock:
            return loss_pct > 0 and (self._rng.random() * 100.0) < loss_pct

    @property
    def is_running(self) -> bool:
        return self._running and self._server_sock is not None

    def start(self) -> int:
        if self.is_running:
            return self.bound_port
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind((self.host, self.port))
        except OSError:
            sock.bind((self.host, 0))
        sock.listen(64)
        sock.settimeout(0.5)
        self._server_sock = sock
        self.bound_port = int(sock.getsockname()[1])
        self._running = True
        self._thread = threading.Thread(target=self._accept_loop, daemon=True)
        self._thread.start()
        return self.bound_port

    def stop(self) -> None:
        self._running = False
        sock = self._server_sock
        self._server_sock = None
        if sock is not None:
            try:
                sock.close()
            except Exception:
                pass
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=1.0)
        self._thread = None
        self.bound_port = 0

    def _accept_loop(self) -> None:
        while self._running:
            srv = self._server_sock
            if srv is None:
                break
            try:
                client, _ = srv.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            threading.Thread(target=self._handle_client, args=(client,), daemon=True).start()

    def _send_error(self, client: socket.socket, status: str, body: str) -> None:
        payload = body.encode("utf-8")
        resp = (
            f"HTTP/1.1 {status}\r\n"
            f"Content-Type: text/plain; charset=utf-8\r\n"
            f"Content-Length: {len(payload)}\r\n"
            f"Connection: close\r\n\r\n"
        ).encode("utf-8") + payload
        try:
            client.sendall(resp)
        except Exception:
            pass

    def _relay_bidirectional(self, client: socket.socket, upstream: socket.socket, bw_kbps: int) -> None:
        sockets = [client, upstream]
        bytes_per_sec = (bw_kbps * 1000.0 / 8.0) if bw_kbps > 0 else 0.0
        chunk_size = 4096 if bytes_per_sec > 0 else 16384
        try:
            while self._running:
                readable, _, exceptional = select.select(sockets, [], sockets, 1.0)
                if exceptional:
                    break
                if not readable:
                    continue
                for src in readable:
                    dst = upstream if src is client else client
                    data = src.recv(chunk_size)
                    if not data:
                        return
                    if bytes_per_sec > 0:
                        delay = len(data) / bytes_per_sec
                        if delay > 0.001:
                            time.sleep(min(delay, 0.5))
                    dst.sendall(data)
        except Exception:
            pass

    def _handle_client(self, client: socket.socket) -> None:
        upstream: Optional[socket.socket] = None
        try:
            client.settimeout(5.0)
            raw = b""
            while b"\r\n\r\n" not in raw and len(raw) < 65536:
                chunk = client.recv(4096)
                if not chunk:
                    return
                raw += chunk
            if not raw:
                return

            header_bytes, _, body_rest = raw.partition(b"\r\n\r\n")
            lines = header_bytes.decode("latin-1", errors="replace").split("\r\n")
            if not lines:
                return
            parts = lines[0].split(" ")
            if len(parts) < 2:
                return
            method, target = parts[0].upper(), parts[1]

            latency_ms, bw_kbps, loss_pct, dns_fail = self._snapshot()

            if dns_fail:
                if latency_ms > 0:
                    time.sleep(min(latency_ms / 1000.0, 2.0))
                self._send_error(client, "502 Bad Gateway", "HEART Chaos Proxy: simulated DNS failure")
                return

            if self._should_drop(loss_pct):
                self._send_error(client, "503 Service Unavailable", "HEART Chaos Proxy: simulated packet drop")
                return

            if latency_ms > 0:
                time.sleep(min(latency_ms / 1000.0, 10.0))

            if method == "CONNECT":
                host, _, port_str = target.rpartition(":")
                host = host.strip("[]")
                port = int(port_str) if port_str.isdigit() else 443
                upstream = socket.create_connection((host, port), timeout=10.0)
                client.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                self._relay_bidirectional(client, upstream, bw_kbps)
            else:
                parsed = urlsplit(target)
                host = parsed.hostname or ""
                port = parsed.port or (443 if parsed.scheme == "https" else 80)
                if not host:
                    for ln in lines[1:]:
                        if ln.lower().startswith("host:"):
                            hval = ln.split(":", 1)[1].strip()
                            if ":" in hval:
                                host, pstr = hval.rpartition(":")[0], hval.rpartition(":")[2]
                                port = int(pstr) if pstr.isdigit() else 80
                            else:
                                host = hval
                            break
                if not host:
                    self._send_error(client, "400 Bad Request", "HEART Chaos Proxy: missing host")
                    return
                upstream = socket.create_connection((host, port), timeout=10.0)
                upstream.sendall(header_bytes + b"\r\n\r\n" + body_rest)
                self._relay_bidirectional(client, upstream, bw_kbps)
        except Exception:
            try:
                self._send_error(client, "502 Bad Gateway", "HEART Chaos Proxy: upstream error")
            except Exception:
                pass
        finally:
            for s in (upstream, client):
                if s is not None:
                    try:
                        s.close()
                    except Exception:
                        pass

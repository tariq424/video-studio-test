"""Studio's web server with a fixed pool of request threads (2026-12-29, job 20261229_013352).

Flask's threaded dev server starts one new thread per request, and its accept loop waits until that thread has started. During
job 20261229_013352 one such thread never started (02:46): the accept loop waited on it for five hours, the port refused every
connection, the owner's page showed a stale error and the watchdog failed a job that was working. The same freeze shows in the
health log on 12-26. Here the accept loop never starts a thread: it hands each connection to a queue that worker threads,
started once at boot, take from. A thread that will not start can no longer stop the whole server.

If every worker is busy, the accept loop asks a spawner thread (started at boot) for one more worker; it never starts one itself."""
import queue
import threading

from werkzeug.serving import BaseWSGIServer

WORKERS = 32


class PoolWSGIServer(BaseWSGIServer):
    multithread = True
    daemon_threads = True

    def __init__(self, *a, workers=WORKERS, **k):
        super().__init__(*a, **k)
        self._q = queue.Queue(); self._idle = 0; self._lock = threading.Lock(); self._n = 0; self._more = queue.Queue()
        for _ in range(workers): self._spawn()
        threading.Thread(target=self._spawner, name="http-spawner", daemon=True).start()

    def _spawner(self):
        while True:
            self._more.get(); self._spawn()

    def _spawn(self):
        with self._lock: self._n += 1; n = self._n
        threading.Thread(target=self._work, name=f"http-{n}", daemon=True).start()

    def _work(self):
        while True:
            with self._lock: self._idle += 1
            req, addr = self._q.get()
            with self._lock: self._idle -= 1
            try: self.finish_request(req, addr)
            except Exception: self.handle_error(req, addr)
            finally: self.shutdown_request(req)

    def process_request(self, request, client_address):
        """Never blocks: queue the connection; when no worker is free, the spawner thread (not this loop) adds one."""
        self._q.put((request, client_address))
        with self._lock: busy = self._q.qsize() > self._idle
        if busy: self._more.put(1)


def run(app, host, port, workers=WORKERS):
    srv = PoolWSGIServer(host, port, app, workers=workers)
    print(f" * Serving Flask app on http://{host}:{port} ({workers} pooled request threads)", flush=True)
    srv.serve_forever()

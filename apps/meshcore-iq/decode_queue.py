"""FIFO constrained by both capture count and sample memory."""
import queue
import time


class CaptureQueue(queue.Queue):
    def __init__(self, maxsize=64, maxbytes=128 * 1024 * 1024):
        super().__init__(maxsize)
        self.maxbytes = maxbytes
        self.bytes = 0

    def _get(self):
        item = super()._get()
        self.bytes -= item[1].nbytes
        return item

    def put(self, item, block=True, timeout=None):
        size = item[1].nbytes
        if size > self.maxbytes:
            raise queue.Full
        with self.not_full:
            deadline = None if timeout is None else time.monotonic() + timeout
            while self._qsize() >= self.maxsize or self.bytes + size > self.maxbytes:
                if not block:
                    raise queue.Full
                remaining = None if deadline is None else deadline - time.monotonic()
                if remaining is not None and remaining <= 0:
                    raise queue.Full
                self.not_full.wait(remaining)
            self._put(item)
            self.bytes += size
            self.unfinished_tasks += 1
            self.not_empty.notify()

    def full(self, incoming_bytes=0):
        with self.mutex:
            return self._qsize() >= self.maxsize or self.bytes >= self.maxbytes or self.bytes + incoming_bytes > self.maxbytes

    def queued_bytes(self):
        with self.mutex:
            return self.bytes

    def clear_pending(self):
        """Explicit user cancellation; preserve a job already held by a worker."""
        with self.mutex:
            count=self._qsize()
            self.queue.clear();self.bytes=0
            self.unfinished_tasks-=count
            if not self.unfinished_tasks:self.all_tasks_done.notify_all()
            self.not_full.notify_all()
            return count

    def oldest_wait(self):
        with self.mutex:
            if not self.queue:return 0.
            cfg=self.queue[0][3]
            return max(0.,time.perf_counter()-cfg.get('queued_monotonic',time.perf_counter()))

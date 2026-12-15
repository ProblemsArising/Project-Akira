"""Session-scoped microphone input with bounded, nonblocking frame delivery."""

from contextlib import contextmanager
from queue import Empty, Full, Queue
from threading import Lock
from time import monotonic


class ContinuousCapture:
    """Keep the device running between turns, delivering only requested audio."""

    def __init__(self, stream_factory, stop_event, *, device, rate, channels, frame_size, retain=False):
        self.rate = rate
        self.frame_size = frame_size
        self.noise_floor = None
        self._stop = stop_event
        self._lock = Lock()
        self._retain = retain
        self._last_warning = float("-inf")
        self._reading = False
        self._frames = None
        self._stream = stream_factory(
            device=device, samplerate=rate, channels=channels, dtype="float32",
            blocksize=frame_size, callback=self._receive,
        )
        try:
            self._stream.start()
        except BaseException:
            self._stream.close()
            raise

    def _receive(self, data, frames, timing, status):
        # Snapshot the queue so an in-flight callback cannot cross turns.
        target = self._frames
        if target is None or self._stop.is_set():
            return
        live = self._reading
        item = (data.copy(), live and bool(status))
        try:
            target.put_nowait(item)
        except Full:
            try:
                target.get_nowait()
            except Empty:
                pass
            # Eviction from the optional look-back buffer is normal.
            target.put_nowait((item[0], live))

    def warn_overflow(self):
        now = monotonic()
        if now - self._last_warning >= 10:
            self._last_warning = now
            print("⚠️ Live microphone input dropped frames. Continuing capture.")

    @contextmanager
    def window(self, *, continuation=False, recent_seconds=0):
        with self._lock:
            if self._reading:
                raise RuntimeError("Microphone capture already has a reader")
            # Reuse only the tail of the transcription gap for rapid phrases.
            # Normal playback windows still start at the live edge.
            if recent_seconds and not continuation and self._frames is not None:
                keep = int(recent_seconds * self.rate / self.frame_size)
                while self._frames.qsize() > keep:
                    self._frames.get_nowait()
            elif not continuation or self._frames is None:
                self._frames = Queue(maxsize=max(2, self.rate // self.frame_size))
            self._reading = True
        try:
            yield self
        finally:
            with self._lock:
                self._reading = False
                self._frames = (Queue(maxsize=max(2, 3 * self.rate // self.frame_size))
                                if self._retain and not self._stop.is_set() else None)

    def read(self, size):
        if size != self.frame_size or not self._reading:
            raise RuntimeError("Invalid microphone read")
        while not self._stop.is_set():
            try:
                return self._frames.get(timeout=0.03)
            except Empty:
                with self._lock:
                    if self._stop.is_set():
                        break
                    if self._stream is None or not self._stream.active:
                        raise RuntimeError("Microphone stream stopped unexpectedly")
        raise CaptureStopped

    def close(self):
        with self._lock:
            if self._stream is not None:
                stream, self._stream = self._stream, None
                stream.close()


class CaptureStopped(Exception):
    """Stop Listening interrupted a pending frame read."""

"""Session-scoped microphone input with bounded, nonblocking frame delivery."""

from contextlib import contextmanager
from queue import Empty, Full, Queue
from threading import Lock


class ContinuousCapture:
    """Keep the device running between turns, delivering only requested audio."""

    def __init__(self, stream_factory, stop_event, *, device, rate, channels, frame_size, retain=False):
        self.rate = rate
        self.frame_size = frame_size
        self.noise_floor = None
        self._stop = stop_event
        self._lock = Lock()
        self._retain = retain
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
        item = (data.copy(), bool(status))
        try:
            target.put_nowait(item)
        except Full:
            try:
                target.get_nowait()
            except Empty:
                pass
            target.put_nowait((item[0], True))

    @contextmanager
    def window(self):
        with self._lock:
            if self._reading:
                raise RuntimeError("Microphone capture already has a reader")
            self._reading = True
            if self._frames is None:
                # In duplex mode keep the newest audio while Whisper owns the WAV.
                seconds = 3 if self._retain else 1
                self._frames = Queue(maxsize=max(2, seconds * self.rate // self.frame_size))
        try:
            yield self
        finally:
            with self._lock:
                self._reading = False
                if not self._retain:
                    self._frames = None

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

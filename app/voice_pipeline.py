"""One microphone producer per listening session, independent of model work."""

from contextlib import AbstractContextManager
from queue import Empty, Queue
from threading import Event, Thread, current_thread
from typing import Callable
from time import monotonic


class VoicePipeline:
    """Transfer ownership of the recorder's reusable WAV to one consumer.

    Only the consumer can release the recording slot. The capture device can
    keep running while the file is in use, without buffering playback audio.
    """

    def __init__(
        self,
        session: Callable[[], AbstractContextManager],
        record: Callable[[], str | None],
        stop: Event,
    ):
        self._session = session
        self._record = record
        self._stop = stop
        self._slot = Event()
        self._slot.set()
        self._released = False
        self._recordings: Queue[str] = Queue(maxsize=1)
        self._error: BaseException | None = None
        self._done = Event()
        self._thread = Thread(target=self._capture, name="ProjectAkiraCapture", daemon=True)

    def resume(self):
        """Release the WAV exactly once, after Whisper has consumed it."""
        if not self._released:
            self._released = True
            self._slot.set()

    def continuation(self, voiced: Event, grace: float = 1.5) -> str | None:
        """Allow a short pause plus the recorder's own bounded utterance window."""
        self.resume()
        deadline = monotonic() + grace
        while not self._stop.is_set() and not self._done.is_set():
            try:
                audio = self._recordings.get(timeout=.05)
            except Empty:
                if monotonic() >= deadline and not voiced.is_set():
                    break
            else:
                self._released = False
                return audio
        if self._error is not None:
            raise self._error
        return None

    def on_capture_thread(self) -> bool:
        return current_thread() is self._thread

    def _capture(self) -> None:
        try:
            with self._session():
                while not self._stop.is_set():
                    if not self._slot.wait(.05):
                        continue
                    if self._stop.is_set():
                        break
                    audio = self._record()
                    if audio and not self._stop.is_set():
                        self._slot.clear()
                        self._recordings.put_nowait(audio)
        except BaseException as error:
            self._error = error
        finally:
            self._done.set()

    def run(self, consume: Callable[[str], object], interrupt: Callable[[], None]) -> None:
        self._thread.start()
        try:
            while not self._stop.is_set() and not self._done.is_set():
                try:
                    audio = self._recordings.get(timeout=.05)
                except Empty:
                    continue
                if self._stop.is_set():
                    break
                self._released = False
                consume(audio)
                self.resume()
        finally:
            try:
                if not self._done.is_set() and not self._stop.is_set():
                    interrupt()
            finally:
                self._slot.set()
                self._thread.join()
        if self._error is not None:
            raise self._error

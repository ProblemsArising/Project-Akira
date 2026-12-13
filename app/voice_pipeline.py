"""One microphone producer per listening session, independent of model work."""

from contextlib import AbstractContextManager
from queue import Empty, Queue
from threading import Event, Thread, current_thread
from typing import Callable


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
        self._recordings: Queue[str] = Queue(maxsize=1)
        self._error: BaseException | None = None
        self._done = Event()
        self._thread = Thread(target=self._capture, name="ProjectAkiraCapture", daemon=True)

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
                consume(audio)
                self._slot.set()
        finally:
            try:
                if not self._done.is_set() and not self._stop.is_set():
                    interrupt()
            finally:
                self._slot.set()
                self._thread.join()
        if self._error is not None:
            raise self._error

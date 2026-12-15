"""Best-effort Whisper previews. Only the recorder thread publishes text."""

from concurrent.futures import ThreadPoolExecutor
from math import ceil, gcd

import numpy as np


def decode(frames, rate):
    from audio.whisper_stt import get_transcriber

    samples = np.concatenate(frames, axis=0).mean(axis=1, dtype=np.float32)
    if rate != 16000:
        from scipy.signal import resample_poly

        divisor = gcd(rate, 16000)
        samples = resample_poly(samples, 16000 // divisor, rate // divisor)
    return get_transcriber().preview(samples)


class PartialTranscripts:
    """One worker, one in-flight snapshot, and no backlog across turns."""

    def __init__(self, publish, stop):
        self.publish = publish
        self.stop = stop
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="AkiraPreview")
        self.pending = None
        self.disabled = False
        self.reset()

    def reset(self):
        if self.pending is not None:
            self.pending.cancel()
            self.pending = None
        self.checked = False
        self.next_at = 1.5
        self.previous = ""

    def update(self, frames, rate, duration, silence, *, confirm=None):
        if self.disabled or self.stop.is_set():
            return
        try:
            if self.pending is not None:
                if not self.pending.done():
                    return
                text = self.pending.result().strip()
                self.pending = None
                if text and text != self.previous and not self.stop.is_set():
                    # A single guessed word on a short clip is weak evidence.
                    # Short commands still get the full pass at end of speech.
                    if confirm and len(text.split()) >= 2:
                        confirm(text)
                    if self.publish:
                        self.publish(text)
                    self.previous = text
            check = confirm and not self.checked and duration >= .65
            if (check or (self.publish and duration >= self.next_at)) and silence < .25:
                if check:
                    self.checked = True
                # Frames have already been copied out of PortAudio's buffers.
                count = ceil(8 * rate / len(frames[-1]))
                self.pending = self.pool.submit(decode, frames[-count:], rate)
                self.next_at = duration + 2
        except Exception:
            self.disabled = True
            print("Live transcript preview unavailable. Final transcription is still enabled.")

    def close(self):
        self.reset()
        self.pool.shutdown(wait=False, cancel_futures=True)

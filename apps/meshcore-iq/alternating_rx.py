"""Time-share one RTL-SDR V4 between EU868 and a second frequency."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import math
import time

import numpy as np
from ft8_mode import AUDIO_RATE, SLOT_SECONDS, SlotDecoder, decode_audio
from hf_scan import MIN_RF, MAX_RF
from multi_eu868 import CENTER, WideChannel


MODES = ('NFM', 'AM', 'USB', 'LSB', 'WFM', 'CW', 'RTTY', 'FT8', 'FT4')
RF_RATE = 1_000_000
TUNER_OFFSET = 125_000
SETTLE_SAMPLES = RF_RATE // 10
UTC_LEAD = 1.5


@dataclass(frozen=True)
class Settings:
    frequency: int
    mode: str
    mesh_seconds: float
    other_seconds: float

    @classmethod
    def parse(cls, frequency, mode, mesh_seconds, other_seconds):
        from frequency_controls import parse

        frequency = parse(frequency)
        if not MIN_RF <= frequency <= MAX_RF:
            raise ValueError('Drugie pasmo RTL-SDR V4: wpisz częstotliwość od 0,5 do 1766 MHz.')
        if mode not in MODES:
            raise ValueError('Wybierz emisję drugiego pasma.')
        mesh_seconds = float(mesh_seconds.replace(',', '.'))
        other_seconds = SLOT_SECONDS[mode] if mode in ('FT8', 'FT4') else float(other_seconds.replace(',', '.'))
        if not (2 <= mesh_seconds <= 120 and 2 <= other_seconds <= 120):
            raise ValueError('Czas nasłuchu: wpisz od 2 do 120 sekund dla każdego pasma.')
        return cls(frequency, mode, mesh_seconds, other_seconds)

    @property
    def timed(self):
        return self.mode in ('FT8', 'FT4')

    @property
    def tuner_hz(self):
        return max(MIN_RF, self.frequency - TUNER_OFFSET)


def next_boundary(utc, mesh_seconds, period):
    return math.ceil((utc + mesh_seconds + UTC_LEAD) / period) * period


class SlotStop:
    """Stop a stream at a slot boundary without stopping the whole session."""

    def __init__(self, stop, seconds):
        self.stop = stop
        self.deadline = time.monotonic() + seconds

    def is_set(self):
        return self.stop.is_set() or time.monotonic() >= self.deadline


def after_retune(on_block):
    remaining = SETTLE_SAMPLES

    def feed(samples):
        nonlocal remaining
        skip = min(remaining, len(samples))
        remaining -= skip
        if skip < len(samples):
            on_block(samples[skip:])

    return feed


def mesh_blocks(channel, on_block):
    """Preserve the 10 ms cadence expected by the LoRa energy detector."""
    pending = np.empty(0, dtype=np.complex64)
    block_size = RF_RATE // 100

    def feed(samples):
        nonlocal pending
        samples = np.concatenate((pending, samples)) if len(pending) else samples
        end = len(samples) // block_size * block_size
        for offset in range(0, end, block_size):
            on_block(channel.feed_iq(samples[offset:offset + block_size]))
        pending = samples[end:].copy()

    return feed


class TimedSlot(SlotDecoder):
    def __init__(self, stop, mode, boundary, enqueue):
        super().__init__(lambda _: None, lambda _: None, stop, mode=mode)
        self.boundary = boundary
        self.enqueue = enqueue
        self.first_block = True
        self.complete = False

    def feed(self, samples):
        if not len(samples) or self.complete:
            return
        if self.first_block:
            self.first_block = False
            delay = self.boundary - (time.time() - len(samples) / AUDIO_RATE)
            if delay < -0.15:
                self.complete = True
                return
            self.skip = max(0, round(delay * AUDIO_RATE))
            self.filled = max(0, round(-delay * AUDIO_RATE))
            self.buffer[:self.filled] = 0
        super().feed(samples)

    def decode(self, block):
        if not self.complete:
            self.complete = True
            self.enqueue(self.boundary, block.copy())


def receive(config, settings, stop, mesh_slot, other_preview, phase, text, log, quality):
    from cw import Decoder as CwDecoder
    from hf_audio import Frontend, Sink
    from hf_modes import listen_bandwidth, passband
    from rtl_scan_stream import scanner_stream
    from rtty import Audio, Decoder as RttyDecoder

    tuner = dict(config, index=config['rtl_index'], rate=RF_RATE)
    mesh = dict(tuner, frequency=CENTER - TUNER_OFFSET)
    other = dict(tuner, frequency=settings.tuner_hz)
    worker = ThreadPoolExecutor(max_workers=1) if settings.timed else None
    pending = None
    sink_failed = False

    def decode(boundary, audio):
        mode = settings.mode
        stamp = time.strftime('%H:%M:%S', time.gmtime(boundary))
        try:
            rows = decode_audio(audio, stop, mode=mode)
        except (OSError, RuntimeError) as error:
            text(f'{stamp} UTC · {mode}: {error}\n')
            return
        if stop.is_set():
            return
        for row in rows:
            text(f'{stamp} UTC · {mode} · {row["audio_hz"]} Hz · {row["text"]}\n')
        if not rows:
            text(f'{stamp} UTC · {mode}: bez odczytanych wiadomości.\n')

    def enqueue(boundary, audio):
        nonlocal pending
        if pending is None or pending.done():
            pending = worker.submit(decode, boundary, audio)
        else:
            text(f'{settings.mode}: pominięto okres, dekoder nadal zajęty.\n')

    try:
        with scanner_stream(config['source']) as stream:
            while not stop.is_set():
                utc = time.time()
                mesh_time = settings.mesh_seconds
                boundary = None
                if settings.timed:
                    boundary = next_boundary(utc, mesh_time, settings.other_seconds)
                    mesh_time = boundary - utc - UTC_LEAD

                phase(CENTER, None)
                feed, finish = mesh_slot()
                mesh_feed = mesh_blocks(WideChannel(), feed)
                def mesh_block(iq):
                    quality(iq)
                    mesh_feed(iq)
                stream(mesh, SlotStop(stop, mesh_time), after_retune(mesh_block), log)
                finish()
                if stop.is_set():
                    break

                mode = settings.mode
                phase(settings.frequency, mode)
                sink = None
                decoder = None
                bandwidth = listen_bandwidth(mode, settings.frequency, None, None)
                low, high = passband(mode, bandwidth)
                if settings.timed:
                    frontend = Audio(RF_RATE, AUDIO_RATE, True, settings.frequency - settings.tuner_hz)
                    decoder = TimedSlot(stop, mode, boundary, enqueue)
                else:
                    frontend = Frontend(settings.tuner_hz, settings.frequency, mode, bandwidth=bandwidth)
                    if mode == 'CW':
                        decoder = CwDecoder()
                    elif mode == 'RTTY':
                        decoder = RttyDecoder()
                        rtty_audio = Audio(48000, 8000)
                if not settings.timed and not sink_failed:
                    try:
                        sink = Sink()
                    except Exception as error:
                        sink_failed = True
                        text(f'Wyjście audio niedostępne: {error}\n')

                def listen(iq):
                    other_preview(iq, RF_RATE, other, high - low)
                    audio = frontend.feed(iq)
                    if decoder is not None:
                        result = decoder.feed(rtty_audio.feed(audio) if mode == 'RTTY' else audio)
                        if result:
                            text(result)
                    if sink is not None:
                        sink.feed(audio, .35)

                duration = (boundary + settings.other_seconds + .35 - time.time()
                            if settings.timed else settings.other_seconds)
                try:
                    if duration > 0:
                        stream(other, SlotStop(stop, duration), after_retune(listen), log)
                    if settings.timed and not decoder.complete:
                        decoder.finish()
                        if not decoder.complete and not stop.is_set():
                            text(f'{mode}: nie odebrano pełnego okna UTC.\n')
                finally:
                    if sink is not None:
                        sink.close()
    finally:
        if worker is not None:
            stop.set()
            worker.shutdown(wait=True, cancel_futures=True)

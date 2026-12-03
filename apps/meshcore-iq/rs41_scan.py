"""Find a live RS41 by confirming GPS on spectral candidates, then follow it."""
import threading
import time
from itertools import cycle

import numpy as np
from scipy.ndimage import median_filter, uniform_filter1d
from scipy.signal import find_peaks, resample_poly

from hf_scan import LinkedStop, RANGES
from rs41 import Decoder, RATE, receive
from rtl_scan_stream import scanner_stream


LOW, HIGH = RANGES['Radiosondy 400–406 MHz']
SCAN_RATE = 1_200_000
STEP = 420_000
FFT = 4096
SETTLE = SCAN_RATE // 4
DWELL = SCAN_RATE * 21 // 10
LOSS_SECONDS = 15


def segments():
    # Observe the lower side of the passband, away from the tuner DC spike.
    for low in range(LOW, HIGH, STEP):
        high = min(low + STEP, HIGH)
        yield low, high, high + 45_000


def candidates(samples, center, low, high):
    starts = np.linspace(0, len(samples)-FFT, 96, dtype=int)
    frames = samples[starts[:, None] + np.arange(FFT)]
    power = np.abs(np.fft.fftshift(np.fft.fft(frames*np.hanning(FFT), axis=1), axes=1))**2
    bin_hz = SCAN_RATE / FFT
    level = uniform_filter1d(np.percentile(power, 75, axis=0), size=round(9000/bin_hz))
    floor = median_filter(level, size=round(65_000/bin_hz) | 1)
    strength = level / np.maximum(floor, 1e-12)
    peaks, _ = find_peaks(level, distance=round(13_000/bin_hz))
    peaks = sorted(peaks, key=lambda peak: strength[peak], reverse=True)
    for peak in peaks:
        frequency = round(center + (peak-FFT//2)*bin_hz)
        if low-3000 <= frequency <= high+3000 and strength[peak] >= 2.5:
            yield min(HIGH, max(LOW, round(frequency/1000)*1000))


def confirm(samples, center, low, high, stop):
    ticks = np.arange(len(samples), dtype=np.float64)
    for frequency in candidates(samples, center, low, high):
        if stop.is_set():
            return None
        shift = np.exp((-2j*np.pi*(frequency-center)/SCAN_RATE)*ticks)
        # The polyphase filter rejects adjacent channels before reducing the sample rate.
        channel = resample_poly(samples*shift, RATE, SCAN_RATE)
        fixes = []
        decoder = Decoder(frequency, fixes.append)
        for start in range(0, len(channel), 9600):
            if stop.is_set():
                return None
            decoder.feed_iq(channel[start:start+9600], offset=0)
            if fixes:
                return fixes[0]
    return None


def seek(config, stop, on_log, on_status, *, on_input=None):
    with scanner_stream('RTL-SDR USB') as stream:
        for low, high, center in cycle(segments()):
            if stop.is_set():
                return
            on_status(low, high)
            done = threading.Event()
            samples = np.empty(DWELL, dtype=np.complex64)
            settling, used = SETTLE, 0

            def collect(block):
                nonlocal settling, used
                skipped = min(settling, len(block))
                settling -= skipped
                block = block[skipped:skipped+DWELL-used]
                if on_input is not None and len(block):
                    on_input(block)
                samples[used:used+len(block)] = block
                used += len(block)
                if used == DWELL:
                    done.set()

            stream(dict(config, rate=SCAN_RATE, frequency=center),
                   LinkedStop(stop, done), collect, on_log)
            if stop.is_set():
                return
            if used != DWELL:
                raise RuntimeError('RTL-SDR: niepełny odczyt fragmentu pasma sond.')
            position = confirm(samples, center, low, high, stop)
            if position and not stop.is_set():
                return position


class PositionTimeout:
    """A stop condition refreshed by positions of the tracked sonde."""

    def __init__(self):
        self.refresh()

    def refresh(self):
        self.deadline = time.monotonic() + LOSS_SECONDS

    def is_set(self):
        return time.monotonic() >= self.deadline


def scan(config, stop, on_position, on_log, on_status, on_lock, on_loss, *, on_input=None):
    monitor = {'on_input': on_input} if on_input is not None else {}
    while not stop.is_set():
        position = seek(config, stop, on_log, on_status, **monitor)
        if position is None or stop.is_set():
            return
        on_lock(position)
        on_position(position)
        timeout = PositionTimeout()

        def follow(fix):
            if fix.serial == position.serial and not stop.is_set() and not timeout.is_set():
                timeout.refresh()
                on_position(fix)

        receive(dict(config, frequency=position.frequency),
                LinkedStop(stop, timeout), follow, on_log, **monitor)
        if not stop.is_set() and timeout.is_set():
            on_loss(position)

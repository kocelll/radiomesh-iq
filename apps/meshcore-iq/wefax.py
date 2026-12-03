"""Receive-only HF weather fax (WEFAX, F3C) audio decoder (UX53-r29).

Written from the public transmission format (WMO / national met services):
1900 Hz centre, black 1500 Hz, white 2300 Hz; 120 lines per minute; index of co-operation 576
(line of pi*576 = 1810 pixels) or 288; start tone = black/white at 300 Hz (IOC 576) or 675 Hz (IOC 288)
for 5 s; phasing = lines of 25 ms white + 475 ms black; every picture line starts with the 25 ms
white bar; stop tone = 450 Hz for 5 s.
Events go to on_event like the SSTV decoder: 'start', 'row', 'complete', 'lost'.
"""
from dataclasses import dataclass
import math

import numpy as np
from scipy.signal import firwin, lfilter

CENTER = 1900.
SHIFT = 400.
START_TONES = {300.: 576, 675.: 288}
STOP_TONE = 450.
MAX_LINES = 2400


@dataclass(frozen=True)
class Chart:
    name: str
    width: int
    height: int


def tone_ratio(x, frequency, fs):
    """Share of the block's AC power in one frequency (1 for a sine, ~0.8 for a square wave)."""
    x = x - x.mean()
    energy = float(np.dot(x, x))
    if energy <= 1e-9:
        return 0.
    n = np.arange(len(x))
    value = np.dot(x, np.exp(-2j * np.pi * frequency / fs * n))
    return float(2 * abs(value) ** 2 / (len(x) * energy))


def synthesize(rate, lines, lpm=120, ioc=576, start=True, phasing=20, stop=True, noise=0., seed=0):
    """Test signal: a WEFAX transmission of `lines` (rows of 0..1, any width) as audio. Used by tests."""
    sequence = []
    line = 60 / lpm
    if start:
        t = np.arange(int(5 * rate)) / rate
        tone = next(f for f, value in START_TONES.items() if value == ioc)
        sequence.append(np.where(np.sin(2 * np.pi * tone * t) >= 0, 1., 0.))
    bar = int(.05 * line * rate)
    count = int(line * rate)
    for _ in range(phasing):
        row = np.zeros(count)
        row[:bar] = 1
        sequence.append(row)
    for row in lines:
        content = np.interp(np.linspace(0, len(row) - 1, count - bar), np.arange(len(row)), row)
        sequence.append(np.r_[np.ones(bar), content])
    if stop:
        t = np.arange(int(5 * rate)) / rate
        sequence.append(np.where(np.sin(2 * np.pi * STOP_TONE * t) >= 0, 1., 0.))
        sequence.append(np.zeros(int(2 * rate)))
    luma = np.concatenate(sequence) if sequence else np.zeros(0)
    frequency = CENTER - SHIFT + 2 * SHIFT * luma
    audio = .5 * np.sin(2 * np.pi * np.cumsum(frequency) / rate)
    if noise:
        audio = audio + np.random.default_rng(seed).normal(0, noise, len(audio))
    return audio.astype(np.float32)


class Decoder:
    def __init__(self, rate, on_event, lpm=120, slant_ppm=0.):
        if not 8000 <= rate <= 192000:
            raise ValueError('WEFAX: próbkowanie audio musi wynosić 8–192 kHz.')
        self.rate = rate
        self.on_event = on_event
        self.decimation = max(1, rate // 12000)
        self.fs = rate / self.decimation
        self.taps = firwin(2 * round(rate * .0015) + 1, 1150, fs=rate)
        self.filter = np.zeros(len(self.taps) - 1, dtype=complex)
        self.count = 0
        self.previous = 0j
        self.lpm = lpm
        self.set_slant(slant_ppm)
        self.block = int(self.fs * .25)
        self.luma = np.zeros(0)
        self.pos = 0.
        self.state = 'wait'
        self.run = 0
        self.ioc = 576
        self.fold = None
        self.phasing_lines = 0
        self.searched = 0
        self.stop_run = 0
        self.chart = None
        self.lines = 0

    def set_slant(self, ppm):
        """Sound-card / SDR clock error in ppm; straightens a slanted chart."""
        self.slant_ppm = float(ppm)
        self.line = self.fs * 60 / self.lpm * (1 + self.slant_ppm * 1e-6)

    # --- demodulation -------------------------------------------------------------------------
    def feed(self, audio):
        audio = np.asarray(audio, dtype=np.float64).reshape(-1)
        if not len(audio):
            return
        n = self.count + np.arange(len(audio))
        self.count += len(audio)
        mixed = audio * np.exp(-2j * np.pi * CENTER / self.rate * n)
        mixed, self.filter = lfilter(self.taps, [1], mixed, zi=self.filter)
        start = (-(n[0])) % self.decimation
        z = mixed[start::self.decimation]
        if not len(z):
            return
        shifted = np.r_[self.previous, z[:-1]]
        self.previous = z[-1]
        offset = np.angle(z * np.conj(shifted)) * self.fs / (2 * np.pi)
        luma = np.clip((offset + SHIFT) / (2 * SHIFT), 0, 1)
        self.luma = np.r_[self.luma, luma]
        self.process()

    def force_start(self):
        """Start a picture now (joined in the middle of a chart: no start tone, line phase unknown)."""
        if self.state != 'image':
            self.begin(self.pos, note=' · bez sygnału startu')

    # --- state machine ------------------------------------------------------------------------
    def process(self):
        while True:
            if self.state in ('wait', 'start'):
                if not self.tones():
                    break
            elif self.state == 'phasing':
                if not self.phasing():
                    break
            elif not self.image():
                break
        keep = int(self.pos) - int(2 * self.line)
        if keep > 0:
            self.luma = self.luma[keep:]
            self.pos -= keep

    def tones(self):
        at = int(self.pos)
        if len(self.luma) - at < self.block:
            return False
        x = self.luma[at:at + self.block]
        self.pos += self.block
        found = next((f for f in START_TONES if tone_ratio(x, f, self.fs) > .45), None)
        if self.state == 'wait':
            self.run = self.run + 1 if found else 0
            if self.run >= 8:                           # 2 s of start tone
                self.ioc = START_TONES[found]
                self.state = 'start'
                self.run = 0
        elif found is None:
            self.run += 1
            if self.run >= 2:
                self.state = 'phasing'
                self.fold = np.zeros(int(self.line))
                self.phasing_lines = 0
                self.searched = 0
                self.search_from = self.pos - 2 * self.block      # the tone ended about here
        else:
            self.run = 0
        return True

    def bar_position(self, row):
        """Start index of the 25 ms window with the most white (circular)."""
        width = max(1, int(.05 * len(row)))
        circular = np.r_[row, row[:width]]
        sums = np.convolve(circular, np.ones(width), mode='valid')[:len(row)]
        return int(np.argmax(sums)), float(sums.max() / width)

    def phasing(self):
        at = int(self.pos)
        size = int(self.line)
        if len(self.luma) - at < size:
            return False
        row = self.luma[at:at + size]
        start, white = self.bar_position(row)
        rest = np.median(row)
        if white > .6 and rest < .3:
            self.fold[:len(row)] += row
            self.phasing_lines += 1
            self.pos += self.line
            return True
        self.searched += 1
        if self.phasing_lines >= 3:
            offset, _ = self.bar_position(self.fold)
            self.begin(self.pos + offset)
        elif self.searched >= 3:
            # No phasing lines (weather charts are mostly white, so the bar cannot be found reliably):
            # keep every line from the end of the start tone; the picture may be shifted sideways.
            self.begin(self.search_from, note=' · bez fazowania')
        else:
            self.pos += self.line
        return True

    def begin(self, position, note=''):
        self.pos = float(position)
        width = int(round(math.pi * self.ioc))
        self.chart = Chart(f'WEFAX {self.lpm}/{self.ioc}{note}', width, MAX_LINES)
        self.lines = 0
        self.stop_run = 0
        self.state = 'image'
        self.on_event('start', self.chart)

    def image(self):
        at = self.pos
        size = int(math.ceil(self.line)) + 1
        if len(self.luma) - int(at) < size:
            return False
        grid = at + np.arange(self.chart.width) * (self.line / self.chart.width)
        values = np.interp(grid, np.arange(len(self.luma)), self.luma)
        row = int(at)
        segment = self.luma[row:row + int(self.line)]
        self.pos += self.line
        gray = (values * 255 + .5).astype(np.uint8)
        self.on_event('row', (self.lines, np.repeat(gray[:, None], 3, axis=1)))
        self.lines += 1
        stop = tone_ratio(segment, STOP_TONE, self.fs) > .45
        start = any(tone_ratio(segment, f, self.fs) > .45 for f in START_TONES)
        self.stop_run = self.stop_run + 1 if (stop or start) else 0
        if self.stop_run >= 3 or self.lines >= MAX_LINES:
            ended = self.lines - self.stop_run if self.stop_run >= 3 else self.lines
            self.on_event('complete', Chart(self.chart.name, self.chart.width, max(1, ended)))
            self.state = 'start' if start else 'wait'
            self.run = 0
            self.chart = None
        return True

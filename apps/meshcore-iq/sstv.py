"""Incremental receive-only SSTV audio decoder.

Scan timing follows the public Robot 36, Martin 1 and PD120 mode tables.
The demodulator and decoder preserve their state between audio blocks.
"""
from dataclasses import dataclass
import struct
import zlib

import numpy as np
from scipy.signal import firwin, lfilter


@dataclass(frozen=True)
class Mode:
    name: str
    width: int
    height: int
    period: float
    sync: float


MODES = {
    8: Mode('Robot 36', 320, 240, .150, .009),
    44: Mode('Martin 1', 320, 256, .446446, .004862),
    95: Mode('PD120', 640, 496, .50848, .020),
}


def write_png(path, image):
    """Write an RGB frame at its native dimensions without an image dependency."""
    height, width, channels = image.shape
    if channels != 3 or image.dtype != np.uint8:
        raise ValueError('PNG wymaga obrazu RGB 8 bitów.')

    def chunk(kind, data):
        return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data))

    rows = b''.join(b'\0' + row.tobytes() for row in image)
    path.write_bytes(b'\x89PNG\r\n\x1a\n'
                     + chunk(b'IHDR', struct.pack('>IIBBBBB', width, height, 8, 2, 0, 0, 0))
                     + chunk(b'IDAT', zlib.compress(rows)) + chunk(b'IEND', b''))


def read_wav(path, channel):
    from scipy.io import wavfile

    try:
        rate, samples = wavfile.read(path, mmap=True)
    except ValueError:
        rate, samples = wavfile.read(path)
    if samples.ndim == 2:
        if channel >= samples.shape[1]:
            raise ValueError('Nagranie nie zawiera wybranego kanału audio.')
        samples = samples[:, channel]
    elif channel:
        raise ValueError('Nagranie jest mono. Wybierz „Lewy / mono”.')
    return rate, samples


def pcm_float(samples):
    if samples.dtype == np.uint8:
        return (samples.astype(np.float32) - 128) / 128
    if samples.dtype.kind == 'i':
        return samples.astype(np.float32) / -np.iinfo(samples.dtype).min
    return np.nan_to_num(samples.astype(np.float32), nan=0., posinf=0., neginf=0.)


def receive_rtl(config, stop, tuning, on_event, on_log, on_progress, on_audio=None, *, on_input=None):
    """Use the same RTL helper as the other receivers and demodulate USB or FM."""
    from aviation_ui import rtl_stream
    from hf_audio import Frontend

    rate = 240000
    center = min(1766000000, config['frequency'] + 36000)
    mode = config['mode']
    frontend = Frontend(center, config['frequency'], mode, rate=rate,
                        bandwidth=18000 if mode == 'NFM' else None)
    decoder = config.get('decoder', Decoder)(48000, on_event)
    if config.get('on_decoder'):
        config['on_decoder'](decoder)
    count = 0
    reported = 0

    def block(iq):
        nonlocal count, reported
        if on_input is not None:
            on_input(iq)
        frontend.omega = 2 * np.pi * (tuning() - center) / rate
        audio = frontend.feed(iq)
        decoder.feed(audio)
        if on_audio is not None:
            on_audio(audio, 48000)
        count += len(iq)
        if count - reported >= rate // 4:
            reported = count
            level = float(np.sqrt(np.mean(audio**2))) if len(audio) else 0.
            on_progress(count, 20 * np.log10(max(level, 1e-6)))

    rtl_stream(dict(config, rate=rate, frequency=center), stop, block, on_log)
    return count


class Decoder:
    def __init__(self, rate, on_event):
        if not 8000 <= rate <= 192000:
            raise ValueError('SSTV: próbkowanie audio musi wynosić 8–192 kHz.')
        self.rate = rate
        self.decimation = max(1, rate // 12000)
        self.fs = rate / self.decimation
        self.taps = firwin(2 * round(rate * .001) + 1, 1450, fs=rate)
        self.filter = np.zeros(len(self.taps) - 1, dtype=complex)
        self.count = 0
        self.previous = 0j
        self.buffer = np.empty(0)
        self.on_event = on_event
        self.mode = None
        self.offset = 0.
        self.next_line = 0.
        self.line = 0
        self.pair = None
        self.missed_sync = 0

    def feed(self, audio):
        audio = np.asarray(audio).reshape(-1)
        if not len(audio):
            return
        phase = -2j * np.pi * ((self.count * 1900) % self.rate) / self.rate
        mixed = audio * np.exp(phase - 2j * np.pi * 1900 / self.rate * np.arange(len(audio)))
        filtered, self.filter = lfilter(self.taps, [1], mixed, zi=self.filter)
        z = filtered[(-self.count) % self.decimation::self.decimation]
        self.count += len(audio)
        if not len(z):
            return
        phase_diff = z * np.conj(np.r_[self.previous, z[:-1]])
        self.previous = z[-1]
        freq = 1900 + self.fs / (2 * np.pi) * np.angle(phase_diff)
        freq[np.abs(z) < .0001] = 0
        self.buffer = np.concatenate((self.buffer, freq))
        self.process()

    def process(self):
        while True:
            if self.mode is None:
                if not self.find_header():
                    break
            elif not self.read_line():
                break

    def smooth_tones(self):
        # Average several periods for timing. Distortion can make the
        # instantaneous estimate swing even on a constant tone.
        size = 2 * round(.0008 * self.fs) + 1
        return np.convolve(self.buffer, np.ones(size) / size, mode='same')

    def find_header(self):
        fs = self.fs
        n = len(self.buffer)
        if n < .25 * fs:
            return False
        # The second 1900 Hz leader is followed by a 1200 Hz start bit,
        # seven data bits, even parity, and a 1200 Hz stop bit.
        smoothed = self.smooth_tones()
        leader = abs(smoothed - 1900) < 100
        changes = np.flatnonzero(np.diff(np.r_[False, leader, False]))
        for start, end in changes.reshape(-1, 2):
            if end - start < .22 * fs or end + .292 * fs >= n:
                continue
            offset = np.median(smoothed[start + round(.02 * fs):end - round(.004 * fs)]) - 1900
            positions = end + np.rint((.015 + .030 * np.arange(10)) * fs).astype(int)
            half = round(.006 * fs)
            tones = np.array([np.mean(smoothed[p-half:p+half]) for p in positions]) - offset
            if abs(tones[0] - 1200) > 60 or abs(tones[-1] - 1200) > 60:
                continue
            data = tones[1:-1]
            bits = data < 1200
            if np.any(abs(data - np.where(bits, 1100, 1300)) > 60) or sum(bits) % 2:
                continue
            code = sum(int(bit) << i for i, bit in enumerate(bits[:7]))
            self.buffer = self.buffer[end:]
            self.mode = MODES.get(code)
            if self.mode is None:
                self.on_event('unsupported', code)
                return True
            self.offset = offset
            self.next_line = .30 * fs
            self.line = 0
            self.pair = None
            self.missed_sync = 0
            self.on_event('start', self.mode)
            return True
        # Only the trailing leader and incomplete VIS need to survive.
        self.buffer = self.buffer[-round(.7 * fs):]
        return False

    def read_line(self):
        mode, fs = self.mode, self.fs
        expected = self.next_line
        sync_end = expected + mode.sync * fs
        # Some encoders combine the last VIS tone and the first sync pulse.
        margin = round((.028 if self.line == 0 else .009) * fs)
        before = max(1, round(sync_end) - margin)
        after = round(sync_end) + margin
        if len(self.buffer) < max(after + 2, round(expected + mode.period * fs) + margin):
            return False
        sync = abs(self.smooth_tones() - (1200 + self.offset)) < 105
        ends = np.flatnonzero(sync[before-1:after] & ~sync[before:after+1]) + before
        pulse = max(2, round(mode.sync * fs * .55))
        ends = [end for end in ends if end >= pulse and np.mean(sync[end-pulse:end]) > .75]
        if ends:
            expected = min(ends, key=lambda end: abs(end - sync_end)) - mode.sync * fs
            self.missed_sync = 0
        else:
            self.missed_sync += 1
            if self.missed_sync > 4:
                self.on_event('lost', self.line)
                self.mode = None
                return True

        def pixels(start, duration):
            center = expected + (start + duration * (np.arange(mode.width) + .5) / mode.width) * fs
            lo = np.floor(center).astype(int)
            frequency = self.buffer[lo] + (self.buffer[lo+1] - self.buffer[lo]) * (center - lo)
            return np.clip((frequency - self.offset - 1500) / 800, 0, 1)

        if mode.name == 'Robot 36':
            y, chroma = pixels(.012, .088), pixels(.106, .044)
            if self.line % 2 == 0:
                self.pair = (y, chroma)
                self.on_event('row', (self.line, self.rgb(y, chroma, .5)))
            else:
                earlier_y, red = self.pair
                self.on_event('row', (self.line - 1, self.rgb(earlier_y, red, chroma)))
                self.on_event('row', (self.line, self.rgb(y, red, chroma)))
            self.line += 1
        elif mode.name == 'Martin 1':
            green, blue, red = (pixels(.005434 + i * .147004, .146432) for i in range(3))
            self.on_event('row', (self.line, np.rint(255*np.stack((red, green, blue), axis=1)).astype(np.uint8)))
            self.line += 1
        else:
            y, red, blue, next_y = (pixels(.02208 + i * .1216, .1216) for i in range(4))
            self.on_event('row', (self.line, self.rgb(y, red, blue)))
            self.on_event('row', (self.line + 1, self.rgb(next_y, red, blue)))
            self.line += 2

        end = expected + mode.period * fs
        keep = max(0, round(end) - margin)
        self.buffer = self.buffer[keep:]
        self.next_line = end - keep
        if self.line == mode.height:
            self.on_event('complete', mode)
            self.mode = None
        return True

    @staticmethod
    def rgb(y, red, blue):
        red = red - .5
        blue = blue - .5
        rgb = np.stack((y + 1.402*red, y - .714136*red - .344136*blue, y + 1.772*blue), axis=1)
        return np.rint(np.clip(rgb, 0, 1) * 255).astype(np.uint8)

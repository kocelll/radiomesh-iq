"""Receive conventional VHF ACARS with an AM envelope and coherent MSK."""
from functools import lru_cache

import numpy as np
from scipy.ndimage import uniform_filter1d
from scipy.signal import butter, sosfilt


DEFAULT_CHANNELS = (131_525_000, 131_550_000, 131_725_000, 131_825_000, 131_850_000)
RF_RATE = 960_000
AUDIO_RATE = 48_000
DEMOD_RATE = 24_000
SAMPLES_PER_BIT = DEMOD_RATE // 2400
SYNC = np.unpackbits(np.array([0x16, 0x16, 0x01], dtype=np.uint8), bitorder='little')
SYNC_SIGNS = SYNC.astype(np.int16) * 2 - 1
MAX_BODY = 234


@lru_cache(maxsize=1)
def crc_table():
    table = []
    for byte in range(256):
        for _ in range(8):
            byte = (byte >> 1) ^ (0x8408 if byte & 1 else 0)
        table.append(byte)
    return table


def crc(data):
    value = 0
    table = crc_table()
    for byte in data:
        value = (value >> 8) ^ table[(value ^ byte) & 255]
    return value


def parse_frame(frame):
    """Validate parity and CRC before exposing the raw text and header fields."""
    if not 15 <= len(frame) <= MAX_BODY + 2 or frame[-3] not in (0x83, 0x97):
        return None
    if crc(frame) or any(byte.bit_count() % 2 != 1 for byte in frame[:-2]):
        return None
    payload = bytes(byte & 127 for byte in frame[:-2])
    if payload[12] not in (2, 3, 23):
        return None
    mode = chr(payload[0])
    registration = payload[1:8].decode('ascii').strip(' .')
    label = payload[9:11].decode('ascii').replace('\x7f', '␡')
    block = chr(payload[11])
    if not mode.isascii() or not mode.isalnum() or not all(c.isalnum() or c in '-.' for c in registration):
        return None
    message = payload[13:-1].decode('ascii') if payload[12] == 2 else ''
    return dict(mode=mode, registration=registration, label=label, block=block,
                text=message.strip(), continued=payload[-1] == 23)


class Decoder:
    """Decode bounded overlapping audio windows, accepting only valid frames."""
    window_samples = DEMOD_RATE * 6 // 5
    step_samples = DEMOD_RATE // 5

    def __init__(self, report):
        self.report = report
        self.filter = butter(4, (500, 3900), btype='bandpass', fs=AUDIO_RATE, output='sos')
        self.state = np.zeros((len(self.filter), 2))
        self.decimation_phase = 0
        self.buffer = np.empty(0)
        self.start = 0
        self.recent = {}
        n = np.arange(2 * SAMPLES_PER_BIT)
        self.template = np.sin(np.pi * (n + .5) / len(n))

    def feed(self, audio):
        if not len(audio):
            return
        filtered, self.state = sosfilt(self.filter, audio, zi=self.state)
        self.buffer = np.concatenate((self.buffer, filtered[self.decimation_phase::2]))
        self.decimation_phase = (self.decimation_phase - len(audio)) % 2
        while len(self.buffer) >= self.window_samples:
            self.decode(self.buffer[:self.window_samples])
            self.buffer = self.buffer[self.step_samples:]
            self.start += self.step_samples
        self.recent = {key: [pos for pos in positions if pos >= self.start]
                       for key, positions in self.recent.items() if positions[-1] >= self.start}

    def finish(self):
        self.decode(self.buffer)

    def decode(self, audio):
        if len(audio) < 1500:
            return
        n = np.arange(len(audio))
        baseband = audio * np.exp(-2j * np.pi * (1800 / DEMOD_RATE) * n)
        matched = np.correlate(baseband, self.template, mode='valid')
        for phase in range(SAMPLES_PER_BIT):
            symbols = matched[phase::SAMPLES_PER_BIT]
            symbols = symbols * (-1j) ** (np.arange(len(symbols)) % 4)
            # Squaring removes the symbol sign. Estimate the residual carrier
            # phase locally so moderate frequency error does not flip the bits.
            carrier = uniform_filter1d(symbols**2, 31)
            soft = (symbols * np.exp(-.5j * np.unwrap(np.angle(carrier)))).real
            bits = (soft >= 0).astype(np.uint8)
            sync = np.correlate(bits.astype(np.int16) * 2 - 1, SYNC_SIGNS, mode='valid')
            for found in np.flatnonzero(abs(sync) == len(SYNC)):
                position = self.start + phase + int(found) * SAMPLES_PER_BIT
                body = int(found) + len(SYNC)
                count = min(MAX_BODY + 2, (len(bits) - body) // 8)
                if count < 15:
                    continue
                data = bits[body:body+count*8] ^ int(sync[found] < 0)
                frame = np.packbits(data, bitorder='little').tobytes()
                for end in range(12, len(frame) - 2):
                    if frame[end] not in (0x83, 0x97):
                        continue
                    raw = frame[:end+3]
                    result = parse_frame(raw)
                    if result is None:
                        continue
                    positions = self.recent.setdefault(raw, [])
                    if all(abs(previous - position) > SAMPLES_PER_BIT * 3 for previous in positions):
                        positions.append(position)
                        positions.sort()
                        self.report(result)
                    break


class Receiver:
    """Channelize one I/Q stream into independent ACARS decoders."""
    def __init__(self, center, rate, channels, report):
        if rate % AUDIO_RATE:
            raise ValueError('ACARS: próbkowanie I/Q musi być wielokrotnością 48 kHz.')
        self.factor = rate // AUDIO_RATE
        self.samples = 0
        self.angles = 2 * np.pi * (center - np.asarray(channels)) / rate
        self.filter = butter(8, 8_500, fs=rate, output='sos')
        self.state = np.zeros((len(self.filter), len(channels), 2), dtype=complex)
        self.decoders = [Decoder(lambda message, hz=frequency:report(dict(message, frequency=hz)))
                         for frequency in channels]

    def feed(self, iq):
        indices = np.arange(len(iq))
        phases = (self.samples * self.angles) % (2 * np.pi)
        translated = iq * np.exp(1j * (phases[:, None] + self.angles[:, None] * indices))
        filtered, self.state = sosfilt(self.filter, translated, axis=-1, zi=self.state)
        audio = abs(filtered[:, (-self.samples) % self.factor::self.factor])
        self.samples += len(iq)
        for decoder, channel in zip(self.decoders, audio):
            decoder.feed(channel)

    def finish(self):
        for decoder in self.decoders:
            decoder.finish()

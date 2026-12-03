"""Receive RDS PS and RadioText from the FM multiplex."""
from functools import lru_cache

import numpy as np
from scipy.signal import butter, sosfilt


SAMPLES_PER_BIT = 16
BIT_RATE = 1187.5
SYMBOL_SAMPLE_RATE = int(SAMPLES_PER_BIT * BIT_RATE)
BLOCK_BITS = 26
GROUP_BITS = 4 * BLOCK_BITS
OFFSETS = (0x0FC, 0x198, 0x168, 0x1B4)
OFFSET_C_PRIME = 0x350
CRC_POLYNOMIAL = 0x5B9
BIT_WEIGHTS = 1 << np.arange(BLOCK_BITS - 1, -1, -1, dtype=np.uint32)

# Basic character set, EN 50067 Annex E. Preserve the broadcaster's text.
EXTENDED = (
    'áàéèíìóòúùÑÇŞβ¡Ĳ'
    'âäêëîïôöûüñçşǧıĳ'
    'ªα©‰Ǧěňőπ€£$←↑→↓'
    'º¹²³±İńűµ¿÷°¼½¾§'
    'ÁÀÉÈÍÌÓÒÚÙŘČŠŽÐĿ'
    'ÂÄÊËÎÏÔÖÛÜřčšžđŀ'
    'ÃÅÆŒŷÝÕØÞŊŔĆŚŹŦð'
    'ãåæœŵýõøþŋŕćśźŧ '
)
SPECIAL = {0x24: '¤', 0x5E: '―', 0x60: '‖', 0x7E: '¯'}


def text(data):
    return ''.join(EXTENDED[value - 128] if value >= 128 else
                   SPECIAL.get(value, chr(value) if 32 <= value < 127 else ' ')
                   for value in data).strip()


@lru_cache(maxsize=1)
def checkwords():
    values = np.arange(65536, dtype=np.uint32) << 10
    for bit in range(25, 9, -1):
        values ^= ((values >> bit) & 1) * (CRC_POLYNOMIAL << (bit - 10))
    return values


def groups(bits, overlap=0):
    """Return only groups with four valid blocks in the expected order."""
    if len(bits) < GROUP_BITS:
        return
    words = np.lib.stride_tricks.sliding_window_view(bits, BLOCK_BITS) @ BIT_WEIGHTS
    data = words >> 10
    offsets = checkwords()[data] ^ (words & 1023)
    for start in np.flatnonzero(offsets[:len(bits) - GROUP_BITS + 1] == OFFSETS[0]):
        b, c, d = start + np.arange(1, 4) * BLOCK_BITS
        if start + GROUP_BITS <= overlap or offsets[b] != OFFSETS[1] or offsets[d] != OFFSETS[3]:
            continue
        expected_c = OFFSET_C_PRIME if data[b] & 0x0800 else OFFSETS[2]
        if offsets[c] == expected_c:
            yield tuple(int(data[index]) for index in (start, b, c, d))


class Station:
    def __init__(self):
        self.pi = None
        self.name = self.radiotext = ''
        self.ps = {}
        self.rt = {}
        self.rt_key = None

    def feed(self, pi, control, block_c, block_d):
        if pi != self.pi:
            self.__init__()
            self.pi = pi
        kind = control >> 12
        if kind == 0:
            self.ps[control & 3] = block_d.to_bytes(2, 'big')
            if len(self.ps) == 4:
                self.name = text(b''.join(self.ps[index] for index in range(4)))
                self.ps.clear()
        elif kind == 2:
            key = control & 0x0810  # Version 2A/2B and text A/B flag.
            if key != self.rt_key:
                self.rt_key = key
                self.rt.clear()
                self.radiotext = ''
            payload = block_d.to_bytes(2, 'big')
            if not key & 0x0800:
                payload = block_c.to_bytes(2, 'big') + payload
            self.rt[control & 15] = payload
            assembled = bytearray()
            for index in range(16):
                if index not in self.rt:
                    break
                assembled.extend(self.rt[index])
                if b'\r' in assembled or index == 15:
                    self.radiotext = text(assembled.partition(b'\r')[0])
                    break


class Decoder:
    """Translate 57 kHz to baseband and recover differential biphase symbols."""
    def __init__(self, rate, report):
        self.rate = rate
        self.report = report
        self.oscillator_step = -2j * np.pi * 57000 / rate
        self.filter = butter(4, 2500, fs=rate, output='sos')
        self.filter_state = np.zeros((len(self.filter), 2), dtype=complex)
        self.decimation = rate // 12000
        self.interval = rate / SYMBOL_SAMPLE_RATE
        self.batch = rate // 2
        self.overlap = 190  # Bits retained across adjacent decode windows.
        self.consumed = 0
        self.retained = 0
        self.buffer = np.empty(0, dtype=complex)
        self.station = Station()
        self.last_valid = 0
        self.displayed = ('', '')

    def feed(self, multiplex):
        start = self.consumed
        oscillator = np.exp(self.oscillator_step * (start + np.arange(len(multiplex))))
        filtered, self.filter_state = sosfilt(self.filter, multiplex * oscillator, zi=self.filter_state)
        self.consumed += len(multiplex)
        self.buffer = np.concatenate((self.buffer, filtered[(-start) % self.decimation::self.decimation]))
        size = self.batch // self.decimation
        if len(self.buffer) < size:
            return
        decimated_interval = self.interval / self.decimation
        sample_times = np.arange(0, len(self.buffer) - 1, decimated_interval)
        samples = np.interp(sample_times, np.arange(len(self.buffer)), self.buffer)
        symbol_count = (len(samples) - SAMPLES_PER_BIT) // SAMPLES_PER_BIT
        indices = np.arange(symbol_count)[:, None] * SAMPLES_PER_BIT + np.arange(SAMPLES_PER_BIT)
        # Score all clock phases by energy after subtracting the two half-bits.
        integrated = np.r_[0, np.cumsum(samples)]
        symbols = 2 * integrated[indices + 8] - integrated[indices] - integrated[indices + 16]
        phase_energy = np.mean(abs(symbols)**2, axis=0)
        for phase in np.argsort(phase_energy)[-4:][::-1]:
            sequence = symbols[:, phase]
            bits = (np.real(sequence[1:] * sequence[:-1].conj()) < 0).astype(np.uint32)
            overlap = max(0, int(self.retained / decimated_interval / SAMPLES_PER_BIT) - 2)
            decoded = list(groups(bits, overlap))
            if not decoded:
                continue
            self.last_valid = self.consumed
            for group in decoded:
                self.station.feed(*group)
            break
        keep = round(self.overlap * self.rate / (BIT_RATE * self.decimation))
        self.buffer = self.buffer[-keep:]
        self.retained = len(self.buffer)
        if self.consumed - self.last_valid > 5 * self.rate:
            self.station = Station()
        display = self.station.name, self.station.radiotext
        if display != self.displayed:
            self.displayed = display
            self.report(*display)

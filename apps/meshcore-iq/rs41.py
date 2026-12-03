"""Vaisala RS41 receiver. Frame layout and test vectors: rs1729/RS, rs41/rs41.txt."""
from binascii import crc_hqx
import math
import struct
import time

import numpy as np
from scipy.signal import firwin, lfilter

from radiosonde import Position


RATE = 240_000
IF_HZ = 40_000
MASK = bytes.fromhex(
    '96 83 3e 51 b1 49 08 98 32 05 59 0e f9 44 c6 26'
    ' 21 60 c2 ea 79 5d 6d a1 54 69 47 0c dc e8 5c f1'
    ' f7 76 82 7f 07 99 a2 2c 93 7c 30 63 f5 10 2e 61'
    ' d0 bc b4 b6 06 aa f4 23 78 6e 3b ae bf 7b 4c c1'
)
SYNC = np.unpackbits(np.frombuffer(bytes.fromhex('10 b6 ca 11 22 96 12 f8'),
                                  dtype=np.uint8), bitorder='little').astype(np.int16) * 2 - 1
PARITY = 24
EXP = []
LOG = [0] * 256
value = 1
for exponent in range(255):
    EXP.append(value)
    LOG[value] = exponent
    value <<= 1
    if value & 256:
        value ^= 0x11d
EXP *= 2


def multiply(a, b):
    return EXP[LOG[a] + LOG[b]] if a and b else 0


def divide(a, b):
    return EXP[LOG[a] - LOG[b] + 255] if a else 0


def evaluate(coefficients, x):
    result = 0
    for coefficient in reversed(coefficients):
        result = multiply(result, x) ^ coefficient
    return result


def repair(codeword):
    """Correct a parity-first RS(255,231) word with roots alpha^0 through alpha^23."""
    syndromes = [evaluate(codeword, x) for x in EXP[:PARITY]]
    if not any(syndromes):
        return codeword
    locator, previous = [1] + [0] * PARITY, [1] + [0] * PARITY
    degree, shift, last = 0, 1, 1
    for i, syndrome in enumerate(syndromes):
        for j in range(1, degree + 1):
            syndrome ^= multiply(locator[j], syndromes[i-j])
        if not syndrome:
            shift += 1
            continue
        saved = locator.copy()
        scale = divide(syndrome, last)
        for j in range(PARITY + 1 - shift):
            locator[j + shift] ^= multiply(scale, previous[j])
        if 2 * degree <= i:
            degree, previous, last, shift = i + 1 - degree, saved, syndrome, 1
        else:
            shift += 1
    if not 1 <= degree <= PARITY // 2:
        return None
    errors = [i for i in range(255) if not evaluate(locator[:degree + 1], EXP[255-i])]
    if len(errors) != degree:
        return None
    # The first syndromes give a Vandermonde system for the error magnitudes.
    rows = [[EXP[(row*index) % 255] for index in errors] + [syndromes[row]]
            for row in range(degree)]
    for col in range(degree):
        pivot = next(row for row in range(col, degree) if rows[row][col])
        rows[col], rows[pivot] = rows[pivot], rows[col]
        rows[col] = [divide(a, rows[col][col]) for a in rows[col]]
        for row in range(degree):
            if row != col:
                scale = rows[row][col]
                rows[row] = [a ^ multiply(scale, b) for a, b in zip(rows[row], rows[col])]
    corrected = bytearray(codeword)
    for index, row in zip(errors, rows):
        corrected[index] ^= row[-1]
    return corrected if not any(evaluate(corrected, x) for x in EXP[:PARITY]) else None


def block(frame, offset, kind, size):
    if frame[offset:offset+2] != bytes((kind, size)):
        return None
    start = offset + 2
    body = frame[start:start+size]
    crc = int.from_bytes(frame[start+size:start+size+2], 'little')
    return body if crc_hqx(body, 0xffff) == crc else None


def position(frame, frequency):
    status = block(frame, 0x39, 0x79, 40)
    gps = block(frame, 0x112, 0x7b, 21)
    if status is None or gps is None or gps[18] < 4:
        return None
    serial = status[2:10].rstrip(b'\0 ')
    if not serial.isalnum():
        return None
    x, y, z = (value / 100 for value in struct.unpack_from('<iii', gps))
    a, b = 6378137.0, 6356752.314245
    horizontal = math.hypot(x, y)
    if not 6_300_000 <= math.hypot(horizontal, z) <= 6_450_000:
        return None
    angle = math.atan2(a*z, b*horizontal)
    lat = math.atan2(z + ((a*a-b*b)/b)*math.sin(angle)**3,
                     horizontal - ((a*a-b*b)/a)*math.cos(angle)**3)
    lon = math.atan2(y, x)
    altitude = horizontal*math.cos(lat) + z*math.sin(lat) - math.hypot(
        a*math.cos(lat), b*math.sin(lat))
    return Position(serial.decode('ascii'), 'RS41', math.degrees(lat), math.degrees(lon),
                    altitude, frequency, time.time(), 'RTL-SDR · RS41')


def decode(wire, frequency):
    frame = bytearray(value ^ MASK[i % len(MASK)] for i, value in enumerate(wire))
    result = position(frame, frequency)
    if result:
        return result
    for length in (320, 518):
        if len(frame) < length:
            continue
        corrected = frame[:length]
        for lane in range(2):
            start = 8 + lane * PARITY
            message = frame[56+lane:length:2]
            word = repair(frame[start:start+PARITY] + message + bytes(231-len(message)))
            if word is not None:
                corrected[56+lane:length:2] = word[PARITY:PARITY+len(message)]
        result = position(corrected, frequency)
        if result:
            return result
    return None


class Decoder:
    """Streaming IQ or discriminator audio; frame sync survives read boundaries."""

    def __init__(self, frequency, on_position):
        self.frequency = frequency
        self.on_position = on_position
        self.sample = 0
        self.previous = 0j
        self.taps = firwin(101, 16000, fs=RATE)
        self.iq_state = np.zeros(len(self.taps)-1, dtype=np.complex128)
        self.dc_state = np.zeros(1)
        self.symbol_state = np.zeros(4)
        self.pending = np.empty(0, dtype=np.float32)

    def feed_iq(self, iq, offset=-IF_HZ):
        if not len(iq):
            return
        n = np.arange(len(iq)) + self.sample % RATE
        baseband, self.iq_state = lfilter(self.taps, [1.],
                                          iq * np.exp(-2j*np.pi*offset/RATE*n), zi=self.iq_state)
        channel = baseband[(-self.sample) % 5::5]
        self.sample += len(iq)
        if len(channel):
            previous = np.r_[self.previous, channel[:-1]]
            self.previous = channel[-1]
            self.feed_audio(np.angle(channel * previous.conj()))

    def feed_audio(self, audio):
        """Feed 48 kHz discriminator samples, ten samples per RS41 symbol."""
        if not len(audio):
            return
        dc, self.dc_state = lfilter([.005], [1., -.995], audio, zi=self.dc_state)
        smooth, self.symbol_state = lfilter(np.full(5, .2), [1.], audio-dc, zi=self.symbol_state)
        self.pending = np.r_[self.pending, smooth]
        # Keep enough lookahead for either frame length, including XDATA.
        available = (len(self.pending) // 10) - 518*8 + 1
        if available <= 0:
            return
        candidates = []
        for phase in range(10):
            bits = self.pending[phase::10] > 0
            score = np.correlate(bits[:available+63].astype(np.int16)*2-1, SYNC, 'valid')
            candidates.extend((10*i+phase, abs(int(score[i])), score[i] < 0, bits[i:i+518*8])
                              for i in np.flatnonzero(np.abs(score) >= 58))
        accepted = -1
        candidates.sort(key=lambda item: (item[0] // 10, -item[1]))
        for start, _, inverted, bits in candidates:
            if start < accepted:
                continue
            wire = np.packbits(bits ^ inverted, bitorder='little').tobytes()
            result = decode(wire, self.frequency)
            if result is not None:
                self.on_position(result)
                accepted = start + 320*80 - 10
        self.pending = self.pending[max(available*10, accepted):]


def receive(config, stop, on_position, on_log, *, on_input=None):
    from aviation_ui import rtl_stream

    frequency = config['frequency']
    decoder = Decoder(frequency, on_position)
    def block(iq):
        if on_input is not None:
            on_input(iq)
        decoder.feed_iq(iq)
    rtl_stream(dict(config, frequency=frequency+IF_HZ, rate=RATE), stop, block, on_log)

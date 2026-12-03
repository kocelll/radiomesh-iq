"""Receive-only MFSK16, using the ZL1BPU / IZ8BLY on-air format."""
from collections import deque

import numpy as np

from mfsk16_alphabet import VARICODE

RATE = 8000
SYMBOL = 512
HOP = SYMBOL // 8
SPACING = RATE / SYMBOL
BANDWIDTH = 316
DEFAULT_TONE = 1500
TONE_RANGE = (320, 3100)
FFT_SIZE = 4096
TRACE = 48
DELAY = np.array([30, 20, 10, 0])
# fldigi labels its over-the-air tone-to-nibble mapping Gray decode.
TONE_BITS = np.array([
    [1 if ((tone ^ (tone >> 1)) >> bit) & 1 else -1 for bit in (3, 2, 1, 0)]
    for tone in range(16)
])
STATES = np.arange(64)
PREDECESSORS = np.stack((STATES // 2, STATES // 2 + 32))
PARITY = np.array([[2 * ((register & p).bit_count() % 2) - 1 for p in (0x6d, 0x4f)]
                   for register in range(128)]).reshape(2, 64, 2)
CODE = {int(bits, 2): index for index, bits in enumerate(VARICODE)}


def audio_frontend(config, iq):
    from psk31 import Audio as MonoAudio
    from rtty import Audio as IQAudio

    tone = config.get('tone', DEFAULT_TONE)
    if not TONE_RANGE[0] <= tone <= TONE_RANGE[1]:
        raise ValueError('MFSK16: środek audio musi wynosić 320–3100 Hz.')
    rate, offset = config['rate'], config.get('offset', 0)
    if iq:
        if abs(offset) >= rate / 2 or abs(offset + tone) + BANDWIDTH / 2 >= rate / 2:
            raise ValueError('MFSK16: kanał jest poza pasmem I/Q.')
        return IQAudio(rate, RATE, True, offset)
    if not RATE <= rate <= 192000:
        raise ValueError('MFSK16: wejście audio 8–192 kHz.')
    return MonoAudio(rate)


class Text:
    """Undo the diagonal interleaver, convolutional code and Varicode."""
    def __init__(self):
        self.symbols = np.zeros((31, 4))
        self.index = 0
        self.metric = np.zeros(64)
        self.paths = deque(maxlen=TRACE)
        self.accepted = deque(maxlen=32)
        self.word = 0
        self.previous_cr = False

    def _character(self, bit, trusted):
        self.word = ((self.word << 1) | bit) & 0xffff
        if self.word & 7 != 1:
            return ''
        character = CODE.get(self.word >> 1, 0)
        self.word = 1
        if not trusted:
            return ''
        if character == 10 and self.previous_cr:
            self.previous_cr = False
            return ''
        self.previous_cr = character == 13
        if character in (10, 13):
            return '\n'
        return chr(character) if 32 <= character <= 126 or 160 <= character <= 255 else ''

    def _trace(self):
        state = int(self.metric.argmax())
        recovered = []
        for paths, errors in reversed(self.paths):
            recovered.append((state & 1, errors[state]))
            state = paths[state]
        return reversed(recovered)

    def _consume(self, bit, errors):
        self.accepted.append(errors)
        trusted = len(self.accepted) >= 12 and sum(self.accepted) <= 0.20 * len(self.accepted)
        return self._character(bit, trusted)

    def _pair(self, pair):
        scores = self.metric[PREDECESSORS] + PARITY @ pair
        choice = (scores[1] > scores[0]).astype(int)
        self.metric = scores[choice, STATES]
        self.metric -= self.metric.max()
        path = PREDECESSORS[choice, STATES]
        evidence = PARITY[choice, STATES] * pair
        residual = np.where(abs(evidence) < .12, .5, evidence < 0).sum(axis=1)
        self.paths.append((path, residual))
        if len(self.paths) < TRACE:
            return ''
        return self._consume(*next(self._trace()))

    def feed(self, soft):
        self.symbols[self.index] = soft
        a, b, c, d = self.symbols[(self.index - DELAY) % len(self.symbols), np.arange(4)]
        self.index = (self.index + 1) % len(self.symbols)
        return self._pair(np.array([a, b])) + self._pair(np.array([c, d]))

    def finish(self):
        tail = list(self._trace())
        if len(tail) == TRACE:
            tail = tail[1:]
        self.paths.clear()
        return ''.join(self._consume(bit, errors) for bit, errors in tail)


class Decoder:
    def __init__(self, config):
        self.tone = float(config.get('tone', DEFAULT_TONE))
        if not TONE_RANGE[0] <= self.tone <= TONE_RANGE[1]:
            raise ValueError('MFSK16: środek audio musi wynosić 320–3100 Hz.')
        self.samples = np.empty(0)
        first = self.tone - 7.5 * SPACING
        self.mix = np.exp(-2j * np.pi * first * np.arange(SYMBOL) / RATE)
        self.bins = np.arange(-3, 4)[:, None] + np.arange(-2, 18) * (FFT_SIZE // SYMBOL)
        self.history = deque(maxlen=16 * 8)
        self.frame = 0
        self.phase = None
        self.frequency = 3
        self.bad_symbols = 0
        self.text = None

    def _magnitudes(self, samples):
        windows = np.lib.stride_tricks.sliding_window_view(samples, SYMBOL)[::HOP]
        return abs(np.fft.fft(windows * self.mix, n=FFT_SIZE, axis=1)[:, self.bins]) ** 2

    def _symbol(self, power):
        outer = max(power[:2].max(), power[-2:].max())
        power = power[2:-2]
        peak = power.max()
        if peak <= 1e-10 or peak < .26 * power.sum() or outer > 1.3 * peak:
            self.bad_symbols += 1
            if self.bad_symbols >= 10:
                text = self.text.finish()
                self.phase = None
                self.history.clear()
                self.text = None
                return text
            return self.text.feed(np.zeros(4))
        self.bad_symbols = 0
        # Relative tone likelihood is more useful than amplitude across fades.
        evidence = (power / peak) ** 2
        return self.text.feed(evidence @ TONE_BITS / evidence.sum())

    def _acquire(self):
        powers = np.asarray(self.history)
        peak = powers[..., 2:-2].max(axis=-1)
        quality = peak / np.maximum(powers.sum(axis=-1), 1e-10)
        scores = quality.reshape(-1, 8, 7).mean(axis=0)
        relative_phase, frequency = np.unravel_index(scores.argmax(), scores.shape)
        symbols = powers[relative_phase::8, frequency]
        tones = symbols.argmax(axis=1)
        if scores[relative_phase, frequency] < .42 or len(set(tones)) < 4 or np.count_nonzero((tones < 2) | (tones >= 18)) > 1:
            return ''
        self.frequency = frequency
        self.phase = (self.frame + 1 - len(powers) + relative_phase) % 8
        self.bad_symbols = 0
        self.text = Text()
        text = []
        for power in symbols:
            text.append(self._symbol(power))
            if self.text is None:
                break
        return ''.join(text)

    def feed(self, samples):
        self.samples = np.concatenate((self.samples, np.asarray(samples).reshape(-1)))
        if len(self.samples) < SYMBOL:
            return ''
        magnitudes = self._magnitudes(self.samples)
        self.samples = self.samples[len(magnitudes) * HOP:]
        text = []
        for power in magnitudes:
            if self.phase is None:
                self.history.append(power)
                if self.frame % 8 == 7 and len(self.history) == self.history.maxlen:
                    text.append(self._acquire())
            elif self.frame % 8 == self.phase:
                text.append(self._symbol(power[self.frequency]))
            self.frame += 1
        return ''.join(text)

    def finish(self):
        return self.text.finish() if self.text is not None else ''

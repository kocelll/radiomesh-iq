"""Streaming LoRa preamble/activity detector for the live capture gate.

The energy gate only sees packets that raise the in-channel power by the
threshold. LoRa is decodable below the noise floor, so a weak packet never
reaches the decoder. Here every half symbol the stream is multiplied by a
down-chirp and transformed: an up-chirp collapses into one strong FFT bin
(processing gain 2^SF). A preamble is the same bin in consecutive windows;
any strong bin while capturing means LoRa symbols are still arriving.
"""
import math
import numpy as np

PREAMBLE_MATCHES = 3      # same bin in 4 consecutive symbols (SF7: 5 symbols)
PREAMBLE_RATIO = 4.0      # peak / mean power per window
ACTIVITY_RATIO = 12.0     # single-window evidence of chirps while capturing
BIN_TOLERANCE = 2


class Detector:
    def __init__(self, rate, sf, bw, offset=0.0, swap=False):
        self.rate, self.sf, self.bw = int(rate), int(sf), int(bw)
        self.target = 2 * self.bw                     # two samples per chip
        self.n = 2 * (1 << self.sf)                   # samples per symbol at target rate
        self.hop = self.n // 2
        # SF7 has the fewest bins and most windows per second: one more match
        # keeps random noise from looking like a preamble.
        self.matches = PREAMBLE_MATCHES + (1 if self.sf == 7 else 0)
        self.symbol_seconds = (1 << self.sf) / self.bw
        t = np.arange(self.n) / self.target
        self.down = np.exp(-1j * np.pi * self.bw / self.symbol_seconds * t * t).astype(np.complex64)
        self.swap = bool(swap)
        self.offset = float(offset)
        self.mix_phase = 0.0
        self.buffer = np.zeros(0, dtype=np.complex64)
        self.history = []                             # (bin, ratio) of recent windows
        self.resampler = self._resampler()
        self.last_ratio = 0.0

    def _resampler(self):
        if self.rate == self.target:
            return lambda z: z
        if self.rate % self.target == 0:
            from fast_dsp import Decimator
            from scipy.signal import firwin
            factor = self.rate // self.target
            taps = firwin(16 * factor + 1, .45 * self.target, fs=self.rate)
            decimator = Decimator(taps, factor)
            return decimator.feed
        from scipy.signal import resample_poly
        g = math.gcd(self.rate, self.target)
        up, down = self.target // g, self.rate // g
        return lambda z: resample_poly(z, up, down).astype(np.complex64)

    def _mix(self, z):
        if self.swap:
            z = np.conj(z)
        if self.offset:
            step = -2 * np.pi * self.offset / self.rate
            z = z * np.exp(1j * (self.mix_phase + step * np.arange(len(z)))).astype(np.complex64)
            self.mix_phase = (self.mix_phase + step * len(z)) % (2 * np.pi)
        return z

    def feed(self, z):
        """Returns (preamble_seen, activity_seen) for this block."""
        z = self.resampler(self._mix(np.asarray(z, dtype=np.complex64)))
        if len(z):
            self.buffer = np.concatenate((self.buffer, z))
        count = 0 if len(self.buffer) < self.n else 1 + (len(self.buffer) - self.n) // self.hop
        if not count:
            return False, False
        starts = np.arange(count) * self.hop
        windows = self.buffer[starts[:, None] + np.arange(self.n)]
        self.buffer = self.buffer[count * self.hop:]
        power = np.abs(np.fft.fft(windows * self.down, axis=1)) ** 2
        peak = power.argmax(axis=1)
        ratio = power.max(axis=1) / (power.mean(axis=1) + 1e-30)
        self.last_ratio = float(ratio.max())
        activity = bool(np.any(ratio >= ACTIVITY_RATIO))
        preamble = False
        # Windows overlap by half a symbol, so neighbours see the chirp at two
        # different alignments. Compare each window with the one a full
        # symbol (two hops) earlier: in a preamble that bin stays the same.
        # The two interleaved chains (even/odd hops) are counted separately:
        # the half-symbol-shifted alignment gets less energy and may drop
        # below the threshold in noise without breaking the other chain.
        for b, r in zip(peak.tolist(), ratio.tolist()):
            run = 0
            if r >= PREAMBLE_RATIO and len(self.history) >= 2:
                previous, previous_ratio, previous_run = self.history[-2]
                delta = abs(b - previous)
                delta = min(delta, self.n - delta)
                if previous_ratio >= PREAMBLE_RATIO and delta <= BIN_TOLERANCE:
                    run = previous_run + 1
            self.history.append((b, r, run))
            if run >= self.matches:
                preamble = True
            if len(self.history) > 4:
                del self.history[0]
        return preamble, activity or preamble


def for_config(rate, cfg):
    """Detector for a single LoRa preset; None when it does not apply."""
    from multi_eu868 import MODES
    if cfg.get('multi_mode', MODES[0]) != MODES[0]:
        return None
    if cfg.get('protocol') not in ('meshcore', 'meshtastic', 'lora_aprs', 'meshcom'):
        return None
    if cfg.get('input_kind', 'iq') != 'iq' or cfg.get('lora_detector', True) is False:
        return None
    try:
        sf, bw = int(cfg['sf']), int(cfg['bw'])
    except (KeyError, TypeError, ValueError):
        return None
    if sf not in range(7, 13) or bw not in (62500, 125000, 250000, 500000) or rate < 1.2 * bw:
        return None
    return Detector(rate, sf, bw, cfg.get('offset', 0) or 0, cfg.get('swap', False))

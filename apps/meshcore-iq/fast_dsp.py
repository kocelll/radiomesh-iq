"""Streaming DSP helpers for the RTL front end (float32, decimating FIR)."""
import numpy as np

# U8 sample -> centred float32, as in (a-127.5)/128.
_U8 = ((np.arange(256, dtype=np.float32) - np.float32(127.5)) / np.float32(128)).astype(np.float32)
# exp(-2j*pi*0.125*n) has period 8: shift +fs/8 (+125 kHz at 1 MS/s) to DC.
_MIX8 = np.exp(-2j * np.pi * .125 * np.arange(8)).astype(np.complex64)


def u8_iq(raw):
    """Interleaved unsigned 8-bit I/Q bytes -> complex64."""
    a = np.frombuffer(raw, dtype=np.uint8)
    z = np.empty(len(a) // 2, dtype=np.complex64)
    z.real = _U8[a[0:2 * len(z):2]]
    z.imag = _U8[a[1:2 * len(z):2]]
    return z


class Mixer8:
    """Continuous-phase multiply by exp(-2j*pi*n/8)."""
    def __init__(self):
        self.phase = 0

    def feed(self, z):
        n = len(z)
        if n:
            index = (np.arange(n) + self.phase) & 7
            z = z * _MIX8[index]
            self.phase = (self.phase + n) & 7
        return z


class Decimator:
    """Polyphase FIR decimator: lfilter(taps, [1], x)[::factor] for a stream.

    Each of the `factor` branches filters only every factor-th sample with
    taps[p::factor], so the work drops by `factor`. Samples that do not fill
    a complete group of `factor` wait for the next block.
    """
    def __init__(self, taps, factor):
        from scipy.signal import lfilter
        self._lfilter = lfilter
        taps = np.asarray(taps, dtype=np.float64)
        self.factor = int(factor)
        self.branches = [taps[p::self.factor] for p in range(self.factor)]
        self.states = [np.zeros(max(0, len(h) - 1), dtype=np.complex128) for h in self.branches]
        self.previous = np.zeros(self.factor, dtype=np.complex64)  # last row of the previous group
        self.pending = np.zeros(0, dtype=np.complex64)

    def feed(self, z):
        z = np.asarray(z, dtype=np.complex64)
        D = self.factor
        if len(self.pending):
            z = np.concatenate((self.pending, z))
        usable = len(z) - len(z) % D
        self.pending = z[usable:].copy()
        if not usable:
            return np.zeros(0, dtype=np.complex64)
        rows = z[:usable].reshape(-1, D)  # rows[m, j] = x[mD + j]
        out = None
        for p, h in enumerate(self.branches):
            if p == 0:
                sequence = rows[:, 0]
            else:
                # x[mD - p] = rows[m-1, D-p]; the first value comes from the previous block.
                sequence = np.concatenate((self.previous[D - p:D - p + 1], rows[:-1, D - p]))
            if len(h) > 1:
                y, self.states[p] = self._lfilter(h, [1], sequence, zi=self.states[p])
            else:
                y = h[0] * sequence
            out = y if out is None else out + y
        self.previous = rows[-1].copy()
        return out.astype(np.complex64)

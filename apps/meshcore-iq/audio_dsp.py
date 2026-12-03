"""Receive audio clean-up for the Radio view (UX53-r29), written from the textbook methods.

- NoiseBlanker (NB): blanks short impulses on the complex baseband before the channel filter.
- SpectralCleaner: one short-time FFT pass (sqrt-Hann, 50 % overlap) that does
  * NR  - noise reduction: minimum-statistics noise floor + Wiener-style gain with smoothing,
  * ANF - automatic notch: attenuates narrow, steady carriers (heterodynes) that stand far
          above their neighbours for a while; meant for AM / SSB voice, not for CW.
- AudioRows: magnitude rows of the processed audio for the spectrogram (0..4 kHz).
All stateful and block-based, so the audio can arrive in pieces of any length.
"""
import numpy as np
from scipy.ndimage import median_filter
from scipy.signal import lfilter


class NoiseBlanker:
    """Zero the samples whose magnitude jumps far above the running average (impulse noise)."""

    def __init__(self, rate, threshold=6., guard=.0004, time_constant=.02):
        self.threshold = threshold
        self.guard = max(1, int(rate * guard))
        self.alpha = 1 - np.exp(-1 / (rate * time_constant))
        self.state = np.zeros(1)
        self.level = None
        self.blanked = 0

    def feed(self, z):
        z = np.asarray(z, dtype=complex)
        if not len(z):
            return z
        magnitude = np.abs(z)
        if self.level is None:
            self.level = float(np.median(magnitude)) or 1e-9
            self.state = np.array([(1 - self.alpha) * self.level])
        average, self.state = lfilter([self.alpha], [1, -(1 - self.alpha)], magnitude, zi=self.state)
        # Compare with the average just before each sample so an impulse cannot raise its own reference.
        reference = np.r_[self.level, average[:-1]]
        self.level = float(average[-1])
        hits = magnitude > self.threshold * np.maximum(reference, 1e-12)
        if not hits.any():
            return z
        mask = np.convolve(hits.astype(np.int8), np.ones(2 * self.guard + 1, dtype=np.int8), mode='same') > 0
        self.blanked += int(mask.sum())
        out = z.copy()
        out[mask] = 0
        return out


class SpectralCleaner:
    """Noise reduction and automatic notch on 48 kHz (or other) mono audio, by overlap-add."""

    def __init__(self, rate=48000, size=1024):
        self.rate = rate
        self.size = size
        self.hop = size // 2
        self.window = np.sqrt(np.hanning(size + 1)[:size])
        self.pending = np.zeros(0, dtype=np.float64)
        self.tail = np.zeros(self.hop)
        self.history = np.zeros(self.size)
        self.noise = None
        self.gain = np.ones(size // 2 + 1)
        self.peak_age = np.zeros(size // 2 + 1)
        self.frames = 0
        self.nr = False
        self.anf = False
        self.strength = .7      # 0..1: how hard NR pulls the noise down

    def configure(self, nr, anf, strength=None):
        self.nr, self.anf = bool(nr), bool(anf)
        if strength is not None:
            self.strength = float(min(1., max(0., strength)))

    @property
    def active(self):
        return self.nr or self.anf

    def feed(self, audio):
        audio = np.asarray(audio, dtype=np.float64).reshape(-1)
        if not self.active:
            return audio.astype(np.float32)
        self.pending = np.r_[self.pending, audio]
        out = []
        while len(self.pending) >= self.hop:
            block, self.pending = self.pending[:self.hop], self.pending[self.hop:]
            self.history = np.r_[self.history[self.hop:], block]
            spectrum = np.fft.rfft(self.history * self.window)
            spectrum *= self.frame_gain(np.abs(spectrum) ** 2)
            frame = np.fft.irfft(spectrum, self.size) * self.window
            out.append(self.tail + frame[:self.hop])
            self.tail = frame[self.hop:]
        if not out:
            return np.zeros(0, dtype=np.float32)
        return np.concatenate(out).astype(np.float32)

    def frame_gain(self, power):
        self.frames += 1
        gain = np.ones_like(power)
        if self.nr:
            # Noise floor per bin: follows the quiet frames, ignores frames well above it, creeps up slowly
            # so it recovers when the band gets noisier.
            if self.noise is None:
                self.noise = power.copy() + 1e-14
            quiet = power < 4 * self.noise
            self.noise = np.where(quiet, .92 * self.noise + .08 * power, self.noise * 1.01)
            self.noise = np.maximum(self.noise, 1e-14)
            floor = 10 ** (-(6 + 14 * self.strength) / 20)           # deepest cut: -6 .. -20 dB
            snr = np.maximum(power / (self.noise * (1 + 2 * self.strength)) - 1, 0)
            wiener = np.maximum(snr / (snr + 1), floor)
            self.gain = .5 * self.gain + .5 * wiener                   # smoothing keeps "musical noise" low
            gain *= self.gain
        if self.anf:
            # A heterodyne: a bin far above the median of its neighbourhood, at the same place for ~1 s.
            neighbourhood = median_filter(power, size=31, mode='nearest')
            tonal = power > 40 * np.maximum(neighbourhood, 1e-14)
            tonal[:4] = False                                           # keep DC / very low bins alone
            self.peak_age = np.where(tonal, self.peak_age + 1, np.maximum(self.peak_age - 3, 0))
            steady = self.peak_age >= max(3, int(self.rate / self.hop))
            if steady.any():
                notch = np.convolve(steady.astype(float), np.ones(5), mode='same') > 0
                gain = np.where(notch, gain * .02, gain)
        return gain


class AudioRows:
    """Rows of dB magnitudes 0..top Hz for the audio spectrogram, about `rows_per_second` per second."""

    def __init__(self, rate=48000, top=4000, size=1024, rows_per_second=12):
        self.rate = rate
        self.size = size
        self.bins = int(top / (rate / size)) + 1
        self.every = max(1, int(rate / rows_per_second))
        self.buffer = np.zeros(0, dtype=np.float32)
        self.window = np.hanning(size)

    def feed(self, audio):
        """Return a list of rows (each `bins` long, dB) ready since the last call."""
        self.buffer = np.r_[self.buffer, np.asarray(audio, dtype=np.float32).reshape(-1)]
        rows = []
        while len(self.buffer) >= max(self.every, self.size):
            frame = self.buffer[:self.size]
            self.buffer = self.buffer[self.every:]
            magnitude = np.abs(np.fft.rfft(frame * self.window))[:self.bins] / (self.size / 4)
            rows.append(20 * np.log10(np.maximum(magnitude, 1e-7)).astype(np.float32))
        return rows

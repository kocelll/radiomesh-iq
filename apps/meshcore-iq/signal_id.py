"""Signal recognition for the scanner's Auto mode.

Listens to about two seconds of I/Q around the dial and decides what is
there from the shape of the signal: narrowband FM (constant envelope,
4-16 kHz wide), AM (steady or smoothly fading carrier with matching
sidebands), CW (a narrow carrier keyed on and off), RTTY / NAVTEX (two
tones a standard shift apart that alternate), PSK31 (a narrow carrier
whose phase keeps reversing) and SSB voice (a 1-3.5 kHz block without a
carrier; the side holding most energy gives the sideband).  Digital
modes that are far too slow or too dense for a two-second look (FT8,
FT4, WSPR, JS8) are named from their frequencies only.

Own implementation for RadioMesh IQ (MIT).  Approach inspired by the
AUTO feature described in OFFgrid-SDR 2.4; no code was copied.
"""
from dataclasses import dataclass
import numpy as np

CAPTURE_SECONDS = 2.0
HF_RATE = 8000           # +-4 kHz view for HF checks
VHF_RATE = 62500         # +-31 kHz view for FM width on VHF/UHF
RTTY_SHIFTS = (170, 425, 450, 850)
NAVTEX_HZ = (490000, 518000, 4209500)
RTTY_MARK = 2125         # receiver's RTTY decoder: mark tone above the USB dial
PSK_TONE = 1000          # receiver's PSK31 decoder: tone above the USB dial
LIKELY, POSSIBLY = 'prawdopodobnie', 'możliwe'
VOICE_CV = .15           # speech rises and falls; band-limited noise measures ~0.07


@dataclass
class Result:
    mode: str            # receiver mode name (hf_modes.MODES)
    tune: float          # dial frequency to use, Hz
    label: str           # Polish description
    sure: str            # LIKELY / POSSIBLY / '' for frequency-only answers
    listened: bool = True

    def text(self):
        return f'Auto: {self.label}' + (f' ({self.sure})' if self.sure else '')


# ------------------------------------------------------------- frequency-only
def fixed_mode(dial):
    """Bands where the frequency alone settles the mode (no listening)."""
    f = float(dial)
    if 87.5e6 <= f < 108e6:
        return Result('WFM', f, 'radiofonia UKF FM', '', False)
    if 108e6 <= f < 118e6:
        return Result('AM', f, 'radionawigacja lotnicza (VOR/ILS) – zawsze AM', '', False)
    if 118e6 <= f < 137e6:
        return Result('AM', f, 'pasmo lotnicze – zawsze AM', '', False)
    if 156e6 <= f <= 162.05e6:
        return Result('NFM', f, 'morskie VHF – zawsze NFM', '', False)
    if 446e6 <= f <= 446.2e6:
        return Result('NFM', f, 'PMR446 – zawsze NFM', '', False)
    from hf_modes import suggestion
    mode, tune, why = suggestion(f)
    if mode in ('FT8', 'FT4', 'WSPR'):
        return Result(mode, tune, f'{mode} – rozpoznane po częstotliwości ({why})', '', False)
    return None


def band_sideband(dial):
    """Usual SSB side: LSB below 10 MHz (except 60 m), USB above."""
    return 'USB' if dial >= 10e6 or 5351500 <= dial <= 5366500 else 'LSB'


# ---------------------------------------------------------------- capture
class Capture:
    """Collect ~2 s of raw I/Q around the dial; the heavy work happens off the receiver thread.

    ``feed`` only copies blocks (cheap, on the receiver thread).  ``samples`` mixes the dial
    to 0 Hz and decimates with a polyphase filter (on the analysis thread).
    """

    def __init__(self, dial, rate, out_rate, seconds=CAPTURE_SECONDS):
        self.dial, self.rate = float(dial), float(rate)
        self.factor = max(1, int(round(rate / out_rate)))
        self.out_rate = rate / self.factor
        self.want_raw = int(rate * seconds)
        self.want = int(self.out_rate * seconds)
        self.parts, self.count = [], 0
        self.center = None

    @property
    def done(self):
        return self.count >= self.want_raw

    def feed(self, z, center):
        if self.done or not len(z):
            return
        if self.center is not None and center != self.center:
            self.parts, self.count = [], 0          # retuned while listening: start over
        self.center = center
        block = np.array(z, dtype=np.complex64, copy=True)
        self.parts.append(block)
        self.count += len(block)

    def samples(self):
        if not self.parts:
            return np.zeros(0, np.complex64)
        z = np.concatenate(self.parts)[:self.want_raw]
        mixed = z * np.exp(-2j * np.pi * (self.dial - self.center) / self.rate * np.arange(len(z))).astype(np.complex64)
        return _decimate(mixed, self.factor)[:self.want].astype(np.complex64)


# --------------------------------------------------------------- analysis
def _decimate(x, k):
    """Low-pass to the new Nyquist and keep every k-th sample (polyphase, in stages)."""
    from scipy.signal import resample_poly
    for step in _stages(k):
        x = resample_poly(x, 1, step)
    return x


def _stages(k):
    steps = []
    for p in (5, 4, 3, 2):
        while k % p == 0 and k > 1:
            steps.append(p); k //= p
    if k > 1:
        steps.append(k)
    return steps


class Spectrum:
    """Averaged (Welch) power spectrum of a baseband capture, ~1 Hz bins."""

    def __init__(self, x, fs, seg=2048, nfft=8192):
        seg = min(seg, max(64, len(x) // 4))
        window = np.hanning(seg)
        acc = np.zeros(nfft)
        segs = 0
        for start in range(0, len(x) - seg + 1, seg // 2):
            acc += np.abs(np.fft.fft(x[start:start + seg] * window, nfft)) ** 2
            segs += 1
        self.power = np.fft.fftshift(acc / max(1, segs))
        self.freq = np.fft.fftshift(np.fft.fftfreq(nfft, 1 / fs))
        self.bin = fs / nfft
        span = np.abs(self.freq) <= min(3800, fs * .475)
        self.floor = float(np.median(self.power[span])) or 1e-30

    def db(self, f):
        return 10 * np.log10(self.power[self._index(f)] / self.floor + 1e-12)

    def mean_db(self, a, b):
        lo, hi = self._index(min(a, b)), self._index(max(a, b))
        return float(10 * np.log10(self.power[lo:hi + 1].mean() / self.floor + 1e-12))

    def _index(self, f):
        return int(np.clip(np.searchsorted(self.freq, f), 0, len(self.freq) - 1))

    def peaks(self, span=1600, threshold=15, merge=25):
        sel = np.where(np.abs(self.freq) <= span)[0]
        db = 10 * np.log10(self.power[sel] / self.floor + 1e-12)
        found = []
        for k in range(1, len(sel) - 1):
            if db[k] >= threshold and db[k] >= db[k - 1] and db[k] >= db[k + 1]:
                f = float(self.freq[sel[k]])
                near = next((p for p in found if abs(p[0] - f) < merge), None)
                if near is None:
                    found.append([f, float(db[k])])
                elif db[k] > near[1]:
                    near[0], near[1] = f, float(db[k])
        return sorted(found, key=lambda p: -p[1])


def _tone_power(x, fs, f, frame):
    """Power of one tone in consecutive frames (narrow mix and sum)."""
    n = (len(x) // frame) * frame
    if n == 0:
        return np.zeros(0)
    mixed = x[:n] * np.exp(-2j * np.pi * f * np.arange(n) / fs)
    return np.abs(mixed.reshape(-1, frame).sum(axis=1)) ** 2


def _tone_slices(x, fs, f, frame):
    n = (len(x) // frame) * frame
    mixed = x[:n] * np.exp(-2j * np.pi * f * np.arange(n) / fs)
    return mixed.reshape(-1, frame).sum(axis=1)


def _envelope_cv(x, fs):
    frame = max(1, int(fs / 100))
    n = (len(x) // frame) * frame
    if n == 0:
        return 0.0
    level = np.sqrt((np.abs(x[:n]) ** 2).reshape(-1, frame).sum(axis=1))
    return float(level.std() / (level.mean() or 1))


def _clusters(points, gap):
    groups = []
    for f in points:
        if groups and f - groups[-1][-1] <= gap:
            groups[-1].append(f)
        else:
            groups.append([f])
    return groups


def _fm_width(x, fs):
    """Occupied width and centre of the cluster nearest the dial (VHF view)."""
    s = Spectrum(x, fs, seg=1024, nfft=4096)
    s.floor = float(np.median(s.power[np.abs(s.freq) <= fs * .45])) or 1e-30
    occupied = [f for f in range(-int(fs * .45), int(fs * .45), 50) if s.mean_db(f - 25, f + 25) >= 8]
    if not occupied:
        return 0.0, 0.0
    groups = _clusters(occupied, 1500)
    groups.sort(key=lambda g: min(abs(v) for v in g))
    g = groups[0]
    return float(g[-1] - g[0]), (g[0] + g[-1]) / 2


def _carrier_shape(x, fs, f):
    """How a narrow carrier behaves over time: keyed (CW), steady (AM), phase reversals (PSK)."""
    power = _tone_power(x, fs, f, max(1, int(fs / 100)))                 # 10 ms frames
    if len(power) < 10:
        return None
    top = power.max() or 1e-30
    off = float((power < top / 10).mean())
    amp = np.sqrt(power)
    cv = float(amp.std() / (amp.mean() or 1))
    a, b = power[:-1], power[1:]
    live = np.maximum(a, b) >= top / 100
    jumps = np.abs(10 * np.log10((a[live] + 1e-30) / (b[live] + 1e-30))) >= 10
    jump_rate = float(jumps.sum() / (len(x) / fs))
    sl = _tone_slices(x, fs, f, max(1, int(fs / 200)))                   # 5 ms slices
    mag = np.abs(sl)
    strong = mag >= mag.max() * .3
    pair = strong[1:] & strong[:-1]
    coh = float((np.real(sl[1:] * np.conj(sl[:-1]))[pair].sum() / ((mag[1:] * mag[:-1])[pair].sum() or 1)))
    far = strong[3:] & strong[:-3]
    rev = float((np.real(sl[3:] * np.conj(sl[:-3]))[far] < 0).mean()) if far.any() else 0.0
    return dict(off=off, cv=cv, jumps=jump_rate, coh=coh, rev=rev)


def _band_cv(x, fs, lo, hi):
    """How much the power inside [lo, hi] Hz rises and falls (20 ms frames): speech does, noise doesn't."""
    spectrum = np.fft.fft(x)
    f = np.fft.fftfreq(len(x), 1 / fs)
    spectrum[(f < lo) | (f > hi)] = 0
    y = np.fft.ifft(spectrum)
    frame = max(1, int(fs / 50))
    n = (len(y) // frame) * frame
    if n == 0:
        return 0.0
    level = np.sqrt((np.abs(y[:n]) ** 2).reshape(-1, frame).sum(axis=1))
    return float(level.std() / (level.mean() or 1))


def _ssb_block(x, fs, s, threshold, dial, peaks):
    occupied = [f for f in range(-3700, 3701, 25) if s.mean_db(f - 150, f + 150) >= threshold]
    best, energy = None, 0.0
    for g in _clusters(occupied, 600):
        lo, hi = g[0] + 125, g[-1] - 125
        width = hi - lo
        if width < 900 or width > 3600 or min(abs(lo), abs(hi), 0 if lo < 0 < hi else 1e9) > 2500:
            continue
        sel = (s.freq >= lo) & (s.freq <= hi)
        e = float(s.power[sel].sum())
        if e > energy:
            best, energy = (lo, hi, width, sel), e
    if best is None:
        return None
    lo, hi, width, sel = best
    if _band_cv(x, fs, lo, hi) < VOICE_CV:
        return None                                   # steady: noise shaping or a carrier, not speech
    weights = s.power[sel]
    pos = float(((weights * s.freq[sel]).sum() / weights.sum() - lo) / width)
    mid = (lo + hi) / 2
    if any(db >= 25 and abs(f - mid) <= max(150, width * .1) for f, db in peaks) and .4 < pos < .6:
        return None                                   # carrier in the middle: AM, not SSB
    usb = True if pos < .42 else False if pos > .58 else band_sideband(dial) == 'USB'
    freqs, power = s.freq[sel], s.power[sel]
    cum = np.cumsum(power if usb else power[::-1])
    edge_index = int(np.searchsorted(cum, cum[-1] * .02))
    edge = float((freqs if usb else freqs[::-1])[min(edge_index, len(freqs) - 1)])
    side = 'USB' if usb else 'LSB'
    tune = dial + (edge - 250 if usb else edge + 250)
    weak = ', słaby' if threshold < 4 else ''
    return Result(side, tune, f'głos SSB ({side}{weak})', POSSIBLY)


def classify(x, fs, dial):
    """Recognise the signal in baseband capture ``x`` (sample rate ``fs``) centred on ``dial``."""
    fixed = fixed_mode(dial)
    if fixed is not None:
        return fixed
    x = np.asarray(x, dtype=np.complex128)
    if len(x) < fs * .8:
        return None
    vhf = dial >= 30e6
    if vhf:
        width, centre = _fm_width(x, fs)
        if 4000 <= width <= 16000 and _envelope_cv(x, fs) < .25:
            return Result('NFM', round((dial + centre) / 500) * 500, f'NFM, szerokość ok. {width / 1000:.0f} kHz', LIKELY)
        k = max(1, int(round(fs / HF_RATE)))
        x, fs = _decimate(x, k), fs / k
    s = Spectrum(x, fs)
    peaks = s.peaks()
    at = lambda f: dial + f

    if not vhf:
        result = _rtty(x, fs, s, peaks, dial)
        if result:
            return result
    if peaks and peaks[0][1] >= 20:
        result = _carrier(x, fs, s, peaks, dial, vhf)
        if result:
            return result
    if not vhf:
        for threshold in (4, 2):
            result = _ssb_block(x, fs, s, threshold, dial, peaks)
            if result:
                return result
    if vhf and peaks and peaks[0][1] >= 15:
        return Result('AM', at(peaks[0][0]), 'nośna AM', POSSIBLY)
    return None


def _rtty(x, fs, s, peaks, dial):
    frame = max(1, int(fs / 400))                       # 2.5 ms
    top = peaks[:6]
    for i in range(len(top)):
        for j in range(i + 1, len(top)):
            a, b = sorted((top[i][0], top[j][0]))
            shift = b - a
            centre = dial + (a + b) / 2
            navtex = any(abs(centre - n) < 2000 for n in NAVTEX_HZ)
            want = 170 if navtex and 140 <= shift <= 230 else next(
                (sh for sh in RTTY_SHIFTS if abs(shift - sh) < (25 if sh == 170 else max(10, sh * .025))), None)
            if not want or abs(top[i][1] - top[j][1]) > 8:
                continue
            if s.mean_db(a + shift * .3, b - shift * .3) > min(top[i][1], top[j][1]) - 10:
                continue
            pa, pb = _tone_power(x, fs, a, frame), _tone_power(x, fs, b, frame)
            n = min(len(pa), len(pb))
            if n < 10:
                continue
            corr = float(np.corrcoef(pa[:n], pb[:n])[0, 1])
            if not np.isfinite(corr) or corr > -.35:
                continue
            sure = LIKELY if corr <= -.5 else POSSIBLY
            if navtex:
                return Result('USB', centre - 1000, 'NAVTEX (170 Hz, 100 Bd) – tylko odsłuch', sure)
            # Space tone (lower) sits RTTY_MARK+shift above the USB dial in the decoder's convention.
            return Result('RTTY', centre - (RTTY_MARK + want / 2), f'RTTY, przesunięcie {want} Hz', sure)
    return None


def _carrier(x, fs, s, peaks, dial, vhf):
    p, level = peaks[0]
    shape = _carrier_shape(x, fs, p)
    if shape is None:
        return None
    lo, hi = s.mean_db(p - 3000, p - 150), s.mean_db(p + 150, p + 3000)
    broad = max(s.mean_db(p - 1500, p - 250), s.mean_db(p + 250, p + 1500))
    narrow = s.mean_db(p - 60, p + 60) - max(s.mean_db(p + 150, p + 450), s.mean_db(p - 450, p - 150)) > 10
    at = dial + p
    if not vhf and shape['rev'] > .15 and narrow and broad < 20 and shape['off'] < .2:
        return Result('PSK31', at - PSK_TONE, 'PSK31 (tekst krótkofalowców)', POSSIBLY)
    if (shape['off'] > .15 and shape['cv'] > .5 and shape['coh'] >= .45 and shape['rev'] < .05
            and shape['jumps'] >= 1.2 and (broad < 6 or broad < level - 25)):
        return Result('CW', at, 'CW (Morse)', LIKELY if shape['off'] > .25 else POSSIBLY)
    if (shape['cv'] >= .45 and shape['jumps'] < 1.5 and shape['coh'] >= .9 and shape['rev'] < .05 and narrow
            and abs(lo - hi) < 6 and ((lo > 3 and hi > 3) or level >= 30)):
        return Result('AM', at, 'AM (zanikający sygnał)', LIKELY)
    if shape['cv'] < .45:
        one_sided = max(lo, hi) > 6 and abs(lo - hi) >= 6
        if not one_sided:
            if lo > 3 and hi > 3:
                return Result('AM', at, 'AM', LIKELY if abs(lo - hi) < 3 else POSSIBLY)
            return Result('AM', at, 'stała nośna (AM)', POSSIBLY)
    return None


def fallback(dial):
    """Nothing clear: the band's usual mode, said plainly."""
    if dial >= 30e6:
        return Result('NFM', dial, 'brak wyraźnego sygnału – ustawiono NFM (dostrój bliżej)', '', True)
    from hf_scan import RANGES
    ham = any(a <= dial <= b for name, (a, b) in RANGES.items() if b <= 30e6 and not name.startswith('Radio'))
    mode = band_sideband(dial) if ham else 'AM'
    return Result(mode, dial, f'brak wyraźnego sygnału – ustawiono {mode} (dostrój bliżej)', '', True)

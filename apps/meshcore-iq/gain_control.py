"""Software gain assistant for the RTL-SDR V4 (R828D) in mesh reception.

rtl_sdr takes a fixed gain at start, so a change means a short restart.
The tuner AGC ("0 = auto") reacts to every burst and hurts LoRa, which
can be decoded below the noise floor. The rule here is slow and favours
weak signals:

* measure only while no capture is open, so our own nearby transmitter
  does not pull the gain down for the rest of the session;
* go down when the input clips or sits near full scale while idle;
* go up when the idle noise is so low that 8-bit quantisation dominates;
* at most one change per HOLD_SECONDS, with hysteresis between the limits;
* every change restarts rtl_sdr (waterfall and level pause ~1-2 s), so: one
  larger step up instead of several small ones, and no step up for
  RISE_BLOCK_SECONDS after a step down (strong bursts near 433.92 MHz made the
  gain swing up and down, restarting the tuner every few seconds).
"""
import math
import time

# Gains reported by the R820T/R828D tuner (dB).
TUNER_GAINS = (0.0, 0.9, 1.4, 2.7, 3.7, 7.7, 8.7, 12.5, 14.4, 15.7, 16.6, 19.7, 20.7,
               22.9, 25.4, 28.0, 29.7, 32.8, 33.8, 36.4, 37.2, 38.6, 40.2, 42.1, 43.4,
               43.9, 44.5, 48.0, 49.6)
MIN_GAIN = 3.7
MAX_GAIN = 40.2
START_GAIN = 20.7
CLIP_PERCENT = .5          # idle samples at full scale -> too much gain
PEAK_HIGH_DBFS = -1.5      # idle peaks this close to full scale -> too much gain
NOISE_LOW_DBFS = -38.0     # idle RMS below this -> raise gain
NOISE_HIGH_DBFS = -14.0    # idle RMS above this -> lower gain
HOLD_SECONDS = 30.0
RISE_BLOCK_SECONDS = 300.0  # after lowering, keep the lower gain this long
TARGET_RMS_DBFS = -32.0    # one step up aims here instead of +3 dB at a time
MAX_RISE_DB = 12.0
IDLE_SAMPLES = 8           # consecutive idle measurements needed to raise gain


def nearest(gain):
    return min(TUNER_GAINS, key=lambda value: abs(value - float(gain)))


def step(gain, direction, size_db):
    """Next tuner gain at least `size_db` away in `direction` (+1/-1)."""
    gain = nearest(gain)
    if direction > 0:
        options = [g for g in TUNER_GAINS if g >= gain + size_db and g <= MAX_GAIN]
        return options[0] if options else nearest(min(MAX_GAIN, gain))
    options = [g for g in TUNER_GAINS if g <= gain - size_db and g >= MIN_GAIN]
    return options[-1] if options else nearest(max(MIN_GAIN, gain))


class AutoGain:
    def __init__(self, gain=START_GAIN, clock=time.monotonic):
        self.gain = nearest(gain if gain and float(gain) > 0 else START_GAIN)
        self.clock = clock
        self.changed_at = clock()
        self.quiet_low = 0
        self.lowered_at = None
        self.reason = ''

    def update(self, measurement, busy):
        """measurement: (rms_dbfs, peak_dbfs, clipped_percent) or None.

        busy: a capture/packet is in progress. Returns a new gain or None.
        """
        if measurement is None:
            return None
        rms, peak, clipped = measurement
        if not all(math.isfinite(v) for v in (rms, peak, clipped)):
            return None
        if busy:
            self.quiet_low = 0
            return None
        if self.clock() - self.changed_at < HOLD_SECONDS:
            return None
        target = None
        if clipped >= CLIP_PERCENT or peak >= PEAK_HIGH_DBFS:
            target = step(self.gain, -1, 6 if clipped >= 5 else 3)
            reason = f'przesterowanie bez pakietu (szczyt {peak:.1f} dBFS, {clipped:.1f}% przy granicy)'
        elif rms >= NOISE_HIGH_DBFS:
            target = step(self.gain, -1, 3)
            reason = f'wysoki poziom tła ({rms:.1f} dBFS)'
        elif rms <= NOISE_LOW_DBFS:
            self.quiet_low += 1
            recently_lowered = self.lowered_at is not None and self.clock() - self.lowered_at < RISE_BLOCK_SECONDS
            if recently_lowered:
                self.quiet_low = 0
            elif self.quiet_low >= IDLE_SAMPLES:
                target = step(self.gain, +1, min(MAX_RISE_DB, max(3.0, TARGET_RMS_DBFS - rms)))
                reason = f'niskie tło ({rms:.1f} dBFS), słabe sygnały giną w kwantyzacji'
        else:
            self.quiet_low = 0
        if target is None or target == self.gain:
            return None
        self.reason = reason
        if target < self.gain:
            self.lowered_at = self.clock()
        self.gain = target
        self.changed_at = self.clock()
        self.quiet_low = 0
        return target

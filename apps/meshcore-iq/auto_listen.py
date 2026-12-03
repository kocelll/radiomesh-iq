"""Auto mode for the scanner windows: listen ~2 s after tuning, then recognise the signal."""
import threading
import tkinter as tk

SETTLE_MS = 1200        # wait for the tuning to settle (and the user to stop turning)
KEEP_HZ = 300           # fine tuning within this of the last result keeps it


class AutoListener:
    def __init__(self, window):
        self.w = window
        self.capture = None
        self.found = None
        self.token = 0
        self.timer = None
        self.retry = 0
        self.text = tk.StringVar(value='')
        self.oneshot = None     # callback(found, dial) for a single recognition ("Dekoduj")

    # ---- UI thread
    def active(self):
        return self.w.mode.get() == 'Auto' or self.oneshot is not None

    def reset(self):
        self.oneshot = None
        self.token += 1
        self.capture = None
        self.found = None
        self.retry = 0
        if self.timer is not None:
            self.w.w.after_cancel(self.timer)
            self.timer = None
        self.text.set('')

    def override(self, frequency):
        """The recognised mode while the dial stays on the recognised signal."""
        if self.active() and self.found is not None and abs(frequency - self.found.tune) < KEEP_HZ:
            return self.found
        return None

    def schedule(self, delay=SETTLE_MS):
        if not self.active():
            return
        if self.timer is not None:
            self.w.w.after_cancel(self.timer)
        self.token += 1
        self.capture = None
        self.timer = self.w.w.after(delay, self.begin)

    def identify(self, callback):
        """Listen once now, whatever the mode, and report the result to ``callback``."""
        if not self.running():
            return False
        if self.timer is not None:
            self.w.w.after_cancel(self.timer)
            self.timer = None
        self.oneshot = callback
        self.found = None
        self.begin()
        if self.oneshot is None or self.capture is not None:
            return True
        self.oneshot = None
        return False

    def cancel(self):
        if self.oneshot is not None:
            self.oneshot = None
            self.capture = None
            self.token += 1

    def running(self):
        thread = self.w.thread
        return bool(thread and thread.is_alive() and not self.w.stop.is_set())

    def begin(self, retry=0):
        from signal_id import Capture, fixed_mode, HF_RATE, VHF_RATE
        self.timer = None
        if not self.active() or not self.running():
            return
        try:
            dial = float(self.w.dial.get())
        except ValueError:
            return
        if self.found is not None and abs(dial - self.found.tune) < KEEP_HZ:
            return
        fixed = fixed_mode(dial)
        if fixed is not None:
            self.apply(fixed, dial)
            return
        if self.w.source.get().startswith('Malahit'):
            rate = int(self.w.malahit_rate.get())
        else:
            from hf_scan import RATE
            rate = RATE
        self.retry = retry
        self.found = None
        self.token += 1
        self.capture = (self.token, Capture(dial, rate, VHF_RATE if dial >= 30e6 else HF_RATE))
        message = 'Auto: słucham sygnału…' if not retry else 'Auto: słucham jeszcze raz…'
        self.text.set(message)
        self.w.status.set(message)

    def result(self, token, dial, found):
        from signal_id import fallback
        if token != self.token or not self.active():
            return
        try:
            now = float(self.w.dial.get())
        except ValueError:
            return
        if abs(now - dial) > KEEP_HZ:
            return
        if found is None and not self.retry:
            self.begin(retry=1)
            return
        self.apply(found or fallback(dial), dial)

    def apply(self, found, dial):
        if self.oneshot is not None:
            callback, self.oneshot = self.oneshot, None
            self.text.set(found.text())
            if self.w.mode.get() == 'Auto':
                self.found = found
            callback(found, dial)
            return
        self.found = found
        self.text.set(found.text())
        self.w.status.set(found.text())
        if found.listened and abs(found.tune - dial) >= 1:
            self.w.set_frequency(found.tune, show_fragment=False, from_auto=True)
        else:
            self.w.update_mode()

    # ---- receiver thread
    def feed(self, z, center):
        entry = self.capture
        if entry is None:
            return
        token, capture = entry
        capture.feed(z, center)
        if capture.done and self.capture is entry:
            self.capture = None
            threading.Thread(target=self.analyse, args=(token, capture), daemon=True).start()

    def analyse(self, token, capture):
        from signal_id import classify
        try:
            found = classify(capture.samples(), capture.out_rate, capture.dial)
        except Exception as error:      # never let a bad capture stop reception
            self.w.emit('log', f'Auto: błąd rozpoznawania: {error}\n')
            found = None
        self.w.emit('auto_id', (token, capture.dial, found))

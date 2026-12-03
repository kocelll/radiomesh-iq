"""Receive-only differential BPSK31, from the published G3PLX specification."""
import numpy as np
from scipy.signal import butter, firwin, lfilter, sosfilt

RATE = 8000
BASE_RATE = 500
SYMBOL = 16  # 31.25 symbols/s at 500 samples/s
AFC_RANGE = 80

# ASCII 0..127, in code-point order. Two zeros delimit each character.
VARICODE = """
1010101011 1011011011 1011101101 1101110111 1011101011 1101011111 1011101111 1011111101
1011111111 11101111 11101 1101101111 1011011101 11111 1101110101 1110101011
1011110111 1011110101 1110101101 1110101111 1101011011 1101101011 1101101101 1101010111
1101111011 1101111101 1110110111 1101010101 1101011101 1110111011 1011111011 1101111111
1 111111111 101011111 111110101 111011011 1011010101 1010111011 101111111
11111011 11110111 101101111 111011111 1110101 110101 1010111 110101111
10110111 10111101 11101101 11111111 101110111 101011011 101101011 110101101
110101011 110110111 11110101 110111101 111101101 1010101 111010111 1010101111
1010111101 1111101 11101011 10101101 10110101 1110111 11011011 11111101
101010101 1111111 111111101 101111101 11010111 10111011 11011101 10101011
11010101 111011101 10101111 1101111 1101101 101010111 110110101 101011101
101110101 101111011 1010101101 111110111 111101111 111111011 1010111111 101101101
1011011111 1011 1011111 101111 101101 11 111101 1011011
101011 1101 111101011 10111111 11011 111011 1111 111
111111 110111111 10101 10111 101 110111 1111011 1101011
11011111 1011101 111010101 1010110111 110111011 1010110101 1011010111 1110110101
""".split()
CHARACTERS = {code: chr(i) for i, code in enumerate(VARICODE) if 32 <= i < 127 or i in (9, 10, 13)}

class Audio:
    """Streaming conversion of real WAV or sound-card audio to 8 kHz."""
    def __init__(self, rate):
        if not 8000 <= rate <= 192000:
            raise ValueError('PSK31: wejście audio 8–192 kHz.')
        self.rate = rate
        self.filter = butter(6,3500,fs=rate,output='sos')
        self.state = np.zeros((len(self.filter),2))
        self.samples = 0
        self.output = 0
        self.previous = 0.

    def feed(self, audio):
        audio = np.asarray(audio,dtype=float).reshape(-1)
        if self.rate==RATE or not len(audio):
            return audio
        filtered, self.state = sosfilt(self.filter,audio,zi=self.state)
        end = self.samples + len(filtered)
        last_output = (end-1)*RATE//self.rate + 1
        positions = np.arange(self.output,last_output)*self.rate/RATE - self.samples + 1
        source = np.r_[self.previous,filtered]
        result = np.interp(positions,np.arange(len(source)),source)
        self.previous = filtered[-1]
        self.samples, self.output = end, last_output
        return result


class Decoder:
    def __init__(self, tone=1000):
        if not 150 <= tone <= 3300:
            raise ValueError('PSK31: ton audio musi wynosić od 150 do 3300 Hz.')
        self.tone = tone
        self.lo = 2 * np.pi * tone / RATE
        self.input_filter = butter(5, 140, fs=RATE, output='sos')
        self.input_state = np.zeros((len(self.input_filter), 2), complex)
        self.channel_filter = firwin(49, 43, fs=BASE_RATE)
        self.samples = 0
        self.base_samples = 0
        self.candidate = np.empty(0, complex)
        self.frequency = None
        self.reset_symbols()

    def reset_symbols(self):
        self.channel_state = np.zeros(len(self.channel_filter)-1, complex)
        self.buffer = np.empty(0, complex)
        self.clock = None
        self.previous = None
        self.bias = 0.
        self.unreliable = 0
        self.word = ''
        self.zeros = 0
        self.framed = False
        self.power = 0.

    def acquire(self):
        values = self.candidate[-1000:]
        square = values**2 * np.hanning(len(values))
        spectrum = np.abs(np.fft.fftshift(np.fft.fft(square, 4096)))**2
        freqs = np.fft.fftshift(np.fft.fftfreq(4096, 1/BASE_RATE))
        selected = np.flatnonzero(np.abs(freqs) <= 2*AFC_RANGE)
        peak = selected[np.argmax(spectrum[selected])]
        local = spectrum[peak-5:peak+6].sum()
        if local < .13 * spectrum[selected].sum() or local < 1e-18:
            return False
        a, b, c = np.log(spectrum[peak-1:peak+2] + 1e-30)
        adjustment = .5*(a-c)/(a-2*b+c) if a-2*b+c < -1e-9 else 0.
        self.frequency = (freqs[peak] + adjustment*BASE_RATE/4096)/2
        return True

    def feed(self, audio):
        audio = np.asarray(audio, dtype=float).reshape(-1)
        if not len(audio):
            return ''
        phase = (self.samples*self.lo) % (2*np.pi)
        mixed = audio * np.exp(-1j*(phase + self.lo*np.arange(len(audio))))
        filtered, self.input_state = sosfilt(self.input_filter, mixed, zi=self.input_state)
        step = RATE//BASE_RATE
        samples = filtered[(-self.samples) % step::step]
        self.samples += len(audio)
        self.base_samples += len(samples)
        if self.frequency is None:
            self.candidate = np.concatenate((self.candidate, samples))[-1000:]
            if len(self.candidate) < 1000 or not self.acquire():
                return ''
            samples, self.candidate = self.candidate, np.empty(0, complex)
            self.reset_symbols()
        omega = 2*np.pi*self.frequency/BASE_RATE
        phase = (omega*(self.base_samples-len(samples))) % (2*np.pi)
        corrected = samples * np.exp(-1j*(phase+omega*np.arange(len(samples))))
        channel, self.channel_state = lfilter(self.channel_filter,[1],corrected,zi=self.channel_state)
        self.buffer = np.concatenate((self.buffer, channel))
        return self.symbols()

    def symbols(self):
        if self.clock is None:
            skip = len(self.channel_filter)-1
            usable = (len(self.buffer)-skip)//SYMBOL*SYMBOL
            if usable <= 0:
                return ''
            powers = abs(self.buffer[skip:skip+usable].reshape(-1,SYMBOL))**2
            self.clock = float(skip + np.argmax(powers.mean(axis=0)))
            self.power = float(np.median(powers.max(axis=1)))
        out = []
        while round(self.clock)+3 < len(self.buffer):
            at = round(self.clock)
            current = np.mean(self.buffer[at-2:at+3])
            energy = abs(current)**2
            if self.previous is not None:
                difference = current * np.conj(self.previous)
                phase = np.angle(difference*np.exp(-1j*self.bias))
                bit = abs(phase) < np.pi/2
                residual = np.angle(np.exp(1j*(phase if bit else phase+np.pi)))
                good = abs(residual)<.85 and min(energy,abs(self.previous)**2)>max(1e-12,.035*self.power)
                if good:
                    self.unreliable = 0
                    self.bias += .06*residual
                    self.power = .99*self.power + .01*energy
                    out.append(self.accept(bit))
                    middle = self.buffer[at-SYMBOL//2]
                    timing = ((self.previous-current)*np.conj(middle)).real
                    self.clock += .24*np.clip(timing / max(energy+abs(self.previous)**2,1e-12),-1,1)
                else:
                    self.word, self.zeros, self.framed = '', 0, False
                    self.unreliable += 1
                    if self.unreliable >= 14:
                        self.frequency = None
                        self.reset_symbols()
                        return ''.join(out)
            self.previous = current
            self.clock += SYMBOL
        keep = max(0, int(self.clock)-SYMBOL)
        self.buffer = self.buffer[keep:]
        self.clock -= keep
        return ''.join(out)

    def accept(self, bit):
        if bit:
            self.word += ('0'*self.zeros if self.word else '')+'1'
            self.zeros = 0
            if len(self.word) > 10:
                self.word, self.framed = '', False
            return ''
        self.zeros = min(2, self.zeros+1)
        if self.zeros == 2:
            char = CHARACTERS.get(self.word,'') if self.framed else ''
            self.word, self.zeros, self.framed = '', 0, True
            return '\n' if char=='\r' else char
        return ''

    def finish(self):
        # Allow filter latency to pass even if the recording ends immediately
        # after the last character.
        return self.feed(np.zeros(RATE//5))

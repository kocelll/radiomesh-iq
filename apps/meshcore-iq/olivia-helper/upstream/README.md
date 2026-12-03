# olivia-modem

A standalone C++20 Olivia MFSK modem library extracted from [fldigi](https://sourceforge.net/projects/fldigi/), stripped of all FLTK, libsamplerate, and fldigi-global dependencies, and packaged as a clean static library with a simple C++ API.

## License

GPL-3.0-or-later — inherited from fldigi, which contains the original Olivia DSP implementation by Pawel Jalocha (SP9VRC).

## What is Olivia?

Olivia MFSK is a forward-error-correcting (FEC) digital mode designed for weak-signal HF communication. It was developed by Pawel Jalocha (SP9VRC) and first published in 2003–2004. Key properties:

- **MFSK modulation** — multiple frequency-shift keying with 4, 8, 16, or 32 tones
- **Forward error correction** — Walsh–Hadamard FEC over a configurable bandwidth (125–2000 Hz)
- **Configurable bandwidth/throughput trade-off** — narrower bandwidth means lower throughput but better sensitivity
- **Standard modes**: 8/500 (8 tones, 500 Hz bandwidth) is the most common; 4/250 and 16/1000 are also widely used
- **Interoperable** with fldigi and other Olivia-compatible applications on all platforms

## What this library is

This library extracts Pawel Jalocha's `MFSK_Transmitter` and `MFSK_Receiver` C++ templates from the fldigi source tree and wraps them in a clean, self-contained C++20 API:

- No FLTK
- No fldigi globals, callbacks, or threading model
- No libsamplerate or libsndfile
- No external dependencies — just the C++ standard library and `libm`
- Audio is always 8000 Hz floating-point `double`, range `[-1.0 .. +1.0]`
- Works on Linux x86-64, Raspberry Pi (aarch64/armv7), and any POSIX system with a C++20 compiler

## Building

```bash
cmake -B build -DCMAKE_BUILD_TYPE=Release
cmake --build build
# Output: build/libpskmodem.a  (rename pending: actually build/liboliviamodem.a)
```

Requirements: CMake 3.16+, a C++20 compiler, and `libm`.

## API

```cpp
#include "oliviamodem.h"

// Configure the modem (all fields have sensible defaults)
OliviaConfig cfg;
cfg.tones       = 8;      // 4, 8, 16, or 32
cfg.bandwidthHz = 500;    // 125, 250, 500, 1000, or 2000 Hz
cfg.sendTones   = true;   // include preamble/postamble synchronisation tones

OliviaLib modem(cfg);

// TX — encode text to 8000 Hz PCM
std::vector<double> audio = modem.modulate("Hello, world!", 1500.0 /* carrier Hz */);

// RX — feed audio samples, receive characters via callback
modem.feedAudio(samples, count, [](uint8_t c) {
    std::putchar(c);
});

// Flush any buffered partial FEC block at end of stream
modem.flush([](uint8_t c) { std::putchar(c); });

// Reset receiver state for a new transmission
modem.reset();

// Metrics
double snr        = modem.snr();           // linear SNR
double freqOffset = modem.freqOffsetHz();  // carrier offset in Hz
```

## Submode table

| Mode   | Tones | Bandwidth | Throughput | Notes |
|--------|-------|-----------|------------|-------|
| 8/500  | 8     | 500 Hz    | ~45 WPM    | Most common; good sensitivity |
| 4/250  | 4     | 250 Hz    | ~23 WPM    | Narrow; very weak signal |
| 8/250  | 8     | 250 Hz    | ~23 WPM    | Narrow with more tones |
| 16/500 | 16    | 500 Hz    | ~45 WPM    | More robust FEC |
| 8/1000 | 8     | 1000 Hz   | ~90 WPM    | Higher throughput |
| 16/1000| 16    | 1000 Hz   | ~90 WPM    | Common high-speed mode |
| 32/1000| 32    | 1000 Hz   | ~90 WPM    | Maximum FEC depth |

## Credits

The DSP core is the work of Pawel Jalocha (SP9VRC), who designed the Olivia mode and implemented the original C++ templates. His work is distributed as part of fldigi under the GPL-3.0 license. This library preserves that license.

The fldigi project (Dave Freese W1HKJ and contributors) integrated and maintained the Olivia implementation over many years.

This wrapper library was written by Jeff Francis (N0GQ) to make Pawel's DSP core available as an embeddable static library for use in other applications.

## Use in jf8call

olivia-modem is one of the modems available in [JF8Call](https://github.com/jfrancis42/jf8call), a JS8Call-compatible station application. JF8Call uses olivia-modem through its `IModem` interface alongside the native JS8/GFSK8 modem, Codec2, and PSK31/63/FEC (libpsk).

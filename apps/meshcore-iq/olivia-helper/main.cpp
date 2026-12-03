// SPDX-License-Identifier: GPL-3.0-or-later
#include "oliviamodem.h"
#include <array>
#include <cmath>
#include <cstdio>
#include <exception>
#ifdef _WIN32
#include <fcntl.h>
#include <io.h>
#endif

int main(int argc, char **argv) {
    if (argc != 4) return 2;
    try {
        OliviaConfig config;
        config.tones = std::stoi(argv[1]);
        config.bandwidthHz = std::stoi(argv[2]);
        config.rxCenterHz = std::stod(argv[3]);
        config.squelch = 5.0;
        const int bw = config.bandwidthHz;
        const double center = config.rxCenterHz;
        if ((config.tones != 4 && config.tones != 8 && config.tones != 16 && config.tones != 32) ||
            (bw != 125 && bw != 250 && bw != 500 && bw != 1000 && bw != 2000) ||
            !std::isfinite(center) || center < bw / 2.0 + 150 || center > 3850 - bw / 2.0)
            return 2;
#ifdef _WIN32
        _setmode(_fileno(stdin), _O_BINARY);
#endif
        OliviaLib modem(config);
        std::array<unsigned char, 1600> pcm;
        std::array<double, 800> audio;
        bool previousCR = false;
        auto character = [&previousCR](uint8_t ch) {
            if (ch == 10 && previousCR) {
                previousCR = false;
                return;
            }
            previousCR = ch == 13;
            if (previousCR) ch = 10;
            if ((ch >= 32 && ch < 127) || ch == 10 || ch == 13)
                std::printf("%02x", static_cast<unsigned>(ch));
        };
        while (std::fread(pcm.data(), 1, pcm.size(), stdin) == pcm.size()) {
            for (size_t i = 0; i < audio.size(); ++i) {
                const int value = pcm[2*i] + 256 * pcm[2*i+1];
                audio[i] = (value >= 32768 ? value - 65536 : value) / 32768.0;
            }
            modem.feedAudio(audio.data(), static_cast<int>(audio.size()), character);
            std::puts("");
            std::fflush(stdout);
        }
        if (std::ferror(stdin)) return 1;
        modem.flush(character);
        std::puts("");
    } catch (const std::exception &error) {
        std::fprintf(stderr, "%s\n", error.what());
        return 1;
    }
}

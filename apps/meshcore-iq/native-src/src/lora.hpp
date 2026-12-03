#pragma once
#include "core.hpp"
#include <optional>
#include <array>

namespace radiomesh {
// Physical symbol analysis only. Packet framing/FEC/CRC are separate stages.
struct LoraSymbol {
    unsigned bin{};
    double fractionalBin{};
    double peakToMeanDb{};
    double power{};
    // Max-log evidence for Gray-coded bits: positive favors zero.
    // Keep full-rate and reduced-rate mappings separate (explicit header).
    std::array<float,12> bitEvidence{},reducedBitEvidence{};
    bool softValid{};
};
class LoraSymbolAnalyzer {
public:
    // Input must already be resampled to exactly the channel bandwidth.
    explicit LoraSymbolAnalyzer(unsigned spreadingFactor, bool inverted=false,unsigned fftOversample=1);
    LoraSymbol analyze(std::span<const Sample> symbol) const;
    std::size_t symbolSamples() const { return reference_.size(); }
private:
    std::vector<Sample> reference_;
    unsigned oversample_;
};
struct LoraPreambleCandidate {
    std::size_t windowStart{}; // Search window, not a recovered packet boundary.
    std::size_t repeatedSymbols{};
    double bin{}; // Contains both timing displacement and carrier offset.
    double minimumPeakDb{};
};
// Bounded, incremental search at Fs == BW. Does not infer sync word or payload.
class LoraPreambleSearch {
public:
    explicit LoraPreambleSearch(unsigned sf, bool inverted=false,
                                double thresholdDb=12, unsigned repeats=6);
    std::vector<LoraPreambleCandidate> feed(std::span<const Sample> input);
    void reset();
private:
    LoraSymbolAnalyzer analyzer_;
    std::vector<Sample> pending_;
    std::size_t base_{}, next_{}, suppressUntil_{};
    double threshold_;
    unsigned repeats_;
};
struct LoraDelimiterCandidate {
    std::size_t windowStart{};
    double downchirpBin{};
    double minimumPeakDb{};
};
// Confirms opposite-direction chirps following a preamble candidate.
// The returned window is approximate: CFO/STO refinement is still required.
std::optional<LoraDelimiterCandidate> findLoraDelimiter(
    std::span<const Sample> samples, const LoraPreambleCandidate& preamble,
    unsigned sf, bool inverted=false, double thresholdDb=12);
struct LoraFractionalOffset {
    double bins{}; // Ambiguous modulo one FFT bin; not total CFO.
    double coherence{};
};
LoraFractionalOffset estimateLoraFractionalOffset(
    std::span<const Sample> repeatedChirps, unsigned sf);
class FrequencyCorrector {
public:
    // Cycles/sample, e.g. estimated bins / symbol length at Fs=BW.
    explicit FrequencyCorrector(double offset);
    std::vector<Sample> feed(std::span<const Sample> input);
    void reset(){phase_=0;}
private:
    double step_{},phase_{};
};
struct LoraTimingEstimate {
    std::size_t delimiterStart{}, dataStart{};
    double carrierBins{};
    double coherence{};
};
// Fits the nominal 2.25-symbol delimiter and last unmodulated preamble chirp
// (before the two sync symbols). Integer-sample timing only; standard framing.
// Requires the fractional carrier offset measured on repeated preamble chirps.
std::optional<LoraTimingEstimate> refineLoraTiming(
    std::span<const Sample> samples, const LoraDelimiterCandidate& delimiter,
    unsigned sf, bool inverted, double fractionalCarrierBins,
    double minimumCoherence=0.7);
std::vector<LoraSymbol> analyzeLoraDataSymbols(std::span<const Sample> samples,
    const LoraTimingEstimate& timing,unsigned sf,bool inverted,std::size_t count);
struct LoraSyncSymbols {
    LoraSymbol first,second;
};
// Raw corrected sync symbols; network ID interpretation is protocol-specific.
LoraSyncSymbols analyzeLoraSyncSymbols(std::span<const Sample> samples,
    const LoraTimingEstimate& timing,unsigned sf,bool inverted);
struct LoraExplicitHeader {
    unsigned payloadBytes{},codingRate{}; // CR denominator is 4 + codingRate.
    bool hasPayloadCrc{};
    unsigned correctedBits{};
    std::vector<std::uint8_t> payloadPrefixNibbles;
};
// Standard explicit header, SF7..12. Null for failed FEC/checksum/fields.
std::optional<LoraExplicitHeader> decodeLoraExplicitHeader(
    std::span<const LoraSymbol> symbols,unsigned sf);
struct LoraPayload {
    std::vector<std::uint8_t> bytes;
    std::optional<bool> crcValid; // Empty when the transmitter omitted CRC.
    unsigned correctedBits{};
};
std::size_t loraPayloadSymbolCount(const LoraExplicitHeader& header,unsigned sf,bool lowDataRate);
std::optional<LoraPayload> decodeLoraPayload(std::span<const LoraSymbol> symbols,
    const LoraExplicitHeader& header,unsigned sf,bool lowDataRate);
struct LoraClockEstimate { double samplesPerSymbolError{},coherence{}; };
LoraClockEstimate estimateLoraClock(std::span<const Sample> repeatedChirps,unsigned sf);
std::vector<LoraSymbol> analyzeLoraClockCorrectedSymbols(std::span<const Sample> samples,
    const LoraTimingEstimate& timing,unsigned sf,bool inverted,std::size_t count,
    double samplesPerSymbolError,double initialSampleOffset=0);
struct LoraFrame {
    LoraTimingEstimate timing;
    LoraExplicitHeader header;
    LoraPayload payload;
    LoraSyncSymbols sync;
    LoraClockEstimate clock;
    bool inverted{};
    double sampleOffset{};
    unsigned preambleSymbols{};
};
struct LoraDecodeStats {
    std::size_t preambles{}, delimiters{}, timings{}, headers{}, crcFailures{}, accepted{};
};
// Complete explicit-header frames at Fs=BW, SF7..12. Emits only CRC-valid
// payloads; overlapping preamble candidates are merged. CRC-less frames are
// supported by the low-level payload decoder, not this recovery search.
std::vector<LoraFrame> decodeLoraCapture(std::span<const Sample> samples,
    unsigned sf,bool lowDataRate=false,double thresholdDb=12,
    LoraDecodeStats* stats=nullptr);
}

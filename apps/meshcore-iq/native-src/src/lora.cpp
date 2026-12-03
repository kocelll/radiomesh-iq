#include "lora.hpp"
#include <cmath>
#include <numbers>
#include <stdexcept>
#include <algorithm>
#include <bit>

namespace radiomesh {
namespace {
std::complex<double> interpolateIq(std::span<const Sample> samples,double position){
    constexpr int half=12;
    const auto center=static_cast<long long>(std::floor(position));
    if(center<half || center+half>=static_cast<long long>(samples.size()))throw std::invalid_argument("IQ interpolation outside input");
    std::complex<double> value{};double normalization=0;
    for(int tap=-half+1;tap<=half;++tap){
        const double x=position-(center+tap);
        const double sinc=std::abs(x)<1e-12?1:std::sin(std::numbers::pi*x)/(std::numbers::pi*x);
        const double window=0.5+0.5*std::cos(std::numbers::pi*x/half);
        const double weight=sinc*window;
        value+=std::complex<double>(samples[static_cast<std::size_t>(center+tap)])*weight;normalization+=weight;
    }
    return value/normalization;
}
// Mathematical wire format cross-checked against EPFL gr-lora_sdr:
// https://github.com/tapparelj/gr-lora_sdr (header, diagonal interleaver,
// Gray mapping, Hamming parity). No GNU Radio code or dependency is included.
unsigned parity(unsigned value){return std::popcount(value)&1u;}
unsigned headerCodeword(unsigned nibble){
    unsigned word=0;
    for(unsigned bit=0;bit<4;++bit)word|=((nibble>>bit)&1u)<<(7-bit);
    constexpr unsigned masks[]={7,14,11,13};
    for(unsigned bit=0;bit<4;++bit)word|=parity(nibble&masks[bit])<<(3-bit);
    return word;
}
unsigned codewordFor(unsigned nibble,unsigned rate){
    return rate==1?((headerCodeword(nibble)>>4)<<1)|parity(nibble):headerCodeword(nibble)>>(4-rate);
}
std::optional<std::vector<std::uint8_t>> decodeBlock(std::span<const LoraSymbol> symbols,
    unsigned sf,unsigned rate,bool reduced,unsigned& corrected){
    const unsigned width=sf-(reduced?2:0),n=1u<<sf,columns=4+rate;
    std::vector<unsigned> words(width);
    std::vector<std::array<float,8>> evidence(width);
    bool soft=true;
    for(unsigned column=0;column<columns;++column){
        const auto& symbol=symbols[column];
        if(symbol.bin>=n || !std::isfinite(symbol.power) || symbol.power<=0)return {};
        unsigned value=((symbol.bin+n-1)%n)/(reduced?4:1);value^=value>>1;
        soft=soft && symbol.softValid;
        for(unsigned bit=0;bit<width;++bit){
            words[(column+bit)%width]|=((value>>bit)&1u)<<(columns-1-column);
            evidence[(column+bit)%width][columns-1-column]=(reduced?symbol.reducedBitEvidence:symbol.bitEvidence)[bit];
        }
    }
    std::vector<std::uint8_t> nibbles;
    for(unsigned row=0;row<width;++row){
        const auto word=words[row];
        unsigned best=9,decoded=0,ties=0;
        for(unsigned nibble=0;nibble<16;++nibble){
            const unsigned distance=std::popcount(word^codewordFor(nibble,rate));
            if(distance<best){best=distance;decoded=nibble;ties=1;}
            else if(distance==best)++ties;
        }
        // CR4/5 and CR4/6 provide detection only in this hard-decision decoder.
        if(best>(rate>=3?1u:0u) || ties!=1){
            if(!soft)return {};
            double bestCost=1e100,runnerUp=1e100;unsigned selected=0;
            for(unsigned nibble=0;nibble<16;++nibble){
                const auto code=codewordFor(nibble,rate);double cost=0;
                for(unsigned bit=0;bit<columns;++bit){const auto e=evidence[row][bit];if(!std::isfinite(e))return {};if(bool((code>>bit)&1u)!=(e<0))cost+=std::abs(e);}
                if(cost<bestCost){runnerUp=bestCost;bestCost=cost;selected=nibble;}else runnerUp=std::min(runnerUp,cost);
            }
            // Equal evidence must not manufacture a decision. Final payload
            // CRC and explicit-header checksum remain independent gates.
            if(runnerUp-bestCost<1e-5)return {};
            decoded=selected;best=std::popcount(word^codewordFor(decoded,rate));
            if(best>(rate>=3?2u:1u))return {};
        }
        corrected+=best;nibbles.push_back(static_cast<std::uint8_t>(decoded));
    }
    return nibbles;
}
void validatePayloadSettings(const LoraExplicitHeader& header,unsigned sf){
    if(sf<7 || sf>12 || header.payloadBytes==0 || header.payloadBytes>255 ||
       header.codingRate<1 || header.codingRate>4 || header.payloadPrefixNibbles.size()!=sf-7 ||
       std::any_of(header.payloadPrefixNibbles.begin(),header.payloadPrefixNibbles.end(),[](auto x){return x>15;}))
        throw std::invalid_argument("Invalid LoRa payload settings");
}
}
LoraClockEstimate estimateLoraClock(std::span<const Sample> samples,unsigned sf){
    if(sf<5 || sf>12)throw std::invalid_argument("Invalid LoRa SF");
    const std::size_t n=std::size_t{1}<<sf,count=samples.size()/n;
    if(count<6 || count>64)throw std::invalid_argument("Clock estimate requires 6..64 chirps");
    for(const auto sample:samples)
        if(!std::isfinite(sample.real()) || !std::isfinite(sample.imag()))
            throw std::invalid_argument("Nonfinite LoRa clock input");
    const auto separation=(count-3)*n;
    const double bound=std::min(8.0,separation*0.001);
    double bestDelta=0,bestScore=-1,center=0,step=bound/4;
    for(unsigned iteration=0;iteration<4;++iteration){
        for(int candidate=-4;candidate<=4;++candidate){
            const double delta=center+candidate*step;
            if(std::abs(delta)>bound)continue;
            std::complex<double> correlation{};double energyA=0,energyB=0;
            for(std::size_t i=16;i<16+n;++i){
                const std::complex<double> a=samples[i],b=interpolateIq(samples,i+separation+delta);
                correlation+=std::conj(a)*b;energyA+=std::norm(a);energyB+=std::norm(b);
            }
            const double score=energyA==0 || energyB==0?0:std::norm(correlation)/(energyA*energyB);
            if(score>bestScore){bestScore=score;bestDelta=delta;}
        }
        center=bestDelta;step/=4;
    }
    return {bestDelta/(count-3),std::clamp(bestScore,0.0,1.0)};
}
std::vector<LoraSymbol> analyzeLoraClockCorrectedSymbols(std::span<const Sample> samples,
    const LoraTimingEstimate& timing,unsigned sf,bool inverted,std::size_t count,double error,double offset){
    LoraSymbolAnalyzer analyzer(sf,inverted,8);const auto n=analyzer.symbolSamples();
    if(!std::isfinite(error) || !std::isfinite(offset) || std::abs(error)>n*0.001 || std::abs(offset)>2)
        throw std::invalid_argument("Invalid LoRa clock correction");
    const double ratio=1+error/n;
    const double first=double(timing.dataStart)+offset;
    const double last=first+(double(count)*n-1)*ratio;
    if(!std::isfinite(timing.carrierBins) || count>samples.size()/n+1 ||
       (count && (first<12 || last+12>=double(samples.size()))))
        throw std::invalid_argument("Truncated LoRa corrected symbols");
    std::vector<LoraSymbol> result;result.reserve(count);
    for(std::size_t symbol=0;symbol<count;++symbol){
        std::vector<Sample> corrected;corrected.reserve(n);
        for(std::size_t j=0;j<n;++j){
            const double local=(symbol*n+j)*ratio;
            const auto sample=interpolateIq(samples,timing.dataStart+offset+local);
            const auto rotation=std::polar(1.0,-2*std::numbers::pi*timing.carrierBins*local/n);
            corrected.emplace_back(sample*rotation);
        }
        result.push_back(analyzer.analyze(corrected));
    }
    return result;
}
std::size_t loraPayloadSymbolCount(const LoraExplicitHeader& header,unsigned sf,bool reduced){
    validatePayloadSettings(header,sf);
    const std::size_t nibbles=2*(header.payloadBytes+(header.hasPayloadCrc?2:0));
    const auto prefix=header.payloadPrefixNibbles.size();
    const auto remaining=nibbles>prefix?nibbles-prefix:0;
    const unsigned width=sf-(reduced?2:0);
    return ((remaining+width-1)/width)*(4+header.codingRate);
}
std::optional<LoraPayload> decodeLoraPayload(std::span<const LoraSymbol> symbols,
    const LoraExplicitHeader& header,unsigned sf,bool reduced){
    const auto required=loraPayloadSymbolCount(header,sf,reduced);
    if(symbols.size()<required)return {};
    auto nibbles=header.payloadPrefixNibbles;
    unsigned corrected=0;
    const unsigned columns=4+header.codingRate;
    for(std::size_t start=0;start<required;start+=columns){
        const auto block=decodeBlock(symbols.subspan(start,columns),sf,header.codingRate,reduced,corrected);
        if(!block)return {};
        nibbles.insert(nibbles.end(),block->begin(),block->end());
    }
    LoraPayload result{{},{},corrected};
    unsigned whitening=255;
    const unsigned bytes=header.payloadBytes+(header.hasPayloadCrc?2:0);
    for(unsigned i=0;i<bytes;++i){
        unsigned value=nibbles[2*i]|(nibbles[2*i+1]<<4);
        if(i<header.payloadBytes){value^=whitening;whitening=((whitening<<1)|parity(whitening&0xB8))&255;}
        result.bytes.push_back(static_cast<std::uint8_t>(value));
    }
    if(header.hasPayloadCrc){
        if(header.payloadBytes<2)return {};
        std::uint16_t crc=0;
        for(unsigned i=0;i<header.payloadBytes-2;++i){
            crc^=static_cast<std::uint16_t>(result.bytes[i])<<8;
            for(unsigned bit=0;bit<8;++bit)crc=static_cast<std::uint16_t>((crc<<1)^((crc&0x8000)?0x1021:0));
        }
        crc^=(result.bytes[header.payloadBytes-2]<<8)|result.bytes[header.payloadBytes-1];
        const unsigned received=result.bytes[header.payloadBytes]|(result.bytes[header.payloadBytes+1]<<8);
        result.crcValid=crc==received;
        result.bytes.resize(header.payloadBytes);
    }
    return result;
}
std::optional<LoraExplicitHeader> decodeLoraExplicitHeader(std::span<const LoraSymbol> symbols,unsigned sf){
    if(sf<7 || sf>12 || symbols.size()!=8)
        throw std::invalid_argument("Explicit LoRa header requires eight symbols, SF7..12");
    unsigned corrected=0;
    const auto decoded=decodeBlock(symbols,sf,4,true,corrected);
    if(!decoded)return {};
    const auto& nibbles=*decoded;
    const unsigned packed=nibbles[0]|(nibbles[1]<<4)|(nibbles[2]<<8);
    constexpr unsigned checks[]={0xF21,0x752,0xA94,0x1E8,0x00F};
    unsigned checksum=0;
    for(unsigned bit=0;bit<5;++bit)checksum|=parity(packed&checks[bit])<<bit;
    const unsigned length=(nibbles[0]<<4)|nibbles[1],rate=nibbles[2]>>1;
    if(nibbles[3]>1 || ((nibbles[3]<<4)|nibbles[4])!=checksum || length==0 || rate<1 || rate>4)return {};
    LoraExplicitHeader result{length,rate,(nibbles[2]&1u)!=0,corrected,{}};
    for(std::size_t i=5;i<nibbles.size();++i)result.payloadPrefixNibbles.push_back(static_cast<std::uint8_t>(nibbles[i]));
    return result;
}
LoraFractionalOffset estimateLoraFractionalOffset(std::span<const Sample> input,unsigned sf){
    if(sf<5 || sf>12)throw std::invalid_argument("LoRa SF must be 5..12");
    const std::size_t n=std::size_t{1}<<sf;
    if(input.size()<2*n)throw std::invalid_argument("At least two repeated chirps required");
    std::complex<double> correlation{};
    double previousEnergy=0,nextEnergy=0;
    for(const auto sample:input)
        if(!std::isfinite(sample.real()) || !std::isfinite(sample.imag()))
            throw std::invalid_argument("Nonfinite LoRa input");
    for(std::size_t i=n;i<input.size();++i){
        const std::complex<double> a=input[i-n],b=input[i];
        correlation+=std::conj(a)*b;
        previousEnergy+=std::norm(a);nextEnergy+=std::norm(b);
    }
    if(previousEnergy==0 || nextEnergy==0)return {};
    return {std::arg(correlation)/(2*std::numbers::pi),
        std::clamp(std::abs(correlation)/std::sqrt(previousEnergy*nextEnergy),0.0,1.0)};
}
FrequencyCorrector::FrequencyCorrector(double offset){
    if(!std::isfinite(offset))throw std::invalid_argument("Invalid frequency offset");
    step_=-2*std::numbers::pi*std::remainder(offset,1.0);
}
std::vector<Sample> FrequencyCorrector::feed(std::span<const Sample> input){
    for(const auto sample:input)
        if(!std::isfinite(sample.real()) || !std::isfinite(sample.imag()))
            throw std::invalid_argument("Nonfinite frequency correction input");
    std::vector<Sample> output;output.reserve(input.size());
    for(const auto sample:input){
        output.push_back(sample*std::polar(1.0f,static_cast<float>(phase_)));
        phase_=std::remainder(phase_+step_,2*std::numbers::pi);
    }
    return output;
}
std::optional<LoraTimingEstimate> refineLoraTiming(std::span<const Sample> samples,
    const LoraDelimiterCandidate& delimiter,unsigned sf,bool inverted,double fractional,double minimum){
    LoraSymbolAnalyzer down(sf,!inverted);
    const auto n=down.symbolSamples(),length=2*n+n/4;
    if(!std::isfinite(fractional) || std::abs(fractional)>0.5 ||
       !std::isfinite(minimum) || minimum<=0 || minimum>1)
        throw std::invalid_argument("Invalid LoRa timing settings");
    if(delimiter.windowStart>samples.size() || samples.size()-delimiter.windowStart<n)return {};
    const auto measured=down.analyze(samples.subspan(delimiter.windowStart,n));
    const double initialBin=std::round(measured.fractionalBin-fractional)+fractional;
    const double direction=inverted?1:-1;
    std::vector<std::complex<double>> reference(length);
    for(std::size_t i=0;i<length;++i){
        const double t=i%n;
        reference[i]=std::polar(1.0,-direction*std::numbers::pi*(t*t/n-t));
    }
    const auto begin=delimiter.windowStart>n?delimiter.windowStart-n:0;
    const auto available=samples.size()>=length?samples.size()-length:0;
    if(samples.size()<length || begin>available)return {};
    const auto end=std::min(available,delimiter.windowStart+n);
    std::optional<LoraTimingEstimate> best;
    for(auto start=begin;start<=end;++start){
        const double delta=static_cast<double>(start)-delimiter.windowStart;
        const double bin=std::remainder(initialBin+direction*delta,static_cast<double>(n));
        const auto rotation=std::polar(1.0,-2*std::numbers::pi*bin/n);
        std::complex<double> oscillator{1,0},correlation{};
        double energy=0;
        for(std::size_t i=0;i<length;++i){
            const std::complex<double> sample=samples[start+i];
            if(!std::isfinite(sample.real()) || !std::isfinite(sample.imag()))
                throw std::invalid_argument("Nonfinite LoRa input");
            correlation+=sample*reference[i]*oscillator;
            energy+=std::norm(sample);oscillator*=rotation;
        }
        double score=energy==0?0:std::norm(correlation)/(energy*length);
        // Standard framing has two sync upchirps immediately before the SFD.
        // Fit the last unmodulated preamble chirp as well: SFD alone leaves
        // a timing/carrier ambiguity because a shifted chirp is still a tone.
        if(start<3*n)continue;
        std::complex<double> upCorrelation{},upOscillator{1,0};
        double upEnergy=0;
        for(std::size_t i=0;i<n;++i){
            const std::complex<double> sample=samples[start-3*n+i];
            if(!std::isfinite(sample.real()) || !std::isfinite(sample.imag()))
                throw std::invalid_argument("Nonfinite LoRa input");
            upCorrelation+=sample*std::conj(reference[i])*upOscillator;
            upEnergy+=std::norm(sample);upOscillator*=rotation;
        }
        score*=upEnergy==0?0:std::norm(upCorrelation)/(upEnergy*n);
        if(score>=minimum && (!best || score>best->coherence))
            best=LoraTimingEstimate{start,start+length,bin,std::min(score,1.0)};
    }
    return best;
}
std::vector<LoraSymbol> analyzeLoraDataSymbols(std::span<const Sample> samples,
    const LoraTimingEstimate& timing,unsigned sf,bool inverted,std::size_t count){
    LoraSymbolAnalyzer analyzer(sf,inverted);
    const auto n=analyzer.symbolSamples();
    if(timing.dataStart>samples.size() || count>(samples.size()-timing.dataStart)/n)
        throw std::invalid_argument("Incomplete LoRa data symbols");
    FrequencyCorrector correction(timing.carrierBins/n);
    std::vector<LoraSymbol> result;result.reserve(count);
    for(std::size_t i=0;i<count;++i){
        const auto corrected=correction.feed(samples.subspan(timing.dataStart+i*n,n));
        result.push_back(analyzer.analyze(corrected));
    }
    return result;
}
LoraSyncSymbols analyzeLoraSyncSymbols(std::span<const Sample> samples,
    const LoraTimingEstimate& timing,unsigned sf,bool inverted){
    const LoraSymbolAnalyzer analyzer(sf,inverted);
    const auto n=analyzer.symbolSamples();
    if(timing.delimiterStart<2*n || timing.delimiterStart>samples.size())
        throw std::invalid_argument("Incomplete LoRa sync symbols");
    auto syncTiming=timing;syncTiming.dataStart=timing.delimiterStart-2*n;
    const auto symbols=analyzeLoraDataSymbols(samples,syncTiming,sf,inverted,2);
    return {symbols[0],symbols[1]};
}
LoraSymbolAnalyzer::LoraSymbolAnalyzer(unsigned sf,bool inverted,unsigned oversample):oversample_(oversample) {
    if(sf<5 || sf>12) throw std::invalid_argument("LoRa SF must be 5..12");
    if(oversample==0 || oversample>16 || (oversample&(oversample-1)))throw std::invalid_argument("FFT oversampling must be 1/2/4/8/16");
    const std::size_t count=std::size_t{1}<<sf;
    reference_.reserve(count);
    for(std::size_t i=0;i<count;++i) {
        const double t=static_cast<double>(i);
        const double phase=std::numbers::pi*(t*t/count-t);
        reference_.emplace_back(std::polar(1.0f,static_cast<float>(inverted?phase:-phase)));
    }
}
LoraSymbol LoraSymbolAnalyzer::analyze(std::span<const Sample> input) const {
    if(input.size()!=reference_.size()) throw std::invalid_argument("Incomplete LoRa symbol");
    std::vector<Sample> mixed(input.size()*oversample_);
    double power=0;
    for(std::size_t i=0;i<input.size();++i) {
        if(!std::isfinite(input[i].real()) || !std::isfinite(input[i].imag()))
            throw std::invalid_argument("Nonfinite LoRa input");
        mixed[i]=input[i]*reference_[i];
        power+=std::norm(input[i]);
    }
    const auto bins=fft(mixed);
    std::size_t peak=0;
    double sum=0;
    for(std::size_t i=0;i<bins.size();++i) {
        sum+=std::norm(bins[i]);
        if(std::norm(bins[i])>std::norm(bins[peak])) peak=i;
    }
    if(sum==0) return {};
    const double left=std::norm(bins[(peak+bins.size()-1)%bins.size()]);
    const double center=std::norm(bins[peak]);
    const double right=std::norm(bins[(peak+1)%bins.size()]);
    const double denominator=left-2*center+right;
    const double correction=denominator==0?0:0.5*(left-right)/denominator;
    double fractional=(peak+correction)/oversample_;
    if(fractional<0) fractional+=input.size();
    if(fractional>=input.size()) fractional-=input.size();
    const auto bin=static_cast<unsigned>(std::llround(fractional))%input.size();
    LoraSymbol result{static_cast<unsigned>(bin),fractional,10*std::log10(center/(sum/bins.size())),power/input.size()};
    const auto sf=std::bit_width(input.size())-1;
    for(bool reduced:{false,true}){
        const auto width=sf-(reduced?2:0);std::array<double,12> zero{},one{};
        for(unsigned k=0;k<input.size();++k){
            unsigned value=((k+input.size()-1)%input.size())/(reduced?4:1);value^=value>>1;
            const double weight=std::norm(bins[k*oversample_]);
            for(unsigned bit=0;bit<width;++bit){auto& best=((value>>bit)&1u)?one[bit]:zero[bit];best=std::max(best,weight);}
        }
        auto& target=reduced?result.reducedBitEvidence:result.bitEvidence;
        for(unsigned bit=0;bit<width;++bit)target[bit]=float((zero[bit]-one[bit])/center);
    }
    result.softValid=true;return result;
}
LoraPreambleSearch::LoraPreambleSearch(unsigned sf,bool inverted,double threshold,unsigned repeats)
    :analyzer_(sf,inverted),threshold_(threshold),repeats_(repeats) {
    if(!std::isfinite(threshold) || threshold<0 || repeats<3 || repeats>32)
        throw std::invalid_argument("Invalid LoRa preamble search settings");
}
std::optional<LoraDelimiterCandidate> findLoraDelimiter(
    std::span<const Sample> samples,const LoraPreambleCandidate& preamble,
    unsigned sf,bool inverted,double threshold) {
    LoraSymbolAnalyzer down(sf,!inverted),up(sf,inverted);
    if(!std::isfinite(threshold) || threshold<0 || preamble.repeatedSymbols<3)
        throw std::invalid_argument("Invalid LoRa delimiter search settings");
    const auto n=down.symbolSamples();
    if(preamble.windowStart>samples.size() ||
       preamble.repeatedSymbols>(samples.size()-preamble.windowStart)/n) return {};
    const auto begin=preamble.windowStart+preamble.repeatedSymbols*n;
    // Bound search work: exceptionally long preambles require a later candidate.
    const auto end=begin+std::min(samples.size()-begin,std::size_t{32}*n);
    if(end-begin<2*n) return {};
    std::optional<LoraDelimiterCandidate> best;
    for(auto start=begin;start<=end-2*n;start+=n/16){
        const auto first=samples.subspan(start,n),second=samples.subspan(start+n,n);
        const auto a=down.analyze(first),b=down.analyze(second);
        const double delta=std::abs(a.fractionalBin-b.fractionalBin);
        const double distance=std::min(delta,static_cast<double>(n)-delta);
        const double score=std::min(a.peakToMeanDb,b.peakToMeanDb);
        if(a.power==0 || b.power==0 || score<threshold || distance>1.25)continue;
        // Reject repeated upchirps, which alone are not a start delimiter.
        if(score<=std::max(up.analyze(first).peakToMeanDb,up.analyze(second).peakToMeanDb)+3)continue;
        if(!best || score>best->minimumPeakDb)
            best=LoraDelimiterCandidate{start,a.fractionalBin,score};
    }
    return best;
}
void LoraPreambleSearch::reset(){pending_.clear();base_=next_=suppressUntil_=0;}
std::vector<LoraPreambleCandidate> LoraPreambleSearch::feed(std::span<const Sample> input){
    for(const auto sample:input)
        if(!std::isfinite(sample.real()) || !std::isfinite(sample.imag()))
            throw std::invalid_argument("Nonfinite LoRa input");
    std::vector<LoraPreambleCandidate> found;
    const auto n=analyzer_.symbolSamples();
    const auto needed=n*repeats_;
    // Consume bounded slices, even if callers pass an entire recording.
    while(!input.empty()) {
        const auto take=std::min(input.size(),needed);
        pending_.insert(pending_.end(),input.begin(),input.begin()+take);
        input=input.subspan(take);
        while(next_+needed<=base_+pending_.size()){
            if(next_>=suppressUntil_){
                double first=0, minimum=1e9;
                bool match=true;
                for(unsigned symbol=0;symbol<repeats_;++symbol){
                    const auto result=analyzer_.analyze(std::span<const Sample>(pending_).subspan(next_-base_+symbol*n,n));
                    if(symbol==0) first=result.fractionalBin;
                    const double delta=std::abs(result.fractionalBin-first);
                    const double circular=std::min(delta,static_cast<double>(n)-delta);
                    minimum=std::min(minimum,result.peakToMeanDb);
                    if(result.power==0 || result.peakToMeanDb<threshold_ || circular>1.25){match=false;break;}
                }
                if(match){found.push_back({next_,repeats_,first,minimum});suppressUntil_=next_+needed;}
            }
            next_+=n/4;
        }
        const auto discard=next_-base_;
        pending_.erase(pending_.begin(),pending_.begin()+discard);
        base_=next_;
    }
    return found;
}
std::vector<LoraFrame> decodeLoraCapture(std::span<const Sample> samples,unsigned sf,
    bool lowDataRate,double thresholdDb,LoraDecodeStats* stats){
    if(sf<7 || sf>12)throw std::invalid_argument("Capture decoder requires SF7..12");
    const std::size_t n=std::size_t{1}<<sf;
    std::vector<LoraFrame> frames;
    const auto original=samples;std::vector<Sample> conjugated;
    for(bool inverted:{false,true}){
        // Conjugation reverses both chirp direction AND symbol-bin sign.
        // Merely reversing the reference chirp found preambles but fed
        // negative payload bins to the standard Gray/FEC decoder.
        if(inverted){conjugated.reserve(original.size());for(auto z:original)conjugated.push_back(std::conj(z));samples=conjugated;}else samples=original;
        LoraPreambleSearch search(sf,false,thresholdDb);
        const auto candidates=search.feed(samples);
        if(stats)stats->preambles+=candidates.size();
        std::size_t acceptedUntil=0;
        for(const auto& candidate:candidates){
            if(candidate.windowStart<acceptedUntil)continue;
            const auto fractional=estimateLoraFractionalOffset(
                samples.subspan(candidate.windowStart,candidate.repeatedSymbols*n),sf);
            const auto delimiter=findLoraDelimiter(samples,candidate,sf,false,thresholdDb);
            if(!delimiter)continue;
            if(stats)++stats->delimiters;
            // The score is a PRODUCT of two normalized correlations (SFD
            // and preamble). A channel FIR plus fractional resampling lowers
            // it even for an intact CRC-valid frame; 0.7 discarded the golden
            // Malahit frame after the real receiver pipeline (score 0.658).
            // This is candidate selection, not packet validation: explicit
            // header checksum, FEC and payload CRC are still mandatory.
            // The score is normalised by signal+noise energy, so a fixed 0.35
            // rejected every frame below about +2 dB SNR (62.5 kHz) although
            // the timing was right. Noise alone scores ~1e-5; 0.02 keeps a
            // wide margin and lets SF8 frames decode down to about -6 dB.
            const auto timing=refineLoraTiming(samples,*delimiter,sf,false,fractional.bins,0.02);
            if(!timing || timing->dataStart>samples.size() ||
               samples.size()-timing->dataStart<8*n)continue;
            if(stats)++stats->timings;
            const auto header=decodeLoraExplicitHeader(
                analyzeLoraDataSymbols(samples,*timing,sf,false,8),sf);
            if(!header || !header->hasPayloadCrc)continue;
            if(stats)++stats->headers;
            const auto count=8+loraPayloadSymbolCount(*header,sf,lowDataRate);
            if(count>samples.size()/n || count*n>samples.size()-timing->dataStart)continue;
            LoraClockEstimate clock{};
            const auto begin=candidate.windowStart+n;
            if(timing->delimiterStart>=3*n && timing->delimiterStart-3*n>begin){
                const auto training=std::min(std::size_t{64},(timing->delimiterStart-3*n-begin)/n);
                if(training>=6)clock=estimateLoraClock(samples.subspan(begin,training*n),sf);
            }
            const double error=clock.coherence>=0.8?clock.samplesPerSymbolError:0;
            for(unsigned trial=0;trial<17;++trial){
                const double offset=trial==0?0:((trial%2)?-1:1)*double((trial+1)/2)/8;
                const double first=double(timing->dataStart)+offset;
                const double last=first+(double(count)*n-1)*(1+error/n);
                if(first<12 || last+12>=double(samples.size()))continue;
                const auto symbols=analyzeLoraClockCorrectedSymbols(samples,*timing,sf,
                    false,count,error,offset);
                const auto correctedHeader=decodeLoraExplicitHeader(
                    std::span<const LoraSymbol>(symbols).first(8),sf);
                if(!correctedHeader || correctedHeader->payloadBytes!=header->payloadBytes ||
                   correctedHeader->codingRate!=header->codingRate || !correctedHeader->hasPayloadCrc)continue;
                const auto payload=decodeLoraPayload(std::span<const LoraSymbol>(symbols).subspan(8),
                    *correctedHeader,sf,lowDataRate);
                if(!payload || !payload->crcValid.value_or(false)){if(stats)++stats->crcFailures;continue;}
                frames.push_back({*timing,*correctedHeader,*payload,
                    analyzeLoraSyncSymbols(samples,*timing,sf,false),clock,inverted,offset,
                    unsigned((timing->delimiterStart-candidate.windowStart)/n>2?(timing->delimiterStart-candidate.windowStart)/n-2:0)});
                acceptedUntil=timing->dataStart+count*n;
                if(stats)++stats->accepted;
                break;
            }
        }
    }
    std::sort(frames.begin(),frames.end(),[](const auto& a,const auto& b){
        return a.timing.dataStart<b.timing.dataStart;
    });
    return frames;
}

}

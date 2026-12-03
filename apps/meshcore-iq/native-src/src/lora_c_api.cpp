#include "lora_c_api.h"
#include "lora.hpp"
#include <algorithm>
#include <cmath>
#include <exception>
#include <string>
namespace { thread_local std::string error; }
extern "C" uint32_t rm_lora_abi_version(){return 1;}
extern "C" const char* rm_lora_last_error(){return error.c_str();}
extern "C" int32_t rm_lora_decode(const float* iq,uint64_t count,uint32_t sf,
    uint32_t ldro,double threshold,RmLoraFrame* out,uint32_t capacity,RmLoraStats* stats){
    error.clear();
    try {
        if(!iq || !out || !stats || !capacity || capacity>4096 || count>16*1024*1024 ||
           sf<7 || sf>12 || ldro>1 || !std::isfinite(threshold) || threshold<3 || threshold>40)
            throw std::invalid_argument("Invalid native LoRa request");
        // Copy rather than alias float[] as complex<float>[] (strict aliasing).
        std::vector<radiomesh::Sample> samples; samples.reserve(count);
        for(uint64_t i=0;i<count;++i){
            if(!std::isfinite(iq[2*i]) || !std::isfinite(iq[2*i+1]))
                throw std::invalid_argument("Non-finite I/Q sample");
            samples.emplace_back(iq[2*i],iq[2*i+1]);
        }
        radiomesh::LoraDecodeStats s;
        const auto frames=radiomesh::decodeLoraCapture(samples,sf,ldro,threshold,&s);
        *stats={s.preambles,s.delimiters,s.timings,s.headers,s.crcFailures,s.accepted};
        if(frames.size()>capacity){error="Native frame output overflow";return -2;}
        for(std::size_t i=0;i<frames.size();++i){
            const auto& f=frames[i];auto& r=out[i];r={};
            r.size=uint32_t(f.payload.bytes.size());
            r.coding_rate=f.header.codingRate;r.inverted=f.inverted;
            r.preamble_symbols=f.preambleSymbols;
            // Sync symbols encode two nibbles, eight bins per nibble.
            r.sync_word=((f.sync.first.bin/8 & 15)<<4)|(f.sync.second.bin/8 & 15);
            r.data_start=f.timing.dataStart;r.carrier_bins=f.timing.carrierBins;
            r.timing_offset=f.sampleOffset;r.clock_error=f.clock.samplesPerSymbolError;
            std::copy(f.payload.bytes.begin(),f.payload.bytes.end(),r.payload);
        }
        return int32_t(frames.size());
    } catch(const std::exception& e){error=e.what();return -1;}
      catch(...){error="Unknown native LoRa error";return -1;}
}

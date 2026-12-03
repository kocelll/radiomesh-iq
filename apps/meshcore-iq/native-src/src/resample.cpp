#include "core.hpp"
#include <algorithm>
#include <cmath>
#include <numbers>
#include <stdexcept>
namespace radiomesh {
std::vector<Sample> resampleIq(std::span<const Sample> input,int inputRate,int outputRate){
    if(inputRate<1000 || inputRate>3000000 || outputRate<1000 || outputRate>3000000 || input.size()>32*1024*1024)throw std::invalid_argument("Invalid I/Q resampling parameters");
    if(inputRate==outputRate)return {input.begin(),input.end()};
    const double ratio=double(inputRate)/outputRate,cutoff=.48*std::min(1.,1./ratio);
    constexpr int phases=1024,half=32,length=65;std::vector<float> taps(phases*length);
    for(int phase=0;phase<phases;++phase){double fraction=double(phase)/phases,sum=0;for(int j=-half;j<=half;++j){double t=j-fraction;double h=std::abs(t)<1e-12?2*cutoff:std::sin(2*std::numbers::pi*cutoff*t)/(std::numbers::pi*t);h*=.42+.5*std::cos(std::numbers::pi*t/(half+1))+.08*std::cos(2*std::numbers::pi*t/(half+1));taps[phase*length+j+half]=float(h);sum+=h;}for(int j=0;j<length;++j)taps[phase*length+j]/=float(sum);}
    auto count=std::size_t(std::ceil(input.size()/ratio));if(count>32*1024*1024)throw std::invalid_argument("I/Q output too large");std::vector<Sample> out(count);
    for(std::size_t i=0;i<count;++i){double position=i*ratio;auto center=std::int64_t(position);int phase=std::clamp(int((position-center)*phases),0,phases-1);Sample sum{};for(int j=-half;j<=half;++j){auto at=center+j;if(at>=0 && std::size_t(at)<input.size())sum+=input[at]*taps[phase*length+j+half];}out[i]=sum;}return out;
}
}

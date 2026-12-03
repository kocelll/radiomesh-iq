#include "core.hpp"
#include <algorithm>
#include <cmath>
#include <cstring>
#include <fstream>
#include <filesystem>
#include <iterator>
#include <map>
#include <numbers>
#include <stdexcept>
#include <chrono>

namespace radiomesh {
Rtty::Rtty(int rate,double mark,double shift,double baud,bool reverse):rate_(rate),frame_(std::max(1,rate/1000)),baud_(baud),reverse_(reverse),markFilter_(rate,1,-mark,std::min(baud*1.2,shift*.4)),spaceFilter_(rate,1,-mark-shift,std::min(baud*1.2,shift*.4)){
    if(rate<8000 || !std::isfinite(baud) || baud<20 || baud>300 || shift<50 || shift>1000 || mark<100 || mark+shift>=rate*.5)throw std::invalid_argument("Invalid RTTY rate/mark/shift/baud");
}
std::string Rtty::feed(std::span<const Sample> input){
    auto before=text_.size();auto mark=markFilter_.feed(input),space=spaceFilter_.feed(input);
    for(std::size_t i=0;i<mark.size();++i){double m=std::norm(mark[i]),s=std::norm(space[i]),power=m+s;double value=power>1e-6?(m-s)/(power+1e-12):1.;if(reverse_)value=-value;sum_+=value;if(++count_==frame_){tick(sum_/count_);count_=0;sum_=0;}}
    return text_.substr(before);
}
void Rtty::tick(double metric){
    clock_+=double(frame_)/rate_;bool bit=metric>=0;
    if(next_<0){if(previous_ && !bit){next_=clock_+.5/baud_;bits_.clear();}}
    else if(clock_>=next_){
        if(bits_.empty()){if(bit)next_=-1;else{bits_.push_back(0);next_+=1/baud_;}}
        else if(bits_.size()<=5){bits_.push_back(bit);next_+=1/baud_;}
        else{if(bit){unsigned code=0;for(std::size_t i=1;i<bits_.size();++i)code|=bits_[i]<<(i-1);if(code==31)figures_=false;else if(code==27)figures_=true;else{
            static constexpr char letters[]="\x00" "E\nA SIU\rDRJNFCKTZLWHYPQOBG\x00" "MXV\x00";
            static constexpr char figures[]="\x00" "3\n- \a 7\r$4',!:(5\")2#6019?&\x00" "./;\x00";
            static_assert(sizeof(letters)==33 && sizeof(figures)==33);char character=(figures_?figures:letters)[code];if(character)text_+=character;
        }}else ++errors_;next_=-1;}
    }
    previous_=bit;
}
CaptureQueue::CaptureQueue(std::size_t bytes,std::size_t count):maxBytes_(bytes),maxCount_(count) {
    if(!bytes || !count) throw std::invalid_argument("Empty queue capacity");
}
bool CaptureQueue::push(Capture&& capture) {
    std::lock_guard lock(mutex_);
    auto n=capture.samples.size()*sizeof(Sample);
    if(closed_) return false;
    if(queue_.size()>=maxCount_ || n>maxBytes_-bytes_) { ++drops_;return false; }
    bytes_+=n;queue_.push_back(std::move(capture));ready_.notify_one();return true;
}
std::optional<Capture> CaptureQueue::pop() {
    std::unique_lock lock(mutex_);
    ready_.wait(lock,[this]{return closed_ || !queue_.empty();});
    if(queue_.empty()) return {};
    auto capture=std::move(queue_.front());queue_.pop_front();
    bytes_-=capture.samples.size()*sizeof(Sample);return capture;
}
std::optional<Capture> CaptureQueue::tryPop(){
    std::lock_guard lock(mutex_);if(queue_.empty())return {};
    auto capture=std::move(queue_.front());queue_.pop_front();bytes_-=capture.samples.size()*sizeof(Sample);return capture;
}
void CaptureQueue::close(){std::lock_guard lock(mutex_);closed_=true;ready_.notify_all();}
std::size_t CaptureQueue::bytes()const{std::lock_guard lock(mutex_);return bytes_;}
std::size_t CaptureQueue::size()const{std::lock_guard lock(mutex_);return queue_.size();}
std::uint64_t CaptureQueue::drops()const{std::lock_guard lock(mutex_);return drops_;}
ChannelFilter::ChannelFilter(int rate,int factor,double shift,double cutoff):rate_(rate),factor_(factor),step_(2*std::numbers::pi*shift/rate){
    if(rate<=0 || factor<1 || rate%factor || !std::isfinite(shift) || !std::isfinite(cutoff) || std::abs(shift)>=rate*.5 || cutoff<=0 || cutoff>=rate/(2.0*factor))throw std::invalid_argument("Invalid channel filter settings");
    constexpr int length=129;state_.resize(length);taps_.resize(length);double sum=0;
    for(int i=0;i<length;++i){int t=i-length/2;double h=t?std::sin(2*std::numbers::pi*cutoff*t/rate)/(std::numbers::pi*t):2*cutoff/rate;h*=.54-.46*std::cos(2*std::numbers::pi*i/(length-1));taps_[i]=float(h);sum+=h;}
    for(auto& tap:taps_)tap/=sum;
}
std::vector<Sample> ChannelFilter::feed(std::span<const Sample> input){
    std::vector<Sample> output;output.reserve(input.size()/factor_+1);
    for(auto sample:input){
        state_[cursor_]=sample*Sample(float(std::cos(phase_)),float(std::sin(phase_)));
        if(decimation_==0){Sample sum{};auto position=cursor_;for(auto tap:taps_){sum+=tap*state_[position];position=position?position-1:state_.size()-1;}output.push_back(sum);}
        cursor_=(cursor_+1)%state_.size();decimation_=(decimation_+1)%factor_;
        phase_=std::remainder(phase_+step_,2*std::numbers::pi);
    }
    return output;
}
StreamPipeline::StreamPipeline(int rate,int factor,double shift,double cutoff,float threshold,Tap tap):rate_(rate),factor_(factor),shift_(shift),cutoff_(cutoff),threshold_(threshold),tap_(std::move(tap)){
    ChannelFilter validate(rate,factor,shift,cutoff);EnergyGate gate(validate.outputRate(),threshold);
    if(validate.outputRate()<100 || validate.outputRate()%100)throw std::invalid_argument("Output sample rate must support exact 10 ms blocks");
    worker_=std::thread([this]{process();});
}
StreamPipeline::~StreamPipeline(){close();}
void StreamPipeline::close(){input_.close();if(worker_.joinable())worker_.join();}
bool StreamPipeline::push(Capture&& block){return input_.push(std::move(block));}
std::vector<Sample> StreamPipeline::takePreview(){std::lock_guard lock(previewMutex_);return std::move(preview_);}
void StreamPipeline::process(){
    ChannelFilter filter(rate_,factor_,shift_,cutoff_);EnergyGate gate(outputRate(),threshold_);
    std::vector<Sample> frame;const auto frameSize=std::size_t(outputRate()/100);frame.reserve(frameSize);
    std::uint64_t expected=0,number=0;double frameTime=0;
    auto emit=[&](std::vector<Sample>&& samples,double time){Capture capture;capture.number=++number;capture.rate=outputRate();capture.receivedAt=time+double(frameSize)/outputRate()-double(samples.size())/outputRate();capture.samples=std::move(samples);++detected;captures_.push(std::move(capture));};
    while(auto block=input_.pop()){
        auto start=std::chrono::steady_clock::now();
        if(block->number!=expected){++discontinuities;filter=ChannelFilter(rate_,factor_,shift_,cutoff_);gate=EnergyGate(outputRate(),threshold_);frame.clear();}
        expected=block->number+1;auto filtered=filter.feed(block->samples);processed+=block->samples.size();
        if(tap_)tap_(*block,filtered);
        for(std::size_t i=0;i<filtered.size();++i){if(frame.empty())frameTime=block->receivedAt+double(i)/outputRate();frame.push_back(filtered[i]);if(frame.size()==frameSize){if(auto capture=gate.feed(frame))emit(std::move(*capture),frameTime);frame.clear();}}
        {std::lock_guard lock(previewMutex_);if(filtered.size()>4096)filtered.erase(filtered.begin(),filtered.end()-4096);preview_=std::move(filtered);}
        processingMs=std::chrono::duration<double,std::milli>(std::chrono::steady_clock::now()-start).count();
    }
    if(auto capture=gate.finish())emit(std::move(*capture),frameTime);
    captures_.close();
}
EnergyGate::EnergyGate(int rate,float threshold):threshold_(threshold) {
    if(rate<=0 || !std::isfinite(threshold) || threshold<0)throw std::invalid_argument("Invalid gate settings");
}
std::optional<std::vector<Sample>> EnergyGate::feed(std::span<const Sample> block) {
    if(block.empty())return {};
    double sum=0;for(auto sample:block)sum+=std::norm(sample);
    power_=10*std::log10(sum/block.size()+1e-20);
    if(!initialized_){noise_=power_;initialized_=true;}
    ++warm_;bool active=power_>noise_+threshold_ && warm_>15;
    if(capture_.empty() && !active)noise_=std::min(power_,noise_+.015f);
    if(active && capture_.empty()) {
        for(const auto& pre:pre_)capture_.insert(capture_.end(),pre.begin(),pre.end());
        parts_=0;
    }
    std::optional<std::vector<Sample>> result;
    if(!capture_.empty()) {
        capture_.insert(capture_.end(),block.begin(),block.end());++parts_;
        quiet_=active?0:quiet_+1;
        if(quiet_>=15 || parts_>=800 || capture_.size()>=24*1024*1024/sizeof(Sample))result=finish();
    }
    pre_.emplace_back(block.begin(),block.end());if(pre_.size()>12)pre_.pop_front();
    return result;
}
std::optional<std::vector<Sample>> EnergyGate::finish(){
    if(capture_.empty())return {};
    auto result=std::move(capture_);capture_.clear();quiet_=parts_=0;return result;
}
std::vector<Sample> fft(std::span<const Sample> input) {
    auto n=input.size();if(!n || (n&(n-1)))throw std::invalid_argument("FFT size must be a power of two");
    std::vector<Sample> output(input.begin(),input.end());
    for(std::size_t i=1,j=0;i<n;++i){auto bit=n>>1;for(;j&bit;bit>>=1)j^=bit;j^=bit;if(i<j)std::swap(output[i],output[j]);}
    for(std::size_t length=2;length<=n;length<<=1){
        auto angle=-2*std::numbers::pi/length;Sample step(std::cos(angle),std::sin(angle));
        for(std::size_t start=0;start<n;start+=length){Sample weight(1,0);
            for(std::size_t j=0;j<length/2;++j){auto a=output[start+j],b=weight*output[start+j+length/2];
                output[start+j]=a+b;output[start+j+length/2]=a-b;weight*=step;}
        }
        if(length==n)break;
    }
    return output;
}
std::vector<float> spectrumDb(std::span<const Sample> input) {
    std::vector<Sample> window(input.begin(),input.end());double sum=0;
    for(std::size_t i=0;i<window.size();++i){double w=.5-.5*std::cos(2*std::numbers::pi*i/window.size());window[i]*=w;sum+=w;}
    auto output=fft(window);std::vector<float> db(output.size());
    for(std::size_t i=0;i<output.size();++i)db[i]=10*std::log10(std::norm(output[(i+output.size()/2)%output.size()])/(sum*sum)+1e-20);
    return db;
}
static unsigned u16(const unsigned char* p){return p[0]|unsigned(p[1])<<8;}
static std::uint32_t u32(const unsigned char* p){return p[0]|std::uint32_t(p[1])<<8|std::uint32_t(p[2])<<16|std::uint32_t(p[3])<<24;}
Wav readWav(const std::string& filename,bool iq) {
    std::u8string utf8(filename.begin(),filename.end());
    std::ifstream file(std::filesystem::path(utf8),std::ios::binary);if(!file)throw std::runtime_error("Cannot open WAV");
    std::vector<unsigned char> bytes((std::istreambuf_iterator<char>(file)),{});
    if(bytes.size()<12 || std::memcmp(bytes.data(),"RIFF",4) || std::memcmp(bytes.data()+8,"WAVE",4))throw std::runtime_error("Invalid RIFF/WAVE");
    Wav result;std::size_t dataStart=0,dataLength=0;unsigned bits=0,format=0,alignment=0;
    for(std::size_t pos=12;pos+8<=bytes.size();) {
        auto size=u32(bytes.data()+pos+4);auto start=pos+8;
        if(size>bytes.size()-start)throw std::runtime_error("Truncated WAV chunk");
        if(!std::memcmp(bytes.data()+pos,"fmt ",4) && size>=16){format=u16(bytes.data()+start);result.channels=u16(bytes.data()+start+2);result.rate=u32(bytes.data()+start+4);alignment=u16(bytes.data()+start+12);bits=u16(bytes.data()+start+14);}
        if(!std::memcmp(bytes.data()+pos,"data",4)){dataStart=start;dataLength=size;}
        pos=start+size+(size&1);
    }
    if(format!=1 || bits!=16 || result.rate<=0 || result.channels<1 || result.channels>2 || alignment!=unsigned(result.channels*2) || !dataStart || dataLength%alignment || (iq && result.channels!=2))throw std::runtime_error("Expected PCM16 WAV, stereo for I/Q");
    for(auto pos=dataStart;pos<dataStart+dataLength;pos+=alignment){
        auto left=std::int16_t(u16(bytes.data()+pos));auto right=iq?std::int16_t(u16(bytes.data()+pos+2)):0;
        result.samples.emplace_back(left/32768.f,right/32768.f);
    }
    return result;
}
static const std::map<std::string,std::string> morse={
    {".-","A"},{"-...","B"},{"-.-.","C"},{"-..","D"},{".","E"},{"..-.","F"},{"--.","G"},{"....","H"},{"..","I"},{".---","J"},{"-.-","K"},{".-..","L"},{"--","M"},{"-.","N"},{"---","O"},{".--.","P"},{"--.-","Q"},{".-.","R"},{"...","S"},{"-","T"},{"..-","U"},{"...-","V"},{".--","W"},{"-..-","X"},{"-.--","Y"},{"--..","Z"},
    {"-----","0"},{".----","1"},{"..---","2"},{"...--","3"},{"....-","4"},{".....","5"},{"-....","6"},{"--...","7"},{"---..","8"},{"----.","9"},{".-.-.-","."},{"--..--",","},{"..--..","?"},{"-..-.","/"},{"-....-","-"}};
Morse::Morse(int rate,double frequency,double wpm,bool automatic):rate_(rate),frequency_(frequency),unit_(1.2/wpm),automatic_(automatic){
    if(rate<1000 || !std::isfinite(frequency) || !std::isfinite(wpm) || frequency<=0 || frequency>=rate/2. || wpm<5 || wpm>60)throw std::invalid_argument("Invalid CW settings");
}
std::string Morse::feed(std::span<const Sample> input){
    auto before=text_.size();const double omega=2*std::numbers::pi*frequency_/rate_;float alpha=1-std::exp(-2*std::numbers::pi*100/rate_);
    for(auto sample:input){Sample mixed=sample*Sample(std::cos(phase_),-std::sin(phase_));phase_=std::fmod(phase_+omega,2*std::numbers::pi);
        filtered_+=alpha*(mixed-filtered_);sum_+=std::abs(filtered_);
        if(++count_>=rate_/200){tick(sum_/count_,double(count_)/rate_);count_=0;sum_=0;}
    }
    return text_.substr(before);
}
void Morse::commit(){if(!symbols_.empty()){auto found=morse.find(symbols_);text_+=found==morse.end()?"?":found->second;symbols_.clear();}}
void Morse::tick(double value,double dt){
    history_.push_back(value);if(history_.size()>400)history_.pop_front();
    std::vector<double> sorted(history_.begin(),history_.end());std::sort(sorted.begin(),sorted.end());
    auto threshold=std::max({.002,sorted[std::size_t((sorted.size()-1)*.15)]*2.5,sorted.back()*.30});bool active=value>threshold;
    if(active==active_)duration_+=dt;
    else{
        if(active_){auto length=duration_;if(length>=.012){
            if(automatic_){auto candidate=length>unit_*1.8?length/3:length;if(marks_.empty())unit_=candidate;
                marks_.push_back(length);if(marks_.size()>20)marks_.pop_front();auto shortest=*std::min_element(marks_.begin(),marks_.end());
                if(shortest<unit_*1.8)candidate=shortest;
                unit_=std::clamp(.5*unit_+.5*candidate,1.2/60,1.2/5);}
            symbols_+=length>unit_*1.9?'-':'.';}
            characterDone_=wordDone_=false;
        }
        active_=active;duration_=dt;
    }
    if(!active_){if(duration_>unit_*2.2 && !characterDone_){commit();characterDone_=true;}
        if(duration_>unit_*5.5 && !wordDone_){if(!text_.empty() && text_.back()!=' ')text_+=' ';wordDone_=true;}}
}
std::string Morse::finish(){std::vector<Sample> silence(rate_*std::max(1.,unit_*8));feed(silence);commit();while(!text_.empty() && text_.back()==' ')text_.pop_back();return text_;}
}

#pragma once
#include <complex>
#include <condition_variable>
#include <cstddef>
#include <cstdint>
#include <deque>
#include <mutex>
#include <optional>
#include <span>
#include <string>
#include <vector>
#include <atomic>
#include <thread>
#include <functional>

namespace radiomesh {
using Sample = std::complex<float>;
struct Capture {
    std::uint64_t number{};
    int rate{};
    double receivedAt{};
    std::vector<Sample> samples;
};
class CaptureQueue {
public:
    explicit CaptureQueue(std::size_t maxBytes=128*1024*1024, std::size_t maxCount=64);
    bool push(Capture&& capture);
    std::optional<Capture> pop();
    std::optional<Capture> tryPop();
    void close();
    std::size_t bytes() const;
    std::size_t size() const;
    std::uint64_t drops() const;
private:
    mutable std::mutex mutex_;
    std::condition_variable ready_;
    std::deque<Capture> queue_;
    std::size_t bytes_{}, maxBytes_, maxCount_;
    std::uint64_t drops_{};
    bool closed_{};
};
class ChannelFilter {
public:
    ChannelFilter(int rate,int factor,double shiftHz,double cutoffHz);
    std::vector<Sample> feed(std::span<const Sample> input);
    int outputRate()const{return rate_/factor_;}
private:
    int rate_,factor_,decimation_{};
    std::size_t cursor_{};
    double phase_{},step_;
    std::vector<float> taps_;
    std::vector<Sample> state_;
};
class StreamPipeline {
public:
    using Tap=std::function<void(const Capture&,std::span<const Sample>)>;
    StreamPipeline(int rate,int factor,double shiftHz,double cutoffHz,float thresholdDb,Tap tap={});
    ~StreamPipeline();
    bool push(Capture&& block);
    void close();
    std::optional<Capture> takeCapture(){return captures_.tryPop();}
    std::vector<Sample> takePreview();
    std::size_t pending()const{return input_.size();}
    std::uint64_t inputDrops()const{return input_.drops();}
    std::uint64_t captureDrops()const{return captures_.drops();}
    std::atomic<std::uint64_t> processed{0},detected{0},discontinuities{0};
    std::atomic<double> processingMs{0};
    int outputRate()const{return rate_/factor_;}
private:
    void process();
    int rate_,factor_;
    double shift_,cutoff_;
    float threshold_;
    CaptureQueue input_{32*1024*1024,128},captures_{32*1024*1024,8};
    std::mutex previewMutex_;
    std::vector<Sample> preview_;
    Tap tap_;
    std::thread worker_;
};
class EnergyGate {
public:
    explicit EnergyGate(int rate, float thresholdDb=4);
    std::optional<std::vector<Sample>> feed(std::span<const Sample> block);
    std::optional<std::vector<Sample>> finish();
    float powerDb() const { return power_; }
private:
    std::deque<std::vector<Sample>> pre_;
    std::vector<Sample> capture_;
    float threshold_,noise_{},power_{};
    bool initialized_{};
    int quiet_{},warm_{},parts_{};
};
std::vector<Sample> fft(std::span<const Sample> input);
std::vector<float> spectrumDb(std::span<const Sample> input);
std::vector<Sample> resampleIq(std::span<const Sample> input,int inputRate,int outputRate);
struct Wav {
    int rate{},channels{};
    std::vector<Sample> samples;
};
Wav readWav(const std::string& filename, bool iq);
class Morse {
public:
    Morse(int rate, double frequency=700, double wpm=20, bool automatic=true);
    std::string feed(std::span<const Sample> input);
    std::string finish();
    double wpm() const { return 1.2/unit_; }
private:
    void tick(double value,double dt);
    void commit();
    int rate_,count_{};
    double frequency_,phase_{},unit_,duration_{},sum_{};
    Sample filtered_{};
    bool automatic_,active_{},characterDone_{},wordDone_{};
    std::deque<double> history_,marks_;
    std::string symbols_,text_;
};
class Rtty {
public:
    Rtty(int rate,double mark=2125,double shift=170,double baud=45.45,bool reverse=false);
    std::string feed(std::span<const Sample> input);
    std::string finish()const{return text_;}
    unsigned errors()const{return errors_;}
private:
    void tick(double metric);
    int rate_,frame_,count_{};
    double baud_,sum_{},clock_{},next_=-1;
    bool reverse_,previous_=true,figures_=false;
    unsigned errors_{};
    std::vector<int> bits_;
    std::string text_;
    ChannelFilter markFilter_,spaceFilter_;
};
}

#pragma once
#include <stdint.h>
#if defined(_WIN32)
#define RM_EXPORT __declspec(dllexport)
#else
#define RM_EXPORT __attribute__((visibility("default")))
#endif
#ifdef __cplusplus
extern "C" {
#endif
// Versioned C ABI: no C++ allocations or exceptions cross this boundary.
typedef struct {
    uint32_t size, coding_rate, sync_word, inverted;
    uint32_t preamble_symbols, reserved;
    uint64_t data_start;
    double carrier_bins, timing_offset, clock_error;
    uint8_t payload[256];
} RmLoraFrame;
typedef struct {
    uint64_t preambles, delimiters, timings, headers, crc_failures, accepted;
} RmLoraStats;
RM_EXPORT uint32_t rm_lora_abi_version(void);
// Input is interleaved float32 I/Q at Fs=BW. All results have valid PHY CRC.
// Negative result means an error; -2 means output overflow (never truncate).
RM_EXPORT int32_t rm_lora_decode(const float* iq, uint64_t count, uint32_t sf,
    uint32_t ldro, double threshold_db, RmLoraFrame* out, uint32_t capacity,
    RmLoraStats* stats);
RM_EXPORT const char* rm_lora_last_error(void);
#ifdef __cplusplus
}
#endif

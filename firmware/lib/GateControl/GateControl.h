// Arduino-free helpers for the mask-driven gate controller.
#pragma once
#include <stdint.h>

// Parses "G<n>" (optional trailing '\r'), 0 <= n < 2^numGates. Bit g-1 = gate g open.
bool parseGateMask(const char* line, uint8_t numGates, uint8_t& mask);

// Host-silence watchdog. Expired until first fed; wrap-safe for uint32_t millis.
class Watchdog {
public:
    explicit Watchdog(uint32_t timeoutMs) : timeoutMs_(timeoutMs) {}
    void feed(uint32_t now) { last_ = now; fed_ = true; }
    bool expired(uint32_t now) const { return !fed_ || (uint32_t)(now - last_) >= timeoutMs_; }

private:
    uint32_t timeoutMs_;
    uint32_t last_ = 0;
    bool fed_ = false;
};

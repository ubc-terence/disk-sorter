// Arduino-free helpers for the mask-driven gate controller.
#pragma once
#include <stdint.h>

// Parses "G<n>" (optional trailing '\r'), 0 <= n < 2^numGates. Bit g-1 = gate g open.
bool parseGateMask(const char* line, uint8_t numGates, uint8_t& mask);

// Parses "A<g> <rest> <divert>" (single spaces, optional trailing '\r'): set gate g's
// angles, each 0..180 degrees. gate is returned 0-based.
bool parseAngles(const char* line, uint8_t numGates, uint8_t& gate, int& rest, int& divert);

// Parses "M<g>R" (show rest) or "M<g>D" (show divert), optional trailing '\r'.
// gate is returned 0-based.
bool parsePose(const char* line, uint8_t numGates, uint8_t& gate, bool& divert);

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

// Assembles serial bytes into lines. A line longer than MAX_LEN characters is discarded
// whole (never dispatched truncated): feed() returns TOO_LONG at its newline.
class LineReader {
public:
    static const int MAX_LEN = 63;
    enum Result { NONE, LINE, TOO_LONG };

    // On LINE, line() holds the text without '\n' or a trailing '\r'. Empty lines -> NONE.
    Result feed(char c);
    const char* line() const { return buf_; }

private:
    char buf_[MAX_LEN + 1] = {0};
    int len_ = 0;
    bool overflow_ = false;
};

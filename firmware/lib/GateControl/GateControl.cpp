#include "GateControl.h"

bool parseGateMask(const char* line, uint8_t numGates, uint8_t& mask) {
    if (!line || line[0] != 'G' || numGates == 0 || numGates > 8) return false;
    const char* p = line + 1;
    if (*p < '0' || *p > '9') return false;
    uint32_t v = 0;
    while (*p >= '0' && *p <= '9') {
        v = v * 10 + (uint32_t)(*p - '0');
        if (v > 255) return false;
        p++;
    }
    if (*p == '\r') p++;
    if (*p != '\0') return false;
    if (v >= (1u << numGates)) return false;
    mask = (uint8_t)v;
    return true;
}

// Reads 1-3 decimal digits at p into v; returns the position after them, or nullptr.
static const char* readNumber(const char* p, int& v) {
    int n = 0;
    v = 0;
    while (*p >= '0' && *p <= '9') {
        if (++n > 3) return nullptr;
        v = v * 10 + (*p - '0');
        p++;
    }
    return n ? p : nullptr;
}

static bool atEnd(const char* p) {
    if (*p == '\r') p++;
    return *p == '\0';
}

static const char* readGate(const char* p, uint8_t numGates, uint8_t& gate) {
    int g;
    p = readNumber(p, g);
    if (!p || g < 1 || g > numGates) return nullptr;
    gate = (uint8_t)(g - 1);
    return p;
}

bool parseAngles(const char* line, uint8_t numGates, uint8_t& gate, int& rest, int& divert) {
    if (!line || line[0] != 'A') return false;
    uint8_t g;
    int r, d;
    const char* p = readGate(line + 1, numGates, g);
    if (!p || *p++ != ' ') return false;
    p = readNumber(p, r);
    if (!p || *p++ != ' ') return false;
    p = readNumber(p, d);
    if (!p || !atEnd(p) || r > 180 || d > 180) return false;
    gate = g;
    rest = r;
    divert = d;
    return true;
}

bool parsePose(const char* line, uint8_t numGates, uint8_t& gate, bool& divert) {
    if (!line || line[0] != 'M') return false;
    uint8_t g;
    const char* p = readGate(line + 1, numGates, g);
    if (!p || (*p != 'R' && *p != 'D') || !atEnd(p + 1)) return false;
    gate = g;
    divert = *p == 'D';
    return true;
}

LineReader::Result LineReader::feed(char c) {
    if (c != '\n') {
        if (len_ < MAX_LEN) {
            buf_[len_++] = c;
        } else {
            overflow_ = true;
        }
        return NONE;
    }
    bool tooLong = overflow_;
    int n = len_;
    len_ = 0;
    overflow_ = false;
    if (tooLong) {
        buf_[0] = '\0';
        return TOO_LONG;
    }
    if (n && buf_[n - 1] == '\r') n--;
    buf_[n] = '\0';
    return n ? LINE : NONE;
}

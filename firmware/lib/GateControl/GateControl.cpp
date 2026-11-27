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

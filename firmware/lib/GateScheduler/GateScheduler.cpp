#include "GateScheduler.h"

#include <stdlib.h>

bool parseSortCommand(const char* line, SortCommand& out) {
    if (!line || line[0] != 'C') return false;
    char* end;
    long cls = strtol(line + 1, &end, 10);
    if (end == line + 1 || cls < 0 || cls > 99) return false;
    out.cls = (int)cls;
    out.hasSpeed = false;
    out.speedMmS = 0;
    while (*end == ' ') end++;
    if (*end == '\0' || *end == '\r') return true;
    char* speedEnd;
    float speed = strtof(end, &speedEnd);
    if (speedEnd == end) return false;
    while (*speedEnd == ' ' || *speedEnd == '\r') speedEnd++;
    if (*speedEnd != '\0') return false;
    out.speedMmS = speed;
    out.hasSpeed = true;
    return true;
}

Window gateWindow(uint32_t now, const SortCommand& cmd, const GateTiming& gate,
                  const TimingParams& p) {
    bool useSpeed = cmd.hasSpeed && cmd.speedMmS >= p.minSpeedMmS;
    // Time for the disk's centre to travel from the trigger line to the gate.
    uint32_t travel = useSpeed ? (uint32_t)(gate.distanceMm / cmd.speedMmS * 1000.0f + 0.5f)
                               : gate.defaultTravelMs;
    uint32_t pass = useSpeed ? (uint32_t)(p.diskDiameterMm / cmd.speedMmS * 1000.0f + 0.5f)
                             : p.defaultPassMs;
    travel = travel > p.latencyMs ? travel - p.latencyMs : 0;
    uint32_t arrive = now + travel;                // disk centre at the gate
    Window w;
    w.openAt = arrive - pass / 2 - p.leadMs;
    if (!timeReached(w.openAt, now)) w.openAt = now;   // already late: open at once
    w.closeAt = arrive + pass / 2 + p.holdMs;
    return w;
}

bool GateQueue::add(const Window& w) {
    if (count_ >= kCapacity) return false;
    windows_[count_++] = w;
    return true;
}

bool GateQueue::isOpen(uint32_t now) {
    bool open = false;
    size_t keep = 0;
    for (size_t i = 0; i < count_; i++) {
        const Window& w = windows_[i];
        if (timeReached(now, w.closeAt)) continue;            // finished: drop
        if (timeReached(now, w.openAt)) open = true;
        windows_[keep++] = w;
    }
    count_ = keep;
    return open;
}

// Hardware-free sorting logic: parse host lines and decide when each gate is open.
// Kept free of Arduino headers so it can be unit-tested natively.
#pragma once
#include <stdint.h>
#include <stddef.h>

// One line from the host: "C<class>" or "C<class> <speed_mm_s>".
struct SortCommand {
    int cls;          // 0 = unknown, 1..N = taught classes
    float speedMmS;   // valid only if hasSpeed
    bool hasSpeed;
};

// Returns false for anything that isn't a well-formed C command.
bool parseSortCommand(const char* line, SortCommand& out);

struct GateTiming {
    float distanceMm;        // trigger line (in the camera image) -> gate, along the belt
    uint32_t defaultTravelMs;  // used when the host couldn't measure the speed
};

struct TimingParams {
    float diskDiameterMm;    // disk length along the belt
    uint32_t latencyMs;      // camera + processing + USB delay, subtracted from travel
    uint32_t leadMs;         // open this long before the disk's leading edge arrives
    uint32_t holdMs;         // stay open this long after its trailing edge passes
    uint32_t defaultPassMs;  // time a disk takes to pass, when speed is unknown
    float minSpeedMmS;       // slower readings are treated as "speed unknown"
};

struct Window {
    uint32_t openAt;   // millis()
    uint32_t closeAt;
};

// When the gate must be open for a disk that crossed the trigger line at `now`.
Window gateWindow(uint32_t now, const SortCommand& cmd, const GateTiming& gate,
                  const TimingParams& p);

// True if time a is at or after time b, correct across millis() wrap-around.
inline bool timeReached(uint32_t a, uint32_t b) { return (int32_t)(a - b) >= 0; }

// Pending open windows for one gate. Overlapping windows (disks close together)
// simply keep the gate open across both.
class GateQueue {
public:
    static const size_t kCapacity = 16;
    bool add(const Window& w);         // false if full
    bool isOpen(uint32_t now);         // also drops windows that have closed
    size_t size() const { return count_; }
private:
    Window windows_[kCapacity];
    size_t count_ = 0;
};

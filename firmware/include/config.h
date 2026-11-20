// Physical layout of the sorter. Measure and edit these, then re-flash.
#pragma once
#include <stdint.h>

// ---- Servos ---------------------------------------------------------------
// GPIO 3 and 4 on the ESP32-C3 Super Mini: not strapping pins (2, 8, 9), not
// USB (18, 19), not the onboard LED (8).
static const int NUM_GATES = 2;
static const int SERVO_PINS[NUM_GATES] = {3, 4};
static const int REST_ANGLE[NUM_GATES] = {0, 0};      // gate closed: disk passes by
static const int DIVERT_ANGLE[NUM_GATES] = {60, 60};  // gate across the belt
static const int SERVO_MIN_US = 500;    // pulse width at 0 degrees (SG90-style)
static const int SERVO_MAX_US = 2400;   // pulse width at 180 degrees

// ---- Class -> gate ----------------------------------------------------------
// Index = class number from the host: 0 unknown, 1 yellow, 2 purple, 3 blue
// (the order of `classes` in config.toml). -1 = no gate, the disk runs to the
// end of the belt. With two gates and three colours, one colour and the
// unknowns share the end bin.
static const int CLASS_TO_GATE[] = {-1, 0, 1, -1};
static const int NUM_CLASSES = sizeof(CLASS_TO_GATE) / sizeof(CLASS_TO_GATE[0]);

// ---- Timing -----------------------------------------------------------------
// Distance along the belt from the trigger line (the yellow line in the preview)
// to each gate's pivot, in mm. With speed reported by the host, travel time is
// distance / speed. If the host can't measure speed, DEFAULT_TRAVEL_MS is used.
static const float GATE_DISTANCE_MM[NUM_GATES] = {150.0f, 250.0f};
static const uint32_t DEFAULT_TRAVEL_MS[NUM_GATES] = {1500, 2500};

static const float DISK_DIAMETER_MM = 24.3f;
static const uint32_t LATENCY_MS = 80;       // camera exposure + processing + USB
static const uint32_t LEAD_MS = 150;         // servo needs ~100-150 ms to swing 60 degrees
static const uint32_t HOLD_MS = 100;         // keep open after the disk has passed
static const uint32_t DEFAULT_PASS_MS = 400; // disk transit time when speed is unknown
static const float MIN_SPEED_MM_S = 5.0f;    // slower readings are not trusted

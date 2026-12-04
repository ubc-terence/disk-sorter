// Physical layout of the sorter. Measure and edit these, then re-flash.
// REST_ANGLE / DIVERT_ANGLE are only boot defaults: the host sends the angles from
// config.toml ([gates] rest_deg / divert_deg) when it connects.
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

// ---- Watchdog ---------------------------------------------------------------
// The host sends G<mask> on change and every 200 ms. If nothing arrives for this
// long, all gates close.
static const uint32_t WATCHDOG_MS = 500;

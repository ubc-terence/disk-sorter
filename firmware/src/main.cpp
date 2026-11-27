// Disk sorter gate controller for the ESP32-C3 Super Mini.
//
// The host decides when each gate is open. Host -> board:
//   G<mask>      bit g-1 = gate g open, e.g. "G3" opens gates 1 and 2. Sent on
//                change and every 200 ms as a heartbeat. Replies "ACK G<mask>"
//                only when the mask changes.
// Also:
//   PING         replies PONG
//   T<gate>      swing gate 1..NUM_GATES for 1 s (wiring / angle check),
//                regardless of mask and watchdog
//   ?            print pins, angles and watchdog
// If no G line arrives for WATCHDOG_MS, all gates close ("watchdog: gates closed").
// A line longer than 63 characters is discarded and answered "ERR line too long".
#include <Arduino.h>

#include "GateControl.h"
#include "config.h"

static Watchdog watchdog(WATCHDOG_MS);
static uint8_t hostMask = 0;
static uint32_t testUntil[NUM_GATES];
static bool testActive[NUM_GATES];
static bool gateOpen[NUM_GATES];

static const uint32_t SERVO_HZ = 50;
static const uint8_t SERVO_BITS = 14;

static void writeAngle(int gate, int angle) {
    uint32_t us = SERVO_MIN_US + (uint32_t)(SERVO_MAX_US - SERVO_MIN_US) * angle / 180;
    uint32_t duty = us * ((1u << SERVO_BITS) - 1) / (1000000u / SERVO_HZ);
    ledcWrite(SERVO_PINS[gate], duty);
}

static void printConfig() {
    for (int g = 0; g < NUM_GATES; g++) {
        Serial.printf("gate %d: pin %d, rest %d, divert %d\n", g + 1, SERVO_PINS[g],
                      REST_ANGLE[g], DIVERT_ANGLE[g]);
    }
    Serial.printf("watchdog: %lu ms\n", (unsigned long)WATCHDOG_MS);
}

static void handleLine(const char* line) {
    uint32_t now = millis();
    if (strcmp(line, "PING") == 0) {
        Serial.println("PONG");
        return;
    }
    if (strcmp(line, "?") == 0) {
        printConfig();
        return;
    }
    if (line[0] == 'T') {
        int g = atoi(line + 1) - 1;
        if (g < 0 || g >= NUM_GATES) {
            Serial.printf("ERR no gate %s\n", line + 1);
            return;
        }
        testUntil[g] = now + 1000;
        testActive[g] = true;
        Serial.printf("ACK test gate %d\n", g + 1);
        return;
    }
    uint8_t mask;
    if (parseGateMask(line, NUM_GATES, mask)) {
        watchdog.feed(now);
        if (mask != hostMask) {
            hostMask = mask;
            Serial.printf("ACK G%u\n", (unsigned)mask);
        }
        return;
    }
    Serial.printf("ERR bad command '%s'\n", line);
}

void setup() {
    Serial.begin(115200);
    for (int g = 0; g < NUM_GATES; g++) {
        ledcAttach(SERVO_PINS[g], SERVO_HZ, SERVO_BITS);
        writeAngle(g, REST_ANGLE[g]);
        gateOpen[g] = false;
        testActive[g] = false;
    }
    Serial.println("disk sorter gate controller ready");
}

void loop() {
    static LineReader reader;
    while (Serial.available()) {
        switch (reader.feed((char)Serial.read())) {
            case LineReader::LINE:
                handleLine(reader.line());
                break;
            case LineReader::TOO_LONG:
                Serial.println("ERR line too long");   // dropped whole, never truncated
                break;
            case LineReader::NONE:
                break;
        }
    }
    uint32_t now = millis();
    if (hostMask && watchdog.expired(now)) {
        hostMask = 0;
        Serial.println("watchdog: gates closed");
    }
    for (int g = 0; g < NUM_GATES; g++) {
        if (testActive[g] && (int32_t)(now - testUntil[g]) >= 0) testActive[g] = false;
        bool open = ((hostMask >> g) & 1) || testActive[g];
        if (open != gateOpen[g]) {
            writeAngle(g, open ? DIVERT_ANGLE[g] : REST_ANGLE[g]);
            gateOpen[g] = open;
        }
    }
}

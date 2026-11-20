// Disk sorter gate controller for the ESP32-C3 Super Mini.
//
// Host -> board, one line per disk as it crosses the camera's trigger line:
//   C<class> <speed_mm_s>    e.g. "C2 48.5"
//   C<class>                 speed unknown: DEFAULT_TRAVEL_MS is used
// Also:
//   PING                     replies PONG
//   T<gate>                  swing gate 1..NUM_GATES for 1 s (wiring / angle check)
//   ?                        print the configuration
// Board -> host: one ACK or ERR line per command.
#include <Arduino.h>

#include "GateScheduler.h"
#include "config.h"

static const TimingParams TIMING = {DISK_DIAMETER_MM, LATENCY_MS, LEAD_MS, HOLD_MS,
                                    DEFAULT_PASS_MS, MIN_SPEED_MM_S};
static GateQueue queues[NUM_GATES];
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
        Serial.printf("gate %d: pin %d, rest %d, divert %d, %.0f mm, default %lu ms\n",
                      g + 1, SERVO_PINS[g], REST_ANGLE[g], DIVERT_ANGLE[g],
                      GATE_DISTANCE_MM[g], (unsigned long)DEFAULT_TRAVEL_MS[g]);
    }
    for (int c = 0; c < NUM_CLASSES; c++) {
        Serial.printf("class %d -> %s%d\n", c, CLASS_TO_GATE[c] < 0 ? "pass-through " : "gate ",
                      CLASS_TO_GATE[c] + 1);
    }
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
        queues[g].add({now, now + 1000});
        Serial.printf("ACK test gate %d\n", g + 1);
        return;
    }
    SortCommand cmd;
    if (!parseSortCommand(line, cmd)) {
        Serial.printf("ERR bad command '%s'\n", line);
        return;
    }
    if (cmd.cls >= NUM_CLASSES) {
        Serial.printf("ERR class %d not in CLASS_TO_GATE\n", cmd.cls);
        return;
    }
    int g = CLASS_TO_GATE[cmd.cls];
    if (g < 0) {
        Serial.printf("ACK C%d pass-through\n", cmd.cls);
        return;
    }
    Window w = gateWindow(now, cmd, {GATE_DISTANCE_MM[g], DEFAULT_TRAVEL_MS[g]}, TIMING);
    if (!queues[g].add(w)) {
        Serial.printf("ERR gate %d queue full, C%d dropped\n", g + 1, cmd.cls);
        return;
    }
    Serial.printf("ACK C%d gate %d open in %lu ms for %lu ms%s\n", cmd.cls, g + 1,
                  (unsigned long)(w.openAt - now), (unsigned long)(w.closeAt - w.openAt),
                  cmd.hasSpeed && cmd.speedMmS >= MIN_SPEED_MM_S ? "" : " (default timing)");
}

void setup() {
    Serial.begin(115200);
    for (int g = 0; g < NUM_GATES; g++) {
        ledcAttach(SERVO_PINS[g], SERVO_HZ, SERVO_BITS);
        writeAngle(g, REST_ANGLE[g]);
        gateOpen[g] = false;
    }
    Serial.println("disk sorter gate controller ready");
}

void loop() {
    static char buf[64];
    static size_t len = 0;
    while (Serial.available()) {
        char c = Serial.read();
        if (c == '\n') {
            buf[len] = '\0';
            if (len && buf[len - 1] == '\r') buf[--len] = '\0';
            if (len) handleLine(buf);
            len = 0;
        } else if (len < sizeof(buf) - 1) {
            buf[len++] = c;
        }
    }
    uint32_t now = millis();
    for (int g = 0; g < NUM_GATES; g++) {
        bool open = queues[g].isOpen(now);
        if (open != gateOpen[g]) {
            writeAngle(g, open ? DIVERT_ANGLE[g] : REST_ANGLE[g]);
            gateOpen[g] = open;
        }
    }
}

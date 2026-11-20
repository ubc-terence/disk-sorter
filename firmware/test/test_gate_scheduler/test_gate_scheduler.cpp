#include <unity.h>

#include "GateScheduler.h"

static const TimingParams P = {24.3f, 80, 150, 100, 400, 5.0f};
static const GateTiming GATE = {150.0f, 1500};

void setUp() {}
void tearDown() {}

void test_parse_with_and_without_speed() {
    SortCommand c;
    TEST_ASSERT_TRUE(parseSortCommand("C2 48.5", c));
    TEST_ASSERT_EQUAL(2, c.cls);
    TEST_ASSERT_TRUE(c.hasSpeed);
    TEST_ASSERT_FLOAT_WITHIN(0.01f, 48.5f, c.speedMmS);
    TEST_ASSERT_TRUE(parseSortCommand("C0", c));
    TEST_ASSERT_EQUAL(0, c.cls);
    TEST_ASSERT_FALSE(c.hasSpeed);
    TEST_ASSERT_TRUE(parseSortCommand("C3 50\r", c));
}

void test_parse_rejects_garbage() {
    SortCommand c;
    TEST_ASSERT_FALSE(parseSortCommand("", c));
    TEST_ASSERT_FALSE(parseSortCommand("X1", c));
    TEST_ASSERT_FALSE(parseSortCommand("C", c));
    TEST_ASSERT_FALSE(parseSortCommand("C1 fast", c));
    TEST_ASSERT_FALSE(parseSortCommand("C1 50 60", c));
}

void test_window_uses_measured_speed() {
    // 150 mm at 50 mm/s = 3000 ms, minus 80 latency -> centre arrives at 2920.
    // Disk passes in 24.3/50 = 486 ms, so open 243 + 150 lead early.
    Window w = gateWindow(1000, {1, 50.0f, true}, GATE, P);
    TEST_ASSERT_EQUAL_UINT32(1000 + 2920 - 243 - 150, w.openAt);
    TEST_ASSERT_EQUAL_UINT32(1000 + 2920 + 243 + 100, w.closeAt);
}

void test_window_falls_back_to_default_travel() {
    Window w = gateWindow(0, {1, 0, false}, GATE, P);
    TEST_ASSERT_EQUAL_UINT32(1420 - 200 - 150, w.openAt);
    Window slow = gateWindow(0, {1, 1.0f, true}, GATE, P);   // below minSpeed
    TEST_ASSERT_EQUAL_UINT32(w.openAt, slow.openAt);
}

void test_window_opens_immediately_when_late() {
    Window w = gateWindow(5000, {1, 2000.0f, true}, GATE, P);   // very fast belt
    TEST_ASSERT_EQUAL_UINT32(5000, w.openAt);
}

void test_queue_open_close_and_overlap() {
    GateQueue q;
    q.add({100, 200});
    q.add({180, 300});
    TEST_ASSERT_FALSE(q.isOpen(50));
    TEST_ASSERT_TRUE(q.isOpen(150));
    TEST_ASSERT_TRUE(q.isOpen(250));    // second window keeps it open
    TEST_ASSERT_EQUAL(1, q.size());
    TEST_ASSERT_FALSE(q.isOpen(300));
    TEST_ASSERT_EQUAL(0, q.size());
}

void test_queue_handles_millis_wraparound() {
    GateQueue q;
    q.add({0xFFFFFF00u, 0x00000100u});
    TEST_ASSERT_FALSE(q.isOpen(0xFFFFFE00u));
    TEST_ASSERT_TRUE(q.isOpen(0x00000010u));
    TEST_ASSERT_FALSE(q.isOpen(0x00000100u));
}

void test_queue_full() {
    GateQueue q;
    for (size_t i = 0; i < GateQueue::kCapacity; i++) TEST_ASSERT_TRUE(q.add({0, 10}));
    TEST_ASSERT_FALSE(q.add({0, 10}));
}

int main() {
    UNITY_BEGIN();
    RUN_TEST(test_parse_with_and_without_speed);
    RUN_TEST(test_parse_rejects_garbage);
    RUN_TEST(test_window_uses_measured_speed);
    RUN_TEST(test_window_falls_back_to_default_travel);
    RUN_TEST(test_window_opens_immediately_when_late);
    RUN_TEST(test_queue_open_close_and_overlap);
    RUN_TEST(test_queue_handles_millis_wraparound);
    RUN_TEST(test_queue_full);
    return UNITY_END();
}

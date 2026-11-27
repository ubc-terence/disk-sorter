#include <unity.h>

#include "GateControl.h"

void setUp() {}
void tearDown() {}

void test_parse_valid() {
    uint8_t m = 99;
    TEST_ASSERT_TRUE(parseGateMask("G0", 2, m));
    TEST_ASSERT_EQUAL_UINT8(0, m);
    TEST_ASSERT_TRUE(parseGateMask("G1", 2, m));
    TEST_ASSERT_EQUAL_UINT8(1, m);
    TEST_ASSERT_TRUE(parseGateMask("G3", 2, m));
    TEST_ASSERT_EQUAL_UINT8(3, m);
    TEST_ASSERT_TRUE(parseGateMask("G2\r", 2, m));
    TEST_ASSERT_EQUAL_UINT8(2, m);
}

void test_parse_invalid() {
    uint8_t m = 0;
    TEST_ASSERT_FALSE(parseGateMask("G4", 2, m));
    TEST_ASSERT_FALSE(parseGateMask("G", 2, m));
    TEST_ASSERT_FALSE(parseGateMask("G1x", 2, m));
    TEST_ASSERT_FALSE(parseGateMask("C1", 2, m));
    TEST_ASSERT_FALSE(parseGateMask("", 2, m));
}

void test_watchdog() {
    Watchdog w(500);
    TEST_ASSERT_TRUE(w.expired(0));
    w.feed(1000);
    TEST_ASSERT_FALSE(w.expired(1499));
    TEST_ASSERT_TRUE(w.expired(1500));
}

void test_watchdog_wrap() {
    Watchdog w(500);
    w.feed(0xFFFFFF00u);
    TEST_ASSERT_FALSE(w.expired(0x00000010u));
    TEST_ASSERT_TRUE(w.expired(0x00000100u));
}

int main() {
    UNITY_BEGIN();
    RUN_TEST(test_parse_valid);
    RUN_TEST(test_parse_invalid);
    RUN_TEST(test_watchdog);
    RUN_TEST(test_watchdog_wrap);
    return UNITY_END();
}

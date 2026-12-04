#include <string.h>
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

static LineReader::Result feedAll(LineReader& r, const char* s) {
    LineReader::Result last = LineReader::NONE;
    for (; *s; s++) last = r.feed(*s);
    return last;
}

void test_line_reader_lines() {
    LineReader r;
    TEST_ASSERT_EQUAL(LineReader::LINE, feedAll(r, "G1\n"));
    TEST_ASSERT_EQUAL_STRING("G1", r.line());
    TEST_ASSERT_EQUAL(LineReader::LINE, feedAll(r, "PING\r\n"));
    TEST_ASSERT_EQUAL_STRING("PING", r.line());
    TEST_ASSERT_EQUAL(LineReader::NONE, feedAll(r, "\n"));      // empty line ignored
    TEST_ASSERT_EQUAL(LineReader::NONE, feedAll(r, "\r\n"));
}

void test_line_reader_longest_line_fits() {
    LineReader r;
    char line[LineReader::MAX_LEN + 2];
    memset(line, 'A', LineReader::MAX_LEN);
    line[LineReader::MAX_LEN] = '\n';
    line[LineReader::MAX_LEN + 1] = '\0';
    TEST_ASSERT_EQUAL(LineReader::LINE, feedAll(r, line));
    TEST_ASSERT_EQUAL(LineReader::MAX_LEN, strlen(r.line()));
}

void test_line_reader_discards_over_long_line() {
    LineReader r;
    // "G1" followed by padding: a truncated dispatch would read "G1AAAA..." or worse,
    // with a shorter buffer, "G1" itself.
    for (int i = 0; i < 3 * LineReader::MAX_LEN; i++) {
        TEST_ASSERT_EQUAL(LineReader::NONE, r.feed(i < 2 ? "G1"[i] : 'A'));
    }
    TEST_ASSERT_EQUAL(LineReader::TOO_LONG, r.feed('\n'));
    TEST_ASSERT_EQUAL(LineReader::LINE, feedAll(r, "G2\n"));     // next line is clean
    TEST_ASSERT_EQUAL_STRING("G2", r.line());
}

void test_line_reader_one_over_is_too_long() {
    LineReader r;
    char line[LineReader::MAX_LEN + 3];
    memset(line, 'A', LineReader::MAX_LEN + 1);
    line[LineReader::MAX_LEN + 1] = '\n';
    line[LineReader::MAX_LEN + 2] = '\0';
    TEST_ASSERT_EQUAL(LineReader::TOO_LONG, feedAll(r, line));
}

void test_parse_angles_valid() {
    uint8_t g = 99;
    int rest = -1, divert = -1;
    TEST_ASSERT_TRUE(parseAngles("A1 10 70", 2, g, rest, divert));
    TEST_ASSERT_EQUAL_UINT8(0, g);
    TEST_ASSERT_EQUAL_INT(10, rest);
    TEST_ASSERT_EQUAL_INT(70, divert);
    TEST_ASSERT_TRUE(parseAngles("A2 0 180\r", 2, g, rest, divert));
    TEST_ASSERT_EQUAL_UINT8(1, g);
    TEST_ASSERT_EQUAL_INT(0, rest);
    TEST_ASSERT_EQUAL_INT(180, divert);
}

void test_parse_angles_invalid() {
    uint8_t g = 0;
    int rest = 0, divert = 0;
    TEST_ASSERT_FALSE(parseAngles("A3 10 70", 2, g, rest, divert));    // no gate 3
    TEST_ASSERT_FALSE(parseAngles("A0 10 70", 2, g, rest, divert));
    TEST_ASSERT_FALSE(parseAngles("A1 10 181", 2, g, rest, divert));   // out of range
    TEST_ASSERT_FALSE(parseAngles("A1 -5 70", 2, g, rest, divert));
    TEST_ASSERT_FALSE(parseAngles("A1 10", 2, g, rest, divert));       // missing field
    TEST_ASSERT_FALSE(parseAngles("A1 10 70 5", 2, g, rest, divert));  // extra field
    TEST_ASSERT_FALSE(parseAngles("A1 1x 70", 2, g, rest, divert));
    TEST_ASSERT_FALSE(parseAngles("A1  10 70", 2, g, rest, divert));
    TEST_ASSERT_FALSE(parseAngles("G1", 2, g, rest, divert));
    TEST_ASSERT_FALSE(parseAngles("", 2, g, rest, divert));
}

void test_parse_pose() {
    uint8_t g = 99;
    bool divert = false;
    TEST_ASSERT_TRUE(parsePose("M1D", 2, g, divert));
    TEST_ASSERT_EQUAL_UINT8(0, g);
    TEST_ASSERT_TRUE(divert);
    TEST_ASSERT_TRUE(parsePose("M2R\r", 2, g, divert));
    TEST_ASSERT_EQUAL_UINT8(1, g);
    TEST_ASSERT_FALSE(divert);
    TEST_ASSERT_FALSE(parsePose("M3D", 2, g, divert));
    TEST_ASSERT_FALSE(parsePose("M1X", 2, g, divert));
    TEST_ASSERT_FALSE(parsePose("M1", 2, g, divert));
    TEST_ASSERT_FALSE(parsePose("M1DD", 2, g, divert));
}

int main() {
    UNITY_BEGIN();
    RUN_TEST(test_parse_valid);
    RUN_TEST(test_parse_invalid);
    RUN_TEST(test_watchdog);
    RUN_TEST(test_watchdog_wrap);
    RUN_TEST(test_line_reader_lines);
    RUN_TEST(test_line_reader_longest_line_fits);
    RUN_TEST(test_line_reader_discards_over_long_line);
    RUN_TEST(test_line_reader_one_over_is_too_long);
    RUN_TEST(test_parse_angles_valid);
    RUN_TEST(test_parse_angles_invalid);
    RUN_TEST(test_parse_pose);
    return UNITY_END();
}

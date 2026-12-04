from disk_sorter.config import GatesConfig
from disk_sorter.gates import DiskState, gate_mask

R = 12.3
G = GatesConfig(positions_mm=[40.0, 90.0])


def d(s, v=50.0, gate=1):
    return DiskState(s_mm=s, v_mm_s=v, r_mm=R, gate=gate)


def test_closed_when_far():
    assert gate_mask([d(-20)], G) == (0, [])


def test_opens_with_lead():
    assert gate_mask([d(12)], G)[0] == 1
    assert gate_mask([d(10)], G)[0] == 0


def test_stopped_disk_waits():
    assert gate_mask([d(20, 0)], G)[0] == 0
    assert gate_mask([d(23, 0)], G)[0] == 1


def test_closes_after_pass():
    assert gate_mask([d(58)], G)[0] == 0
    assert gate_mask([d(57)], G)[0] == 1


def test_gate2_routes():
    assert gate_mask([d(62, 50, 2)], G)[0] == 2
    for s in (-10, 12, 62, 100):
        assert gate_mask([d(s, 50, None)], G)[0] == 0


def test_negative_velocity_treated_as_stopped():
    assert gate_mask([d(20, -30)], G)[0] == 0


def test_conflict_leading_disk_wins():
    assert gate_mask([d(25, 50, 1), d(27, 50, None)], G) == (0, [1])
    assert gate_mask([d(27, 50, 1), d(25, 50, None)], G) == (1, [1])


def test_in_and_out_times_are_per_gate():
    # Gate 1 at 40 mm: the disk's front edge (s + 12.3) is 100 mm/s * in_s + 5 mm away
    # when it opens; it closes once the back edge (s - 12.3) is 100 mm/s * out_s + 5 past.
    g = GatesConfig(positions_mm=[40.0, 90.0], in_s=[0.5, 0.23], out_s=[0.2, 0.0])
    v = 100.0
    assert gate_mask([d(-27.4, v)], g)[0] == 0     # 52.7 mm before: just outside
    assert gate_mask([d(-27.2, v)], g)[0] == 1     # in 0.5 s
    assert gate_mask([d(77.2, v)], g)[0] == 1      # back edge 24.9 mm past
    assert gate_mask([d(77.4, v)], g)[0] == 0      # out 0.2 s + 5 mm = 25 mm
    # Gate 2 keeps the default-like timing.
    assert gate_mask([d(49.8, v, 2)], g)[0] == 2   # front edge 27.9 mm away: 23 + 5 reach
    assert gate_mask([d(49.6, v, 2)], g)[0] == 0   # 28.1 mm away


def test_default_timing_is_the_old_lead_and_hold():
    g = GatesConfig()
    assert g.in_s == [0.23, 0.23] and g.out_s == [0.0, 0.0] and g.margin_mm == 5.0

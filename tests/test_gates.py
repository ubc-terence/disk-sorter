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

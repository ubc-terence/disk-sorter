"""Per-frame servo gate decisions from observed disk positions."""
from __future__ import annotations

from dataclasses import dataclass

from .config import GatesConfig


@dataclass
class DiskState:
    s_mm: float
    v_mm_s: float
    r_mm: float
    gate: int | None  # 1-based target gate, None if unrouted


def gate_mask(disks: list[DiskState], gcfg: GatesConfig) -> tuple[int, list[int]]:
    """Return (mask, conflicting gates); bit g-1 set means gate g is open."""
    mask = 0
    conflicts: list[int] = []
    for idx, pos in enumerate(gcfg.positions_mm):
        g = idx + 1
        due = []
        for dk in disks:
            v = max(dk.v_mm_s, 0.0)
            if dk.s_mm - dk.r_mm > pos + v * gcfg.out_s[idx] + gcfg.margin_mm:
                continue  # passed, and out_s has gone by
            reach = v * gcfg.in_s[idx] + gcfg.margin_mm
            if pos - (dk.s_mm + dk.r_mm) <= reach:
                due.append(dk)
        if not due:
            continue
        if any(dk.gate == g for dk in due) and any(dk.gate != g for dk in due):
            conflicts.append(g)
        if max(due, key=lambda dk: dk.s_mm).gate == g:
            mask |= 1 << idx
    return mask, conflicts

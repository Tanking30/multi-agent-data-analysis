"""Deterministic, independently testable metric rules from PRD §§05, 08."""

from decimal import Decimal as D
from math import prod


def delta(before, after):
    if before is None or after is None:
        return None, None
    change = after - before
    return change, D(change) / D(before) if before else None


def ticket_eligible(before, after):
    """Called only after both periods have been independently verified."""
    return (
        before is not None
        and after is not None
        and before > 0
        and after >= 0
        and (before - after) * 100 > before * 10
    )


def contributions(before, after):
    """Replace each factor, in the displayed order, leaving all others fixed."""
    return [
        prod(after[:i]) * (new - old) * prod(before[i + 1 :])
        for i, (old, new) in enumerate(zip(before, after, strict=False))
    ]


def channel_effects(before, after):
    """Each value is (unique visitors, unique payers). Effects in percentage points."""
    if not before or before.keys() != after.keys():
        return None
    if any(v <= 0 or not 0 <= p <= v for rows in (before, after) for v, p in rows.values()):
        return None
    v0, v1 = (sum(v for v, _ in rows.values()) for rows in (before, after))
    result = []
    for channel in sorted(before):
        a, b = before[channel], after[channel]
        w0, w1 = D(a[0]) / v0, D(b[0]) / v1
        r0, r1 = D(a[1]) / a[0], D(b[1]) / b[0]
        result.append(
            dict(
                channel=channel,
                w0=w0,
                w1=w1,
                r0=r0,
                r1=r1,
                mix=(w1 - w0) * (r0 + r1) * 50,
                within=(r1 - r0) * (w0 + w1) * 50,
            )
        )
    return result

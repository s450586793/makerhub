"""Tests for SiteRateLimiter."""

from __future__ import annotations

from makerhub.refresh.service import SiteRateLimiter


def test_limiter_spaces_calls_per_site():
    t = [0.0]
    waits: list[float] = []
    lim = SiteRateLimiter(
        clock=lambda: t[0],
        sleep=lambda s: (waits.append(s), t.__setitem__(0, t[0] + s)),
    )
    for _ in range(3):
        lim.acquire("cn", 2)
    assert lim.acquire("global", 2) == 0
    assert waits == [60.0]

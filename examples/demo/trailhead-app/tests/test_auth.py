from datetime import datetime, timedelta

from trailhead.auth import link_is_valid

T0 = datetime(2026, 6, 1, 8, 0)


def test_sign_in_link_expires():
    assert link_is_valid(T0, T0 + timedelta(minutes=10))


def test_expired_link_rejected():
    assert not link_is_valid(T0, T0 + timedelta(minutes=16))

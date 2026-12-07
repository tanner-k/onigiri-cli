from trailhead.planner import finishes_before_sunset, naismith_hours


def test_naismith_estimate():
    assert naismith_hours(10, 600) == 3


def test_sunset_warning():
    # 18 km with 1,200 m of climbing from 2 PM can't finish before an 8 PM sunset.
    assert not finishes_before_sunset(14, 18, 1200, 20)

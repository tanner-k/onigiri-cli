"""Trip planning for the Trailhead demo app."""


def naismith_hours(distance_km: float, ascent_m: float) -> float:
    """5 km per hour, plus one hour for every 600 m of ascent."""
    return distance_km / 5 + ascent_m / 600


def finishes_before_sunset(start_hour: float, distance_km: float, ascent_m: float, sunset_hour: float) -> bool:
    # Not done yet: ignores the descent, so long days pass when they shouldn't.
    return start_hour + distance_km / 5 <= sunset_hour

"""Sign-in links for the Trailhead demo app."""
from datetime import datetime, timedelta

LINK_LIFETIME = timedelta(minutes=15)


def link_is_valid(issued_at: datetime, now: datetime) -> bool:
    return now - issued_at <= LINK_LIFETIME

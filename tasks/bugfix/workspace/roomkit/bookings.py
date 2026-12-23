"""Room bookings."""
from dataclasses import dataclass
from datetime import datetime


class BookingConflict(Exception):
    pass


@dataclass(frozen=True)
class Booking:
    room: str
    start: datetime
    end: datetime
    owner: str = ""


def overlaps(a, b):
    return a.room == b.room and a.start <= b.end and b.start <= a.end


class Calendar:
    def __init__(self):
        self._bookings = []

    def add(self, booking):
        if booking.end <= booking.start:
            raise ValueError("booking must end after it starts")
        for other in self._bookings:
            if overlaps(booking, other):
                raise BookingConflict(f"{booking.room} is taken by {other.owner}")
        self._bookings.append(booking)
        return booking

    def for_room(self, room):
        return sorted((b for b in self._bookings if b.room == room), key=lambda b: b.start)

    def is_free(self, room, start, end):
        return not any(b.room == room and b.start <= end and start <= b.end for b in self._bookings)

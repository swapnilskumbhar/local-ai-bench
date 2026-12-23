import unittest
from datetime import date, datetime

from roomkit.billing import price, split
from roomkit.bookings import Booking, BookingConflict, Calendar
from roomkit.cache import RoomCache
from roomkit.recurrence import occurrences


def at(hour):
    return datetime(2026, 3, 2, hour)


class RoomkitTests(unittest.TestCase):
    def test_overlap_is_rejected(self):
        c = Calendar()
        c.add(Booking("A", at(9), at(11)))
        with self.assertRaises(BookingConflict):
            c.add(Booking("A", at(10), at(12)))

    def test_other_room_is_fine(self):
        c = Calendar()
        c.add(Booking("A", at(9), at(11)))
        c.add(Booking("B", at(9), at(11)))

    def test_weekly(self):
        self.assertEqual(occurrences(date(2026, 1, 5), "week", 3), [date(2026, 1, 5), date(2026, 1, 12), date(2026, 1, 19)])

    def test_even_split(self):
        self.assertEqual(split(900, 3), [300, 300, 300])

    def test_price(self):
        self.assertEqual(price(90, 2000), 3000)

    def test_cache_capacity(self):
        c = RoomCache(2)
        for k in "abc":
            c.put(k, k)
        self.assertEqual(len(c), 2)

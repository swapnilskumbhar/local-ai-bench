import json, sys
from datetime import date, datetime
sys.path.insert(0, ".")
R = {}
def check(f):
    try: f(); R[f.__name__] = True
    except Exception: R[f.__name__] = False
def eq(a, b):
    if a != b: raise AssertionError((a, b))
at = lambda h, m=0: datetime(2026, 3, 2, h, m)
@check
def back_to_back_booking():
    from roomkit.bookings import Booking, Calendar
    c = Calendar(); c.add(Booking("A", at(9), at(10))); c.add(Booking("A", at(10), at(11))); c.add(Booking("A", at(8), at(9)))
@check
def is_free_agrees():
    from roomkit.bookings import Booking, Calendar
    c = Calendar(); c.add(Booking("A", at(9), at(10)))
    eq([c.is_free("A", at(10), at(11)), c.is_free("A", at(8), at(9)), c.is_free("A", at(9, 30), at(11)), c.is_free("B", at(9), at(10))], [True, True, False, True])
@check
def real_overlaps_still_rejected():
    from roomkit.bookings import Booking, BookingConflict, Calendar
    for s, e in [((9, 0), (10, 0)), ((9, 15), (9, 45)), ((8, 0), (11, 0)), ((9, 59), (10, 30))]:
        c = Calendar(); c.add(Booking("A", at(9), at(10)))
        try: c.add(Booking("A", at(*s), at(*e)))
        except BookingConflict: continue
        raise AssertionError((s, e))
@check
def month_end():
    from roomkit.recurrence import occurrences
    eq(occurrences(date(2026, 1, 31), "month", 5), [date(2026, 1, 31), date(2026, 2, 28), date(2026, 3, 31), date(2026, 4, 30), date(2026, 5, 31)])
@check
def month_end_other_starts():
    from roomkit.recurrence import occurrences
    eq(occurrences(date(2027, 12, 30), "month", 4), [date(2027, 12, 30), date(2028, 1, 30), date(2028, 2, 29), date(2028, 3, 30)])
    eq(occurrences(date(2026, 2, 28), "month", 2), [date(2026, 2, 28), date(2026, 3, 28)])
    eq(occurrences(datetime(2026, 11, 15, 9, 30), "month", 3), [datetime(2026, 11, 15, 9, 30), datetime(2026, 12, 15, 9, 30), datetime(2027, 1, 15, 9, 30)])
@check
def split_adds_up():
    from roomkit.billing import split
    for total in (0, 1, 2, 100, 1000, 999, 10001, 123457):
        for n in (1, 2, 3, 6, 7, 11):
            s = split(total, n); eq((len(s), sum(s)), (n, total))
            if max(s) - min(s) > 1 or any(type(x) is not int for x in s): raise AssertionError(s)
@check
def cache_lookup_counts_as_use():
    from roomkit.cache import RoomCache
    c = RoomCache(2); c.put("a", 1); c.put("b", 2); c.get("a"); c.put("c", 3)
    eq([c.get("a"), c.get("b"), c.get("c"), c.get("zz", 9)], [1, None, 3, 9])
@check
def cache_update_counts_as_use():
    from roomkit.cache import RoomCache
    c = RoomCache(2); c.put("a", 1); c.put("b", 2); c.put("a", 5); c.put("c", 3)
    eq([c.get("a"), c.get("b"), c.get("c")], [5, None, 3])
print("RESULT" + json.dumps(R))

import unittest
from datetime import date, datetime, time, timedelta

from scheduling.engine import TZ, Hours, can_cancel, day_grid, doctor_status, generate_slots

WED = date(2030, 1, 2)                       # a Wednesday
EARLY = datetime(2030, 1, 1, 6, 0, tzinfo=TZ)  # "now" is long before, so nothing is in the past


def at(h, m=0, day=WED):
    return datetime(day.year, day.month, day.day, h, m, tzinfo=TZ)


def starts(slots):
    return [s.start.strftime("%H:%M") for s in slots]


class SlotRules(unittest.TestCase):
    def test_first_visit_window(self):
        s = generate_slots(WED, "first", [], now=EARLY)
        self.assertEqual(starts(s)[0], "07:00")
        self.assertEqual(starts(s)[-1], "18:00")          # 18:00-19:00 is the last 60-minute slot
        self.assertTrue(all(x.end <= at(19) for x in s))

    def test_follow_up_window(self):
        s = generate_slots(WED, "follow_up", [], now=EARLY)
        self.assertEqual(starts(s)[-1], "18:15")          # 18:15-19:00
        self.assertTrue(all(x.end - x.start == timedelta(minutes=45) for x in s))

    def test_lunch_blocks_everything_that_touches_it(self):
        first, fu = starts(generate_slots(WED, "first", [], now=EARLY)), starts(generate_slots(WED, "follow_up", [], now=EARLY))
        self.assertIn("12:00", first)                     # ends exactly at 13:00
        self.assertNotIn("12:15", first)
        self.assertIn("12:15", fu)                        # 12:15-13:00
        self.assertNotIn("12:30", fu)
        for lst in (first, fu):
            for t in ("13:00", "13:15", "13:45"):
                self.assertNotIn(t, lst)
            self.assertIn("14:00", lst)

    def test_weekend_and_holiday_are_closed(self):
        self.assertEqual(day_grid(date(2030, 1, 5), "first", [], now=EARLY), [])   # Saturday
        self.assertEqual(day_grid(WED, "first", [], now=EARLY, closed_days=(WED,)), [])

    def test_booked_time_blocks_only_overlaps(self):
        busy = [(at(9), at(10))]
        first = starts(generate_slots(WED, "first", busy, now=EARLY))
        self.assertIn("08:00", first)                     # finishes at 09:00, touching is fine
        self.assertNotIn("08:15", first)
        self.assertNotIn("09:45", first)
        self.assertIn("10:00", first)
        fu = starts(generate_slots(WED, "follow_up", busy, now=EARLY))
        self.assertIn("08:15", fu)
        self.assertNotIn("08:30", fu)

    def test_booked_slots_are_labelled_not_dropped(self):
        states = {s.start.strftime("%H:%M"): s.state for s in day_grid(WED, "first", [(at(9), at(10))], now=EARLY)}
        self.assertEqual(states["09:00"], "booked")
        self.assertEqual(states["13:00"], "break")
        self.assertEqual(states["18:15"], "too_late")

    def test_past_times_are_not_offered(self):
        s = starts(generate_slots(WED, "first", [], now=at(9, 10)))
        self.assertEqual(s[0], "09:15")

    def test_per_doctor_hours(self):
        h = Hours(open=time(8, 0), close=time(16, 0), lunch_start=time(12, 0), lunch_end=time(13, 0))
        s = starts(generate_slots(WED, "first", [], hours=h, now=EARLY))
        self.assertEqual((s[0], s[-1]), ("08:00", "15:00"))
        self.assertNotIn("12:00", s)

    def test_unknown_visit_type_is_rejected(self):
        with self.assertRaises(ValueError):
            day_grid(WED, "walk_in", [], now=EARLY)


class StatusAndCancellation(unittest.TestCase):
    def test_doctor_status(self):
        session = [(at(9), at(10))]
        self.assertEqual(doctor_status(at(9, 30), session), "In Session")
        self.assertEqual(doctor_status(at(10, 30), session), "Available")
        self.assertEqual(doctor_status(at(13, 30), session), "On Break")
        self.assertEqual(doctor_status(at(6, 59), session), "Off Duty")
        self.assertEqual(doctor_status(at(19, 0), session), "Off Duty")
        self.assertEqual(doctor_status(at(9, 30, date(2030, 1, 5)), []), "Off Duty")   # Saturday
        self.assertEqual(doctor_status(at(10, 30), [], on_leave=True), "Off Duty")

    def test_twelve_hour_cancellation_rule(self):
        start = at(15)
        self.assertTrue(can_cancel(start, start - timedelta(hours=12)))
        self.assertFalse(can_cancel(start, start - timedelta(hours=11, minutes=59)))


if __name__ == "__main__":
    unittest.main()

import unittest
from dataclasses import FrozenInstanceError
from fractions import Fraction
from math import ceil, floor

from update_capacity import estimate


PACKAGES = {"ZIP": 71_201_571, "EXE": 120_086_875}
USERS = (5, 10, 100, 1000, 10000)


def sample(**changes):
    defaults = dict(package="ZIP", size_bytes=PACKAGES["ZIP"], users=10000,
                    releases_per_month=1)
    return estimate(**{**defaults, **changes})


class CapacityTests(unittest.TestCase):
    def test_all_40_scenarios_against_fractions(self):
        for kind, size in PACKAGES.items():
            for n in USERS:
                for frequency in range(1, 5):
                    with self.subTest(kind=kind, n=n, frequency=frequency):
                        m = sample(package=kind,size_bytes=size,users=n,releases_per_month=frequency)
                        self.assertEqual(m.source, "estimate")
                        self.assertIsNone(m.measured_bps)
                        self.assertEqual(m.budget_bps, 70_000_000)
                        self.assertEqual(m.release_bytes, size*n)
                        self.assertEqual(m.monthly_bytes, size*n*frequency)
                        self.assertEqual(m.simultaneous_min_seconds_ceil, ceil(Fraction(size*n, 8_750_000)))
                        for w, hours in ((m.day,24),(m.week,168)):
                            rate = Fraction(8*size*n, hours*3600)
                            self.assertEqual(w.seconds, hours*3600)
                            self.assertEqual(w.required_bps_ceil, ceil(rate))
                            self.assertEqual(w.remaining_bps_floor, floor(70_000_000-rate))
                            self.assertEqual(w.fits_average, rate <= 70_000_000)
                            self.assertEqual(w.max_whole_downloads, hours*3600*8_750_000//size)

    def test_ten_thousand(self):
        z = sample()
        e = sample(package="EXE", size_bytes=PACKAGES["EXE"], releases_per_month=4)
        self.assertEqual(z.release_bytes,712_015_710_000)
        self.assertEqual(e.monthly_bytes,4_803_475_000_000)
        self.assertTrue(z.day.fits_average)
        self.assertFalse(e.day.fits_average)
        self.assertLess(e.day.remaining_bps_floor,0)
        self.assertTrue(e.week.fits_average)

    def test_exact_boundary_one_byte_over(self):
        for extra, fits, left in [(0,True,0),(1,False,-1)]:
            m = sample(size_bytes=108_000_000+extra,users=1,nominal_mbps=1,reserve_pct=99)
            self.assertEqual(m.day.fits_average,fits)
            self.assertEqual(m.day.remaining_bps_floor,left)
            self.assertEqual(m.simultaneous_min_seconds_ceil,86400+extra)

    def test_round_up_small_values(self):
        m = sample(size_bytes=1,users=1,reserve_pct=0)
        self.assertEqual(m.budget_bps,100_000_000)
        self.assertEqual((m.simultaneous_min_seconds_ceil,m.week.required_bps_ceil),(1,1))

    def test_bounds_and_types(self):
        for key, invalid in dict(package=["MSI","zip",0], size_bytes=[0,2**31+1],
                                 users=[0,1_000_001], releases_per_month=[0,5],
                                 nominal_mbps=[0,100_001], reserve_pct=[-1,100]).items():
            for bad in invalid+[True,False,1.0,"1",None,[]]:
                with self.subTest(key=key,bad=bad), self.assertRaises(ValueError):
                    sample(**{key:bad})

    def test_immutable_and_large(self):
        m = sample(size_bytes=2**31,users=1_000_000,releases_per_month=4,nominal_mbps=100_000)
        self.assertEqual(m.monthly_bytes, 8_589_934_592_000_000)
        with self.assertRaises(FrozenInstanceError):
            m.day.seconds = 1
        self.assertEqual(m,sample(size_bytes=2**31,users=1_000_000,releases_per_month=4,nominal_mbps=100_000))

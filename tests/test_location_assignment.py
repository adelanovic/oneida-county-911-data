"""Regressions for county scope and printed coordinate formats."""
import importlib.util
from pathlib import Path
import math
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("build_dataset", ROOT / "build_dataset.py")
build = importlib.util.module_from_spec(spec)
spec.loader.exec_module(build)


class LocationAssignmentTests(unittest.TestCase):
    def test_public_streets_hide_address_numbers(self):
        for source, expected in [
            ("123 MAIN ST T", "MAIN ST T"), ("12B EXAMPLE AVE", "EXAMPLE AVE"),
            ("123-125 ROUTE 365", "ROUTE 365"), ("123 2ND ST V", "2ND ST V"),
            ("MAIN ST / 123 TEST RD", "MAIN ST / TEST RD"),
            ("TEST HOSPITAL 123 TEST RD", "TEST HOSPITAL TEST RD"),
            ("6 ST", "6 ST"), ("1ST AVE", "1ST AVE"), ("ROUTE 8", "ROUTE 8"),
            ("ROUTE 12B ACCESS RD", "ROUTE 12B ACCESS RD"),
            ("STATE ROUTE 12B", "STATE ROUTE 12B"), ("123 456", ""),
        ]:
            self.assertEqual(build.public_location(source), expected)

    def test_neighboring_places_do_not_default_to_oneida(self):
        for city, county in [("OSWEGO COUNTY", "OSWEGO"), ("PLAINFIELD OTSEGO CO", "OTSEGO"),
                             ("RUSSIA", "HERKIMER"), ("RUSSIA HERKIMER COUNTY", "HERKIMER"),
                             ("CANASTOTA", "MADISON")]:
            self.assertEqual(build.city_parts(city)[3], county, city)
        self.assertEqual(build.city_parts("OSWEGO COUNTY")[0], "")
        self.assertEqual(build.city_parts("UNRECOGNIZED PLACE"), ("", "", "", ""))
        for city in build.ONEIDA_MUNICIPALITIES:
            self.assertEqual(build.city_parts(city)[3], "ONEIDA")

    def test_truncated_new_york_mills_code_has_scoped_correction(self):
        fixed = build.CITY_FIX["NEW YORK MILLS WHITE"]
        self.assertEqual(build.city_parts(fixed), ("WHITESTOWN", "NEW YORK MILLS", "", "ONEIDA"))

    def test_coordinate_separators_and_wrapped_digits(self):
        for text in ["43.16276877161877, -75.92598121626212",
                     "43.162768771618 77, -75.925981216262 12",
                     "43.16276877161877 ~ - 75.92598121626212"]:
            lat, lon = build.parse_coordinates(text)
            self.assertAlmostEqual(lat, 43.16276877161877)
            self.assertAlmostEqual(lon, -75.92598121626212)

    def test_coordinate_parser_requires_complete_valid_pair(self):
        for text in ["123 SAMPLE ST", "6 ST", "43.1, -195.2", "93.1, -75.2",
                     "43.1, -75.2 MAIN ST", "MAIN ST 43.1, -75.2", "43.1"]:
            self.assertTrue(all(math.isnan(n) for n in build.parse_coordinates(text)), text)


if __name__ == "__main__":
    unittest.main()

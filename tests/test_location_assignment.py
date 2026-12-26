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

    def test_trailing_numbers_and_unit_labels_are_private(self):
        for source, expected in [
            ("SAMPLE NAME WAY 1000", "SAMPLE NAME WAY"), ("MAIN ST 12-14", "MAIN ST"), ("MAIN ST, 12B 14", "MAIN ST"),
            ("GENESEE ST W 1200", "GENESEE ST W"), ("MAIN ST 5 / OAK ST 7", "MAIN ST / OAK ST"),
            ("12 1/2 MAIN ST", "MAIN ST"), ("MAIN ST 12 1/2", "MAIN ST"), ("2ND ST 12", "2ND ST"),
            ("123 SAMPLE RD APT 2 C", "SAMPLE RD"), ("MAIN ST UNIT B", "MAIN ST"), ("MAIN ST BLDG A-3", "MAIN ST"),
            ("MAIN ST STE 200", "MAIN ST"), ("MAIN ST #5", "MAIN ST"), ("APT 2 100 MAIN ST", "MAIN ST"),
            ("100 MAIN ST APT 4B / OAK ST", "MAIN ST / OAK ST"), ("MAIN ST 2ND FLOOR", "MAIN ST"),
            ("BLDG 5 E MAIN ST", "E MAIN ST"), ("OLD STATE RD 1200", "OLD STATE RD"),
        ]:
            self.assertEqual(build.public_location(source), expected)

    def test_numbers_that_name_a_place_survive(self):
        for text in ["6 ST", "2ND ST", "ROUTE 8", "ROUTE #5", "STATE RT 28", "US HWY 20", "COUNTY RD 12", "COUNTY HWY 50",
                     "COUNTY RTE 17", "MAIN ST / COUNTY RD 12", "INTERSTATE 790", "ROUTE 49 EXIT 7", "EXIT #7",
                     "ROUTE 365 EXIT 33 RAMP", "I-90 MM 233", "MILE MARKER 243.5", "MILE MARKER #243", "STOP 7 RD",
                     "DRIVE 13", "OAK DR / DR 13", "PARK DRIVE MNR 2", "TRUCK TRAIL 8", "SAMPLE STORE 3", "LOCK 20",
                     "NY 69, ORISKANY NY 13424", "PARKING LOT 3", "MUNICIPAL LOT B", "SAMPLE PLAZA APTS E",
                     "STATE OFFICE BUILDING", "BUILDING E MAIN ST"]:
            self.assertEqual(build.public_location(text), text)

    def test_neighboring_places_do_not_default_to_oneida(self):
        for city, county in [("OSWEGO COUNTY", "OSWEGO"), ("PLAINFIELD OTSEGO CO", "OTSEGO"),
                             ("RUSSIA", "HERKIMER"), ("RUSSIA HERKIMER COUNTY", "HERKIMER"),
                             ("CANASTOTA", "MADISON")]:
            self.assertEqual(build.city_parts(city)[3], county, city)
        self.assertEqual(build.city_parts("OSWEGO COUNTY")[0], "")
        self.assertEqual(build.city_parts("UNRECOGNIZED PLACE"), ("", "", "", ""))
        self.assertEqual(build.city_parts("UNRECOGNIZED VILLAGE"), ("", "", "", ""))
        for city in build.ONEIDA_MUNICIPALITIES:
            self.assertEqual(build.city_parts(city)[3], "ONEIDA")

    def test_truncated_new_york_mills_code_has_scoped_correction(self):
        fixed = build.CITY_FIX["NEW YORK MILLS WHITE"]
        self.assertEqual(build.city_parts(fixed), ("WHITESTOWN", "NEW YORK MILLS", "", "ONEIDA"))

    def test_coordinate_separators_and_wrapped_digits(self):
        for text in ["43.16276877161877, -75.92598121626212",
                     "43.162768771618 77, -75.925981216262 12",
                     "43.16276877161877 ~ - 75.92598121626212",
                     "43.16276877161877;-75.92598121626212",
                     "43.16276877161877--75.92598121626212"]:
            lat, lon = build.parse_coordinates(text)
            self.assertAlmostEqual(lat, 43.16276877161877)
            self.assertAlmostEqual(lon, -75.92598121626212)

    def test_coordinate_parser_requires_complete_valid_pair(self):
        for text in ["123 SAMPLE ST", "6 ST", "43.1, -195.2", "93.1, -75.2",
                     "43.1, -75.2 MAIN ST", "MAIN ST 43.1, -75.2", "43.1", "43.1-75.2", "43.1---75.2",
                     "43.1 -75.2", "43.1;;-75.2", "43.1;-75.2;-75.3", "43;-75", "43.1--195.2"]:
            self.assertTrue(all(math.isnan(n) for n in build.parse_coordinates(text)), text)


if __name__ == "__main__":
    unittest.main()

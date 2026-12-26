"""Spatial regressions for local matching and conservative point placement."""
import io
import json
import re
import sys
import unittest
from collections import defaultdict
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np
import pandas as pd
from shapely.geometry import LineString, Point, box
from shapely.ops import unary_union

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "geo"))
import attach_geocodes  # noqa: E402
import build_map_data  # noqa: E402
from geocode import (COUNTY_NAME_ALIASES, COUNTY_REFERENCES, Geocoder, county_name_key, has_house_number,  # noqa: E402
                     match_key, medoid, norm_cad, norm_tiger, to_m)

ROOT = Path(__file__).resolve().parents[1]


def with_addresses(*edges):
    """A geocoder holding only (geometry, address count) edges."""
    gc = Geocoder.__new__(Geocoder)
    gc.set_addresses([(i, geom, [range(0, 2 * n, 2)]) for i, (geom, n) in enumerate(edges)])
    return gc


def with_roads(roads):
    """A geocoder holding only these named roads, all inside one 20 km square municipality."""
    gc = Geocoder.__new__(Geocoder)
    gc.geom, gc.by_key, gc._street = roads, defaultdict(list), {}
    for name in roads:
        gc.by_key[match_key(name)].append(name)
    gc.is_primary = dict.fromkeys(roads, True)
    gc.county_area = box(-10_000, -10_000, 10_000, 10_000)
    gc.poly = lambda city: gc.county_area
    gc.candidates = lambda city: list(roads)
    return gc


class GeocodingRegressionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.gc = Geocoder()
        cls.locations = pd.read_csv(ROOT / "geo/locations.csv", keep_default_na=False)

    def test_local_ordinal_beats_same_name_elsewhere(self):
        for city in ["ROME INSIDE", "UTICA", "CAMDEN VILLAGE", "YORKVILLE VILLAGE"]:
            hit = self.gc.street("SECOND ST", city)
            self.assertIsNotNone(hit, city)
            self.assertEqual(hit["matched"], "2ND ST", city)
            self.assertEqual(hit["precision"], "street", city)
            stored = self.locations[(self.locations.street == "SECOND ST") & (self.locations.city == city)].iloc[0]
            self.assertEqual(stored.matched_name, "2ND ST", city)
            self.assertEqual(stored.precision, "street", city)

    def test_county_reference_resolves_missing_streets_locally(self):
        for name in ["HOSPITAL DR", "UTICA ZOO WAY", "WEAVER ST", "TRENTON AVE", "HARBOR PT"]:
            hit = self.gc.county_street(name, "UTICA")
            self.assertIsNotNone(hit, name)
            self.assertEqual(hit["method"], "county_roads")
            self.assertLessEqual(hit["geom"].difference(self.gc.poly("UTICA").buffer(self.gc.BUF)).length, .01)
            self.assertIsNone(self.gc.county_street(name, "ROME INSIDE"))
            stored = self.locations[(self.locations.street == name) & (self.locations.city == "UTICA")].iloc[0]
            self.assertEqual(stored.match_method, "county_roads", name)

    def test_county_reference_preserves_direction_and_ramp(self):
        main = self.gc.county_street("N SOUTH ARTERIAL", "UTICA")
        ramp = self.gc.county_street("N SOUTH ARTERIAL RAMP", "UTICA")
        self.assertIsNotNone(main)
        self.assertIsNotNone(ramp)
        self.assertNotEqual(main["matched"], ramp["matched"])
        self.assertNotEqual(county_name_key("DAWES CT E"), county_name_key("DAWES CT W"))
        self.assertIsNone(self.gc.county_street("DAWES CT", "UTICA"))
        self.assertIsNone(self.gc.county_street("WEAVER RD", "UTICA"))

    def test_whitesboro_county_matches_preserve_local_street_identity(self):
        for name in ["ELLIS AVE", "DEXTER ST", "COMMERCIAL DRIVE RAMP"]:
            hit = self.gc.county_street(name, "WHITESBORO VILLAGE")
            self.assertIsNotNone(hit, name)
            self.assertEqual(hit["matched"], name)
            self.assertEqual(hit["precision"], "street")
            self.assertLessEqual(hit["geom"].difference(self.gc.poly("WHITESBORO VILLAGE").buffer(self.gc.BUF)).length, .01)
            if name != "COMMERCIAL DRIVE RAMP":
                self.assertIsNone(self.gc.county_street(name, "WHITESTOWN"))
            else:
                # Whitestown now has its own reviewed ramp subset, independent of Whitesboro's.
                town_hit = self.gc.county_street(name, "WHITESTOWN")
                self.assertIsNotNone(town_hit)
                self.assertFalse(hit["geom"].equals(town_hit["geom"]))
            stored = self.locations[(self.locations.street == name) & (self.locations.city == "WHITESBORO VILLAGE")].iloc[0]
            self.assertEqual(stored.match_method, "county_roads")
        self.assertNotEqual(self.gc.county_street("DEXTER ST", "WHITESBORO VILLAGE")["matched"],
                            self.gc.street("DEXTER AVE", "WHITESBORO VILLAGE")["matched"])

    def test_whitesboro_school_is_approximate_facility(self):
        stored = self.locations[(self.locations.street == "WHITESBORO MIDDLE SCHOOL") &
                                (self.locations.city == "WHITESBORO VILLAGE")].iloc[0]
        self.assertEqual(stored.precision, "landmark")
        self.assertEqual(stored.match_method, "county_roads")
        self.assertEqual(stored.expected_error_m, "")

    def test_whitesboro_repeated_place_suffix_is_scoped_alias(self):
        hit = self.gc.street("MAIN ST, WHITESBORO", "WHITESBORO VILLAGE")
        original = self.gc.street("MAIN ST", "WHITESBORO VILLAGE")
        self.assertEqual(hit["matched"], "MAIN ST")
        self.assertEqual(hit["method"], "reviewed_alias")
        self.assertTrue(hit["geom"].equals(original["geom"]))
        self.assertIsNone(self.gc.street("MAIN ST, WHITESBORO", "UTICA"))

    def test_number_only_whitesboro_labels_are_withheld(self):
        local = self.locations[self.locations.city == "WHITESBORO VILLAGE"]
        self.assertFalse(local.street.str.fullmatch(r"[\d ]+").any())
        self.assertEqual(local[local.street.eq("")].iloc[0].precision, "none")

    def test_marcy_reference_resolves_named_streets_in_marcy(self):
        for name in ["OLD RIVER RD", "RESIDENTIAL DR", "SEYMOUR RD", "HILLTOP DR", "WILDCAT DR",
                     "TECHNOLOGY DR", "MARCY-SUNY PKWY"]:
            hit = self.gc.county_street(name, "MARCY")
            self.assertIsNotNone(hit, name)
            self.assertEqual(hit["matched"], name)
            self.assertEqual(hit["precision"], "street")
            self.assertLessEqual(hit["geom"].difference(self.gc.poly("MARCY").buffer(self.gc.BUF)).length, .01)
            self.assertIsNone(self.gc.county_street(name, "WHITESTOWN"))
            stored = self.locations[(self.locations.street == name) & (self.locations.city == "MARCY")].iloc[0]
            self.assertEqual(stored.match_method, "county_roads")

    def test_marcy_generic_turnaround_does_not_choose_between_distinct_sites(self):
        self.assertEqual(len(self.gc.county_roads["MARCY", county_name_key("U TURN")]), 2)
        self.assertIsNone(self.gc.county_street("U TURN", "MARCY"))
        stored = self.locations[(self.locations.street == "U TURN") & (self.locations.city == "MARCY")].iloc[0]
        self.assertEqual(stored.precision, "municipality")

    def test_kennedy_complex_estimates_do_not_claim_incident_accuracy(self):
        points = set()
        for suffix in ["HI RISE", "E", "W", "ENTRANCE"]:
            name = "KENNEDY PLAZA APTS " + suffix
            stored = self.locations[(self.locations.street == name) & (self.locations.city == "UTICA")].iloc[0]
            self.assertEqual(stored.precision, "landmark")
            self.assertEqual(stored.match_method, "county_roads")
            self.assertEqual(stored.expected_error_m, "")
            points.add((stored.latitude, stored.longitude))
        self.assertEqual(len(points), 4)

    def test_alphanumeric_house_number_does_not_break_numbered_streets(self):
        self.assertEqual(norm_cad("99999A SEYMOUR AVE"), "SEYMOUR AVE")
        self.assertEqual(norm_cad("6 ST"), "6 ST")
        self.assertEqual(norm_cad("6TH ST"), "6TH ST")

    def test_qualified_highways_never_silently_become_main_roads(self):
        for name in ["ROUTE 49 EB", "ROUTE 49 WB", "ROUTE 291 RAMP", "ROUTE 365 EXIT 33 RAMP"]:
            self.assertEqual(norm_cad(name), name)
        for name, city in [("ROUTE 291 RAMP", "MARCY"), ("ORISKANY BLVD RAMP", "YORKVILLE VILLAGE"),
                           ("ROUTE 12 RAMP", "UTICA")]:
            hit = self.gc.county_street(name, city)
            self.assertIsNotNone(hit, (name, city))
            self.assertIn("RAMP", hit["matched"])
            stored = self.locations[(self.locations.street == name) & (self.locations.city == city)].iloc[0]
            self.assertIn("RAMP", stored.matched_name)
            self.assertTrue(stored.match_method.startswith("county_roads"))

    def test_directional_streets_use_distinct_exact_county_features(self):
        points = []
        for name, city in [("E MAIN ST", "VERONA"), ("W MAIN ST", "VERONA"), ("E LAKE ST", "VIENNA")]:
            hit = self.gc.county_street(name, city)
            self.assertIsNotNone(hit, (name, city))
            self.assertIsNone(self.gc.street(name, city))
            row = self.locations[(self.locations.street == name) & (self.locations.city == city)].iloc[0]
            self.assertEqual(row.match_method, "county_roads")
            points.append((row.latitude, row.longitude))
        self.assertEqual(len(set(points)), 3)

    def test_new_municipal_references_cover_the_largest_gaps(self):
        for name, city in [("WETMORE ST", "NEW YORK MILLS WHITESTOWN"), ("E MAIN ST", "WATERVILLE VILLAGE"),
                           ("RUSSELL AVE", "YORKVILLE VILLAGE"), ("LINE DR", "BOONVILLE VILLAGE"),
                           ("WOODS PARK DR", "NEW HARTFORD"), ("OLD REMSEN RD", "BARNEVELD VILLAGE")]:
            row = self.locations[(self.locations.street == name) & (self.locations.city == city)].iloc[0]
            self.assertEqual(row.precision, "street", (name, city))
            self.assertEqual(row.match_method, "county_roads")
            hit = self.gc.county_street(name, city)
            self.assertLessEqual(hit["geom"].difference(self.gc.poly(city).buffer(self.gc.BUF)).length, .01)

    def test_unsupported_municipality_cannot_match_an_unrelated_county_road(self):
        self.assertIsNone(self.gc.street("DOVER RD", "RUSSIA HERKIMER COUNTY"))
        self.assertIsNone(self.gc.street("NEY AVE", "UNRECOGNIZED PLACE"))

    def test_similarly_scored_different_roads_remain_unresolved(self):
        gc = with_roads({"LONG ALFA RD": LineString([(0, 0), (10, 0)]),
                         "LONG ALFO RD": LineString([(0, 100), (10, 100)])})
        self.assertEqual(gc.resolve("LONG ALFE RD", "TEST"), (None, None))

    def test_rome_county_names_are_scoped_and_clipped(self):
        for name in ["DART CIR", "AIR CITY BLVD", "GEIGER RD", "N DOXTATOR AVE", "S DOXTATOR AVE",
                     "BROADWAY ST", "BOMBER DR", "BATEAUX PL"]:
            hit = self.gc.county_street(name, "ROME INSIDE")
            self.assertIsNotNone(hit, name)
            self.assertEqual(hit["precision"], "street")
            self.assertEqual(hit["method"], "county_roads")
            self.assertLessEqual(hit["geom"].difference(self.gc.poly("ROME INSIDE").buffer(self.gc.BUF)).length, .01)
            self.assertIsNone(self.gc.county_street(name, "WHITESTOWN"))
        self.assertIsNone(self.gc.county_street("DART CIR", "ROME OUTSIDE"))
        self.assertIsNone(self.gc.county_street("ERIE BLVD W", "ROME INSIDE"))
        existing = self.locations[(self.locations.street == "ERIE BLVD W") & (self.locations.city == "ROME INSIDE")].iloc[0]
        self.assertEqual(existing.match_method, "exact")

    def test_rome_facility_locations_do_not_claim_incident_accuracy(self):
        for name in ["PARK DRIVE MNR 2", "REVERE PK", "MOHAWK ACRS NORTH", "FORT STANWIX PK SOUTH", "RCH"]:
            r = self.locations[(self.locations.street == name) & (self.locations.city == "ROME INSIDE")].iloc[0]
            self.assertEqual(r.precision, "landmark", name)
            self.assertEqual(r.match_method, "county_roads", name)
            self.assertEqual(r.expected_error_m, "", name)

    def test_rome_reviewed_corrections_preserve_directions(self):
        for reported, matched in [("BLACK RVER BLVD", "BLACK RIVER BLVD"),
                                  ("ERIE BLVD BLVD W", "ERIE BLVD WEST"), ("NORTH JAMES", "NORTH JAMES ST")]:
            hit = self.gc.county_street(reported, "ROME INSIDE")
            self.assertEqual(hit["matched"], matched)
            self.assertEqual(hit["method"], "county_roads_alias")
            self.assertIsNone(self.gc.county_street(reported, "ROME OUTSIDE"))

    def test_rome_ambiguous_names_are_not_forced_to_a_candidate(self):
        for name, city in [("ERIE BLVD", "ROME INSIDE"), ("FOX ST", "ROME INSIDE"),
                           ("BLACK RIVER RD", "ROME INSIDE"), ("W DOMINICK RD", "ROME INSIDE"),
                           ("U TURN", "ROME OUTSIDE")]:
            self.assertIsNone(self.gc.county_street(name, city))
            r = self.locations[(self.locations.street == name) & (self.locations.city == city)].iloc[0]
            self.assertEqual(r.precision, "municipality", name)

    def test_county_house_numbers_and_ramp_names_do_not_erase_qualifiers(self):
        self.assertEqual(county_name_key("99999B NORTH DOXTATOR AVE"), county_name_key("N DOXTATOR AVE"))
        self.assertEqual(county_name_key("BATEAUX PLACE"), county_name_key("BATEAUX PL"))
        self.assertEqual(county_name_key("STATE ROUTE 49 EAST RAMP"), county_name_key("ROUTE 49 E RAMP"))
        self.assertNotEqual(county_name_key("ROUTE 49 EAST RAMP"), county_name_key("ROUTE 49 WEST RAMP"))
        self.assertNotEqual(county_name_key("ROUTE 49 EAST RAMP"), county_name_key("ROUTE 49"))
        self.assertEqual(county_name_key("ROUTE 26 / ROUTE 365 RAMP"), county_name_key("ROUTE 26 ROUTE 365 RAMP"))
        # Only cleaned names are reviewed for CAD lookup.
        self.assertIsNone(self.gc.county_street("99999 N DOXTATOR AVE", "ROME INSIDE"))
        a = self.gc.county_street(norm_cad("99999 N DOXTATOR AVE"), "ROME INSIDE")
        b = self.gc.county_street("N DOXTATOR AVE", "ROME INSIDE")
        self.assertTrue(a["geom"].equals(b["geom"]))
        self.assertIsNotNone(self.gc.county_street("ROUTE 26 ROUTE 365 RAMP", "ROME OUTSIDE"))

    def test_verona_named_roads_use_local_county_geometry(self):
        for name in ["MERRY ST", "KELLY AVE", "MAPLE AVE", "VOLUNTEER RD", "LAKE SHORE RD SOUTH",
                     "COUNTY HWY 50", "COUNTY ROUTE 50"]:
            hit = self.gc.county_street(name, "VERONA")
            self.assertIsNotNone(hit, name)
            self.assertEqual(hit["precision"], "street")
            self.assertLessEqual(hit["geom"].difference(self.gc.poly("VERONA").buffer(self.gc.BUF)).length, .01)
            self.assertIsNone(self.gc.county_street(name, "WESTMORELAND"))
            r = self.locations[(self.locations.street == name) & (self.locations.city == "VERONA")].iloc[0]
            self.assertEqual(r.precision, "street", name)
        self.assertEqual(self.gc.county_street("COUNTY HWY 50", "VERONA")["matched"], "COUNTY ROUTE 50")

    def test_verona_thruway_aliases_preserve_direction_and_exit(self):
        for reported, matched in [("NY STATE THRUWAY WB", "INTERSTATE 90 WB"),
                                  ("NY STATE THRUWAY EB", "INTERSTATE 90 EB"),
                                  ("NYS THRUWAY EXIT 33", "INTERSTATE 90 EXIT 33"),
                                  ("NY STATE THRUWAY EXIT 33 RAMP", "INTERSTATE 90 EXIT 33 RAMP")]:
            hit = self.gc.county_street(reported, "VERONA")
            self.assertEqual(hit["matched"], matched)
            self.assertEqual(hit["precision"], "street")
        east = self.gc.county_street("NY STATE THRUWAY EB", "VERONA")
        west = self.gc.county_street("NY STATE THRUWAY WB", "VERONA")
        self.assertGreater(east["geom"].length, 10000)
        self.assertGreater(west["geom"].length, 10000)
        self.assertFalse(east["geom"].equals(west["geom"]))
        for name in ["U TURN", "NY STATE THRUWAY RAMP"]:
            self.assertIsNone(self.gc.county_street(name, "VERONA"))
            r = self.locations[(self.locations.street == name) & (self.locations.city == "VERONA")].iloc[0]
            self.assertEqual(r.precision, "municipality")

    def test_verona_facilities_and_parking_do_not_claim_incident_accuracy(self):
        for name in ["MARION MANOR", "MARION MNR", "TURNING STONE CASINO RESORT",
                     "VILLAGES AT STONEY CREEK", "NYS THRUWAY WB PARKING", "NYS THRUWAY EB PARKING"]:
            r = self.locations[(self.locations.street == name) & (self.locations.city == "VERONA")].iloc[0]
            self.assertEqual(r.precision, "landmark", name)
            self.assertTrue(r.match_method.startswith("county_roads"), name)
            self.assertEqual(r.expected_error_m, "", name)

    def test_westmoreland_named_streets_are_local_and_preserve_qualifiers(self):
        for name in ["STOP 7 RD", "ABBE BLVD SOUTH", "DENSLOW DR", "BLACKBERRY PATCH RD", "CHURCH ST"]:
            hit = self.gc.county_street(name, "WESTMORELAND")
            self.assertIsNotNone(hit, name)
            self.assertEqual(hit["matched"], name)
            self.assertEqual(hit["precision"], "street")
            self.assertGreater(hit["geom"].intersection(self.gc.poly("WESTMORELAND")).length, 0)
            self.assertLessEqual(hit["geom"].difference(self.gc.poly("WESTMORELAND").buffer(self.gc.BUF)).length, .01)
            self.assertIsNone(self.gc.county_street(name, "VERONA"))
            r = self.locations[(self.locations.street == name) & (self.locations.city == "WESTMORELAND")].iloc[0]
            self.assertEqual(r.precision, "street", name)
        self.assertIsNone(self.gc.county_street("ABBE BLVD", "WESTMORELAND"))
        self.assertIsNone(self.gc.county_street("STOP 8 RD", "WESTMORELAND"))

    def test_westmoreland_thruway_aliases_keep_directions_and_exit_number(self):
        for reported, matched in [("NY STATE THRUWAY EB", "INTERSTATE 90 EB"),
                                  ("NY STATE THRUWAY WB", "INTERSTATE 90 WB"),
                                  ("NYS THRUWAY EXIT 32", "INTERSTATE 90 EXIT 32"),
                                  ("NY STATE THRUWAY EXIT 32 RAMP", "INTERSTATE 90 EXIT 32 RAMP"),
                                  ("NYS THRUWAY EXIT 32 RAMP", "INTERSTATE 90 EXIT 32 RAMP")]:
            hit = self.gc.county_street(reported, "WESTMORELAND")
            self.assertEqual(hit["matched"], matched)
            self.assertEqual(hit["precision"], "street")
            self.assertLessEqual(hit["geom"].difference(self.gc.poly("WESTMORELAND").buffer(self.gc.BUF)).length, .01)
            if "EXIT 32" in reported:
                self.assertIsNone(self.gc.county_street(reported, "VERONA"))
        east = self.gc.county_street("NY STATE THRUWAY EB", "WESTMORELAND")
        west = self.gc.county_street("NY STATE THRUWAY WB", "WESTMORELAND")
        self.assertFalse(east["geom"].equals(west["geom"]))
        self.assertIsNone(self.gc.county_street("NY STATE THRUWAY RAMP", "WESTMORELAND"))
        r = self.locations[(self.locations.street == "NY STATE THRUWAY RAMP") & (self.locations.city == "WESTMORELAND")].iloc[0]
        self.assertEqual(r.precision, "municipality")

    def test_westmoreland_service_area_is_an_approximate_facility(self):
        for name in ["ONEIDA SERVICE CENTER", "THRUWAY SERVICE ENTRANCE"]:
            r = self.locations[(self.locations.street == name) & (self.locations.city == "WESTMORELAND")].iloc[0]
            self.assertEqual(r.precision, "landmark", name)
            self.assertTrue(r.match_method.startswith("county_roads"), name)
            self.assertEqual(r.expected_error_m, "", name)
        a = self.gc.county_street("ONEIDA SERVICE CENTER", "WESTMORELAND")
        b = self.gc.county_street("THRUWAY SERVICE ENTRANCE", "WESTMORELAND")
        self.assertFalse(a["geom"].equals(b["geom"]))

    def test_kirkland_county_streets_preserve_local_names_and_directions(self):
        for name in ["GREEN APPLE WAY", "MAIN QUAD LN", "MUSEUM LN", "STAFFORD CIR N", "STAFFORD CIR NORTH",
                     "STAFFORD CIR S", "LEWISTON GARDENS RD", "BUNDY CIR", "FARMDALE RD", "FOUNTAIN VW"]:
            hit = self.gc.county_street(name, "KIRKLAND")
            self.assertIsNotNone(hit, name)
            self.assertEqual(hit["precision"], "street")
            self.assertGreater(hit["geom"].intersection(self.gc.poly("KIRKLAND")).length, 0)
            self.assertLessEqual(hit["geom"].difference(self.gc.poly("KIRKLAND").buffer(self.gc.BUF)).length, .01)
            self.assertIsNone(self.gc.county_street(name, "CLINTON VILLAGE"))
            r = self.locations[(self.locations.street == name) & (self.locations.city == "KIRKLAND")].iloc[0]
            self.assertEqual(r.precision, "street", name)
        north = self.gc.county_street("STAFFORD CIR N", "KIRKLAND")
        south = self.gc.county_street("STAFFORD CIR S", "KIRKLAND")
        self.assertFalse(north["geom"].equals(south["geom"]))
        self.assertIsNone(self.gc.county_street("STAFFORD CIR", "KIRKLAND"))
        self.assertIsNone(self.gc.county_street("STAFFORD RD N", "KIRKLAND"))

    def test_utica_street_keeps_kirkland_and_clinton_reporting_areas(self):
        roads = []
        for city in ["KIRKLAND", "CLINTON VILLAGE"]:
            hit = self.gc.county_street("UTICA ST", city)
            self.assertEqual(hit["matched"], "UTICA ST")
            self.assertLessEqual(hit["geom"].difference(self.gc.poly(city).buffer(self.gc.BUF)).length, .01)
            roads.append(hit["geom"])
            r = self.locations[(self.locations.street == "UTICA ST") & (self.locations.city == city)].iloc[0]
            self.assertEqual(r.precision, "street")
        self.assertFalse(roads[0].equals(roads[1]))
        for name in ["W PARK AVE", "BASSETT"]:
            self.assertIsNone(self.gc.county_street(name, "CLINTON VILLAGE"))
            r = self.locations[(self.locations.street == name) & (self.locations.city == "CLINTON VILLAGE")].iloc[0]
            self.assertEqual(r.precision, "municipality", name)
        r = self.locations[(self.locations.street == "SUNSET DR") & (self.locations.city == "CLINTON VILLAGE")].iloc[0]
        self.assertEqual(r.precision, "street")

    def test_new_carriage_house_keeps_facility_and_new_old_distinction(self):
        hit = self.gc.county_street("NEW CARRIAGE HOUSE APTS", "KIRKLAND")
        self.assertEqual(hit["matched"], "NEW CARRIAGE HOUSE APTS")
        self.assertEqual(hit["precision"], "landmark")
        self.assertIsNone(self.gc.county_street("OLDE CARRIAGE HOUSE APTS", "KIRKLAND"))
        r = self.locations[(self.locations.street == "NEW CARRIAGE HOUSE APTS") & (self.locations.city == "KIRKLAND")].iloc[0]
        self.assertEqual(r.precision, "landmark")
        self.assertEqual(r.expected_error_m, "")

    def test_camden_village_gaps_use_exact_local_street_geometry(self):
        for name in ["RIPLEY DR", "FLORENCE HILL RD", "DELANEY DR"]:
            hit = self.gc.county_street(name, "CAMDEN VILLAGE")
            self.assertIsNotNone(hit, name)
            self.assertEqual(hit["matched"], name)
            self.assertEqual(hit["precision"], "street")
            self.assertGreater(hit["geom"].intersection(self.gc.poly("CAMDEN VILLAGE")).length, 0)
            self.assertLessEqual(hit["geom"].difference(self.gc.poly("CAMDEN VILLAGE").buffer(self.gc.BUF)).length, .01)
            self.assertIsNone(self.gc.county_street(name, "CAMDEN"))
            r = self.locations[(self.locations.street == name) & (self.locations.city == "CAMDEN VILLAGE")].iloc[0]
            self.assertEqual(r.precision, "street", name)
            self.assertEqual(r.match_method, "county_roads", name)
        self.assertIsNone(self.gc.county_street("RIPLEY RD", "CAMDEN VILLAGE"))

    def test_outside_whole_road_fallback_is_rejected(self):
        for name, city in [("OLD STATE RD", "TRENTON"), ("ROUTE 49", "WHITESTOWN"),
                           ("ROME NEW LONDON RD", "ROME OUTSIDE")]:
            hit = self.gc.street(name, city)
            if hit is not None:  # A valid local spelling match is also acceptable.
                self.assertEqual(hit["precision"], "street")
                p = self.gc.place_on(hit)[0]
                self.assertLessEqual(Point(p).distance(self.gc.poly(city)), self.gc.BUF + 1)

    def test_missing_direction_does_not_choose_between_east_and_west(self):
        self.assertEqual(self.gc.resolve("ERIE BLVD", "ROME INSIDE"), (None, None))

    def test_all_street_estimates_respect_municipality_tolerance(self):
        for r in self.locations[self.locations.precision.isin(["street", "street_nearby"])].itertuples():
            muni = self.gc.poly(r.city) if r.city else None
            if muni is not None:
                self.assertEqual(r.precision, "street", (r.street, r.city))
                distance = to_m(Point(float(r.longitude), float(r.latitude))).distance(muni)
                self.assertLessEqual(distance, self.gc.BUF + 1, (r.street, r.city, distance))

    def test_clipping_preserves_address_density(self):
        first = LineString([(-100, 0), (100, 0)])
        second = LineString([(0, 100), (100, 100)])
        gc = with_addresses((first, 100), (second, 50))
        area = box(0, -1, 100, 101)
        hit = dict(matched="TEST", geom=unary_union([first.intersection(area), second]), area=area)
        def check_weights(pts, ws):
            np.testing.assert_allclose(ws[pts[:, 1] == 0].sum(), 50)
            np.testing.assert_allclose(ws[pts[:, 1] == 100].sum(), 50)
            return medoid(pts, ws)
        with patch("geocode.medoid", side_effect=check_weights):
            gc.place_on(hit)

    def test_implausible_address_ranges_do_not_dominate(self):
        suspect = LineString([(0, 0), (58, 0)])
        normal = LineString([(0, 100), (100, 100)])
        gc = with_addresses((suspect, 4812), (normal, 50))
        p, _, _ = gc.place_on(dict(matched="TEST", geom=unary_union([suspect, normal]), area=None))
        self.assertGreater(p[1], 90)

    def test_related_facility_is_not_an_exact_landmark(self):
        self.assertIsNone(self.gc.landmark("TURNING STONE CASINO RESORT", "VERONA"))
        landmarks = self.locations[self.locations.precision == "landmark"]
        self.assertTrue(landmarks.expected_error_m.eq("").all())
        self.assertFalse(landmarks.matched_name.str.contains("Heliport", case=False).any())

    def stored(self, street, city):
        return self.locations[(self.locations.street == street) & (self.locations.city == city)].iloc[0]

    def test_adjoining_spelling_variants_are_one_road(self):
        for name, city, length in [("ROME TABERG RD", "ROME OUTSIDE", 7000), ("ROME TABERG RD", "ROME INSIDE", 7000),
                                   ("ROME WESTERNVILLE RD", "ROME OUTSIDE", 3500), ("OBRIEN RD", "FORESTPORT", 4000),
                                   ("STOKES WESTERNVILLE RD", "WESTERN", 7000), ("LAKE VIEW RD", "FORESTPORT", 2000)]:
            row = self.stored(name, city)
            self.assertGreater(float(row.street_length_m), length, (name, city))
            self.assertGreater(float(row.expected_error_m), 300, (name, city))
            hit = self.gc.street(name, city)
            for spelling in self.gc.by_key[match_key(name)]:
                missed = self.gc.geom[spelling].intersection(hit["area"]).difference(hit["geom"].buffer(1))
                self.assertLess(missed.length, 1, (spelling, city))

    def test_distant_spelling_variants_are_not_merged(self):
        near, far = LineString([(0, 0), (200, 0)]), LineString([(4600, 0), (4800, 0)])
        gc = with_roads({"ALFAVIEW AVE": near, "ALFA VIEW AVE": far})
        hit = gc.street("ALFAVIEW AVE", "TEST")
        self.assertTrue(hit["geom"].equals(near))
        self.assertEqual(hit["pieces"], 2)  # The exact spelling is kept but flagged as ambiguous.
        self.assertIsNone(gc.street("ALFA-VIEW AVE", "TEST"))
        gc = with_roads({"ALFAVIEW AVE": near, "ALFA VIEW AVE": LineString([(200, 0), (900, 0)])})
        hit = gc.street("ALFA-VIEW AVE", "TEST")
        self.assertEqual((hit["geom"].length, hit["pieces"]), (900, 1))
        row = self.stored("PLEASANTVIEW AVE", "NEW HARTFORD")
        self.assertLess(float(row.street_length_m), 250)
        self.assertEqual(float(row.n_pieces), 2)

    def test_unqualified_routes_do_not_bind_to_a_cad_stub(self):
        for name, city, length in [("ROUTE 12", "DEERFIELD", 17000), ("ROUTE 49", "ROME OUTSIDE", 16000),
                                   ("ROUTE 69", "ROME OUTSIDE", 20000), ("ROUTE 46", "ROME OUTSIDE", 20000),
                                   ("HARBOR LOCK RD", "UTICA", 900)]:
            row = self.stored(name, city)
            self.assertGreater(float(row.street_length_m), length, (name, city))
            self.assertGreater(float(row.expected_error_m), 200, (name, city))
        self.assertEqual(self.gc.county_street("ROUTE 12", "DEERFIELD")["matched"],
                         "STATE ROUTE 12 / STATE ROUTE 12 NB / STATE ROUTE 12 SB")
        for name, city in [("ROUTE 69", "ROME OUTSIDE"), ("ROUTE 46", "ROME OUTSIDE"), ("HARBOR LOCK RD", "UTICA")]:
            self.assertIsNone(self.gc.county_street(name, city), name)
        # A short named street that follows the reporting boundary is a valid CAD extent, and ramps stay ramps.
        self.assertEqual(self.gc.county_street("ROME NEW LONDON RD", "ROME INSIDE")["matched"], "ROME NEW LONDON RD")
        self.assertEqual(self.gc.county_street("ROUTE 12 RAMP", "UTICA")["matched"], "STATE ROUTE 12 RAMP")

    def test_address_ranges_count_once_under_any_road_name(self):
        west, east = LineString([(0, 0), (500, 0)]), LineString([(500, 0), (1000, 0)])
        crossing = LineString([(250, -200), (250, 200)])
        gc = Geocoder.__new__(Geocoder)
        gc.set_addresses([("w", west, [range(1, 21, 2)]), ("e", east, [range(101, 301, 2), range(100, 300, 2)]),
                          ("e", east, [range(101, 301, 2)]), ("x", crossing, [range(1, 201, 2)])])
        road = unary_union([west, east])
        self.assertEqual(sum(n for _, n in gc.addresses_on(road, None)), 210)
        self.assertGreater(gc.place_on(dict(matched="ROUTE 1", geom=road, area=None))[0][0], 600)
        hit = self.gc.street("ROUTE 12", "SANGERFIELD")
        self.assertGreater(sum(n for _, n in self.gc.addresses_on(hit["geom"], hit["area"])), 1500)

    def test_landmark_does_not_add_specific_words(self):
        self.assertIsNone(self.gc.landmark("ONEIDA LAKE", "VIENNA"))
        self.assertIsNone(self.gc.landmark("ONEIDA LAKE BEACH", "VIENNA"))
        self.assertEqual(self.stored("ONEIDA LAKE", "VIENNA").precision, "municipality")
        self.assertEqual(self.gc.landmark("GLENSIDE CEMETERY", "NEW YORK MILLS WHITESTOWN")[1], "Glenside Cmtry")
        point = self.gc.poly("BOONVILLE VILLAGE").representative_point()
        with patch.object(self.gc, "landmarks", [("THE TEST PARK COMPLEX", "The Test Park Complex", point)]):
            self.assertEqual(self.gc.landmark("TEST PARK", "BOONVILLE VILLAGE")[1], "The Test Park Complex")

    def test_county_and_state_routes_with_one_number_are_different_roads(self):
        self.assertEqual([norm_tiger(n) for n in ["Co Rd 69", "Co Hwy 69", "State Rte 69", "US Hwy 20"]],
                         ["COUNTY ROUTE 69", "COUNTY ROUTE 69", "ROUTE 69", "ROUTE 20"])
        state, county = self.gc.street("ROUTE 69", "ANNSVILLE"), self.gc.street("COUNTY ROUTE 69", "ANNSVILLE")
        self.assertEqual(state["pieces"], 1)
        self.assertLess(state["geom"].intersection(county["geom"]).length, 1)
        self.assertIsNone(self.gc.street("ROUTE 51", ""))  # Only a county route carries this number here,
        self.assertIsNone(self.gc.street("COUNTY ROUTE 51", ""))  # and neighboring counties reuse the numbers.

    def test_error_is_blank_without_an_estimate_and_never_zero(self):
        crossings = self.locations[self.locations.precision == "intersection"]
        self.assertGreater(len(crossings), 0)
        self.assertTrue(crossings[["expected_error_m", "max_error_m"]].eq("").all().all())
        errors = self.locations[self.locations.precision.isin(["street", "street_nearby"])].expected_error_m
        self.assertGreaterEqual(errors.astype(float).min(), 25)

    def test_reference_names_carry_no_house_numbers(self):
        for name in ["123 MAIN ST", "MAIN ST 1000", "12B MAIN ST", "MAIN ST 12B", "SAMPLE WAY 1000"]:
            self.assertTrue(has_house_number(name), name)
        for name in ["ROUTE 12", "ROUTE 12B", "INTERSTATE 90 EXIT 31", "6 ST", "2ND ST", "DRIVE 35"]:
            self.assertFalse(has_house_number(name), name)
        found = 0
        for city, filename in COUNTY_REFERENCES.items():
            reference = json.loads((ROOT / "geo/reference" / filename).read_text(encoding="utf-8"))
            aliases = {**reference.get("reviewed_aliases", {}), **COUNTY_NAME_ALIASES.get(city, {})}
            found += sum(map(has_house_number, [*reference["requested_names"], *aliases, *aliases.values()]))
        self.assertEqual(found, 0)
        self.assertEqual(self.gc.county_street("WILL SMITH WAY", "UTICA")["matched"], "WILL SMITH WAY")


class PublicCoordinateTests(unittest.TestCase):
    def test_printed_coordinates_are_rounded_everywhere(self):
        estimate = dict(street="MAIN ST", city="TEST", city_raw="TEST", latitude="", longitude="",
                        geo_latitude="43.123456", geo_longitude="-75.123456", geo_precision="street")
        lat, lon = "43.16276877161877", "-75.92598121626212"
        printed = dict(estimate, street="", latitude=lat, longitude=lon, geo_latitude=lat, geo_longitude=lon,
                       geo_precision="coordinates")
        source = pd.DataFrame([estimate, printed, dict(printed, city="OTHER"),
                               dict(estimate, street="43.19215;-75.73212", geo_precision="municipality")])
        out = build_map_data.public_coordinates(source)
        self.assertEqual(out.loc[1, ["latitude", "longitude", "geo_latitude", "geo_longitude"]].tolist(),
                         [43.163, -75.926, 43.163, -75.926])
        self.assertEqual(out.street[3], "43.192;-75.732")
        self.assertEqual(out.geo_latitude[0], 43.123456)  # An estimate from road geometry is not a printed coordinate.
        self.assertEqual(out.city.tolist(), source.city.tolist())
        self.assertEqual(source.latitude[1], lat)
        for text in ["259.6 EB NY STATE THRUWAY", "ROUTE 12B", "MAIN ST"]:
            self.assertEqual(build_map_data.public_text(text), text)

    def test_packed_map_has_no_precise_printed_coordinates(self):
        data = json.loads((ROOT / "geo/map_data.json").read_text(encoding="utf-8"))
        printed = [loc for loc in data["locations"] if loc[4] == "coordinates"]
        self.assertGreater(len(printed), 0)
        for lat, lon in [*(loc[:2] for loc in printed), *data["reportedCoordinates"].values()]:
            self.assertEqual((lat, lon), (round(lat, 3), round(lon, 3)))
        self.assertTrue(all(loc[2] == loc[7] == "" for loc in printed))  # No street label borrowed from a shared point.
        self.assertEqual({loc[5] for loc in data["locations"] if loc[4] in ("coordinates", "intersection", "landmark")}, {None})
        text = [*data["streets"], *data["reportedCities"].values(), *(loc[2] for loc in data["locations"])]
        self.assertEqual(sum(bool(re.search(r"\d{2}\.\d{4,}", value)) for value in text), 0)

    def test_reported_coordinates_have_no_error_estimate(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            for name in ["output", "geo"]:
                (root / name).mkdir()
            records, blank = root / "output/oneida_911_records.csv", dict(street="", city="", latitude="", longitude="")
            pd.DataFrame([dict(blank, latitude=43.1627687, longitude=-75.9259812, location_missing=False)]).to_csv(records, index=False)
            pd.DataFrame([dict(blank, precision="none", match_method="", expected_error_m="")]).to_csv(
                root / "geo/locations.csv", index=False)
            with patch.object(attach_geocodes, "ROOT", root), redirect_stdout(io.StringIO()):
                attach_geocodes.main()
            row = pd.read_csv(records, keep_default_na=False, dtype=str).iloc[0]
        self.assertEqual((row.geo_precision, row.geo_expected_error_m), ("coordinates", ""))
        self.assertEqual(row.geo_latitude, "43.1627687")  # Local records stay precise.


if __name__ == "__main__":
    unittest.main()

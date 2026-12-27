"""Build a small made-up extraction from start to finish. No private data or reference files are needed."""
import contextlib
import importlib.util
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("build_dataset", ROOT / "build_dataset.py")
build = importlib.util.module_from_spec(spec)
spec.loader.exec_module(build)

UTICA, SHERIFF = "Utica Police Department", "Oneida County Sheriffs Office"


def report(name, day, *dispatches, fmt="B"):
    """Raw rows for one report. A dispatch is (MM/DD/YYYY HH:MM, agency, call type, location, city)."""
    return [dict(source_file=f"reports/{name}", report_date=day, report_format=fmt, page=1, row_in_file=i,
                 agency_group=agency if fmt == "B" else "", datetime=stamp.replace(" ", "\n"), agency=agency,
                 response_type=kind, location=location, city=city)
            for i, (stamp, agency, kind, location, city) in enumerate(dispatches, 1)]


def run(*reports):
    """-> (records, stdout, stderr) from build_dataset.main() in a temporary folder."""
    with tempfile.TemporaryDirectory() as folder, patch.object(build, "OUT", Path(folder)), \
            contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()) as err:
        pd.DataFrame([row for rows in reports for row in rows]).to_csv(Path(folder) / "raw_records.csv", index=False)
        build.main()
        return pd.read_csv(Path(folder) / "oneida_911_records.csv", keep_default_na=False), out.getvalue(), err.getvalue()


class BuildDatasetTests(unittest.TestCase):
    def test_house_numbers_separate_incidents_but_are_not_published(self):
        day = "01/10/2026 "
        df, out, err = run(report("January-10-2026.pdf", "2026-01-10",
                                  (day + "10:00", UTICA, "FIGHT", "12 SAMPLE ST", "UTICA"),
                                  (day + "10:00", SHERIFF, "FIGHT", "12 SAMPLE ST", "UTICA"),
                                  (day + "10:01", UTICA, "FIGHT", "9876 SAMPLE ST", "UTICA"),
                                  (day + "10:02", UTICA, "FIGHT", "SAMPLE NAME WAY 9875", "UTICA"),
                                  (day + "10:03", UTICA, "FIGHT", "SAMPLE RD APT 9874", "UTICA"),
                                  (day + "10:04", UTICA, "FIGHT", "43.19;-75.73", "UTICA")))
        self.assertEqual(df.street.tolist(), ["SAMPLE ST"] * 3 + ["SAMPLE NAME WAY", "SAMPLE RD", ""])
        self.assertEqual(df.location_raw.tolist()[:5], df.street.tolist()[:5])
        self.assertNotRegex(df.to_csv() + out + err, "987[456]")
        self.assertEqual(df.incident_cluster_id.tolist(), [1, 1, 2, 3, 4, 5])
        self.assertEqual(df.agencies_in_cluster.tolist(), [2, 2, 1, 1, 1, 1])
        self.assertEqual(df[["latitude", "longitude"]].astype(str).values.tolist()[4:], [["", ""], ["43.19", "-75.73"]])

    def test_report_copies_count_once_but_repeated_rows_stay(self):
        rows = [("01/10/2026 10:00", UTICA, "FIGHT", "SAMPLE ST", "UTICA")] * 2
        df, out, _ = run(report("January-9-2026.pdf", "2026-01-10", *rows), report("January-10-2026.pdf", "2026-01-10", *rows))
        self.assertEqual(df.source_file.tolist(), ["reports/January-10-2026.pdf"] * 2)
        self.assertIn("duplicate-report rows dropped 2", out)

    def test_reissue_replaces_every_row_of_older_versions(self):
        same = ("01/10/2026 10:00", UTICA, "FIGHT", "SAMPLE ST", "UTICA")
        removed = ("01/10/2026 11:00", UTICA, "FRAUD", "SAMPLE ST", "UTICA")
        changed = ("01/10/2026 12:00", UTICA, "LOCKOUT", "SAMPLE ST", "UTICA")
        added = ("01/10/2026 13:00", UTICA, "PARKING SUMMONS", "SAMPLE ST", "UTICA")
        other = ("01/11/2026 09:00", UTICA, "DATA", "SAMPLE ST", "UTICA")
        name = "January-10-2026"
        # Version 10 also has to win over version 2, which sorts after it as text.
        df, out, _ = run(report(name + "-v10.pdf", "2026-01-10", same, (changed[0], SHERIFF, *changed[2:]), added),
                         report(name + ".pdf", "2026-01-10", same, removed, changed),
                         report(name + "-v2.pdf", "2026-01-10", same, removed),
                         report("January-11-2026.pdf", "2026-01-11", other))
        self.assertEqual(df.response_type.tolist(), ["FIGHT", "LOCKOUT", "PARKING SUMMONS", "DATA"])
        self.assertEqual(df.agency.tolist()[1], "Oneida County Sheriff's Office")
        self.assertEqual(df.report_version.tolist(), [10, 10, 10, 1])
        self.assertEqual(df.record_id.tolist(), [1, 2, 3, 4])
        self.assertIn("superseded-version rows dropped 5", out)

    def test_clusters_are_bounded_from_their_first_dispatch(self):
        def cluster(*times, location="SAMPLE ST", city="UTICA"):
            df, _, _ = run(report("January-10-2025.pdf", "2025-01-10",
                                  *(("01/10/2025 " + t, UTICA, "FIGHT", location, city) for t in times), fmt="A"))
            return df.incident_cluster_id.tolist()
        self.assertEqual(cluster("10:00:00", "10:01:30", "10:02:00", "10:02:01"), [1, 1, 1, 2])
        self.assertEqual(cluster("10:00:00", "10:00:05", "10:00:06", location=""), [1, 1, 2])
        self.assertEqual(cluster("10:00:00", "10:00:00", location="", city=""), [1, 2])

    def test_year_rollover(self):
        df, _, _ = run(report("January-1-2026.pdf", "2026-01-01",
                              ("01/01/2026 00:01", SHERIFF, "FIGHT", "SAMPLE ST", "UTICA")),
                       report("December-31-2025.pdf", "2025-12-31",
                              ("12/31/2025 23:59", UTICA, "FIGHT", "SAMPLE ST", "UTICA")))
        columns = ["year", "month", "day", "day_of_week", "week_of_year", "day_of_year", "is_weekend"]
        self.assertEqual(df[columns].values.tolist(), [[2025, 12, 31, 2, 1, 365, False], [2026, 1, 1, 3, 1, 1, False]])
        self.assertEqual(df.incident_cluster_id.tolist(), [1, 1])
        self.assertEqual(df.agencies_in_cluster.tolist(), [2, 2])

    def test_new_county_labels_warn_without_stopping_the_build(self):
        day = "01/10/2026 "
        df, out, err = run(report("January-10-2026.pdf", "2026-01-10",
                                  (day + "10:00", UTICA, "SAMPLE NEW TYPE", "SAMPLE ST", "UTICA"),
                                  (day + "11:00", UTICA, "FIGHT", "SAMPLE ST", "NOWHERE VILLAGE"),
                                  (day + "12:00", UTICA, "FIGHT", "SAMPLE ST", "CLINTON VILLAGE")))
        self.assertEqual(df.category.tolist(), ["UNCATEGORIZED", "VIOLENT_CRIME", "VIOLENT_CRIME"])
        self.assertEqual(df.city.tolist(), ["UTICA", "NOWHERE VILLAGE", "CLINTON VILLAGE"])
        self.assertEqual(df[["town", "village", "county", "outside_county"]].values.tolist(),
                         [["UTICA", "", "ONEIDA", False], ["", "", "", False], ["KIRKLAND", "CLINTON", "ONEIDA", False]])
        # The workflow redirects stdout to a file, so annotations must reach stderr.
        self.assertEqual(err.splitlines(), ["::warning::Call types without a category: SAMPLE NEW TYPE (1)",
                                            "::warning::Villages without a town mapping: NOWHERE VILLAGE (1)"])
        self.assertNotIn("::warning::", out)

    def test_harmonized_types_have_a_category_and_no_warning(self):
        expected = [("MVA-HIT/RUN", "MVA-HIT&RUN", "TRAFFIC"), ("BOMB/CBRN\nTHREAT", "BOMB THREAT", "VIOLENT_CRIME"),
                    ("CARJACKING", "CARJACKING", "VIOLENT_CRIME"), ("EVICTION", "EVICTION", "DOMESTIC_DISPUTE"),
                    ("PROCESS SERVICE", "PROCESS SERVICE", "ADMIN_PROACTIVE"),
                    ("PROPERTY EXECUTION", "PROPERTY EXECUTION", "ADMIN_PROACTIVE"), ("ESCAPE", "ESCAPE", "PUBLIC_ORDER"), ("26A09-SICK PERSON", "26A09-SICK PERSON", "MEDICAL")]
        df, _, err = run(report("January-10-2026.pdf", "2026-01-10",
                                *((f"01/10/2026 1{i}:00", UTICA, e[0], "SAMPLE ST", "UTICA") for i, e in enumerate(expected))))
        self.assertEqual(list(zip(df.response_type, df.category)), [e[1:] for e in expected])
        self.assertEqual(err, "")

    def test_state_police_stations_count_as_one_agency(self):
        stations = ["Police Oneida", "Police Marcy", "Police Lee", "Police Remsen", "Police Sylvan Bea",
                    "Police Waterville", "Police Sullivan", "Old Forge"]
        others = ["New York State Park Police", "New York State University Police", "NYS Environmental Conservation P"]
        names = ["New York State " + s for s in stations] + others
        df, _, _ = run(report("January-10-2026.pdf", "2026-01-10",
                              *(("01/10/2026 10:00", name, "FIGHT", "SAMPLE ST", "UTICA") for name in names)))
        self.assertEqual(df.agency.tolist(), ["New York State Police"] * 8 + others[:2] + ["NYS Environmental Conservation Police"])
        self.assertEqual(set(df.agency_type[:8]), {"STATE_POLICE"})
        self.assertEqual(df.agency_raw.tolist(), names)
        self.assertEqual(set(df.agencies_in_cluster), {4})


if __name__ == "__main__":
    unittest.main()

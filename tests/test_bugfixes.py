"""Regression tests for the 2026-12 verification bug fixes (#38-#49).

Network-free: parsers run on archived snapshot fixtures, DB tests use
throwaway databases in temp dirs.
"""
import csv
import io
import sqlite3
import sys
import tempfile
import unittest
from datetime import date, datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import gazette_db  # noqa: E402
from gazette_db import init_db  # noqa: E402
from url_patterns import parse_extraordinary_url, try_decode_base64_param  # noqa: E402


class TestUrlPatterns(unittest.TestCase):
    def test_hyphenated_eras(self):
        base = "https://www.stationeryprinting.tn.gov.in/extraordinary"
        self.assertEqual(
            parse_extraordinary_url(f"{base}/2008/358-Ex-VI-1.pdf")["format_era"],
            "2008")
        self.assertEqual(
            parse_extraordinary_url(f"{base}/2015/100-Ex-VI-2.pdf")["format_era"],
            "2009-2016")
        self.assertEqual(
            parse_extraordinary_url(f"{base}/2020/100_Ex_II_2.pdf")["format_era"],
            "2017-2022")
        self.assertEqual(
            parse_extraordinary_url(f"{base}/2023/116_Ex_IV_2_2023.pdf")["format_era"],
            "2023+")

    def test_unpadded_base64(self):
        self.assertEqual(try_decode_base64_param("MjAyNg"), "2026")
        self.assertEqual(try_decode_base64_param("MjAyNg=="), "2026")
        self.assertEqual(try_decode_base64_param("NDk"), "49")
        # Plain text / numbers are not mangled.
        self.assertEqual(try_decode_base64_param("2026"), "2026")
        self.assertEqual(try_decode_base64_param("gazette"), "gazette")
        self.assertEqual(try_decode_base64_param("panchayat"), "panchayat")


class TestReportCsv(unittest.TestCase):
    def test_csv_format(self):
        import scraper

        with tempfile.TemporaryDirectory() as d:
            db = Path(d) / "t.db"
            old_path = gazette_db.DB_PATH
            gazette_db.DB_PATH = db
            try:
                init_db(str(db))
                conn = gazette_db.get_db(str(db))
                conn.execute(
                    "INSERT INTO extraordinary (issue_no, issue_date,"
                    " gazette_number, category, uid, url, http_status)"
                    " VALUES (7, '2026-01-05', 'Part VI-1', 'C', 'u7',"
                    " 'https://x/7.pdf', 200)")
                conn.commit()
                conn.close()
                out = scraper.generate_report("csv")
            finally:
                gazette_db.DB_PATH = old_path
        rows = list(csv.DictReader(io.StringIO(out)))
        self.assertEqual(rows[0]["table"], "extraordinary")
        self.assertEqual(rows[0]["year"], "2026")
        self.assertEqual(rows[0]["total"], "1")
        self.assertEqual(rows[0]["live"], "1")
        self.assertTrue(scraper.generate_report("text").startswith("="))


class TestTnLibSoup(unittest.TestCase):
    def test_vantage_parser_reads_malformed_snapshot(self):
        snap = (ROOT / "data" / "wayback_snapshots"
                / "extraordinary_2023_20230401004023.html")
        if not snap.exists():
            self.skipTest("snapshot fixture missing")
        from vantage_latest import parse_extraordinary

        rows = parse_extraordinary(snap.read_bytes())
        # html.parser + first-table selection returned 1 row.
        self.assertGreater(len(rows), 100)

    def test_make_soup_uses_lxml(self):
        from tn_lib import make_soup

        soup = make_soup("<table><tr><td>a</td></tr></table>")
        self.assertEqual(soup.find("td").get_text(), "a")


class TestScrapeOrdinaryDates(unittest.TestCase):
    def test_merge_keeps_date_dtype_homogeneous(self):
        import pandas as pd
        import scrape_ordinary as so

        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "GazatteIssues_2026.csv"
            path.write_text(
                "Issue No,Issue No and Date,Date,URL\n"
                "1,1 - dt. 07-01-2026,2026-01-07,https://x/1\n",
                encoding="utf-8")
            existing = so.read_existing(path)
            fresh = pd.DataFrame(
                [{"Issue No": "2", "Issue No and Date": "2 - dt. 14-01-2026",
                  "Date": "2026-01-14", "URL": "https://x/2"}],
                columns=["Issue No", "Issue No and Date", "Date", "URL"],
                dtype=str)
            merged = so.merge_year_frames(existing, fresh, ["URL"])
            self.assertEqual({type(v).__name__ for v in merged["Date"]}, {"str"})
            self.assertEqual(list(merged["Date"]), ["2026-01-07", "2026-01-14"])


class TestBuildDaily(unittest.TestCase):
    def test_nav_links_go_one_level(self):
        import build_daily

        page = build_daily.page_shell("t", "body")
        self.assertNotIn('href="../../', page)
        self.assertIn('href="../index.html"', page)
        self.assertIn('href="../data.html"', page)
        self.assertIn('href="./">Daily', page)

    def test_day_page_header_matches_rendered_rows(self):
        import build_daily

        rows = {"gcc_cr": [{"URL": "https://x/1", "title": "A"},
                           {"URL": "https://x/2", "title": "B"}]}
        page = build_daily.build_day_page(date(2026, 12, 13), rows, {})
        self.assertIn("<p>2 new document(s) across 1 source(s).", page)

    def test_index_counts_not_none(self):
        import build_daily

        index = build_daily.build_index([(date(2026, 12, 13), 3)])
        self.assertIn("3 item(s)", index)
        self.assertNotIn("None item(s)", index)


class TestDailytnPushGate(unittest.TestCase):
    def test_push_gate_wraps_commit_block(self):
        script = (ROOT / "scripts" / "dailytn_update.sh").read_text(encoding="utf-8")
        gate = script.index('if [ "${PUSH:-0}" = "1" ]; then')
        commit = script.index("git commit", gate)
        self.assertLess(gate, commit)
        # The old unparenthesised (A && B) || C form is gone.
        self.assertNotIn('"1" ] && ! git diff --quiet', script)


class TestImportCsvs(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.db = str(self.dir / "t.db")
        self._old_dir, self._old_path = gazette_db.DATA_DIR, gazette_db.DB_PATH
        gazette_db.DATA_DIR = self.dir
        gazette_db.DB_PATH = Path(self.db)
        init_db(self.db)

    def tearDown(self):
        gazette_db.DATA_DIR, gazette_db.DB_PATH = self._old_dir, self._old_path
        self.tmp.cleanup()

    def _write(self, name, header, rows):
        with open(self.dir / name, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=header)
            w.writeheader()
            w.writerows(rows)

    def test_yearly_shards_and_legacy_subject_collisions(self):
        # Legacy master: same (issue, date, part) twice, different
        # department/URL, no Subject column. Old importer collapsed
        # these into one row.
        legacy = ["", "Issue No", "Issue Date", "Gazette Number", "Category",
                  "Department", "URL", "Deleted", "Archived URL", "Archived Date"]
        self._write("ExtraOrdinaryGazattes.csv", legacy, [
            {"": 0, "Issue No": 5, "Issue Date": "2023-01-02",
             "Gazette Number": "Part VI-1", "Category": "C",
             "Department": "Dept One", "URL": "http://x/5a.pdf",
             "Deleted": "False", "Archived URL": "", "Archived Date": ""},
            {"": 1, "Issue No": 5, "Issue Date": "2023-01-02",
             "Gazette Number": "Part VI-1", "Category": "C",
             "Department": "Dept Two", "URL": "http://x/5b.pdf",
             "Deleted": "True", "Archived URL": "", "Archived Date": ""},
        ])
        # Per-year rich shard for 2026.
        rich = ["Issue No", "Issue Date", "Extraordinary Part & Section",
                "PDF Link", "Extraordinary Type", "Subject", "Department", "G.O No"]
        self._write("ExtraOrdinaryGazattes_2026.csv", rich, [
            {"Issue No": 9, "Issue Date": "05-01-2026",
             "Extraordinary Part & Section": "Part II - Section 2",
             "PDF Link": "https://x/9.pdf", "Extraordinary Type": "T",
             "Subject": "Land acquisition", "Department": "Revenue",
             "G.O No": "Notification No. 1"},
        ])
        # Issue + gazette yearly files.
        self._write("GazatteIssues_2026.csv",
                    ["Issue No", "Issue No and Date", "Date", "URL"],
                    [{"Issue No": 9, "Issue No and Date": "9dated:05-01-2026",
                      "Date": "2026-01-05", "URL": "https://x/issue9"}])
        self._write("Gazattes_2026.csv",
                    ["Part", "Content", "URL", "Date", "Issue", "Deleted",
                     "Archived URL", "Archived Date"],
                    [{"Part": "Part I", "Content": "C", "URL": "https://x/g9.pdf",
                      "Date": "2026-01-05", "Issue": 9, "Deleted": "False",
                      "Archived URL": "", "Archived Date": ""}])

        gazette_db.import_csvs(self.db)
        conn = sqlite3.connect(self.db)
        self.assertEqual(
            conn.execute("SELECT COUNT(*) FROM extraordinary").fetchone()[0], 3)
        self.assertEqual(
            conn.execute("SELECT COUNT(*) FROM gazette_issues").fetchone()[0], 1)
        self.assertEqual(
            conn.execute("SELECT COUNT(*) FROM gazettes").fetchone()[0], 1)
        self.assertEqual(
            conn.execute("SELECT http_status FROM extraordinary"
                         " WHERE issue_no = 9").fetchone()[0], None)
        conn.close()
        # Idempotent.
        gazette_db.import_csvs(self.db)
        conn = sqlite3.connect(self.db)
        self.assertEqual(
            conn.execute("SELECT COUNT(*) FROM extraordinary").fetchone()[0], 3)
        conn.close()

    def test_export_writes_per_year_shard(self):
        conn = gazette_db.get_db(self.db)
        conn.execute(
            "INSERT INTO extraordinary (issue_no, issue_date, gazette_number,"
            " category, uid, url, subject, notification_no)"
            " VALUES (3, '2026-02-03', 'Part II-2', 'Cat', 'u3',"
            " 'https://x/3.pdf', 'Subj', 'N.1')")
        conn.commit()
        conn.close()
        (self.dir / "ExtraOrdinaryGazattes_2026.csv").write_text(
            "stale\n", encoding="utf-8")
        gazette_db.export_csvs(self.db)
        shard = (self.dir / "ExtraOrdinaryGazattes_2026.csv").read_text(
            encoding="utf-8")
        self.assertIn("03-02-2026", shard)
        self.assertIn("https://x/3.pdf", shard)


class TestTelegramDates(unittest.TestCase):
    def test_extra_date_accepts_iso_master_format(self):
        import telegram_alert

        self.assertEqual(telegram_alert.parse_extra_date("2026-12-10"),
                         date(2026, 12, 10))
        self.assertEqual(telegram_alert.parse_extra_date("10-12-2026"),
                         date(2026, 12, 10))


class TestSiteBuildHelpers(unittest.TestCase):
    def _stats(self):
        one = {"total": 1, "live": 1, "reachable": 1, "wayback": 0,
               "distinct_urls": 1, "last_checked": "2026-01-01T00:00:00+00:00"}
        return {"extraordinary": dict(one), "gazettes": dict(one),
                "gazette_issues_total": 1, "years": [2026],
                "extraordinary_by_year": [], "gazettes_by_year": []}

    def test_tamil_downloads_are_prefixed(self):
        import build_site

        artifacts = [{"file": "tngazette.db", "url": "artifacts/tngazette.db",
                      "size": "1 MB"}]
        now = datetime.now(timezone.utc)
        en = build_site.render_landing(
            self._stats(), {"samples": [], "departments": []}, artifacts,
            "o/r", "main", now, lang="en")
        ta = build_site.render_landing(
            self._stats(), {"samples": [], "departments": []}, artifacts,
            "o/r", "main", now, lang="ta")
        self.assertIn('href="artifacts/tngazette.db"', en["__DOWNLOADS__"])
        self.assertIn('href="../artifacts/tngazette.db"', ta["__DOWNLOADS__"])

    def test_sitemap_lists_merged_pages(self):
        import build_site

        with tempfile.TemporaryDirectory() as d:
            out = Path(d)
            build_site.write_seo_files(
                out, self._stats(), "o/r", datetime.now(timezone.utc))
            sitemap = (out / "sitemap.xml").read_text(encoding="utf-8")
        for loc in ("data.html", "archives.html", "overview.html",
                    "years.html", "weekly/", "daily/", "goal.html", "go.html"):
            self.assertIn(loc, sitemap)


class TestRequirements(unittest.TestCase):
    def test_pymupdf_declared(self):
        reqs = (ROOT / "requirements.txt").read_text(encoding="utf-8").lower()
        self.assertIn("pymupdf", reqs)


if __name__ == "__main__":
    unittest.main()

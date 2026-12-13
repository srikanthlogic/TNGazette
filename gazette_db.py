"""
Tamil Nadu Gazette Database

SQLite-based storage for all TN Gazette data (extraordinary, regular, issues).
Replaces the old CSV-based storage with proper relational database.
"""

import sqlite3
import csv
import hashlib
import json
import os
import re
from datetime import datetime, date, timezone
from pathlib import Path
from typing import Optional


def now_iso() -> str:
    """Timezone-aware UTC timestamp (datetime.utcnow() is deprecated)."""
    return datetime.now(timezone.utc).isoformat()

DATA_DIR = Path(__file__).parent / "data"
DB_PATH = DATA_DIR / "tngazette.db"

EXTRAORDINARY_TABLE_SQL = """
        CREATE TABLE IF NOT EXISTS extraordinary (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            issue_no INTEGER NOT NULL,
            issue_date TEXT NOT NULL,
            gazette_number TEXT NOT NULL,
            category TEXT NOT NULL,
            department TEXT,
            subject TEXT,
            notification_no TEXT,
            uid TEXT,
            url TEXT,
            url_source TEXT DEFAULT 'scraped',
            http_status INTEGER,
            last_checked TEXT,
            file_size INTEGER,
            content_type TEXT,
            wayback_url TEXT,
            wayback_date TEXT,
            first_seen TEXT,
            last_seen TEXT,
            notes TEXT
        );
"""


def make_extraordinary_uid(
    issue_no,
    issue_date,
    gazette_number,
    subject: Optional[str] = "",
    notification_no: Optional[str] = "",
) -> str:
    """Stable identity for a listing row.

    One issue/part can contain several notifications that all share the same
    PDF, so the PDF URL is not unique. The notification metadata is.
    """
    parts = [
        str(issue_no or ""),
        str(issue_date or ""),
        str(gazette_number or ""),
        str(subject or ""),
        str(notification_no or ""),
    ]
    raw = "|".join(re.sub(r"\s+", " ", p).strip().lower() for p in parts)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()



def get_db(db_path: Optional[str] = None) -> sqlite3.Connection:
    """Get a connection to the gazette database."""
    path = db_path or str(DB_PATH)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init_db(db_path: Optional[str] = None):
    """Create the database schema if it doesn't exist, migrating old layouts."""
    conn = get_db(db_path)
    cur = conn.cursor()

    cur.executescript(EXTRAORDINARY_TABLE_SQL + """
        CREATE TABLE IF NOT EXISTS gazette_issues (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            year INTEGER NOT NULL,
            issue_no INTEGER NOT NULL,
            issue_date TEXT NOT NULL,
            particulars TEXT,
            url TEXT,
            UNIQUE(year, issue_no, issue_date)
        );

        CREATE TABLE IF NOT EXISTS gazettes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            issue_id INTEGER,
            part TEXT NOT NULL,
            content TEXT,
            url TEXT,
            url_source TEXT DEFAULT 'scraped',
            issue_date TEXT,
            year INTEGER,
            http_status INTEGER,
            last_checked TEXT,
            file_size INTEGER,
            content_type TEXT,
            wayback_url TEXT,
            wayback_date TEXT,
            first_seen TEXT,
            last_seen TEXT,
            notes TEXT,
            FOREIGN KEY (issue_id) REFERENCES gazette_issues(id)
        );

        CREATE TABLE IF NOT EXISTS scrape_runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            started_at TEXT NOT NULL,
            finished_at TEXT,
            mode TEXT NOT NULL,
            years TEXT,
            stats TEXT,
            status TEXT DEFAULT 'running'
        );

        CREATE INDEX IF NOT EXISTS idx_extra_issue_date ON extraordinary(issue_date);
        CREATE INDEX IF NOT EXISTS idx_extra_year ON extraordinary(substr(issue_date, 1, 4));
        CREATE INDEX IF NOT EXISTS idx_extra_http_status ON extraordinary(http_status);
        CREATE INDEX IF NOT EXISTS idx_gaz_issue_date ON gazettes(issue_date);
        CREATE INDEX IF NOT EXISTS idx_gaz_year ON gazettes(year);
        CREATE INDEX IF NOT EXISTS idx_gaz_http_status ON gazettes(http_status);
        CREATE INDEX IF NOT EXISTS idx_gaz_issues_year ON gazette_issues(year);
    """)

    migrate_schema(conn)
    conn.commit()
    conn.close()


def migrate_schema(conn: sqlite3.Connection):
    """Bring an existing database up to the current schema."""
    cols = {row["name"] for row in conn.execute("PRAGMA table_info(extraordinary)")}
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'extraordinary'"
    ).fetchone()
    table_sql = row["sql"] if row else ""

    needs_rebuild = bool(cols) and (
        "uid" not in cols
        or "subject" not in cols
        or "notification_no" not in cols
        or re.search(r"UNIQUE\s*\(\s*issue_no", table_sql, re.IGNORECASE)
    )

    if needs_rebuild:
        _rebuild_extraordinary(conn)

    conn.executescript("""
        CREATE INDEX IF NOT EXISTS idx_extra_issue_date ON extraordinary(issue_date);
        CREATE INDEX IF NOT EXISTS idx_extra_year ON extraordinary(substr(issue_date, 1, 4));
        CREATE INDEX IF NOT EXISTS idx_extra_http_status ON extraordinary(http_status);
    """)

    if "uid" in {row["name"] for row in conn.execute("PRAGMA table_info(extraordinary)")}:
        conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_extra_uid ON extraordinary(uid)"
        )

    _rebuild_gazette_issues(conn)

    _dedupe_gazettes(conn)
    conn.execute("""
        CREATE UNIQUE INDEX IF NOT EXISTS idx_gaz_unique
        ON gazettes(COALESCE(issue_id, -1), part, url)
        WHERE url IS NOT NULL AND url != ''
    """)
    conn.commit()


def _rebuild_extraordinary(conn: sqlite3.Connection):
    """Rebuild extraordinary without the old (issue, date, part) unique key."""
    legacy_cols = {row["name"] for row in conn.execute("PRAGMA table_info(extraordinary)")}
    if not legacy_cols:
        return

    for index in ("idx_extra_issue_date", "idx_extra_year", "idx_extra_http_status", "idx_extra_uid"):
        conn.execute(f"DROP INDEX IF EXISTS {index}")
    conn.execute("DROP TABLE IF EXISTS extraordinary_legacy")
    conn.execute("ALTER TABLE extraordinary RENAME TO extraordinary_legacy")
    conn.executescript(EXTRAORDINARY_TABLE_SQL)
    # Create the unique index before copying so duplicates are ignored.
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_extra_uid ON extraordinary(uid)")

    rows = conn.execute("SELECT * FROM extraordinary_legacy ORDER BY id").fetchall()
    columns = [
        "id", "issue_no", "issue_date", "gazette_number", "category",
        "department", "subject", "notification_no", "uid", "url",
        "url_source", "http_status", "last_checked", "file_size",
        "content_type", "wayback_url", "wayback_date", "first_seen",
        "last_seen", "notes",
    ]
    placeholders = ",".join("?" for _ in columns)
    insert_sql = f"INSERT OR IGNORE INTO extraordinary ({','.join(columns)}) VALUES ({placeholders})"

    copied = 0
    for row in rows:
        data = {key: row[key] for key in row.keys()}
        subject = data.get("subject") or ""
        notification_no = data.get("notification_no") or ""
        uid = data.get("uid") or make_extraordinary_uid(
            data.get("issue_no"),
            data.get("issue_date"),
            data.get("gazette_number"),
            subject,
            notification_no,
        )
        data.update(subject=subject, notification_no=notification_no, uid=uid)
        conn.execute(insert_sql, [data.get(column) for column in columns])
        copied += 1

    conn.execute("DROP TABLE extraordinary_legacy")
    conn.execute(
        "UPDATE sqlite_sequence SET seq = (SELECT COALESCE(MAX(id), 0) FROM extraordinary) "
        "WHERE name = 'extraordinary'"
    )
    conn.execute(
        "INSERT OR IGNORE INTO sqlite_sequence(name, seq) "
        "SELECT 'extraordinary', COALESCE(MAX(id), 0) FROM extraordinary"
    )
    print(f"Migrated extraordinary table: {copied} rows, new schema")


def _rebuild_gazette_issues(conn: sqlite3.Connection):
    """Allow two issues with the same number in a year (the site sometimes
    lists a corrected/duplicate issue number on a different date)."""
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'gazette_issues'"
    ).fetchone()
    table_sql = row["sql"] if row else ""
    if not table_sql or "issue_date" in table_sql.split("UNIQUE", 1)[-1].lower():
        return

    conn.commit()
    conn.execute("PRAGMA foreign_keys=OFF")
    conn.execute("DROP TABLE IF EXISTS gazette_issues_new")
    conn.execute("""
        CREATE TABLE gazette_issues_new (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            year INTEGER NOT NULL,
            issue_no INTEGER NOT NULL,
            issue_date TEXT NOT NULL,
            particulars TEXT,
            url TEXT,
            UNIQUE(year, issue_no, issue_date)
        )
    """)
    conn.execute("""
        INSERT INTO gazette_issues_new (id, year, issue_no, issue_date, particulars, url)
        SELECT id, year, issue_no, issue_date, particulars, url
        FROM gazette_issues
    """)
    conn.execute("DROP TABLE gazette_issues")
    conn.execute("ALTER TABLE gazette_issues_new RENAME TO gazette_issues")
    conn.execute(
        "UPDATE sqlite_sequence SET seq = (SELECT COALESCE(MAX(id), 0) FROM gazette_issues) "
        "WHERE name = 'gazette_issues'"
    )
    conn.execute(
        "INSERT OR IGNORE INTO sqlite_sequence(name, seq) "
        "SELECT 'gazette_issues', COALESCE(MAX(id), 0) FROM gazette_issues"
    )
    conn.execute("PRAGMA foreign_keys=ON")
    print("Migrated gazette_issues table: unique key now includes issue_date")


def _dedupe_gazettes(conn: sqlite3.Connection):
    """Remove exact duplicate gazette rows before adding the unique index."""
    dupes = conn.execute("""
        SELECT COALESCE(issue_id, -1) AS iid, part, url, MIN(id) AS keep_id
        FROM gazettes
        WHERE url IS NOT NULL AND url != ''
        GROUP BY iid, part, url
        HAVING COUNT(*) > 1
    """).fetchall()
    removed = 0
    for dupe in dupes:
        cur = conn.execute("""
            DELETE FROM gazettes
            WHERE COALESCE(issue_id, -1) = ?
              AND part = ?
              AND url = ?
              AND id != ?
        """, (dupe["iid"], dupe["part"], dupe["url"], dupe["keep_id"]))
        removed += cur.rowcount
    if removed:
        print(f"Removed {removed} duplicate gazette rows")



def _norm_issue_date(raw) -> str:
    """Normalise a gazette date to ISO YYYY-MM-DD ('' when unparseable)."""
    s = str(raw or "").strip()
    if not s:
        return ""
    if re.match(r"^\d{4}-\d{2}-\d{2}", s):
        return s[:10]
    for fmt in ("%d-%m-%Y", "%d/%m/%Y", "%Y/%m/%d", "%d-%m-%y", "%d/%m/%y"):
        try:
            return datetime.strptime(s, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    m = re.search(r"(\d{1,2})[-/](\d{1,2})[-/](\d{2,4})", s)
    if m:
        d, mo, y = m.groups()
        y = int(y)
        if y < 100:
            y += 2000
        return f"{y:04d}-{int(mo):02d}-{int(d):02d}"
    return s


def _deleted_to_status(raw):
    """Map a CSV Deleted flag to http_status (200 live / 404 dead / None)."""
    v = str(raw or "").strip().lower()
    if v in ("true", "1"):
        return 404
    if v in ("false", "0"):
        return 200
    return None


def _norm_url_key(url) -> str:
    return str(url or "").strip().replace("http://", "https://").replace(" ", "%20")


def _fallback_extraordinary_uid(issue_no, issue_date, gazette_number,
                                category, department, url) -> str:
    """UID for legacy rows without subject/notification text.

    The canonical UID is identical for every legacy row sharing
    (issue, date, part), because subject/notification are blank in those
    files, so INSERT OR IGNORE silently dropped distinct notifications.
    Including URL/category/department keeps them distinct while true
    duplicates (same file row in master and a yearly shard) still match.
    """
    parts = [str(issue_no or ""), str(issue_date or ""),
             str(gazette_number or ""), str(category or ""),
             str(department or ""), _norm_url_key(url)]
    raw = "|".join(re.sub(r"\s+", " ", p).strip().lower() for p in parts)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()


def _csv_rows(path):
    """Read a CSV tolerantly: any header shape, huge fields, NUL-free."""
    import io as _io

    try:
        csv.field_size_limit(1 << 30)
    except OverflowError:  # pragma: no cover - platform dependent
        csv.field_size_limit(2 ** 31 - 1)
    text = path.read_text(encoding="utf-8-sig", errors="replace")
    text = text.replace("\x00", "")
    rows = []
    for raw in csv.DictReader(_io.StringIO(text)):
        row = {}
        for k, v in (raw or {}).items():
            key = k.strip() if isinstance(k, str) else k
            row[key] = v.strip() if isinstance(v, str) else v
        if row and any(str(v or "").strip() for v in row.values()):
            rows.append(row)
    return rows


def _to_int(raw) -> int:
    try:
        return int(str(raw or "").strip() or 0)
    except (TypeError, ValueError):
        try:
            return int(float(str(raw).strip()))
        except (TypeError, ValueError):
            return 0


def import_csvs(db_path: Optional[str] = None):
    """Import every canonical CSV in data/ into the database.

    Imports the master files *and* the per-year shards
    (``ExtraOrdinaryGazattes_{year}.csv`` etc.), tolerating both the
    legacy schema (``URL``, no Subject) and the current one
    (``PDF Link`` / ``Subject`` / ``G.O No``). Master rows are imported
    first so the richest representation of a notification wins; shard
    rows that are already present are skipped.

    Extraordinary identity: rows with subject/notification use the
    canonical ``uid``; legacy rows without them use a fallback UID that
    also covers URL/category/department, and are additionally skipped
    when their (issue, date, URL) matches an already-imported rich row
    (the same notification exported under two schemas).
    """
    conn = get_db(db_path)
    cur = conn.cursor()
    now = now_iso()

    def data_files(master_name, yearly_prefix):
        files = []
        master = DATA_DIR / master_name
        if master.exists():
            files.append(master)
        files.extend(sorted(DATA_DIR.glob(f"{yearly_prefix}_*.csv")))
        return files

    # --- extraordinary ------------------------------------------------------
    canonical_seen, fallback_seen, rich_loose = set(), set(), set()
    notif_seen = set()

    def _notif_key(issue_no_, issue_date_, gazette_number_, notification_no_, url_=""):
        if not notification_no_:
            return None
        gaz = re.sub(r"\s+", "", str(gazette_number_ or "")).lower()
        notif = re.sub(r"\s+", " ", str(notification_no_)).strip().lower()
        # Same notification number can recur for distinct documents
        # (e.g. English/Tamil versions in different PDFs), so the PDF
        # filename is part of the identity.
        fname = _norm_url_key(url_).rsplit("/", 1)[-1]
        return (issue_no_, issue_date_, gaz, notif, fname)

    for r in conn.execute(
            "SELECT uid, issue_no, issue_date, gazette_number, category,"
            " department, subject, notification_no, url FROM extraordinary"):
        if r["uid"]:
            canonical_seen.add(r["uid"])
        loose = (r["issue_no"], r["issue_date"], _norm_url_key(r["url"]))
        nk = _notif_key(r["issue_no"], r["issue_date"], r["gazette_number"],
                        r["notification_no"], r["url"])
        if nk:
            notif_seen.add(nk)
        if r["subject"] or r["notification_no"]:
            rich_loose.add(loose)
        else:
            fallback_seen.add(_fallback_extraordinary_uid(
                r["issue_no"], r["issue_date"], r["gazette_number"],
                r["category"], r["department"], r["url"]))

    extra_imported = 0
    for csv_path in data_files("ExtraOrdinaryGazattes.csv", "ExtraOrdinaryGazattes"):
        # Notification-key dedupe applies across files only: within one
        # file, rows sharing a notification number + PDF can still be
        # distinct notifications (English/Tamil versions), distinguished
        # by subject in the canonical UID.
        pending_notif = set()
        for row in _csv_rows(csv_path):
            issue_date = _norm_issue_date(row.get("Issue Date"))
            if not issue_date:
                continue
            issue_no = _to_int(row.get("Issue No"))
            gazette_number = (row.get("Gazette Number")
                              or row.get("Extraordinary Part & Section") or "")
            category = row.get("Category") or row.get("Extraordinary Type") or ""
            department = row.get("Department") or ""
            subject = row.get("Subject") or ""
            notification_no = (row.get("Notification No")
                               or row.get("G.O No") or "")
            url = row.get("URL") or row.get("PDF Link") or ""
            rich = bool(subject or notification_no)
            loose = (issue_no, issue_date, _norm_url_key(url))
            if rich:
                uid = make_extraordinary_uid(
                    issue_no, issue_date, gazette_number, subject, notification_no)
                # Same notification exported under another schema may carry
                # a differently-worded Subject (e.g. whole-PDF text glued
                # into yearly shards) but the same Notification/G.O. No;
                # dedupe on that so it is not imported twice.
                nk = _notif_key(issue_no, issue_date, gazette_number,
                                notification_no, url)
                if uid in canonical_seen or (nk is not None and nk in notif_seen):
                    continue
            else:
                uid = _fallback_extraordinary_uid(
                    issue_no, issue_date, gazette_number, category,
                    department, url)
                if uid in canonical_seen or uid in fallback_seen or loose in rich_loose:
                    continue
            cur.execute("""
                INSERT OR IGNORE INTO extraordinary
                (issue_no, issue_date, gazette_number, category, department,
                 subject, notification_no, uid, url, http_status,
                 wayback_url, wayback_date, first_seen)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                issue_no, issue_date, gazette_number, category, department,
                subject, notification_no, uid, url,
                _deleted_to_status(row.get("Deleted")),
                row.get("Archived URL") or None,
                row.get("Archived Date") or None,
                now,
            ))
            if cur.rowcount:
                extra_imported += 1
                canonical_seen.add(uid)
                if rich:
                    rich_loose.add(loose)
                    nk = _notif_key(issue_no, issue_date, gazette_number,
                                    notification_no, url)
                    if nk:
                        pending_notif.add(nk)
                else:
                    fallback_seen.add(uid)
        notif_seen |= pending_notif
        conn.commit()
    print(f"Imported {extra_imported} extraordinary gazettes from CSV")

    # --- gazette issues -----------------------------------------------------
    issues_imported = 0
    for csv_path in data_files("GazatteIssues.csv", "GazatteIssues"):
        for row in _csv_rows(csv_path):
            issue_info = row.get("Issue No and Date") or ""
            issue_date = _norm_issue_date(row.get("Date"))
            issue_no = _to_int(row.get("Issue No"))
            if not issue_date or not issue_no:
                m = re.search(r"(\d+)\D*?(\d{1,2}[-/]\d{1,2}[-/]\d{2,4})",
                              issue_info or "")
                if not m:
                    continue
                issue_no = int(m.group(1))
                issue_date = _norm_issue_date(m.group(2))
            if not issue_date or not issue_no:
                continue
            cur.execute("""
                INSERT OR IGNORE INTO gazette_issues
                (year, issue_no, issue_date, particulars, url)
                VALUES (?, ?, ?, ?, ?)
            """, (
                int(issue_date[:4]), issue_no, issue_date,
                row.get("Particulars") or "",
                row.get("URL") or "",
            ))
            if cur.rowcount:
                issues_imported += 1
        conn.commit()
    print(f"Imported {issues_imported} gazette issues from CSV")

    # --- regular gazettes ---------------------------------------------------
    gaz_imported = 0
    for csv_path in data_files("Gazattes.csv", "Gazattes"):
        for row in _csv_rows(csv_path):
            issue_date = _norm_issue_date(row.get("Date"))
            part = row.get("Part") or ""
            if not issue_date or not part:
                continue
            issue_no = _to_int(row.get("Issue"))
            year = int(issue_date[:4])

            issue_id = None
            if issue_no:
                # Match on the full (year, issue_no, issue_date) key: the
                # site reuses issue numbers on different dates, and the
                # old (year, issue_no) lookup attached rows to the wrong
                # issue and then deduped them away.
                cur.execute(
                    "SELECT id FROM gazette_issues"
                    " WHERE year = ? AND issue_no = ? AND issue_date = ?",
                    (year, issue_no, issue_date))
                issue_row = cur.fetchone()
                if not issue_row:
                    cur.execute("""
                        INSERT OR IGNORE INTO gazette_issues
                        (year, issue_no, issue_date, particulars, url)
                        VALUES (?, ?, ?, '', '')
                    """, (year, issue_no, issue_date))
                    cur.execute(
                        "SELECT id FROM gazette_issues"
                        " WHERE year = ? AND issue_no = ? AND issue_date = ?",
                        (year, issue_no, issue_date))
                    issue_row = cur.fetchone()
                issue_id = issue_row["id"] if issue_row else None

            cur.execute("""
                INSERT OR IGNORE INTO gazettes
                (issue_id, part, content, url, issue_date, year, http_status,
                 wayback_url, wayback_date, first_seen)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                issue_id, part, row.get("Content") or "",
                row.get("URL") or "", issue_date, year,
                _deleted_to_status(row.get("Deleted")),
                row.get("Archived URL") or None,
                row.get("Archived Date") or None,
                now,
            ))
            if cur.rowcount:
                gaz_imported += 1
        conn.commit()
    print(f"Imported {gaz_imported} gazettes from CSV")

    conn.close()



def export_csvs(db_path: Optional[str] = None):
    """Export database contents back to CSV for backward compatibility."""
    conn = get_db(db_path)
    cur = conn.cursor()

    # Export Extraordinary
    cur.execute("""
        SELECT issue_no as "Issue No",
               issue_date as "Issue Date",
               gazette_number as "Gazette Number",
               category as "Category",
               department as "Department",
               subject as "Subject",
               notification_no as "Notification No",
               url as "URL",
               CASE WHEN http_status = 200 THEN 'False'
                    WHEN http_status IS NOT NULL THEN 'True'
                    ELSE '' END as "Deleted",
               wayback_url as "Archived URL",
               wayback_date as "Archived Date"
        FROM extraordinary
        ORDER BY issue_date DESC
    """)
    rows = cur.fetchall()
    if rows:
        with open(DATA_DIR / "ExtraOrdinaryGazattes.csv", "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=rows[0].keys())
            writer.writeheader()
            writer.writerows([dict(r) for r in rows])
        print(f"Exported {len(rows)} extraordinary gazettes")

    # Export regular gazette parts (headers match import_csvs / v1 CSVs)
    cur.execute("""
        SELECT g.issue_date as "Date",
               COALESCE(gi.issue_no, '') as "Issue",
               g.part as "Part",
               g.content as "Content",
               g.url as "URL",
               CASE WHEN g.http_status = 200 THEN 'False'
                    WHEN g.http_status IS NOT NULL THEN 'True'
                    ELSE '' END as "Deleted",
               g.wayback_url as "Archived URL",
               g.wayback_date as "Archived Date"
        FROM gazettes g
        LEFT JOIN gazette_issues gi ON g.issue_id = gi.id
        ORDER BY g.issue_date DESC, g.part
    """)
    rows = cur.fetchall()
    if rows:
        with open(DATA_DIR / "Gazattes.csv", "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=rows[0].keys())
            writer.writeheader()
            writer.writerows([dict(r) for r in rows])
        print(f"Exported {len(rows)} gazettes")

    # Export gazette issues ("{no} - dt. {dd-mm-yyyy}" matches import_csvs)
    cur.execute("""
        SELECT issue_no || ' - dt. ' ||
               substr(issue_date, 9, 2) || '-' ||
               substr(issue_date, 6, 2) || '-' || substr(issue_date, 1, 4)
               as "Issue No and Date",
               particulars as "Particulars",
               url as "URL"
        FROM gazette_issues
        ORDER BY issue_date DESC, issue_no
    """)
    rows = cur.fetchall()
    if rows:
        with open(DATA_DIR / "GazatteIssues.csv", "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=rows[0].keys())
            writer.writeheader()
            writer.writerows([dict(r) for r in rows])
        print(f"Exported {len(rows)} gazette issues")

    # --- per-year shards ----------------------------------------------------
    # The weekly pages, site stats and Telegram alerts read the per-year
    # files (Gazattes_{year}.csv etc.), which were previously written only
    # by the external daily pipeline; when that pipeline is not running
    # they fell months behind the DB. Regenerate them from the DB here,
    # in the shard schemas those consumers expect.
    def _iso_to_dmy(iso):
        iso = str(iso or "")
        if len(iso) == 10 and iso[4] == "-" and iso[7] == "-":
            return f"{iso[8:10]}-{iso[5:7]}-{iso[0:4]}"
        return iso

    def _write_shard(path, fieldnames, shard_rows):
        # GitHub rejects files over 100 MB; skip (with a warning) rather
        # than write an uncommittable shard (the 2025 extraordinary index
        # is the known case and stays gitignored/absent by design).
        size = sum(len(str(v or "")) + 8 for r in shard_rows for v in r.values())
        if size > 90_000_000:
            print(f"WARNING: skipping {path.name}: ~{size // 1_000_000} MB "
                  f"exceeds the per-file size limit")
            return 0
        with open(path, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames,
                                    extrasaction="ignore")
            writer.writeheader()
            writer.writerows(shard_rows)
        print(f"Exported {len(shard_rows)} rows to {path.name}")
        return len(shard_rows)

    extra_fields = ["Issue No", "Issue Date", "Extraordinary Part & Section",
                    "PDF Link", "Extraordinary Type", "Subject", "Department",
                    "G.O No"]
    years = [r[0] for r in conn.execute(
        "SELECT DISTINCT substr(issue_date, 1, 4) FROM extraordinary"
        " WHERE issue_date IS NOT NULL AND issue_date != '' ORDER BY 1")]
    for year in years:
        shard = []
        for r in conn.execute("""
                SELECT issue_no, issue_date, gazette_number, url, category,
                       subject, department, notification_no
                FROM extraordinary WHERE substr(issue_date, 1, 4) = ?
                ORDER BY issue_date, issue_no
                """, (year,)):
            shard.append({
                "Issue No": r["issue_no"],
                "Issue Date": _iso_to_dmy(r["issue_date"]),
                "Extraordinary Part & Section": r["gazette_number"] or "",
                "PDF Link": r["url"] or "",
                "Extraordinary Type": r["category"] or "",
                "Subject": r["subject"] or "",
                "Department": r["department"] or "",
                "G.O No": r["notification_no"] or "",
            })
        # Only refresh shards that already exist (plus the latest year,
        # whose shard the weekly pages read); creating shards for every
        # year would change the stats site's documents-vs-rows counting.
        path = DATA_DIR / f"ExtraOrdinaryGazattes_{year}.csv"
        if shard and (path.exists() or str(year) == str(years[-1])):
            _write_shard(path, extra_fields, shard)

    gaz_fields = ["Part", "Content", "URL", "Date", "Issue", "Deleted",
                  "Archived URL", "Archived Date"]
    years = [r[0] for r in conn.execute(
        "SELECT DISTINCT year FROM gazettes WHERE year IS NOT NULL ORDER BY 1")]
    for year in years:
        shard = []
        seen_urls = set()
        for r in conn.execute("""
                SELECT g.part, g.content, g.url, g.issue_date,
                       COALESCE(gi.issue_no, '') AS issue_no,
                       CASE WHEN g.http_status = 200 THEN 'False'
                            WHEN g.http_status IS NOT NULL THEN 'True'
                            ELSE '' END AS deleted,
                       g.wayback_url, g.wayback_date
                FROM gazettes g LEFT JOIN gazette_issues gi ON g.issue_id = gi.id
                WHERE g.year = ? ORDER BY g.issue_date, g.part
                """, (year,)):
            # Yearly gazette files publish documents, not listing
            # entries: collapse duplicate URLs (the DB key is
            # (issue, part, url), so a reused issue number on a second
            # date produces the same URL twice).
            url_key = str(r["url"] or "").strip()
            if url_key:
                if url_key in seen_urls:
                    continue
                seen_urls.add(url_key)
            shard.append({
                "Part": r["part"] or "", "Content": r["content"] or "",
                "URL": r["url"] or "", "Date": r["issue_date"] or "",
                "Issue": r["issue_no"], "Deleted": r["deleted"] or "",
                "Archived URL": r["wayback_url"] or "",
                "Archived Date": r["wayback_date"] or "",
            })
        path = DATA_DIR / f"Gazattes_{year}.csv"
        if shard and (path.exists() or str(year) == str(years[-1])):
            _write_shard(path, gaz_fields, shard)

    issue_fields = ["Issue No", "Issue No and Date", "Date", "URL"]
    legacy_issue_fields = ["", "Issue No and Date", "Particulars", "URL"]
    years = [r[0] for r in conn.execute(
        "SELECT DISTINCT year FROM gazette_issues ORDER BY 1")]
    for year in years:
        shard = []
        for r in conn.execute("""
                SELECT issue_no, issue_date, particulars, url FROM gazette_issues
                WHERE year = ? ORDER BY issue_date, issue_no
                """, (year,)):
            shard.append({
                "Issue No": r["issue_no"],
                "Issue No and Date": f'{r["issue_no"]} - dt. {_iso_to_dmy(r["issue_date"])}',
                "Date": r["issue_date"] or "",
                "Particulars": r["particulars"] or "",
                "URL": r["url"] or "",
            })
        path = DATA_DIR / f"GazatteIssues_{year}.csv"
        if shard and (path.exists() or str(year) == str(years[-1])):
            # Preserve the on-disk format: GazatteIssues_2023.csv is the
            # legacy shape ("", Issue No and Date, Particulars, URL) and
            # consumers/tests rely on it staying that way.
            legacy = False
            if path.exists():
                try:
                    with open(path, newline="", encoding="utf-8") as fh:
                        legacy = next(csv.reader(fh), []) == legacy_issue_fields
                except (OSError, StopIteration):
                    legacy = False
            if legacy:
                legacy_rows = [{
                    "": i,
                    "Issue No and Date": r["Issue No and Date"],
                    "Particulars": r["Particulars"],
                    "URL": r["URL"],
                } for i, r in enumerate(shard)]
                _write_shard(path, legacy_issue_fields, legacy_rows)
            else:
                _write_shard(path, issue_fields, shard)

    conn.close()


def get_stats(db_path: Optional[str] = None) -> dict:
    """Get database statistics."""
    conn = get_db(db_path)
    cur = conn.cursor()

    stats = {}

    # Extraordinary gazettes
    cur.execute("SELECT COUNT(*) as c FROM extraordinary")
    stats["extraordinary_total"] = cur.fetchone()["c"]

    cur.execute("""
        SELECT substr(issue_date, 1, 4) as year, COUNT(*) as count
        FROM extraordinary GROUP BY year ORDER BY year
    """)
    stats["extraordinary_by_year"] = dict(cur.fetchall())

    cur.execute("SELECT COUNT(*) as c FROM extraordinary WHERE http_status = 200")
    stats["extraordinary_live"] = cur.fetchone()["c"]
    cur.execute("SELECT COUNT(*) as c FROM extraordinary WHERE http_status = 404")
    stats["extraordinary_404"] = cur.fetchone()["c"]
    cur.execute("SELECT COUNT(*) as c FROM extraordinary WHERE http_status IS NULL")
    stats["extraordinary_unchecked"] = cur.fetchone()["c"]

    # Regular gazettes
    cur.execute("SELECT COUNT(*) as c FROM gazettes")
    stats["gazettes_total"] = cur.fetchone()["c"]

    cur.execute("""
        SELECT year, COUNT(*) as count
        FROM gazettes WHERE year IS NOT NULL
        GROUP BY year ORDER BY year
    """)
    stats["gazettes_by_year"] = dict(cur.fetchall())

    cur.execute("SELECT COUNT(*) as c FROM gazettes WHERE http_status = 200")
    stats["gazettes_live"] = cur.fetchone()["c"]
    cur.execute("SELECT COUNT(*) as c FROM gazettes WHERE http_status = 404")
    stats["gazettes_404"] = cur.fetchone()["c"]
    cur.execute("SELECT COUNT(*) as c FROM gazettes WHERE http_status IS NULL")
    stats["gazettes_unchecked"] = cur.fetchone()["c"]

    # Gazette issues
    cur.execute("SELECT COUNT(*) as c FROM gazette_issues")
    stats["gazette_issues_total"] = cur.fetchone()["c"]

    conn.close()
    return stats


if __name__ == "__main__":
    import sys

    DATA_DIR.mkdir(exist_ok=True)
    init_db()

    if len(sys.argv) > 1 and sys.argv[1] == "import":
        import_csvs()
    elif len(sys.argv) > 1 and sys.argv[1] == "export":
        export_csvs()
    elif len(sys.argv) > 1 and sys.argv[1] == "stats":
        stats = get_stats()
        for k, v in stats.items():
            print(f"  {k}: {v}")
    elif len(sys.argv) > 1 and sys.argv[1] == "init":
        print("Database initialized at", DB_PATH)
    else:
        # Default: init + import + stats
        print("Initializing database...")
        init_db()
        import_csvs()
        stats = get_stats()
        print("\nDatabase statistics:")
        for k, v in stats.items():
            print(f"  {k}: {v}")

"""Record new SG CTA Index MTD/YTD returns in data/sg_cta_index.csv.

The table on https://cib.societegenerale.com/en/prime-services-indices/ is filled
in by JavaScript from the XML feed below. The figures in the page's own HTML are
placeholders from April 2015, so read the feed and never scrape the page.

The feed only holds the latest trade date. A date already in the CSV is never
changed or added again.
"""

import csv
import os
import re
import ssl
import sys
import time
import urllib.request
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta, timezone
from http.client import HTTPException
from pathlib import Path

FEED_URL = "https://cib.societegenerale.com/fileadmin/indices_feeds/CTA.xml"
CSV_PATH = Path(__file__).resolve().parent / "data" / "sg_cta_index.csv"
FIELDS = ["trade_date", "mtd_pct", "ytd_pct"]
ATTEMPTS = 3
MAX_AGE = timedelta(days=31)

Row = dict[str, str]


def parse_percent(text: str) -> str:
    match = re.fullmatch(r"([+-]?\d+(?:\.\d+)?)\s*%?", text.strip())
    if not match:
        raise ValueError(f"Unexpected return value: {text!r}")
    return match.group(1).removeprefix("+")


def parse_feed(xml: bytes) -> Row:
    try:
        item = ET.fromstring(xml).find("CTA")
    except ET.ParseError as error:
        raise ValueError(f"Feed did not return XML, got: {xml[:200]!r}") from error
    if item is None:
        raise ValueError(f"No <CTA> element in feed: {xml[:200]!r}")
    trade_date = datetime.strptime(item.findtext("trade_date", "").strip(), "%b %d, %Y")
    return {
        "trade_date": trade_date.date().isoformat(),
        "mtd_pct": parse_percent(item.findtext("mtd", "")),
        "ytd_pct": parse_percent(item.findtext("ytd", "")),
    }


def fetch_latest() -> Row:
    """Fetch and parse the feed, retrying dropped connections and bad responses."""
    request = urllib.request.Request(FEED_URL, headers={"User-Agent": "Mozilla/5.0"})
    for attempt in range(1, ATTEMPTS + 1):
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return parse_feed(response.read())
        except (OSError, HTTPException, ValueError) as error:
            reason = getattr(error, "reason", None)
            if attempt == ATTEMPTS or isinstance(reason, ssl.SSLCertVerificationError):
                raise
            print(f"Attempt {attempt} failed ({error}); retrying")
            time.sleep(15 * attempt)
    raise AssertionError("unreachable")


def normalize_date(text: str) -> str:
    # Excel in US format rewrites 2026-12-16 as 12/16/2026 or 12/16/26 on saving.
    for date_format in ("%Y-%m-%d", "%m/%d/%Y", "%m/%d/%y"):
        try:
            return datetime.strptime(text.strip(), date_format).date().isoformat()
        except ValueError:
            continue
    raise ValueError(f"Unrecognized trade_date in {CSV_PATH.name}: {text!r}")


def read_csv() -> tuple[list[str], list[Row]]:
    """Return the CSV's columns, including any added by hand, and its rows."""
    if not CSV_PATH.exists():
        return FIELDS, []
    with CSV_PATH.open(newline="", encoding="utf-8-sig") as file:  # -sig: Excel's BOM
        reader = csv.DictReader(file)
        columns = list(reader.fieldnames or FIELDS)
        rows = list(reader)
    missing = [field for field in FIELDS if field not in columns]
    if missing:
        raise ValueError(f"{CSV_PATH.name} is missing columns: {', '.join(missing)}")
    for row in rows:
        if None in row or None in row.values():
            raise ValueError(f"{CSV_PATH.name} has a row that doesn't fit its columns: {row}")
        row["trade_date"] = normalize_date(row["trade_date"])
    return columns, rows


def write_csv(columns: list[str], rows: list[Row]) -> None:
    CSV_PATH.parent.mkdir(exist_ok=True)
    # Replace the real file only once the new one is complete.
    temporary = CSV_PATH.with_suffix(".tmp")
    with temporary.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, columns, restval="", lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    temporary.replace(CSV_PATH)


def same_returns(a: Row, b: Row) -> bool:
    return all(
        float(parse_percent(a[field])) == float(parse_percent(b[field]))
        for field in ("mtd_pct", "ytd_pct")
    )


def check_plausible(trade_date: str) -> None:
    """Reject a new date that can only be a typo, such as the wrong year."""
    today = datetime.now(timezone.utc).date()
    if not today - MAX_AGE <= date.fromisoformat(trade_date) <= today:
        raise ValueError(f"Feed has an implausible new trade date: {trade_date}")


def main() -> None:
    latest = fetch_latest()
    trade_date = latest["trade_date"]
    summary = "{trade_date}: MTD {mtd_pct}%, YTD {ytd_pct}%".format(**latest)
    columns, rows = read_csv()

    recorded = next((row for row in rows if row["trade_date"] == trade_date), None)
    if recorded is None:
        check_plausible(trade_date)
        write_csv(columns, sorted([*rows, latest], key=lambda row: row["trade_date"]))
        print(f"Added {summary}")
        # Tells the workflow that there is something to commit, and for which date.
        if output := os.environ.get("GITHUB_OUTPUT"):
            with open(output, "a", encoding="utf-8") as file:
                file.write(f"added={trade_date}\n")
    elif same_returns(recorded, latest):
        print(f"No new data. Latest is still {summary}")
    else:
        # "::warning::" shows up as a notice on the GitHub Actions run page.
        print(
            f"::warning::Feed now shows {summary}, but the CSV has "
            f"MTD {recorded['mtd_pct']}%, YTD {recorded['ytd_pct']}%. CSV left unchanged."
        )


if __name__ == "__main__":
    try:
        main()
    except (OSError, HTTPException, ValueError) as error:
        sys.exit(f"::error::{error}")

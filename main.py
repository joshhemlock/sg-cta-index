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
MAX_NEW_AGE = timedelta(days=31)  # an older new date is a typo, such as the wrong year
STALE_AFTER = timedelta(days=14)  # normal lag is about a week, more around holidays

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
    # Never guess at slash dates: 05/01/2027 is January 5 or May 1 depending on the
    # settings of the program that saved the file.
    try:
        return datetime.strptime(text.strip(), "%Y-%m-%d").date().isoformat()
    except ValueError:
        raise ValueError(
            f"{CSV_PATH.name} needs dates like 2026-12-16, but has {text!r}"
        ) from None


def read_csv() -> tuple[list[str], list[Row]]:
    """Return the CSV's columns, including any added by hand, and its rows."""
    if not CSV_PATH.exists():
        return FIELDS, []
    with CSV_PATH.open(newline="", encoding="utf-8-sig") as file:  # -sig: Excel's BOM
        reader = csv.DictReader(file)
        columns = list(reader.fieldnames or FIELDS)
        rows = [row for row in reader if any(row.values())]  # Excel can leave ",,"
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


def age(trade_date: str) -> timedelta:
    return datetime.now(timezone.utc).date() - date.fromisoformat(trade_date)


def main() -> None:
    """Add the latest returns if they are new. Raise if anything needs a look."""
    latest = fetch_latest()
    trade_date = latest["trade_date"]
    summary = "{trade_date}: MTD {mtd_pct}%, YTD {ytd_pct}%".format(**latest)
    columns, rows = read_csv()

    recorded = next((row for row in rows if row["trade_date"] == trade_date), None)
    if recorded is None:
        if not timedelta(0) <= age(trade_date) <= MAX_NEW_AGE:
            raise ValueError(f"Feed has an implausible new trade date: {trade_date}")
        write_csv(columns, sorted([*rows, latest], key=lambda row: row["trade_date"]))
        print(f"Added {summary}")
        # Gives the workflow the date for its commit title.
        if output := os.environ.get("GITHUB_OUTPUT"):
            with open(output, "a", encoding="utf-8") as file:
                file.write(f"added={trade_date}\n")
    elif not same_returns(recorded, latest):
        raise ValueError(
            f"Feed now shows {summary}, but {CSV_PATH.name} has "
            f"MTD {recorded['mtd_pct']}%, YTD {recorded['ytd_pct']}%. Left unchanged."
        )
    elif age(trade_date) > STALE_AFTER:
        raise ValueError(f"Feed may have stopped updating. Latest is still {summary}")
    else:
        print(f"No new data. Latest is still {summary}")


if __name__ == "__main__":
    try:
        main()
    except (OSError, HTTPException, ValueError) as error:
        # A failed run is what makes GitHub send an email; "::error::" labels it there.
        sys.exit(f"::error::{error}")

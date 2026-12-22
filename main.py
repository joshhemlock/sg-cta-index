"""Record new SG CTA Index MTD/YTD returns in data/sg_cta_index.csv.

The table on https://cib.societegenerale.com/en/prime-services-indices/ is filled
in by JavaScript from the XML feed below. The figures in the page's own HTML are
placeholders from April 2015, so read the feed and never scrape the page.

The feed only holds the latest trade date. A date already in the CSV is never
changed or added again.
"""

import csv
import re
import ssl
import sys
import time
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path

FEED_URL = "https://cib.societegenerale.com/fileadmin/indices_feeds/CTA.xml"
CSV_PATH = Path(__file__).resolve().parent / "data" / "sg_cta_index.csv"
FIELDS = ["trade_date", "mtd_pct", "ytd_pct"]
ATTEMPTS = 3


def fetch_feed() -> bytes:
    request = urllib.request.Request(FEED_URL, headers={"User-Agent": "Mozilla/5.0"})
    for attempt in range(1, ATTEMPTS + 1):
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return response.read()
        except OSError as error:  # covers URLError, HTTPError and timeouts
            reason = getattr(error, "reason", None)
            if attempt == ATTEMPTS or isinstance(reason, ssl.SSLCertVerificationError):
                raise
            print(f"Attempt {attempt} failed ({error}); retrying")
            time.sleep(15 * attempt)


def parse_percent(text: str) -> str:
    match = re.fullmatch(r"([+-]?\d+(?:\.\d+)?)\s*%?", text.strip())
    if not match:
        raise ValueError(f"Unexpected return value in feed: {text!r}")
    return match.group(1).removeprefix("+")


def parse_feed(xml: bytes) -> dict[str, str]:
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


def read_rows() -> list[dict[str, str]]:
    if not CSV_PATH.exists():
        return []
    with CSV_PATH.open(newline="") as file:
        return list(csv.DictReader(file))


def write_rows(rows: list[dict[str, str]]) -> None:
    CSV_PATH.parent.mkdir(exist_ok=True)
    with CSV_PATH.open("w", newline="") as file:
        writer = csv.DictWriter(file, FIELDS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def main() -> None:
    latest = parse_feed(fetch_feed())
    summary = "{trade_date}: MTD {mtd_pct}%, YTD {ytd_pct}%".format(**latest)
    rows = read_rows()

    recorded = next((r for r in rows if r["trade_date"] == latest["trade_date"]), None)
    if recorded is None:
        write_rows(sorted([*rows, latest], key=lambda row: row["trade_date"]))
        print(f"Added {summary}")
    elif recorded == latest:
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
    except (OSError, ValueError) as error:
        sys.exit(f"::error::{error}")

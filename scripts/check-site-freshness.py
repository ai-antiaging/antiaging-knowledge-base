#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Check that the published GitHub Pages site is still being updated.

Reads the live sitemap, takes the newest <lastmod> date and compares it with
today (UTC). Exits 1 when the site is older than STALE_DAYS (default 4), so the
site-health workflow can open an issue instead of letting the site silently
freeze again (that is exactly what happened between 2026-11-07 and 2026-11-30).

Network hiccups are reported but never fail the check.
"""
from __future__ import print_function

import datetime
import os
import re
import sys
import time
import urllib.request

SITEMAP_URL = os.environ.get(
    "SITE_SITEMAP",
    "https://ai-antiaging.github.io/antiaging-knowledge-base/sitemap.xml",
)
STALE_DAYS = int(os.environ.get("STALE_DAYS", "4"))

LASTMOD_RE = re.compile(r"<lastmod>\s*([0-9]{4}-[0-9]{2}-[0-9]{2})")


def fetch(url, attempts=3):
    last_error = None
    for i in range(attempts):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "akb-site-health"})
            with urllib.request.urlopen(req, timeout=45) as resp:
                return resp.read().decode("utf-8", "replace")
        except Exception as exc:  # noqa: BLE001 - report, never crash the job
            last_error = exc
            time.sleep(5 * (i + 1))
    raise RuntimeError("could not fetch %s: %s" % (url, last_error))


def main():
    try:
        xml = fetch(SITEMAP_URL)
    except RuntimeError as exc:
        print("WARN: %s" % exc)
        print("WARN: freshness unknown, not failing the check")
        return 0

    dates = sorted({d for d in LASTMOD_RE.findall(xml)})
    if not dates:
        print("WARN: no <lastmod> entries in sitemap")
        return 0

    newest = datetime.date(*[int(p) for p in dates[-1].split("-")])
    today = datetime.datetime.utcnow().date()
    age = (today - newest).days
    print("newest sitemap lastmod: %s" % newest)
    print("today (UTC):            %s" % today)
    print("age:                    %d day(s), threshold %d" % (age, STALE_DAYS))

    if age > STALE_DAYS:
        print("RESULT: STALE - the published site has not been updated recently")
        return 1
    print("RESULT: OK - published site is fresh")
    return 0


if __name__ == "__main__":
    sys.exit(main())

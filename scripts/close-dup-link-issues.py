#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Close the duplicated "发现失效链接" issues opened by the daily link check.

Runs inside GitHub Actions with the repository token (needs issues: write).
Only open issues whose title is exactly the automated title are touched, so
hand-written issues are never closed.

Environment:
    GITHUB_TOKEN       token with issues:write (provided by Actions)
    GITHUB_REPOSITORY  "owner/repo" (provided by Actions)
    KEEP               how many of the newest duplicates to keep open (default 0)
    ISSUE_TITLE        title to match (default 发现失效链接)
"""
from __future__ import print_function

import json
import os
import sys
import time
import urllib.error
import urllib.request

TOKEN = os.environ.get("GITHUB_TOKEN") or os.environ.get("AKB_TOKEN")
REPO = os.environ.get("GITHUB_REPOSITORY", "ai-antiaging/antiaging-knowledge-base")
TITLE = os.environ.get("ISSUE_TITLE", "发现失效链接")
KEEP = int(os.environ.get("KEEP", "0") or 0)
API = "https://api.github.com/repos/%s" % REPO


def call(method, url, payload=None, attempts=4):
    headers = {
        "Authorization": "Bearer %s" % TOKEN,
        "Accept": "application/vnd.github+json",
        "User-Agent": "akb-issue-cleanup",
    }
    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json; charset=utf-8"
    last = None
    for attempt in range(attempts):
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=90) as resp:
                body = resp.read().decode("utf-8")
                return resp.status, (json.loads(body) if body else {})
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read().decode("utf-8", "replace")[:300]
        except Exception as exc:  # noqa: BLE001 - retry truncated reads
            last = exc
            time.sleep(2 * (attempt + 1))
    raise SystemExit("%s %s failed after retries: %s" % (method, url, last))


def list_open_issues():
    issues = []
    page = 1
    while True:
        status, data = call("GET", "%s/issues?state=open&per_page=100&page=%d" % (API, page))
        if status != 200:
            raise SystemExit("listing issues failed: %s %s" % (status, data))
        if not data:
            break
        issues.extend(data)
        if len(data) < 100:
            break
        page += 1
    return issues


def main():
    if not TOKEN:
        raise SystemExit("no token available")
    issues = list_open_issues()
    targets = [i for i in issues if i.get("title") == TITLE]
    # newest first, keep the most recent KEEP ones open
    targets.sort(key=lambda i: i["number"], reverse=True)
    to_close = targets[KEEP:]
    print("open issues: %d | matching title: %d | keeping: %d | closing: %d"
          % (len(issues), len(targets), min(KEEP, len(targets)), len(to_close)))

    closed, failed = 0, []
    for issue in to_close:
        status, _ = call("PATCH", "%s/issues/%s" % (API, issue["number"]),
                         {"state": "closed", "state_reason": "not_planned"})
        if status in (200, 201):
            closed += 1
        else:
            failed.append((issue["number"], status))
        if closed and closed % 25 == 0:
            print("  closed %d ..." % closed)
        time.sleep(0.1)

    print("closed: %d | failed: %d" % (closed, len(failed)))
    if failed:
        print("failures: %s" % failed[:10])
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

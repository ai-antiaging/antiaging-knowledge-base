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
# 每日快讯应该每天出；留 2 天缓冲，避开 GitHub 定时任务常见的十几小时延迟
DIGEST_STALE_DAYS = int(os.environ.get("DIGEST_STALE_DAYS", "2"))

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


def latest_digest_age():
    """最新一期每日快讯距今几天（从仓库里读，工作流已 checkout）。"""
    news_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                            "content", "news")
    if not os.path.isdir(news_dir):
        return None, "本地仓库里没有 content/news"
    dates = []
    for name in os.listdir(news_dir):
        if name.startswith("daily-digest-") and name.endswith(".md"):
            try:
                dates.append(datetime.date(*[int(p) for p in name[13:-3].split("-")]))
            except ValueError:
                continue
    if not dates:
        return None, "没有找到任何 daily-digest 文件"
    newest = max(dates)
    return (datetime.datetime.utcnow().date() - newest).days, str(newest)


def main():
    failures = []

    # 一、整站是否还在发布（sitemap 的 lastmod）
    try:
        xml = fetch(SITEMAP_URL)
        dates = sorted({d for d in LASTMOD_RE.findall(xml)})
        if not dates:
            print("WARN: sitemap 里没有 <lastmod>")
        else:
            newest = datetime.date(*[int(p) for p in dates[-1].split("-")])
            today = datetime.datetime.utcnow().date()
            age = (today - newest).days
            print("sitemap 最新 lastmod: %s（%d 天前，阈值 %d）" % (newest, age, STALE_DAYS))
            if age > STALE_DAYS:
                failures.append("整站内容已 %d 天未更新" % age)
    except RuntimeError as exc:
        print("WARN: %s" % exc)
        print("WARN: 站点新鲜度未知，本次不据此判失败")

    # 二、每日快讯这条线是否还在产出（整站有 snapshot 也可能掩盖快讯故障）
    digest_age, info = latest_digest_age()
    if digest_age is None:
        print("WARN: %s" % info)
    else:
        print("最新每日快讯: %s（%d 天前，阈值 %d）" % (info, digest_age, DIGEST_STALE_DAYS))
        if digest_age > DIGEST_STALE_DAYS:
            failures.append("每日快讯已 %d 天未更新（最新 %s）" % (digest_age, info))

    if failures:
        print("RESULT: STALE - " + "；".join(failures))
        return 1
    print("RESULT: OK - 站点与每日快讯都新鲜")
    return 0


if __name__ == "__main__":
    sys.exit(main())

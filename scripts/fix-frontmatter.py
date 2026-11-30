#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Normalize Hugo front matter so a stray double quote in a paper title
can never break the site build again.

The generators (scripts/research-snapshot.py, scripts/weekly-deep-dive.py)
interpolate PubMed titles straight into YAML scalars such as

    description: "Corrigendum to "STING regulates ..."

which is invalid YAML and aborts `hugo`. This script rewrites every
double-quoted top-level scalar in content front matter, escaping any
embedded quote (and backslash) so the value stays on one line and parses.

Safe to run repeatedly: files that are already valid are left untouched.
Usage: python3 scripts/fix-frontmatter.py [content_dir]
"""
import os
import re
import sys

FRONT_MATTER_RE = re.compile(r"\A(---\r?\n)(.*?)(\r?\n---\s*(?:\r?\n|\Z))", re.S)
SCALAR_RE = re.compile(r"^([A-Za-z0-9_-]+):([ \t]*)(.*)$")


def normalize_scalar(key, value):
    """Return a valid YAML double-quoted scalar for `value`."""
    if len(value) < 2 or not (value.startswith('"') and value.endswith('"')):
        return None
    inner = value[1:-1]
    # undo any existing escaping first, then escape once
    inner = inner.replace('\\"', '"').replace("\\\\", "\\")
    inner = inner.replace("\\", "\\\\").replace('"', '\\"')
    # YAML double-quoted scalars must stay on a single line
    inner = inner.replace("\r", " ").replace("\n", " ")
    return '"%s"' % inner


def fix_file(path):
    with open(path, "r", encoding="utf-8", errors="surrogateescape") as fh:
        text = fh.read()
    match = FRONT_MATTER_RE.match(text)
    if not match:
        return False
    header, body, tail = match.group(1), match.group(2), match.group(3)
    changed = False
    out_lines = []
    for line in body.split("\n"):
        raw = line[:-1] if line.endswith("\r") else line
        m = SCALAR_RE.match(raw)
        if m:
            key, spaces, value = m.group(1), m.group(2), m.group(3)
            fixed = normalize_scalar(key, value)
            if fixed is not None and fixed != value:
                raw = "%s:%s%s" % (key, spaces or " ", fixed)
                changed = True
        out_lines.append(raw)
    if not changed:
        return False
    new_text = header + "\n".join(out_lines) + tail + text[match.end():]
    with open(path, "w", encoding="utf-8", errors="surrogateescape", newline="") as fh:
        fh.write(new_text)
    return True


def main():
    root = sys.argv[1] if len(sys.argv) > 1 else "content"
    if not os.path.isdir(root):
        print("skip: %s is not a directory" % root)
        return 0
    fixed = 0
    for dirpath, _dirnames, filenames in os.walk(root):
        for name in filenames:
            if not name.endswith(".md"):
                continue
            path = os.path.join(dirpath, name)
            try:
                if fix_file(path):
                    fixed += 1
                    print("fixed front matter: %s" % path)
            except Exception as exc:  # never abort the deploy for one file
                print("warning: could not normalize %s: %s" % (path, exc))
    print("front matter normalization done, %d file(s) updated" % fixed)
    return 0


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""Parse the attested Prussian personal names from emnes.twanksta.org.

The site is a small Vue app: all names live in the ``rows`` array of
``index.js``.  The table groups names by etymological stem (``<br><i>gēr-</i>``)
and marks the curated main names with ``<b>``.  Non-bold rows are attested
spellings/variants of the names in the same stem group.

Output: data/names.jsonl, one record per unique (gender, name).  The records
are consumed by build_data.py, which turns them into dictionary entries with
part of speech ``name``.

    python3 scripts/parse_emnes.py                 # fetch from the site
    python3 scripts/parse_emnes.py --input emnes.js
    python3 scripts/parse_emnes.py --out data/names.jsonl

The site's TLS certificate does not cover ``emnes.twanksta.org`` (the host is
served from a shared LiteSpeed certificate), so the fetch intentionally uses
an unverified context.  Only public, read-only HTML/JS is downloaded.
"""
from __future__ import annotations

import argparse
import collections
import html
import json
import re
import ssl
import sys
import urllib.request
from pathlib import Path

URL = "https://emnes.twanksta.org/index.js"
TAG_RE = re.compile(r"<[^>]*>")
WS_RE = re.compile(r"\s+")
DASHES = ("-", "–", "—")


def fetch(url: str) -> str:
    ctx = ssl._create_unverified_context()
    req = urllib.request.Request(url, headers={"User-Agent": "prussian-names-parser/1.0"})
    with urllib.request.urlopen(req, context=ctx, timeout=30) as r:
        return r.read().decode("utf-8")


def extract_rows(src: str) -> list[dict]:
    """Return the JavaScript ``rows: [...]`` array as Python data.

    The array is plain JS object/array literals with single-quoted strings and
    unquoted keys.  We locate the matching bracket, quote the keys and convert
    the single-quoted strings to JSON strings.
    """
    marker = "rows: ["
    start = src.index(marker) + len("rows: ")
    depth = 0
    quote = None
    escaped = False
    end = None
    for i in range(start, len(src)):
        ch = src[i]
        if quote:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == quote:
                quote = None
            continue
        if ch in "'\"`":
            quote = ch
            continue
        if ch == "[":
            depth += 1
        elif ch == "]":
            depth -= 1
            if depth == 0:
                end = i + 1
                break
    if end is None:
        raise ValueError("rows array is not closed")

    arr = src[start:end]
    converted = re.sub(r"([{,]\s*)([A-Za-z_][A-Za-z0-9_]*)\s*:", r'\1"\2":', arr)
    converted = converted.replace("'", '"')
    converted = re.sub(r",\s*([\]}])", r"\1", converted)
    return json.loads(converted)


def clean(value: str) -> str:
    value = TAG_RE.sub("", value or "")
    value = html.unescape(value)
    value = WS_RE.sub(" ", value).strip()
    # A few main names carry a grammatical note in parentheses, e.g.
    # "Āps (u-stibban kāigi dāngs)".
    value = re.sub(r"\s*\([^)]*\)\s*$", "", value).strip()
    return value


def is_affix(item: dict) -> bool:
    raw = (item.get("wirs") or "") + (item.get("gena") or "")
    if "<i>" in raw or "</i>" in raw:
        return True
    if item.get("main"):
        return False
    for key in ("wirs", "gena"):
        name = clean(item.get(key, ""))
        if name and name.endswith(DASHES):
            return True
    return False


def item_names(item: dict) -> list[tuple[str, str]]:
    """(gender, name) pairs in one table row, splitting "Tāni, Tānija"."""
    out: list[tuple[str, str]] = []
    for gender, key in (("m", "wirs"), ("f", "gena")):
        value = clean(item.get(key, ""))
        if not value:
            continue
        for part in re.split(r"\s*,\s*", value):
            part = part.strip()
            if part and not part.endswith(DASHES):
                out.append((gender, part))
    return out


def build(src: str, snapshot_date: str = "") -> list[dict]:
    sections = extract_rows(src)
    if not snapshot_date:
        import datetime
        snapshot_date = datetime.date.today().isoformat()
    groups: list[dict] = []
    current: dict | None = None
    order = 0

    for section in sections:
        for item in section.get("children", []):
            if is_affix(item):
                current = {
                    "section": section.get("label", ""),
                    "stem": clean(item.get("wirs") or item.get("gena")),
                    "items": [],
                }
                groups.append(current)
            else:
                if current is None:
                    current = {"section": section.get("label", ""), "stem": "", "items": []}
                    groups.append(current)
                current["items"].append((order, item))
                order += 1

    # Collect occurrences: (gender, name) -> [(group, item index, is_main, order)]
    occurrences: dict[tuple[str, str], list[tuple[int, int, bool, int]]] = collections.defaultdict(list)
    for gi, group in enumerate(groups):
        for ii, (global_order, item) in enumerate(group["items"]):
            for gender, name in item_names(item):
                occurrences[(gender, name)].append((gi, ii, bool(item.get("main")), global_order))

    def nearest_main(gi: int, ii: int, gender: str) -> str | None:
        candidates = []
        for jj, (_, item) in enumerate(groups[gi]["items"]):
            if not item.get("main"):
                continue
            if any(g == gender for g, _ in item_names(item)):
                candidates.append(jj)
        if not candidates:
            return None
        # Prefer the closest main name; on a tie prefer the following one
        # (variants are usually listed before the main form).
        jj = min(candidates, key=lambda x: (abs(x - ii), 0 if x > ii else 1, x))
        for g, name in item_names(groups[gi]["items"][jj][1]):
            if g == gender:
                return name
        return None

    records = []
    for (gender, name), occ in occurrences.items():
        main = any(o[2] for o in occ)
        targets = set()
        stems = []
        sections_seen = []
        for gi, ii, is_main, _ in occ:
            group = groups[gi]
            if group["stem"] and group["stem"] not in stems:
                stems.append(group["stem"])
            if group["section"] and group["section"] not in sections_seen:
                sections_seen.append(group["section"])
            if not is_main:
                target = nearest_main(gi, ii, gender)
                if target:
                    targets.add(target)
        records.append({
            "id": f"name-{gender}-{name}",
            "headword": name,
            "gender": "masc" if gender == "m" else "fem",
            "pos": "name",
            "main": main,
            "section": sections_seen[0] if sections_seen else "",
            "stems": stems,
            "variant_of": sorted(targets),
            "occurrences": len(occ),
            "source": f"emnes.twanksta.org (Rantawa.org), снимок {snapshot_date}",
            "order": min(o[3] for o in occ),
        })

    records.sort(key=lambda r: (r["order"], r["headword"], r["gender"]))
    for r in records:
        r.pop("order", None)
    return records


def main() -> int:
    here = Path(__file__).resolve().parent.parent
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--input", help="local index.js (default: download from the site)")
    ap.add_argument("--out", default=str(here / "data" / "names.jsonl"))
    ap.add_argument("--date", default="", help="дата снимка для поля source (по умолчанию сегодня)")
    args = ap.parse_args()

    src = Path(args.input).read_text(encoding="utf-8") if args.input else fetch(URL)
    records = build(src, args.date)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8") as fh:
        for record in records:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")
    mains = sum(1 for r in records if r["main"])
    print(f"names:  {len(records)} ({mains} main, {len(records) - mains} variants)")
    print(f"out:    {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

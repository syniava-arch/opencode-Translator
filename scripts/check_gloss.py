#!/usr/bin/env python3
"""Regression checks for reverse glossing (translation → Prussian).

The reverse direction is dictionary-only: a multi-word translation must be
matched as a whole before the text is split into words.  This catches the
case where a Lithuanian adjective is missing from the dictionary while the
noun after it is present, e.g. "jogurtinė grietinė".

    python3 scripts/check_gloss.py
"""
from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))

from translate import Dictionary  # noqa: E402

# (source language, text, expected Prussian headword)
CASES = [
    ("lt", "jogurtinė grietinė", "jōgurtas rugtāgreili"),
    ("lt", "jogurtinė grietinė.", "jōgurtas rugtāgreili"),
    ("lt", "Šiandien valgiau jogurtinę grietinę.", "jōgurtas rugtāgreili"),
    ("ru", "йогуртная сметана", "jōgurtas rugtāgreili"),
    # The phrase rule must not swallow an ordinary single word.
    ("lt", "grietinė", "rugtāgreili"),
]


def main() -> int:
    dictionary = Dictionary()
    failed = 0
    for src, text, expected in CASES:
        tokens = [t for t in dictionary.gloss(text, src, "prs")["tokens"]
                  if not t.get("space")]
        hits = [a["headword"] for t in tokens for a in t.get("analysis", [])]
        if expected in hits:
            print(f"ok   {src}: {text!r} → {expected}")
        else:
            failed += 1
            print(f"FAIL {src}: {text!r} → {hits or '—'}; expected {expected}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())

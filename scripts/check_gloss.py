#!/usr/bin/env python3
"""Regression checks for glossing (translation → Prussian and back).

The reverse direction is dictionary-only: a multi-word translation must be
matched as a whole before the text is split into words.  This catches the
case where a Lithuanian adjective is missing from the dictionary while the
noun after it is present, e.g. "jogurtinė grietinė".

Forward checks cover readings confirmed by the Prūsiska Tāliwidāsna corpus
and the hand-written additions/corrections in data/extra_entries.jsonl,
data/aliases.jsonl and data/corrections.jsonl.

    python3 scripts/check_gloss.py
"""
from __future__ import annotations

import sys
import unicodedata
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))

from translate import Dictionary  # noqa: E402

# (source language, text, expected Prussian headword)
REVERSE_CASES = [
    ("lt", "jogurtinė grietinė", "jōgurtas rugtāgreili"),
    ("lt", "jogurtinė grietinė.", "jōgurtas rugtāgreili"),
    ("lt", "Šiandien valgiau jogurtinę grietinę.", "jōgurtas rugtāgreili"),
    ("ru", "йогуртная сметана", "jōgurtas rugtāgreili"),
    # The phrase rule must not swallow an ordinary single word.
    ("lt", "grietinė", "rugtāgreili"),
    # Corpus-confirmed greetings (Prūsiska Tāliwidāsna).
    ("ru", "добрый день", "Labban dēinan"),
    ("ru", "Добрый день!", "Labban dēinan"),
    ("ru", "добрый вечер", "Labban bētan"),
    ("ru", "спокойной ночи", "Labban naktin"),
    ("ru", "доброе утро", "Kaīls ankstāinai"),
    ("ru", "привет всем", "Kaīls wisēimans"),
    ("en", "Good day", "Labban dēinan"),
    ("en", "Good morning", "Kaīls ankstāinai"),
    # Corpus-confirmed vocabulary additions.
    ("ru", "конопля", "kanappja"),
    ("ru", "билет", "billets"),
    ("ru", "чаще", "deznimais"),
    # awizi.twanksta.org corpus additions (2027-01-01).
    ("ru", "календарный", "kalēndisks"),
    ("ru", "астрономический", "astronōmisks"),
    ("ru", "художница", "kunsteniki"),
    ("ru", "никогда", "nikaddan"),
    ("ru", "недалеко", "nitāli"),
    ("ru", "невозможно", "nimazīngi"),
    ("ru", "признание", "pazināsna"),
]

# (Prussian token, expected headword among candidates, Russian gloss fragment)
FORWARD_CASES = [
    ("pūja", "pūtun", "пить"),
    ("mēri", "mēritwei", "думать"),
    ("mēri", "mēritun", "мерить"),
    ("asmai", "būtwei", "быть"),
    ("Labban", "labs", "добрый"),
    ("Labban", "labban", "хорошо"),
    ("dēinan", "dēinā", "день"),
    ("prūsai", "prūss", "прусс"),
    ("wisēimans", "wisāi", "все"),
    ("Kaīls", "kaīls", "здравствуй"),
    ("Nōrwegijai", "Nōrwegija", "Норвегия"),
    ("Nōrwegijan", "Nōrwegija", "Норвегия"),
    ("padirītun", "padirītun", "смотреть"),
    ("deznimais", "deznimais", "чаще"),
    ("kitawīdiska", "kitawīdisks", "другой"),
    ("etgaiwīntun", "etgaiwīntun", "возрождать"),
    ("Sōčas", "Sōča", "Соча"),
    ("kintuppikans", "kintuppiks", "видео"),
    ("prōduktans", "prōdukts", "продукт"),
    ("daddiskans", "daddisks", "молочный"),
    ("wārmiwins", "wārmiwins", "красное вино"),
    ("gaīlawins", "gaīlawins", "белое вино"),
    ("kefīran", "kefīrs", "кефир"),
    ("kanappjans", "kanappja", "конопля"),
    ("billetins", "billets", "билет"),
    ("bīletins", "billets", "билет"),
    ("billetans", "billets", "билет"),
    ("panorāman", "panorāma", "панорама"),
    ("ērdiw", "ērdiw", "пока"),
    ("Etwinūis", "etwinūis", "извините"),
    ("Ahā", "ahā", "ага"),
    ("Gedimīnas", "Gedimīnas", "Гедиминас"),
    ("Sterlingan", "Sterlings", "Стерлинг"),
    ("Pūjamai", "pūtun", "пить"),
    ("pūjimai", "pūtun", "пить"),
    ("skatātun", "skaitātun", "читать"),
    ("kērdasetrepan", "kērdasetreps", "период"),
    ("zālisks", "zālisks", "травяной"),
    ("Madlimai", "madlimai", "пожалуйста"),
    ("madlimai", "madlimai", "пожалуйста"),
    # awizi.twanksta.org corpus forms and additions (2027-01-01).
    ("dēiwe", "Dēiws", "Бог"),
    ("Dēiwe", "Dēiws", "Бог"),
    ("mettai", "mettan", "год"),
    ("kalēndiskan", "kalēndisks", "календарный"),
    ("kalēndiskas", "kalēndisks", "календарный"),
    ("kalēndiskans", "kalēndisks", "календарный"),
    ("astronōmiska", "astronōmisks", "астрономический"),
    ("astronōmiskai", "astronōmisks", "астрономический"),
    ("kunsteniki", "kunsteniki", "художница"),
    ("nikaddan", "nikaddan", "никогда"),
    ("nitāli", "nitāli", "недалеко"),
    ("nimazīngi", "nimazīngi", "невозможно"),
    ("pazināsnan", "pazināsna", "признание"),
    ("empēreniskai", "empēriniskai", "в общем"),
    ("ūnzai", "wūnzai", "наверху"),
    ("mts", "mettasimtan", "век"),
]


def check_reverse(dictionary: Dictionary) -> int:
    failed = 0
    for src, text, expected in REVERSE_CASES:
        tokens = [t for t in dictionary.gloss(text, src, "prs")["tokens"]
                  if not t.get("space")]
        hits = [a["headword"] for t in tokens for a in t.get("analysis", [])]
        if expected in hits:
            print(f"ok   reverse {src}: {text!r} → {expected}")
        else:
            failed += 1
            print(f"FAIL reverse {src}: {text!r} → {hits or '—'}; expected {expected}")
    return failed


def check_forward(dictionary: Dictionary) -> int:
    failed = 0
    for word, expected, gloss_part in FORWARD_CASES:
        hits = dictionary._gloss_token(word, "ru", limit=6)
        ok = any(
            h["headword"] == expected
            and any(gloss_part in g for g in h.get("translation", []))
            for h in hits
        )
        if ok:
            print(f"ok   forward {word!r} → {expected} ({gloss_part})")
        else:
            failed += 1
            shown = [(h["headword"], h.get("translation", [])) for h in hits]
            print(f"FAIL forward {word!r} → {shown or '—'}; expected {expected} ({gloss_part})")
    return failed


def check_corrections(dictionary: Dictionary) -> int:
    failed = 0
    nor = [e for e in dictionary.entries.values() if e.headword == "Nōrwegija"]
    if len(nor) == 1:
        forms = nor[0].forms
        bad = [f for f, _ in forms if any(ch.isdigit() for ch in f)]
        has_dat = any(f == "Nōrwegijai" and tag == "sg.dat" for f, tag in forms)
        if bad or not has_dat:
            failed += 1
            print(f"FAIL correction Nōrwegija: bad={bad}, has_dat={has_dat}")
        else:
            print("ok   correction Nōrwegija: clean forms + Nōrwegijai (sg.dat)")
    else:
        failed += 1
        print(f"FAIL correction Nōrwegija: found {len(nor)} entries")

    deiws = [e for e in dictionary.entries.values() if e.headword == "Dēiws"]
    if len(deiws) == 1 and any(
            f == "Dēiwe" and tag == "sg.voc" for f, tag in deiws[0].forms):
        print("ok   correction Dēiws: Dēiwe (sg.voc)")
    else:
        failed += 1
        print("FAIL correction Dēiws: missing Dēiwe (sg.voc)")

    mettan = [e for e in dictionary.entries.values() if e.headword == "mettan"]
    if len(mettan) == 1 and any(
            f == "mettai" and tag == "pl.nom" for f, tag in mettan[0].forms):
        print("ok   correction mettan: mettai (pl.nom)")
    else:
        failed += 1
        print("FAIL correction mettan: missing mettai (pl.nom)")

    # Decomposed diacritics in pasted subtitles must stay one token.
    nfd = unicodedata.normalize("NFD", "Pūjamai, prūsiskans")
    tokens = [t for t in dictionary.gloss(nfd, "prs", "ru")["tokens"] if not t.get("space")]
    if [t["token"] for t in tokens] == ["Pūjamai", "prūsiskans"]:
        print("ok   NFC normalization inside gloss()")
    else:
        failed += 1
        print(f"FAIL NFC normalization: {[t['token'] for t in tokens]}")
    return failed


def main() -> int:
    dictionary = Dictionary()
    failed = 0
    failed += check_reverse(dictionary)
    failed += check_forward(dictionary)
    failed += check_corrections(dictionary)
    print(f"\n{'OK' if not failed else f'{failed} FAILED'}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())

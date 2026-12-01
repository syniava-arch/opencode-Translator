#!/usr/bin/env python3
"""Build the translator dataset from the parsed NVH mirror.

Inputs : data/entries.jsonl (see parse_nvh.py)
         data/extra_entries.jsonl (hand-written additions)
         data/names.jsonl (attested personal names, see parse_emnes.py)
         data/aliases.jsonl (spelling variants)
Outputs: data/words.csv, data/forms.csv, data/dictionary.sqlite

Cross-reference entries (headwords that only exist as a form of another word,
``desc`` starting with "↑") inherit the translations of their lemma so that a
search for e.g. "galbimai" still shows the meaning of "galbtwei".
"""
from __future__ import annotations

import csv
import html
import json
import re
import sqlite3
import sys
import unicodedata
from collections import defaultdict
from pathlib import Path

LANGS = ("ru", "en", "de", "lt", "lv", "pl")
TAG_RE = re.compile(r"<[^>]+>")
HREF_RE = re.compile(r'href="#([^"]+)"')
WS_RE = re.compile(r"\s+")

POS_RU = {
    "noun": "сущ.",
    "verb": "глаг.",
    "adj": "прил.",
    "adv": "нареч.",
    "prep": "предлог",
    "num": "числ.",
    "intj": "межд.",
    "sconj": "союз",
    "cconj": "союз",
    "part": "частица",
    "pron": "мест.",
    "postp": "посл.",
    "name": "имя",
    "surname": "фамилия",
}


def clean_desc(value: str) -> str:
    if not value:
        return ""
    value = TAG_RE.sub("", value)
    value = html.unescape(value)
    return WS_RE.sub(" ", value).strip()


def fold(text: str) -> str:
    """Diacritic-insensitive key, like the search on the original site."""
    text = unicodedata.normalize("NFD", text).casefold()
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    # Prussian long vowels and a few orthographic variants
    for src, dst in (("ā", "a"), ("ē", "e"), ("ī", "i"), ("ō", "o"), ("ū", "u"),
                     ("ȳ", "y"), ("’", ""), ("'", "")):
        text = text.replace(src, dst)
    return WS_RE.sub(" ", text).strip()


def load(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.open(encoding="utf-8")]


def load_extras(path: Path, entries: list[dict]) -> list[dict]:
    """Hand-written additions that are not in the upstream NVH dump.

    An extra is skipped if the same headword + part of speech already exists,
    so rebuilding after an upstream update does not create duplicates.
    """
    if not path.exists():
        return []
    existing = {(e["headword"], e.get("pos", "")) for e in entries}
    extras = []
    for e in load(path):
        key = (e["headword"], e.get("pos", ""))
        if key in existing:
            print(f"extra skipped (already present): {e['headword']}")
            continue
        existing.add(key)
        extras.append(e)
    return extras


def apply_corrections(entries: list[dict], path: Path) -> int:
    """Apply small hand-written fixes to existing entries.

    Corrections are matched by headword (and optionally POS) and override only
    the listed fields, so a fresh parse of the upstream dump keeps the fixes.
    Format: {"headword": "pass", "pos": "noun", "translations": {"ru": [...]}}.
    """
    if not path.exists():
        return 0
    applied = 0
    for fix in load(path):
        for e in entries:
            if e["headword"] != fix["headword"]:
                continue
            if "pos" in fix and e.get("pos", "") != fix["pos"]:
                continue
            for field, value in fix.items():
                if field in ("headword", "pos"):
                    continue
                if field == "translations":
                    for lang, items in value.items():
                        e.setdefault("translations", {})[lang] = list(items)
                else:
                    e[field] = value
            applied += 1
    return applied


RU_TRANSLIT = {
    "a": "а", "ā": "а", "b": "б", "c": "ц", "č": "ч", "d": "д",
    "e": "е", "ē": "е", "f": "ф", "g": "г", "h": "х", "i": "и",
    "ī": "и", "j": "й", "k": "к", "l": "л", "m": "м", "n": "н",
    "o": "о", "ō": "о", "p": "п", "r": "р", "s": "с", "š": "ш",
    "t": "т", "u": "у", "ū": "у", "v": "в", "w": "в", "y": "и",
    "ȳ": "и", "z": "з", "ž": "ж",
}


def translit_ru(text: str) -> str:
    """A conservative Prussian→Russian transliteration for name glosses."""
    s = text
    # Initial ja/je/ji/jo/ju, as in Jāns, Jurgis, Jōhans.
    m = re.match(r"^J([aāeēiīoōuū])", s)
    if m:
        s = {"a": "Я", "ā": "Я", "e": "Е", "ē": "Е", "i": "И", "ī": "И",
             "o": "Ё", "ō": "Ё", "u": "Ю", "ū": "Ю"}[m.group(1)] + s[2:]
    for src, dst in (("sch", "ш"), ("Sch", "Ш"), ("ch", "х"), ("Ch", "Х"),
                     ("qu", "кв"), ("Qu", "Кв"), ("x", "кс"), ("X", "Кс")):
        s = s.replace(src, dst)
    for src, dst in (("ai", "ай"), ("ei", "ей"), ("au", "ау")):
        s = s.replace(src, dst)
    out = []
    for ch in s:
        low = ch.lower()
        ru = RU_TRANSLIT.get(low, ch)
        if ch.isupper() and ru != ch:
            ru = ru.upper()
        out.append(ru)
    return "".join(out)


def name_desc(row: dict) -> str:
    gender = "мужское" if row.get("gender") == "masc" else "женское"
    parts = [f"прусское {gender} личное имя"]
    if row.get("main"):
        parts.append("основная форма")
    else:
        variants = row.get("variant_of") or []
        if len(variants) == 1:
            parts.append(f"вариант имени {variants[0]}")
        elif variants:
            parts.append("вариант имён " + ", ".join(variants))
        else:
            parts.append("засвидетельствованная форма")
    stems = [s for s in (row.get("stems") or [])
             if s.rstrip().endswith(("-", "–", "—"))]
    if stems:
        parts.append("основа: " + ", ".join(stems))
    parts.append("источник: emnes.twanksta.org")
    if row.get("headword") == "Mānts":
        parts.append("также фамилия; не переводить как mānta «сокровище»")
    elif row.get("headword") == "Gērks":
        parts.append("варианты: Ērks, Herkus, Gerkus")
    return "; ".join(parts)


def load_names(path: Path, entries: list[dict]) -> list[dict]:
    """Add attested personal names from data/names.jsonl.

    Names are a separate part of speech (``name``), so they can coexist with
    homonymous common words: ``Mānts`` (name/surname) and ``mānta`` (treasure)
    are different entries.  The glossing code prefers the name entry when the
    token is capitalised and the common entry when it is lower-case.
    """
    existing = {(e["headword"], e.get("pos", ""), e.get("gender", "")) for e in entries}
    out = []
    for source in (path, path.with_name("extra_names.jsonl")):
        if not source.exists():
            continue
        for row in load(source):
            head = str(row.get("headword", "")).strip()
            if not head:
                continue
            pos = row.get("pos", "name")
            gender = row.get("gender", "")
            if (head, pos, gender) in existing:
                print(f"name skipped (already present): {head}")
                continue
            translations = row.get("translations") or {
                "ru": [translit_ru(head)],
                "en": [head],
                "de": [head],
                "lt": [head],
                "lv": [head],
                "pl": [head],
            }
            entry = {
                "headword": head,
                "id": row.get("id") or f"name-{gender}-{head}",
                "pos": pos,
                "gender": gender,
                "paradigm": "",
                "desc": row.get("desc") or name_desc(row),
                "translations": translations,
                "forms": row.get("forms") or [{"form": head, "tag": "sg.nom"}],
                "aliases": row.get("aliases") or [],
            }
            existing.add((head, pos, gender))
            out.append(entry)
    return out


def load_aliases(path: Path, entries: list[dict]) -> int:
    """Attach spelling variants (folk spellings) to existing entries.

    Aliases are matched by exact spelling (case-insensitive, diacritics kept),
    so ``mīniks`` reaches ``mēniks`` without hijacking ``miniks`` «кожевник».
    """
    if not path.exists():
        return 0
    by_id = {e["id"]: e for e in entries if "id" in e}
    used: dict[str, dict] = {}
    added = 0
    for row in load(path):
        alias = str(row.get("alias", "")).strip()
        target = by_id.get(row.get("target", ""))
        if not alias or target is None:
            print(f"alias skipped (unknown target): {row.get('alias')} -> {row.get('target')}")
            continue
        key = alias.casefold()
        if key in used and used[key] is not target:
            print(f"alias skipped (duplicate): {alias}")
            continue
        used[key] = target
        target.setdefault("aliases", [])
        if alias not in target["aliases"]:
            target["aliases"].append(alias)
            added += 1
    return added


def resolve_xrefs(entries: list[dict]) -> None:
    by_head: dict[str, list[dict]] = defaultdict(list)
    for e in entries:
        by_head[e["headword"]].append(e)
        by_head[e["headword"].casefold()].append(e)

    for e in entries:
        e["derived_from"] = ""
        desc = e.get("desc", "")
        if e["translations"] or not desc.startswith("↑"):
            continue
        m = HREF_RE.search(desc)
        if not m:
            continue
        target = by_head.get(m.group(1)) or by_head.get(m.group(1).casefold())
        if not target:
            continue
        src = next((t for t in target if t["translations"]), target[0])
        if src is e:
            continue
        e["translations"] = src["translations"]
        e["derived_from"] = src["headword"]
        if "pos" not in e and "pos" in src:
            e["pos"] = src["pos"]
        if "gender" not in e and "gender" in src:
            e["gender"] = src["gender"]


def build(entries_path: Path, out_dir: Path) -> None:
    entries = load(entries_path)
    extras = load_extras(entries_path.parent / "extra_entries.jsonl", entries)
    entries.extend(extras)
    names = load_names(entries_path.parent / "names.jsonl", entries)
    entries.extend(names)
    n_aliases = load_aliases(entries_path.parent / "aliases.jsonl", entries)
    n_corrections = apply_corrections(entries, entries_path.parent / "corrections.jsonl")
    resolve_xrefs(entries)
    out_dir.mkdir(parents=True, exist_ok=True)

    # add stable ids and normalised fields
    for i, e in enumerate(entries, start=1):
        e["eid"] = i
        e["head_norm"] = fold(e["headword"])
        e["desc_clean"] = clean_desc(e.get("desc", ""))
        e.setdefault("aliases", [])
        e.pop("desc", None)
        if "pos" not in e:
            e["pos"] = "phrase" if " " in e["headword"] else ""
        # A few function words are stored without a POS in the NVH; the legacy
        # description starts with the original grammar tag (pn = pronoun, …).
        d0 = e.get("desc_clean", "")
        if d0.startswith("pn ") or d0 == "pn":
            e["pos"] = "pron"
        elif d0.startswith("ij ") or d0 == "ij":
            e["pos"] = "intj"
        elif d0.startswith("cj ") or d0 == "cj":
            e["pos"] = "cconj"
        for f in e["forms"]:
            f["norm"] = fold(f["form"])

    # ── CSV: words ──────────────────────────────────────────────────────────
    with (out_dir / "words.csv").open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh, delimiter=";")
        w.writerow(["id", "headword", "pos", "pos_ru", "gender", "paradigm",
                    "forms", "ru", "en", "de", "lt", "lv", "pl", "notes"])
        for e in entries:
            tr = e["translations"]
            w.writerow([
                e["eid"], e["headword"], e["pos"], POS_RU.get(e["pos"], ""),
                e.get("gender", ""), e.get("paradigm", ""), len(e["forms"]),
                " | ".join(tr.get("ru", [])), " | ".join(tr.get("en", [])),
                " | ".join(tr.get("de", [])), " | ".join(tr.get("lt", [])),
                " | ".join(tr.get("lv", [])), " | ".join(tr.get("pl", [])),
                e["desc_clean"],
            ])

    # ── CSV: forms ──────────────────────────────────────────────────────────
    with (out_dir / "forms.csv").open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh, delimiter=";")
        w.writerow(["entry_id", "headword", "pos", "form", "tag"])
        for e in entries:
            for f in e["forms"]:
                w.writerow([e["eid"], e["headword"], e["pos"], f["form"], f.get("tag", "")])

    # ── SQLite ──────────────────────────────────────────────────────────────
    db_path = out_dir / "dictionary.sqlite"
    if db_path.exists():
        db_path.unlink()
    con = sqlite3.connect(db_path)
    con.executescript("""
        PRAGMA journal_mode=WAL;
        CREATE TABLE entries (
            id INTEGER PRIMARY KEY,
            headword TEXT NOT NULL,
            head_norm TEXT NOT NULL,
            pos TEXT NOT NULL DEFAULT '',
            gender TEXT NOT NULL DEFAULT '',
            paradigm TEXT NOT NULL DEFAULT '',
            desc TEXT NOT NULL DEFAULT '',
            derived_from TEXT NOT NULL DEFAULT ''
        );
        CREATE TABLE translations (
            entry_id INTEGER NOT NULL REFERENCES entries(id),
            lang TEXT NOT NULL,
            sense INTEGER NOT NULL,
            text TEXT NOT NULL,
            text_norm TEXT NOT NULL
        );
        CREATE TABLE forms (
            entry_id INTEGER NOT NULL REFERENCES entries(id),
            form TEXT NOT NULL,
            form_norm TEXT NOT NULL,
            tag TEXT NOT NULL DEFAULT ''
        );
        CREATE TABLE aliases (
            entry_id INTEGER NOT NULL REFERENCES entries(id),
            alias TEXT NOT NULL
        );
        CREATE INDEX idx_entries_norm ON entries(head_norm);
        CREATE INDEX idx_trans_norm ON translations(lang, text_norm);
        CREATE INDEX idx_forms_norm ON forms(form_norm);
        CREATE INDEX idx_forms_entry ON forms(entry_id);
        CREATE INDEX idx_aliases_entry ON aliases(entry_id);
    """)
    con.executemany(
        "INSERT INTO entries VALUES (?,?,?,?,?,?,?,?)",
        [(e["eid"], e["headword"], e["head_norm"], e["pos"], e.get("gender", ""),
          e.get("paradigm", ""), e["desc_clean"], e["derived_from"]) for e in entries],
    )
    con.executemany(
        "INSERT INTO translations VALUES (?,?,?,?,?)",
        [(e["eid"], lang, i, text, fold(text))
         for e in entries for lang in LANGS
         for i, text in enumerate(e["translations"].get(lang, []), start=1)],
    )
    con.executemany(
        "INSERT INTO forms VALUES (?,?,?,?)",
        [(e["eid"], f["form"], f["norm"], f.get("tag", "")) for e in entries for f in e["forms"]],
    )
    con.executemany(
        "INSERT INTO aliases VALUES (?,?)",
        [(e["eid"], a) for e in entries for a in e.get("aliases", [])],
    )
    con.commit()
    con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    con.execute("PRAGMA journal_mode=DELETE")
    con.commit()

    n_forms = sum(len(e["forms"]) for e in entries)
    n_unique_forms = len({f["form"] for e in entries for f in e["forms"]})
    n_with_ru = sum(1 for e in entries if e["translations"].get("ru"))
    print(f"entries:             {len(entries)}")
    print(f"extras:              {len(extras)}")
    print(f"names:               {len(names)}")
    print(f"aliases:             {n_aliases}")
    print(f"corrections:         {n_corrections}")
    print(f"unique headwords:    {len({e['headword'] for e in entries})}")
    print(f"entry form records:  {n_forms}")
    print(f"unique word forms:   {n_unique_forms}")
    print(f"entries with ru:     {n_with_ru}")
    print(f"database:            {db_path} ({db_path.stat().st_size/1e6:.1f} MB)")
    con.close()


def main() -> int:
    here = Path(__file__).resolve().parent.parent
    build(here / "data" / "entries.jsonl", here / "data")
    return 0


if __name__ == "__main__":
    sys.exit(main())

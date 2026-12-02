#!/usr/bin/env python3
"""Build a fully static, client-side version of the dictionary in site/.

The site has no server-side code: it loads one compact JSON file and does
search, inflection lookup and glossing in the browser. The JSON is ~9.5 MB
(~1.8 MB gzipped), so it fits GitHub Pages (1 GB site) and Cloudflare Pages
(25 MiB per file) with plenty of room.

    python3 scripts/build_static.py
    python3 scripts/build_static.py --out .   # собрать прямо в корень репозитория
    cd site && python3 -m http.server 8080
"""
from __future__ import annotations

import datetime
import hashlib
import json
import os
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))

from translate import Dictionary  # noqa: E402

DOWNLOAD_BLOCK = """      <div class="dl">
        <a href="/words.csv" download>words.csv — слова и переводы</a>
        <a href="/forms.csv" download>forms.csv — словоформы</a>
        <a href="/dictionary.sqlite" download>dictionary.sqlite — база</a>
      </div>"""

STATIC_DOWNLOAD_BLOCK = """      <div class="dl">
        <a href="data/dictionary.json" download>dictionary.json — все данные сайта (JSON)</a>
      </div>
      <p style="font-size:12.5px;color:var(--muted)">CSV и SQLite доступны в локальной версии проекта.</p>"""


def source_note() -> str:
    """Human-readable snapshot dates, kept in sync with the local data files."""
    state: dict = {}
    try:
        state = json.loads((HERE / "data" / "upstream_state.json").read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        pass

    date = os.environ.get("PRUSSIAN_SNAPSHOT_DATE", "")
    if not date:
        date = (state.get("wirdeins") or {}).get("committed_at", "")[:10]
    if not date:
        nvh = HERE / "data" / "full.nvh"
        if nvh.exists():
            date = datetime.date.fromtimestamp(nvh.stat().st_mtime).isoformat()

    names_date = ""
    try:
        first = json.loads(
            (HERE / "data" / "names.jsonl").read_text(encoding="utf-8").splitlines()[0]
        )
        match = re.search(r"(\d{4}-\d{2}-\d{2})", first.get("source", ""))
        names_date = match.group(1) if match else ""
    except (FileNotFoundError, IndexError, json.JSONDecodeError):
        pass

    return (
        f"wirdeins.twanksta.org (mirror strfry/wirdeins, {date or '—'}); "
        f"имена: emnes.twanksta.org (Rantawa.org, {names_date or '—'})"
    )


def build_payload() -> dict:
    d = Dictionary()
    tags: list[str] = []
    tag_idx: dict[str, int] = {}
    entries = []
    for e in d.entries.values():
        fs = []
        for form, tag in e.forms:
            i = tag_idx.get(tag)
            if i is None:
                i = len(tags)
                tag_idx[tag] = i
                tags.append(tag)
            fs.append([form, i])
        entries.append([e.id, e.headword, e.pos, e.gender, e.paradigm,
                        e.desc, e.derived_from,
                        {k: v for k, v in e.translations.items()}, fs, e.aliases])

    meta = d.stats()
    meta["source"] = source_note()
    return {"meta": meta, "tags": tags, "entries": entries}


def render_html(meta: dict, version: str) -> str:
    html = (HERE / "web" / "index.html").read_text(encoding="utf-8")
    if DOWNLOAD_BLOCK not in html:
        raise SystemExit("index.html: download block not found — update build_static.py")
    html = html.replace(DOWNLOAD_BLOCK, STATIC_DOWNLOAD_BLOCK)
    marker = "<script>\nconst LANGS"
    if marker not in html:
        raise SystemExit("index.html: inline script marker not found")
    # app.js must run before the UI script, because it replaces window.fetch
    html = html.replace(marker, f'<script src="app.js?v={version}"></script>\n' + marker, 1)
    # pre-render the real counts, so they are correct even before /api/stats answers
    html = re.sub(
        r'(<span id="hdr-counts">).*?(</span>)',
        lambda m: m.group(1) + counts_line(meta) + m.group(2),
        html,
        count=1,
    )
    return html


def plural_ru(n: int, one: str, few: str, many: str) -> str:
    n = abs(n) % 100
    if 11 <= n <= 19:
        return many
    n %= 10
    if n == 1:
        return one
    if 2 <= n <= 4:
        return few
    return many


def counts_line(meta: dict) -> str:
    n = lambda v: f"{v:,}".replace(",", " ")
    entries, forms = meta["entries"], meta["forms"]
    return (f'{n(entries)} {plural_ru(entries, "статья", "статьи", "статей")} · '
            f'{n(forms)} {plural_ru(forms, "словоформа", "словоформы", "словоформ")}')


def main() -> int:
    payload = build_payload()

    site = HERE / "site"
    args = sys.argv[1:]
    if "--out" in args:
        i = args.index("--out")
        if i + 1 >= len(args):
            raise SystemExit("--out requires a directory")
        site = Path(args[i + 1]).expanduser().resolve()
    data = site / "data"
    data.mkdir(parents=True, exist_ok=True)

    out = data / "dictionary.json"
    with out.open("w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, separators=(",", ":"))

    # cache-busting: GitHub Pages caches every file for 10 minutes, so a plain
    # data/dictionary.json can stay stale after a deploy. The hash changes with
    # the data or the client code, which forces browsers and the CDN to fetch
    # the new copy at once.
    version = hashlib.sha256(
        out.read_bytes() + (HERE / "web" / "localapi.js").read_bytes()
    ).hexdigest()[:10]

    app_js = (HERE / "web" / "localapi.js").read_text(encoding="utf-8")
    app_js = app_js.replace(
        'const DATA_URL = "data/dictionary.json";',
        f'const DATA_URL = "data/dictionary.json?v={version}";',
        1,
    )
    (site / "app.js").write_text(app_js, encoding="utf-8")

    (site / "index.html").write_text(render_html(payload["meta"], version), encoding="utf-8")
    (site / ".nojekyll").write_text("", encoding="utf-8")

    size = out.stat().st_size
    print(f"out:     {site}")
    print(f"data:    {out}  ({size/1e6:.2f} MB, gzip ~1.8 MB)")
    print(f"version: {version}")
    print(f"tags:    {len(payload['tags'])}")
    print(f"entries: {len(payload['entries'])}")
    print("every file < 25 MiB:", size < 25 * 1024 * 1024)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""Check the two upstream sources for new entries and corrections.

Sources
-------
* ``github.com/strfry/wirdeins`` — mirror of wirdeins.twanksta.org.
  We watch ``twanksta/nvh/full.nvh`` (the NVH dump with all entries/forms).
* ``emnes.twanksta.org/index.js`` — attested personal names.

The script stores the last seen state in ``data/upstream_state.json`` and can
update the local snapshot atomically.  It never deploys anything by itself.

    python3 scripts/check_upstream.py            # human-readable check
    python3 scripts/check_upstream.py --json     # machine-readable check
    python3 scripts/check_upstream.py --update   # download + reparse + rebuild

The emnes host serves a certificate for ``*.web-hosting.com``, so its public
read-only ``index.js`` is fetched with an unverified TLS context (the same
approach as ``parse_emnes.py``).
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import ssl
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
SCRIPTS = HERE / "scripts"
DATA = HERE / "data"
STATE_PATH = DATA / "upstream_state.json"
FULL_NVH = DATA / "full.nvh"
ENTRIES = DATA / "entries.jsonl"
NAMES = DATA / "names.jsonl"

WIRDEINS_REPO = "strfry/wirdeins"
WIRDEINS_PATH = "twanksta/nvh/full.nvh"
WIRDEINS_BRANCH = "main"
WIRDEINS_API = (
    f"https://api.github.com/repos/{WIRDEINS_REPO}/commits"
    f"?path={WIRDEINS_PATH}&per_page=1"
)
WIRDEINS_RAW = (
    f"https://raw.githubusercontent.com/{WIRDEINS_REPO}/"
    f"{WIRDEINS_BRANCH}/{WIRDEINS_PATH}"
)
EMNES_URL = "https://emnes.twanksta.org/index.js"

sys.path.insert(0, str(SCRIPTS))
from parse_emnes import build as build_names  # noqa: E402


def now_iso() -> str:
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def fetch(url: str, *, insecure: bool = False, timeout: int = 90) -> bytes:
    headers = {
        "User-Agent": "prussian-upstream-check/1.0",
        "Accept": "application/vnd.github+json" if "api.github.com" in url else "*/*",
    }
    req = urllib.request.Request(url, headers=headers)
    if insecure:
        ctx = ssl._create_unverified_context()
    else:
        # The python.org framework build on macOS often ships without a CA
        # bundle; the system store still verifies GitHub correctly.
        cafile = Path("/etc/ssl/cert.pem")
        ctx = ssl.create_default_context(cafile=str(cafile)) if cafile.exists() else ssl.create_default_context()
    with urllib.request.urlopen(req, context=ctx, timeout=timeout) as response:
        return response.read()


def load_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def write_json_atomic(path: Path, payload) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def load_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def local_name_keys(records: list[dict]) -> set[tuple[str, str, str]]:
    return {
        (str(r.get("id", "")), str(r.get("headword", "")), str(r.get("gender", "")))
        for r in records
    }


def name_signature(records: list[dict]) -> list[str]:
    """Content of the name table without the per-run ``source`` date."""
    return sorted(
        json.dumps(
            {k: v for k, v in record.items() if k != "source"},
            ensure_ascii=False,
            sort_keys=True,
        )
        for record in records
    )


def latest_wirdeins_commit() -> dict:
    try:
        data = json.loads(fetch(WIRDEINS_API).decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:300]
        raise RuntimeError(f"GitHub API HTTP {exc.code}: {detail}") from exc
    if not isinstance(data, list) or not data:
        raise RuntimeError("GitHub API вернул пустой список коммитов")
    item = data[0]
    commit = item.get("commit", {})
    return {
        "sha": item.get("sha", ""),
        "date": commit.get("committer", {}).get("date", ""),
        "message": (commit.get("message") or "").splitlines()[0],
    }


def get_snapshot() -> dict:
    state = load_json(STATE_PATH, {})
    commit = latest_wirdeins_commit()
    emnes_raw = fetch(EMNES_URL, insecure=True)
    emnes_hash = sha256(emnes_raw)
    names = build_names(emnes_raw.decode("utf-8"))

    old_names = load_jsonl(NAMES)
    old_keys = local_name_keys(old_names)
    new_keys = local_name_keys(names)
    added = sorted(new_keys - old_keys)
    removed = sorted(old_keys - new_keys)

    local_nvh_hash = sha256(FULL_NVH.read_bytes()) if FULL_NVH.exists() else ""
    prev_w = state.get("wirdeins", {}) if isinstance(state, dict) else {}
    prev_e = state.get("emnes", {}) if isinstance(state, dict) else {}

    reasons: list[str] = []
    if not state:
        reasons.append("нет data/upstream_state.json — нужен первый снимок")
    else:
        if prev_w.get("commit") != commit["sha"]:
            reasons.append(
                f"wirdeins: новый коммит {commit['sha'][:12]} от {commit['date']}"
            )
        if prev_e.get("sha256") != emnes_hash:
            reasons.append(f"emnes: index.js изменился ({emnes_hash[:12]})")
        if (
            local_nvh_hash
            and prev_w.get("local_sha256")
            and prev_w["local_sha256"] != local_nvh_hash
        ):
            reasons.append("локальный data/full.nvh отличается от сохранённого состояния")
    if added:
        reasons.append(f"emnes: новых имён {len(added)}")
    if removed:
        reasons.append(f"emnes: исчезло имён {len(removed)}")

    mains = sum(1 for r in names if r.get("main"))
    return {
        "checked_at": now_iso(),
        "changes": bool(reasons),
        "reasons": reasons,
        "state_present": bool(state),
        "wirdeins": {
            **commit,
            "local_sha256": local_nvh_hash,
            "local_size": FULL_NVH.stat().st_size if FULL_NVH.exists() else 0,
        },
        "emnes": {
            "sha256": emnes_hash,
            "names": len(names),
            "main": mains,
            "variants": len(names) - mains,
            "added": [list(x) for x in added],
            "removed": [list(x) for x in removed],
        },
    }


def print_snapshot(snap: dict) -> None:
    w, e = snap["wirdeins"], snap["emnes"]
    print(f"Проверка: {snap['checked_at']}")
    print(f"wirdeins: {w['sha'][:12]}  {w['date']}  «{w['message']}»")
    print(f"          локальный full.nvh: {w['local_size']} байт, sha256 {w['local_sha256'][:12] or '—'}")
    print(f"emnes:    {e['names']} имён ({e['main']} основных, {e['variants']} вариантов), sha256 {e['sha256'][:12]}")
    if e["added"]:
        print("  новые имена: " + ", ".join(x[1] for x in e["added"][:12]))
    if e["removed"]:
        print("  исчезли: " + ", ".join(x[1] for x in e["removed"][:12]))
    if snap["changes"]:
        print("Изменения:")
        for reason in snap["reasons"]:
            print("  - " + reason)
    else:
        print("Обновлений нет.")


def run(cmd: list[str], *, env: dict[str, str] | None = None) -> None:
    print("+ " + " ".join(cmd))
    subprocess.run(cmd, cwd=HERE, check=True, env=env)


def temporary(suffix: str):
    return tempfile.NamedTemporaryFile(
        dir=DATA, prefix=".upstream-", suffix=suffix, delete=False
    )


def update(snap: dict, *, force: bool = False) -> dict:
    if not snap["changes"] and not force:
        print("Обновлений нет — ничего не меняю.")
        return snap

    full_tmp = None
    entries_tmp = None
    names_tmp = None
    try:
        # 1. Download the new NVH dump and parse it before touching the originals.
        full_tmp = temporary(".nvh")
        full_tmp.write(fetch(WIRDEINS_RAW, timeout=180))
        full_tmp.close()

        entries_tmp = temporary(".jsonl")
        entries_tmp.close()
        run([
            sys.executable, str(SCRIPTS / "parse_nvh.py"),
            full_tmp.name, "-o", entries_tmp.name,
        ])

        # 2. Parse names from the already downloaded index.js.
        emnes_raw = fetch(EMNES_URL, insecure=True)
        names_tmp = temporary(".jsonl")
        names_tmp.close()
        # parse_emnes has no stdin mode; write a short-lived source file instead.
        source_tmp = temporary(".js")
        source_tmp.write(emnes_raw)
        source_tmp.close()
        run([
            sys.executable, str(SCRIPTS / "parse_emnes.py"),
            "--input", source_tmp.name,
            "--out", names_tmp.name,
            "--date", dt.date.today().isoformat(),
        ])

        # 3. Commit the new snapshots atomically.
        os.replace(full_tmp.name, FULL_NVH)
        os.replace(entries_tmp.name, ENTRIES)
        old_names = load_jsonl(NAMES)
        new_names = load_jsonl(Path(names_tmp.name))
        # ``--force`` must not rewrite the source date on every record when the
        # name table itself is unchanged; that produces a huge, meaningless
        # diff.  Compare everything except the per-run ``source`` field so real
        # corrections (main/variant/stems) are still picked up.
        if name_signature(old_names) != name_signature(new_names):
            os.replace(names_tmp.name, NAMES)
        else:
            print("names.jsonl: содержимое не изменилось — оставляю как есть")

        # 4. Rebuild the derived CSVs/SQLite and the browser payload.
        #    build_static.py puts the upstream commit date on the site, not the
        #    download date (which can differ by a day or more).
        run([sys.executable, str(SCRIPTS / "build_data.py")])
        run(
            [sys.executable, str(SCRIPTS / "build_static.py")],
            env={
                **os.environ,
                "PRUSSIAN_SNAPSHOT_DATE": snap["wirdeins"]["date"][:10],
            },
        )

        entries = load_jsonl(ENTRIES)
        names = load_jsonl(NAMES)
        mains = sum(1 for r in names if r.get("main"))
        state = {
            "checked_at": now_iso(),
            "wirdeins": {
                "repo": WIRDEINS_REPO,
                "path": WIRDEINS_PATH,
                "commit": snap["wirdeins"]["sha"],
                "committed_at": snap["wirdeins"]["date"],
                "message": snap["wirdeins"]["message"],
                "local_sha256": sha256(FULL_NVH.read_bytes()),
                "entries": len(entries),
                "forms": sum(len(e.get("forms", [])) for e in entries),
            },
            "emnes": {
                "url": EMNES_URL,
                "sha256": sha256(emnes_raw),
                "names": len(names),
                "main": mains,
                "variants": len(names) - mains,
            },
        }
        write_json_atomic(STATE_PATH, state)
        print("Состояние сохранено: " + str(STATE_PATH))
        return {**snap, "updated": True, "state": state}
    finally:
        for item in (full_tmp, entries_tmp, names_tmp):
            if item is not None:
                try:
                    os.unlink(item.name)
                except FileNotFoundError:
                    pass
        for leftover in DATA.glob(".upstream-*"):
            try:
                leftover.unlink()
            except FileNotFoundError:
                pass


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--json", action="store_true", help="вывести результат в JSON")
    ap.add_argument("--update", action="store_true", help="скачать, пересобрать данные и статику")
    ap.add_argument("--force", action="store_true", help="обновить даже без видимых изменений")
    args = ap.parse_args()

    try:
        snap = get_snapshot()
        if args.update:
            result = update(snap, force=args.force)
            if args.json:
                print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0
        if args.json:
            print(json.dumps(snap, ensure_ascii=False, indent=2))
        else:
            print_snapshot(snap)
        return 0 if not snap["changes"] else 10
    except Exception as exc:  # network, TLS, parse errors
        print(f"Ошибка проверки: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""Monthly upstream maintenance for the Prussian dictionary.

The script is meant to be run by launchd on the 1st of every month, but it can
also be run by hand:

    python3 scripts/monthly_upstream.py                  # check + update locally
    python3 scripts/monthly_upstream.py --deploy         # + rebuild and push Pages
    python3 scripts/monthly_upstream.py --deploy --notify
    python3 scripts/monthly_upstream.py --force --deploy # rebuild even without changes

What it does
------------
1. compares ``strfry/wirdeins`` and ``emnes.twanksta.org`` with the saved state;
2. downloads and reparses the NVH dump and the names table when they changed;
3. writes a human-readable report to ``data/upstream_report.md``;
4. with ``--deploy``, copies the data into the GitHub Pages checkout, rebuilds
   the static site and pushes the commit (only if something actually changed).

The GitHub Pages checkout is ``~/Documents/GitHub/opencode-Translator`` by
default; override it with ``PAGES_REPO`` or ``--repo``.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
SCRIPTS = HERE / "scripts"
DATA = HERE / "data"
DEFAULT_REPO = Path.home() / "Documents" / "GitHub" / "opencode-Translator"

sys.path.insert(0, str(SCRIPTS))
import check_upstream as cu  # noqa: E402

LANGS = ("ru", "en", "de", "lt", "lv", "pl")
POS_RU = {
    "noun": "сущ.",
    "verb": "глаг.",
    "adj": "прил.",
    "adv": "нареч.",
    "prep": "предл.",
    "num": "числит.",
    "pron": "мест.",
    "intj": "межд.",
    "part": "част.",
    "sconj": "союз",
    "cconj": "союз",
    "postp": "послелог",
    "name": "имя",
}
DATA_FILES = (
    "entries.jsonl",
    "names.jsonl",
    "aliases.jsonl",
    "corrections.jsonl",
    "extra_entries.jsonl",
    "extra_names.jsonl",
    "upstream_state.json",
    "upstream_report.md",
)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def repo_is_stale(repo: Path) -> bool:
    """True when the Pages checkout is behind the local data."""
    local_state = cu.DATA / "upstream_state.json"
    repo_state = repo / "data" / "upstream_state.json"
    if not repo_state.exists() or not local_state.exists():
        return True
    try:
        ours = json.loads(local_state.read_text(encoding="utf-8"))
        theirs = json.loads(repo_state.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return True
    if (ours.get("wirdeins", {}).get("commit")
            != theirs.get("wirdeins", {}).get("commit")):
        return True
    if (ours.get("emnes", {}).get("sha256")
            != theirs.get("emnes", {}).get("sha256")):
        return True
    local_entries = cu.DATA / "entries.jsonl"
    repo_entries = repo / "data" / "entries.jsonl"
    if local_entries.exists() and repo_entries.exists():
        return sha256_file(local_entries) != sha256_file(repo_entries)
    return False


def git(repo: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        check=check,
        text=True,
        capture_output=True,
    )


def entry_key(entry: dict, seen: dict) -> tuple:
    base = (
        str(entry.get("id") or entry.get("headword", "")),
        str(entry.get("pos", "")),
        str(entry.get("gender", "")),
    )
    number = seen.get(base, 0)
    seen[base] = number + 1
    return (*base, number)


def index_entries(rows: list[dict]) -> dict:
    seen: dict = {}
    return {entry_key(row, seen): row for row in rows}


def translation_delta(old: dict, new: dict) -> str:
    old_tr = old.get("translations", {}) or {}
    new_tr = new.get("translations", {}) or {}
    parts: list[str] = []
    for lang in LANGS:
        before = set(old_tr.get(lang, []) or [])
        after = set(new_tr.get(lang, []) or [])
        if before == after:
            continue
        bits = []
        if after - before:
            bits.append("+" + ", ".join(sorted(after - before)))
        if before - after:
            bits.append("−" + ", ".join(sorted(before - after)))
        parts.append(f"{lang}: " + "; ".join(bits))
    if old.get("forms") != new.get("forms"):
        parts.append(
            f"формы: {len(old.get('forms', []))} → {len(new.get('forms', []))}"
        )
    if not parts and old.get("desc") != new.get("desc"):
        parts.append("описание")
    return "; ".join(parts) or "прочие поля"


def diff_entries(before: list[dict], after: list[dict]) -> dict:
    old = index_entries(before)
    new = index_entries(after)
    added = [new[key] for key in new.keys() - old.keys()]
    removed = [old[key] for key in old.keys() - new.keys()]
    changed = [
        (old[key], new[key])
        for key in old.keys() & new.keys()
        if old[key] != new[key]
    ]
    added.sort(key=lambda e: e.get("headword", ""))
    removed.sort(key=lambda e: e.get("headword", ""))
    changed.sort(key=lambda pair: pair[0].get("headword", ""))
    return {"added": added, "removed": removed, "changed": changed}


def describe(entry: dict) -> str:
    pos = POS_RU.get(entry.get("pos", ""), entry.get("pos") or "—")
    gender = entry.get("gender", "")
    head = entry.get("headword", "—")
    tail = f"{pos}, {gender}" if gender else pos
    translations = entry.get("translations", {}) or {}
    ru = "; ".join(translations.get("ru", [])[:3])
    en = "; ".join(translations.get("en", [])[:2])
    gloss = " / ".join(x for x in (ru, en) if x)
    return f"**{head}** ({tail}) — {gloss}" if gloss else f"**{head}** ({tail})"


def render_report(snap: dict, diff: dict, *, updated: bool) -> str:
    w = snap["wirdeins"]
    e = snap["emnes"]
    lines = [
        "# Проверка upstream",
        "",
        f"Проверено: {snap['checked_at']}",
        "",
        f"- **wirdeins**: `{w['sha'][:12]}` от {w['date']}, «{w['message']}»",
        f"- **emnes**: {e['names']} имён ({e['main']} основных, {e['variants']} вариантов), "
        f"sha256 `{e['sha256'][:12]}`",
        "",
    ]
    if not updated:
        lines += ["Изменений нет.", ""]
        return "\n".join(lines)

    added = diff["added"]
    removed = diff["removed"]
    changed = diff["changed"]
    lines += [
        "## Сводка",
        "",
        f"- новых статей: {len(added)}",
        f"- изменённых статей: {len(changed)}",
        f"- удалённых статей: {len(removed)}",
        f"- новых имён: {len(e.get('added', []))}",
        f"- исчезших имён: {len(e.get('removed', []))}",
        "",
    ]
    if added:
        lines += ["## Новые статьи", ""]
        lines += [f"- {describe(entry)}" for entry in added]
        lines.append("")
    if changed:
        lines += ["## Изменённые статьи", ""]
        for old, new in changed:
            delta = translation_delta(old, new)
            lines.append(f"- **{new.get('headword', '—')}** — {delta}")
        lines.append("")
    if removed:
        lines += ["## Удалённые статьи", ""]
        lines += [f"- {describe(entry)}" for entry in removed]
        lines.append("")
    if e.get("added"):
        lines += ["## Новые имена", ""]
        for _id, headword, gender in e["added"]:
            lines.append(f"- **{headword}** ({gender or '—'})")
        lines.append("")
    if e.get("removed"):
        lines += ["## Исчезшие имена", ""]
        for _id, headword, gender in e["removed"]:
            lines.append(f"- **{headword}** ({gender or '—'})")
        lines.append("")
    return "\n".join(lines)


def sync_and_push(repo: Path, snap: dict) -> str | None:
    if not (repo / ".git").is_dir():
        raise RuntimeError(f"нет git-репозитория: {repo}")
    branch = git(repo, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
    if branch != "main":
        raise RuntimeError(f"GitHub-репозиторий должен быть на ветке main, сейчас {branch}")
    dirty = git(repo, "status", "--porcelain").stdout.strip()
    if dirty:
        raise RuntimeError(
            "в GitHub-репозитории есть незакоммиченные изменения; "
            "закоммитьте или уберите их перед деплоем:\n" + dirty
        )

    git(repo, "pull", "--ff-only", "origin", "main")
    for name in DATA_FILES:
        source = DATA / name
        if source.exists():
            shutil.copy2(source, repo / "data" / name)

    env = {
        **os.environ,
        "PRUSSIAN_SNAPSHOT_DATE": snap["wirdeins"]["date"][:10],
    }
    subprocess.run(
        [sys.executable, str(SCRIPTS / "build_static.py"), "--out", str(repo)],
        cwd=HERE,
        check=True,
        env=env,
    )

    git(repo, "add", "-A")
    if git(repo, "diff", "--cached", "--quiet", check=False).returncode == 0:
        return None

    summary = (
        f"Новые статьи: {snap.get('entry_added', 0)}; "
        f"изменённые: {snap.get('entry_changed', 0)}; "
        f"удалённые: {snap.get('entry_removed', 0)}; "
        f"новые имена: {len(snap['emnes'].get('added', []))}."
    )
    message = (
        f"Update dictionary from upstream {snap['wirdeins']['date'][:10]}\n\n"
        f"{summary}\n"
        f"wirdeins {snap['wirdeins']['sha'][:12]}, emnes {snap['emnes']['sha256'][:12]}."
    )
    git(repo, "commit", "-m", message)
    git(repo, "push", "origin", "main")
    return git(repo, "rev-parse", "--short", "HEAD").stdout.strip()


def notify(title: str, message: str) -> None:
    script = (
        f"display notification {json.dumps(message, ensure_ascii=False)} "
        f"with title {json.dumps(title, ensure_ascii=False)}"
    )
    subprocess.run(["osascript", "-e", script], check=False)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--deploy", action="store_true", help="собрать и запушить GitHub Pages")
    ap.add_argument("--repo", type=Path, default=None, help="путь к GitHub-репозиторию")
    ap.add_argument("--notify", action="store_true", help="показать уведомление macOS")
    ap.add_argument("--force", action="store_true", help="пересобрать без видимых изменений")
    args = ap.parse_args()

    repo = (args.repo or Path(os.environ.get("PAGES_REPO", DEFAULT_REPO))).expanduser()
    try:
        snap = cu.get_snapshot()
        stale_repo = args.deploy and repo_is_stale(repo)
        if not snap["changes"] and not args.force and not stale_repo:
            print(f"Проверка: {snap['checked_at']}")
            print("Обновлений нет.")
            return 0

        before = cu.load_jsonl(cu.ENTRIES)
        if snap["changes"] or args.force:
            result = cu.update(snap, force=args.force)
        else:
            # The local data is current but a previous deploy did not reach
            # GitHub Pages (dirty checkout, network failure, ...).  Rebuild and
            # push without downloading or reparsing the upstream files again.
            print("Локальные данные уже обновлены; выравниваю GitHub Pages.")
            result = dict(snap)
        result["checked_at"] = cu.now_iso()
        after = cu.load_jsonl(cu.ENTRIES)
        diff = diff_entries(before, after)

        # A forced rebuild can leave the local data unchanged while the Pages
        # checkout is still on an older snapshot.  In that case report and
        # commit the difference against the checkout, not an empty diff.
        if not (diff["added"] or diff["removed"] or diff["changed"]) and args.deploy:
            repo_entries = repo / "data" / "entries.jsonl"
            if repo_entries.exists():
                repo_diff = diff_entries(cu.load_jsonl(repo_entries), after)
                if repo_diff["added"] or repo_diff["removed"] or repo_diff["changed"]:
                    diff = repo_diff

        result["entry_added"] = len(diff["added"])
        result["entry_changed"] = len(diff["changed"])
        result["entry_removed"] = len(diff["removed"])
        report_text = render_report(result, diff, updated=True)
        report = DATA / "upstream_report.md"
        report.write_text(report_text, encoding="utf-8")
        print(report_text)

        deployed = None
        if args.deploy:
            deployed = sync_and_push(repo, result)
            if deployed:
                print(f"GitHub Pages: коммит {deployed}")
                message = (
                    f"Обновление {result['wirdeins']['date'][:10]}: "
                    f"+{result['entry_added']} статей, ~{result['entry_changed']} правок."
                )
            else:
                print("GitHub Pages: изменений для коммита нет.")
                message = "Обновлений для сайта нет."
            if args.notify:
                notify("Прусский словарь", message)
        return 0
    except Exception as exc:
        print(f"Ошибка: {exc}", file=sys.stderr)
        if args.notify:
            notify("Прусский словарь: ошибка", str(exc)[:180])
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

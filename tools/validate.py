#!/usr/bin/env python3
"""Validate data/survey.json and content/essay.md before rendering."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_PATH = ROOT / "data" / "survey.json"
ESSAY_PATH = ROOT / "content" / "essay.md"

VALID_STATUSES = {"g", "y", "o", "r"}
VALID_SIG_STATUSES = {"g", "r"}
REQUIRED_PLACEHOLDERS = (
    "{{FIGURE_0}}",
    "{{TIMELINE}}",
    "{{FIGURE_3}}",
    "{{NOTES}}",
    "{{REFERENCES}}",
)
COMP_RE = re.compile(r"^(?:>=)?2\^\d+$")
REF_TOKEN_RE = re.compile(r"\[(\d+)\]")
NOTE_SYM_RE = re.compile(r"\[([*†‡§])\]")


def _check(cond: bool, msg: str, errors: list[str]) -> None:
    if not cond:
        errors.append(msg)


def validate(data_path: Path = DATA_PATH, essay_path: Path = ESSAY_PATH) -> list[str]:
    errors: list[str] = []
    if not data_path.is_file():
        return [f"Missing data file: {data_path}"]
    if not essay_path.is_file():
        return [f"Missing essay file: {essay_path}"]

    data = json.loads(data_path.read_text(encoding="utf-8"))
    essay = essay_path.read_text(encoding="utf-8")

    meta = data.get("meta", {})
    t_start = meta.get("timeline_start")
    t_end = meta.get("timeline_end")
    _check(isinstance(t_start, int) and isinstance(t_end, int) and t_start < t_end,
           "meta.timeline_start and timeline_end must be ints with start < end", errors)

    refs = {r["id"]: r for r in data.get("references", [])}
    _check(len(refs) == len(data.get("references", [])), "Duplicate reference IDs", errors)
    notes_by_id = {n["id"]: n for n in data.get("notes", [])}
    notes_by_sym = {n["symbol"]: n for n in data.get("notes", [])}
    _check(len(notes_by_id) == len(data.get("notes", [])), "Duplicate note IDs", errors)

    def check_ref_token(tok: str, ctx: str) -> None:
        if tok.startswith("note:"):
            nid = tok.split(":", 1)[1]
            _check(nid in notes_by_id, f"{ctx}: unknown note '{nid}'", errors)
        else:
            _check(tok in refs, f"{ctx}: unknown reference '{tok}'", errors)

    # Validate Figure 0 signatures
    sigs = data.get("signatures", [])
    _check(len(sigs) >= 1, "signatures must be non-empty", errors)
    for i, s in enumerate(sigs):
        for col in ("today", "quantum", "asymmetric_break", "hash_preimages"):
            _check(s.get(col) in VALID_SIG_STATUSES, f"signatures[{i}].{col} invalid: {s.get(col)!r}", errors)
        _check("hash_collisions" not in s, f"signatures[{i}] must not include obsolete hash_collisions column", errors)

    # Validate hashes
    hashes = data.get("hashes", [])
    _check(len(hashes) >= 1, "hashes must be non-empty", errors)
    seen_ids: set[str] = set()
    by_id: dict[str, dict] = {}
    for h in hashes:
        hid = h.get("id", "<missing>")
        _check(hid not in seen_ids, f"Duplicate hash id: {hid}", errors)
        seen_ids.add(hid)
        by_id[hid] = h
        kind = h.get("kind", "hash")
        _check(kind in ("hash", "cipher"), f"hash {hid}: invalid kind {kind!r}", errors)
        year = h.get("year")
        _check(isinstance(year, int) and t_start <= year <= t_end,
               f"hash {hid}: year {year!r} out of range [{t_start}, {t_end}]", errors)
        _check(isinstance(h.get("bits"), int) and h["bits"] > 0, f"hash {hid}: invalid bits", errors)
        cpb = h.get("cpb")
        _check(cpb is None or isinstance(cpb, (int, float)), f"hash {hid}: invalid cpb {cpb!r}", errors)
        for tok in h.get("design_refs", []):
            check_ref_token(tok, f"hash {hid}.design_refs")
        for tok in h.get("fig3_name_refs", []):
            check_ref_token(tok, f"hash {hid}.fig3_name_refs")

        for kind in ("collision", "preimage"):
            sec = h.get(kind, {})
            safe = sec.get("safe")
            _check(safe in VALID_STATUSES, f"hash {hid}.{kind}.safe invalid: {safe!r}", errors)
            for metric in ("comp", "mem"):
                val = sec.get(metric)
                _check(val is None or bool(COMP_RE.match(val)),
                       f"hash {hid}.{kind}.{metric} malformed: {val!r}", errors)
            for tok in sec.get("refs", []):
                check_ref_token(tok, f"hash {hid}.{kind}.refs")
            events = sec.get("events", [])
            _check(len(events) >= 1, f"hash {hid}.{kind}.events must be non-empty", errors)
            prev_y = None
            for idx, ev in enumerate(events):
                ey = ev.get("year")
                st = ev.get("status")
                _check(isinstance(ey, int) and t_start <= ey <= t_end,
                       f"hash {hid}.{kind}.events[{idx}].year invalid: {ey!r}", errors)
                _check(st in VALID_STATUSES, f"hash {hid}.{kind}.events[{idx}].status invalid: {st!r}", errors)
                if idx == 0:
                    _check(ey == year, f"hash {hid}.{kind}.events[0].year ({ey}) != hash.year ({year})", errors)
                if prev_y is not None:
                    _check(ey > prev_y, f"hash {hid}.{kind}.events years not strictly increasing: {prev_y} -> {ey}", errors)
                prev_y = ey
                if h.get("kind") != "cipher" and ev.get("status") in ("r", "y"):
                    _check(
                        ev.get("blocks") in ("1", "multi", "birthday"),
                        f"hash {hid}.{kind}.events[{idx}] ({ey}) must declare blocks in ('1', 'multi', 'birthday')",
                        errors,
                    )
                for tok in ev.get("refs", []):
                    check_ref_token(tok, f"hash {hid}.{kind}.events[{idx}].refs")
            if events:
                _check(events[-1]["status"] == safe,
                       f"hash {hid}.{kind}: final event status '{events[-1]['status']}' != safe '{safe}'", errors)

    # Validate derived_from links & acyclicity
    for hid, h in by_id.items():
        parent = h.get("derived_from")
        if parent is not None:
            _check(parent in by_id, f"hash {hid}: derived_from unknown id {parent!r}", errors)
            cur = parent
            visited = {hid}
            while cur is not None and cur in by_id:
                _check(cur not in visited, f"hash {hid}: cycle in derived_from chain at {cur!r}", errors)
                if cur in visited:
                    break
                visited.add(cur)
                cur = by_id[cur].get("derived_from")

    # Validate declared lineage chains
    for lin in data.get("lineages", []):
        chain = lin.get("chain", [])
        _check(len(chain) >= 2, f"lineage {lin.get('id')}: chain must have >= 2 entries", errors)
        for idx, cid in enumerate(chain):
            _check(cid in by_id, f"lineage {lin.get('id')}: unknown id {cid!r}", errors)
            if idx > 0 and cid in by_id:
                _check(by_id[cid].get("derived_from") == chain[idx - 1],
                       f"lineage {lin.get('id')}: {cid} derived_from != {chain[idx - 1]}", errors)

    # Validate note cross-references
    for n in data.get("notes", []):
        for m in REF_TOKEN_RE.finditer(n["text"]):
            _check(m.group(1) in refs, f"note {n['id']}: unknown ref [{m.group(1)}]", errors)

    # Validate essay placeholders and inline citations
    for ph in REQUIRED_PLACEHOLDERS:
        count = essay.count(ph)
        _check(count == 1, f"content/essay.md: expected placeholder {ph} exactly once, found {count}", errors)

    for m in REF_TOKEN_RE.finditer(essay):
        _check(m.group(1) in refs, f"content/essay.md: unknown ref [{m.group(1)}]", errors)
    for m in NOTE_SYM_RE.finditer(essay):
        _check(m.group(1) in notes_by_sym, f"content/essay.md: unknown note [{m.group(1)}]", errors)

    return errors


def main() -> int:
    errors = validate()
    if errors:
        for e in errors:
            print(f"ERROR: {e}", file=sys.stderr)
        return 1
    data = json.loads(DATA_PATH.read_text(encoding="utf-8"))
    print(f"OK: validated {len(data['hashes'])} hash functions, {len(data['notes'])} notes, {len(data['references'])} references")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

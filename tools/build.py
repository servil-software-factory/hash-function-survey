#!/usr/bin/env python3
"""Build interactive web page (site/index.html) and Typst PDF (site/history-of-hash-function-attacks.pdf)
from the single source of truth: data/survey.json + content/essay.md.
"""

from __future__ import annotations

import argparse
import html
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from validate import DATA_PATH, ESSAY_PATH, ROOT, validate

SITE_DIR = ROOT / "site"
BUILD_DIR = ROOT / "build"

STATUS_META = {
    "g": {"label": "yes", "sig": "safe", "word": "Safe", "hex": "#5f7d58", "bg": "#dfe6dc", "ink": "#273824", "cell": "#dfe6dc"},
    "o": {"label": "maybe", "sig": "maybe", "word": "Small output width", "hex": "#b88a44", "bg": "#f4e4c7", "ink": "#4d3510", "cell": "#edd3a7"},
    "y": {"label": "maybe", "sig": "maybe", "word": "Theoretical / warning", "hex": "#a86424", "bg": "#efd2b4", "ink": "#4a2709", "cell": "#d4914a"},
    "r": {"label": "no", "sig": "unsafe", "word": "Broken", "hex": "#9e2a2b", "bg": "#f3d4d4", "ink": "#681617", "cell": "#9e2a2b"},
}

NOTE_SYM_TO_ID = {"*": "star", "†": "dagger", "‡": "ddagger", "§": "sect"}
NOTE_ID_TO_SYM = {v: k for k, v in NOTE_SYM_TO_ID.items()}

SUP_MAP = str.maketrans("0123456789-", "⁰¹²³⁴⁵⁶⁷⁸⁹⁻")


def slugify(text: str) -> str:
    s = re.sub(r"[*`]", "", text).lower().strip()
    s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")
    return s


def fmt_cpb(cpb: float | int | None) -> str:
    if cpb is None:
        return "–"
    if isinstance(cpb, float) and cpb.is_integer():
        return str(int(cpb))
    return str(cpb)


def parse_comp_exp(val: str | None) -> int:
    if not val:
        return 10**9
    m = re.search(r"2\^(\d+)", val)
    return int(m.group(1)) if m else 10**9


def resolve_timeline(events: list[dict[str, Any]], start: int, end: int) -> dict[int, dict[str, Any]]:
    """Return year -> {status, event (if an event occurred that year)}."""
    by_year = {ev["year"]: ev for ev in events}
    out: dict[int, dict[str, Any]] = {}
    current: str | None = None
    for y in range(start, end + 1):
        ev = by_year.get(y)
        if ev is not None:
            current = ev["status"]
        if current is not None:
            out[y] = {"status": current, "event": ev}
    return out


# ---------------------------------------------------------------------------
# Inline markup formatters (Markdown subset -> HTML or Typst)
# ---------------------------------------------------------------------------

def _inline_to_html(text: str, refs: dict[str, Any], notes: dict[str, Any]) -> str:
    """Convert inline prose (links, *em*, `code`, 2^k, [N], [†]) to safe HTML."""
    out: list[str] = []
    i = 0
    n = len(text)
    token_re = re.compile(
        r"\[([^\]]+)\]\((https?://[^)]+)\)"  # 1,2: markdown link
        r"|\*([^*]+)\*"                      # 3: emphasis
        r"|`([^`]+)`"                        # 4: inline code
        r"|(\d+)\^(\d+)"                     # 5,6: power 2^128
        r"|\[(\d+)\]"                        # 7: reference [18]
        r"|\[([*†‡§])\]"                     # 8: note [‡]
    )
    for m in token_re.finditer(text):
        if m.start() > i:
            out.append(html.escape(text[i:m.start()]))
        if m.group(1) is not None:
            label = html.escape(m.group(1))
            url = html.escape(m.group(2), quote=True)
            out.append(f'<a href="{url}" target="_blank" rel="noopener">{label}</a>')
        elif m.group(3) is not None:
            out.append(f"<em>{html.escape(m.group(3))}</em>")
        elif m.group(4) is not None:
            out.append(f"<code>{html.escape(m.group(4))}</code>")
        elif m.group(5) is not None:
            out.append(f"{m.group(5)}<sup>{m.group(6)}</sup>")
        elif m.group(7) is not None:
            rid = m.group(7)
            tip = html.escape(refs[rid]["label"], quote=True)
            out.append(
                f'<a class="cite" href="#ref-{rid}" data-cite="ref-{rid}" title="[{rid}] {tip}">[{rid}]</a>'
            )
        elif m.group(8) is not None:
            sym = m.group(8)
            nid = NOTE_SYM_TO_ID[sym]
            tip = html.escape(notes[nid]["label"], quote=True)
            out.append(
                f'<a class="cite cite-note" href="#note-{nid}" data-cite="note-{nid}" title="Note [{sym}]: {tip}">[{sym}]</a>'
            )
        i = m.end()
    if i < n:
        out.append(html.escape(text[i:]))
    return "".join(out)


def _typst_escape(s: str) -> str:
    return (
        s.replace("\\", "\\\\")
        .replace("#", "\\#")
        .replace("$", "\\$")
        .replace("*", "\\*")
        .replace("_", "\\_")
        .replace("`", "\\`")
        .replace("<", "\\<")
        .replace(">", "\\>")
        .replace("@", "\\@")
        .replace("[", "\\[")
        .replace("]", "\\]")
    )


def _inline_to_typst(text: str) -> str:
    """Convert inline prose to safe Typst markup."""
    out: list[str] = []
    i = 0
    n = len(text)
    token_re = re.compile(
        r"\[([^\]]+)\]\((https?://[^)]+)\)"  # 1,2: markdown link
        r"|\*([^*]+)\*"                      # 3: emphasis
        r"|`([^`]+)`"                        # 4: inline code
        r"|(\d+)\^(\d+)"                     # 5,6: power 2^128
        r"|\[(\d+)\]"                        # 7: reference [18]
        r"|\[([*†‡§])\]"                     # 8: note [‡]
    )
    for m in token_re.finditer(text):
        if m.start() > i:
            out.append(_typst_escape(text[i:m.start()]))
        if m.group(1) is not None:
            url = m.group(2).replace('"', '\\"')
            out.append(f'#link("{url}")[{_typst_escape(m.group(1))}]')
        elif m.group(3) is not None:
            out.append(f"#emph[{_typst_escape(m.group(3))}]")
        elif m.group(4) is not None:
            out.append(f'#raw("{m.group(4).replace(chr(34), chr(92)+chr(34))}")')
        elif m.group(5) is not None:
            out.append(f"{m.group(5)}#super[{m.group(6)}]")
        elif m.group(7) is not None:
            rid = m.group(7)
            out.append(f'#link(<ref-{rid}>)[#text(fill: rgb("#1d4ed8"), size: 8.5pt)[\\[{rid}\\]]]')
        elif m.group(8) is not None:
            sym = m.group(8)
            nid = NOTE_SYM_TO_ID[sym]
            out.append(f'#link(<note-{nid}>)[#text(fill: rgb("#57534e"), size: 8.5pt)[\\[{_typst_escape(sym)}\\]]]')
        i = m.end()
    if i < n:
        out.append(_typst_escape(text[i:]))
    return "".join(out)


def parse_essay_blocks(essay_text: str) -> list[dict[str, Any]]:
    """Parse content/essay.md into heading, paragraph, and placeholder blocks."""
    blocks: list[dict[str, Any]] = []
    para_lines: list[str] = []

    def flush_para() -> None:
        if para_lines:
            joined = " ".join(line.strip() for line in para_lines)
            blocks.append({"type": "p", "text": joined})
            para_lines.clear()

    for raw in essay_text.splitlines():
        line = raw.strip()
        if not line:
            flush_para()
            continue
        if line.startswith("{{") and line.endswith("}}"):
            flush_para()
            blocks.append({"type": "placeholder", "name": line})
            continue
        if line.startswith("### "):
            flush_para()
            title = line[4:].strip()
            blocks.append({"type": "h3", "title": title, "id": slugify(title)})
            continue
        if line.startswith("## "):
            flush_para()
            title = line[3:].strip()
            blocks.append({"type": "h2", "title": title, "id": slugify(title)})
            continue
        para_lines.append(line)
    flush_para()
    return blocks


# ---------------------------------------------------------------------------
# HTML generator (single self-contained interactive page)
# ---------------------------------------------------------------------------

def _html_ref_tokens(tokens: list[str], refs: dict[str, Any], notes: dict[str, Any]) -> str:
    parts = []
    for tok in tokens:
        if tok.startswith("note:"):
            nid = tok.split(":", 1)[1]
            sym = NOTE_ID_TO_SYM[nid]
            tip = html.escape(notes[nid]["label"], quote=True)
            parts.append(
                f'<a class="cite cite-note" href="#note-{nid}" data-cite="note-{nid}" title="Note [{sym}]: {tip}">[{sym}]</a>'
            )
        else:
            tip = html.escape(refs[tok]["label"], quote=True)
            parts.append(
                f'<a class="cite" href="#ref-{tok}" data-cite="ref-{tok}" title="[{tok}] {tip}">[{tok}]</a>'
            )
    return " ".join(parts)


def _html_comp(val: str | None) -> str:
    if not val:
        return '<span class="muted">—</span>'
    return re.sub(r"2\^(\d+)", r"2<sup>\1</sup>", html.escape(val))


def render_html_figure0(data: dict[str, Any]) -> str:
    legend = "".join(
        f'<span class="legend-item"><span class="pill pill-{item["code"]}">{html.escape(item["label"])}</span> '
        f'<span>{html.escape(item["description"])}</span></span>'
        for item in data["legend_sig"]
    )
    rows_html = []
    for s in data["signatures"]:
        label_html = html.escape(s["type"])
        if s.get("link_text") and s.get("link_url"):
            lt = html.escape(s["link_text"])
            lu = html.escape(s["link_url"], quote=True)
            label_html = label_html.replace(lt, f'<a href="{lu}" target="_blank" rel="noopener">{lt}</a>', 1)
        cells = []
        for col in ("today", "quantum", "asymmetric_break", "hash_preimages"):
            st = s[col]
            lbl = STATUS_META[st]["sig"]
            cells.append(f'<td class="cell-center"><span class="pill pill-{st}">{lbl}</span></td>')
        rows_html.append(f"<tr><td>{label_html}</td>{''.join(cells)}</tr>")

    sig_note = data.get("signatures_note", "")
    note_html = f'<div class="table-legend"><span>{html.escape(sig_note)}</span></div>' if sig_note else ""

    return f"""
<figure class="card figure-block" id="figure-0">
  <figcaption class="fig-head">
    <span class="fig-num">Figure 0</span>
    <span class="fig-title">Safety of digital signature algorithms under threat scenarios</span>
  </figcaption>
  <div class="legend-row">{legend}</div>
  <div class="table-wrap">
    <table class="data-table sig-table">
      <thead>
        <tr>
          <th>Digital signature type</th>
          <th class="cell-center">Today</th>
          <th class="cell-center">Quantum computer</th>
          <th class="cell-center">Asymmetric crypto breakthrough</th>
          <th class="cell-center">Hash pre-images</th>
        </tr>
      </thead>
      <tbody>
        {''.join(rows_html)}
      </tbody>
    </table>
  </div>
  {note_html}
</figure>
"""


def render_html_timeline_shell(data: dict[str, Any]) -> str:
    # Monotonic severity order: safe (lightest) -> small width -> theoretical -> broken (darkest)
    leg_by_code = {item["code"]: item for item in data["legend_hash"]}
    ordered_leg = [leg_by_code[c] for c in ("g", "o", "y", "r") if c in leg_by_code]
    legend_inline = "".join(
        f'<span class="tufte-key-item" title="{html.escape(item["description"], quote=True)}">'
        f'<span class="swatch swatch-{item["code"]}" aria-hidden="true"></span>'
        f'<strong>{html.escape(item["label"])}</strong> '
        f'<span class="muted">({html.escape(item["short"])})</span>'
        f'</span>'
        for item in ordered_leg
    ) + (
        '<span class="tufte-key-item" title="Cryptanalytic hash-function attack succeeding on a single message block (excludes generic short-output birthday brute force); 1B* = fits inside 1 padded compression call (MD4 only).">'
        '<span class="sb-tag sb-tag-key">1B</span> '
        '<strong>1-block cryptanalytic</strong> '
        '<span class="muted">(1B* = 1 call)</span>'
        '</span>'
        '<span class="tufte-key-item" title="Cryptanalytic hash-function attack requiring 2 or more message blocks.">'
        '<span class="mb-tag sb-tag-key">MB</span> '
        '<strong>Multi-block</strong> '
        '<span class="muted">(≥2 blk)</span>'
        '</span>'
    )
    legend_details = "".join(
        f'<div><strong>{html.escape(item["label"])} ({html.escape(item["short"])}):</strong> {html.escape(item["description"])}</div>'
        for item in ordered_leg
    )
    by_id = {h["id"]: h for h in data["hashes"]}
    lineage_cards = []
    for lin in data.get("lineages", []):
        nodes = []
        for idx, cid in enumerate(lin["chain"]):
            h = by_id[cid]
            yr = h.get("display_year", str(h["year"]))
            if idx > 0:
                nodes.append('<span class="lin-arrow" aria-hidden="true">→</span>')
            nodes.append(
                f'<button type="button" class="lin-node" data-lin-id="{html.escape(cid)}">'
                f'{html.escape(h["name"])} <span class="lin-meta">{html.escape(yr)}</span>'
                f'</button>'
            )
        lineage_cards.append(
            f'<div class="lineage-strip">'
            f'<span class="lin-kicker">ARX lineage:</span> '
            f'<span class="lineage-chain">{"".join(nodes)}</span>'
            f'<span class="lineage-desc">{html.escape(lin["description"])}</span>'
            f'</div>'
        )
    cipher_count = sum(1 for h in data["hashes"] if h.get("kind") == "cipher")
    hash_count = len(data["hashes"]) - cipher_count
    cipher_note = (
        '<div class="cipher-note">'
        '<strong>Symmetric Ciphers</strong> and <strong>Hash Functions</strong> are grouped separately with their own security properties: '
        'in <strong>Figure 1</strong>, ciphers track <em>distinguisher, keystream-bias, and block-birthday breaks</em> while hashes track <em>collision resistance</em>; '
        'in <strong>Figure 2</strong>, ciphers track <em>single-key recovery</em> while hashes track <em>(second-)pre-image resistance</em>.'
        '</div>'
    )
    t_start = data["meta"]["timeline_start"]
    t_end = data["meta"]["timeline_end"]
    return f"""
<figure class="card figure-block" id="interactive-timeline">
  <figcaption class="fig-head">
    <span class="fig-num">Figures 1 &amp; 2</span>
    <span class="fig-title">Chronological history of cryptographic attacks ({t_start}–{t_end})</span>
  </figcaption>
  <div class="tufte-legend">
    <div class="tufte-key-row">{legend_inline}</div>
    <details class="legend-details"><summary>Definitions</summary><div class="legend-defs">{legend_details}</div></details>
  </div>
  {"".join(lineage_cards)}
  {cipher_note}

  <div class="controls-bar" role="region" aria-label="Timeline controls">
    <div class="seg-group" role="tablist" aria-label="Attack class view">
      <button type="button" class="seg-btn active" data-mode="collision" role="tab" aria-selected="true">Figure 1: Collisions (Hashes) · Distinguishers (Ciphers)</button>
      <button type="button" class="seg-btn" data-mode="preimage" role="tab" aria-selected="false">Figure 2: Pre-images (Hashes) · Key Recovery (Ciphers)</button>
      <button type="button" class="seg-btn" data-mode="compare" role="tab" aria-selected="false">Stacked Comparison</button>
    </div>

    <div class="filter-row">
      <div class="chip-group" role="group" aria-label="Filter primitives">
        <button type="button" class="chip active" data-filter="all">All ({len(data["hashes"])})</button>
        <button type="button" class="chip" data-filter="hash">Hashes ({hash_count})</button>
        <button type="button" class="chip" data-filter="cipher">Ciphers ({cipher_count})</button>
        <button type="button" class="chip" data-filter="lineage">Salsa20 → BLAKE3</button>
        <button type="button" class="chip" data-filter="broken">Broken</button>
        <button type="button" class="chip" data-filter="maybe">Maybe</button>
        <button type="button" class="chip" data-filter="safe">Safe</button>
        <button type="button" class="chip" data-filter="pre2000">Pre-2000</button>
        <button type="button" class="chip" data-filter="post2000">2000+</button>
      </div>
      <label class="search-wrap">
        <span class="sr-only">Search hash functions</span>
        <input type="search" id="tl-search" placeholder="Filter by hash name…" autocomplete="off">
      </label>
    </div>

    <div class="scrubber-bar">
      <button type="button" id="year-play" class="play-btn" title="Animate timeline year by year">▶ Play</button>
      <label class="scrubber-label" for="year-slider">Snapshot year: <strong id="year-readout">{t_end}</strong></label>
      <input type="range" id="year-slider" min="{t_start}" max="{t_end}" value="{t_end}" step="1">
      <div id="year-stats" class="year-stats" aria-live="polite"></div>
    </div>
  </div>

  <div id="timeline-mount" class="table-wrap timeline-wrap"></div>

  <div id="inspector" class="inspector" aria-live="polite">
    <div class="inspector-hint">Click any hash function or colored cell above to inspect its attack timeline, complexity, and citations.</div>
  </div>
</figure>
"""


def render_html_figure3(data: dict[str, Any], refs: dict[str, Any], notes: dict[str, Any]) -> str:
    status_rank = {"r": 0, "y": 1, "o": 2, "g": 3}
    by_id = {h["id"]: h for h in data["hashes"]}
    lineage_ids = {cid for lin in data.get("lineages", []) for cid in lin["chain"]}

    def render_rows(items: list[dict[str, Any]]) -> str:
        out = []
        for h in items:
            name_refs = _html_ref_tokens(h["fig3_name_refs"], refs, notes)
            kind = h.get("kind", "hash")
            parent_id = h.get("derived_from")
            if parent_id:
                parent_name = html.escape(by_id[parent_id]["name"])
                lineage_sub = f'<div class="derived-tag">↳ derived from {parent_name}</div>'
            elif h["id"] in lineage_ids:
                lineage_sub = '<div class="derived-tag">● Salsa20 → BLAKE3 root</div>'
            else:
                lineage_sub = ""
            name_cell = (
                f'<strong>{html.escape(h["name"])}</strong>'
                + (f' <span class="row-refs">{name_refs}</span>' if name_refs else "")
                + lineage_sub
            )
            c = h["collision"]
            p = h["preimage"]
            c_lbl = STATUS_META[c["safe"]]["label"]
            p_lbl = STATUS_META[p["safe"]]["label"]
            cpb_sort = h["cpb"] if h["cpb"] is not None else 1e9
            c_refs_html = _html_ref_tokens(c["refs"], refs, notes) or '<span class="muted">—</span>'
            p_refs_html = _html_ref_tokens(p["refs"], refs, notes) or '<span class="muted">—</span>'
            cls_list = []
            if h["id"] in lineage_ids:
                cls_list.append("lineage-row")
            if kind == "cipher":
                cls_list.append("cipher-row")
            row_cls = f' class="{" ".join(cls_list)}"' if cls_list else ""
            year_disp = html.escape(h.get("display_year", str(h["year"])))
            bits_disp = html.escape(h.get("bits_label", str(h["bits"])))
            out.append(
                f'<tr{row_cls} data-hash-id="{html.escape(h["id"])}" '
                f'data-name="{html.escape(h["name"].lower())}" '
                f'data-year="{h["year"]}" '
                f'data-bits="{h["bits"]}" '
                f'data-cpb="{cpb_sort}" '
                f'data-csafe="{status_rank[c["safe"]]}" '
                f'data-ccomp="{parse_comp_exp(c["comp"])}" '
                f'data-psafe="{status_rank[p["safe"]]}" '
                f'data-pcomp="{parse_comp_exp(p["comp"])}">'
                f'<td>{name_cell}</td>'
                f'<td class="num">{year_disp}</td>'
                f'<td class="num">{bits_disp}</td>'
                f'<td class="num">{fmt_cpb(h["cpb"])}</td>'
                f'<td class="cell-center"><span class="pill pill-{c["safe"]}">{c_lbl}</span></td>'
                f'<td class="num">{_html_comp(c["comp"])}</td>'
                f'<td class="num">{_html_comp(c["mem"])}</td>'
                f'<td class="cell-center">{c_refs_html}</td>'
                f'<td class="cell-center"><span class="pill pill-{p["safe"]}">{p_lbl}</span></td>'
                f'<td class="num">{_html_comp(p["comp"])}</td>'
                f'<td class="num">{_html_comp(p["mem"])}</td>'
                f'<td class="cell-center">{p_refs_html}</td>'
                f'</tr>'
            )
        return "".join(out)

    ciphers = [h for h in data["hashes"] if h.get("kind") == "cipher"]
    hashes = [h for h in data["hashes"] if h.get("kind") != "cipher"]

    def make_table(tid: str, heading: str, name_col: str, bits_col: str, g1: str, g2: str, items: list[dict[str, Any]]) -> str:
        return f"""
  <div class="table-wrap" style="margin-top:0.5rem;">
    <table class="data-table survey-table" id="{tid}">
      <thead>
        <tr class="group-header">
          <th colspan="4">{heading} ({len(items)})</th>
          <th colspan="4" class="group-coll">{g1}</th>
          <th colspan="4" class="group-pre">{g2}</th>
        </tr>
        <tr>
          <th class="sortable" data-sort="name" data-type="str">{name_col} <span class="sort-ind"></span></th>
          <th class="sortable num" data-sort="year" data-type="num">Year <span class="sort-ind"></span></th>
          <th class="sortable num" data-sort="bits" data-type="num">{bits_col} <span class="sort-ind"></span></th>
          <th class="sortable num" data-sort="cpb" data-type="num">cpb <a class="cite cite-note" href="#note-star" data-cite="note-star" title="Note [*]: Cycles per byte">[*]</a> <span class="sort-ind"></span></th>
          <th class="sortable cell-center" data-sort="csafe" data-type="num">Safe? <span class="sort-ind"></span></th>
          <th class="sortable num" data-sort="ccomp" data-type="num">comp <span class="sort-ind"></span></th>
          <th class="num">mem</th>
          <th class="cell-center">ref</th>
          <th class="sortable cell-center" data-sort="psafe" data-type="num">Safe? <span class="sort-ind"></span></th>
          <th class="sortable num" data-sort="pcomp" data-type="num">comp <span class="sort-ind"></span></th>
          <th class="num">mem</th>
          <th class="cell-center">ref</th>
        </tr>
      </thead>
      <tbody>
        {render_rows(items)}
      </tbody>
    </table>
  </div>"""

    ciphers_tbl = make_table(
        "survey-table-ciphers",
        "Symmetric Ciphers",
        "Cipher",
        "Key/Blk",
        "Distinguisher / Birthday / Bias",
        "Single-Key Recovery",
        ciphers,
    )
    hashes_tbl = make_table(
        "survey-table-hashes",
        "Hash Functions",
        "Hash Function",
        "Bits",
        "Collision Resistance",
        "(Second-)Pre-image Resistance",
        hashes,
    )

    return f"""
<figure class="card figure-block" id="figure-3">
  <figcaption class="fig-head">
    <span class="fig-num">Figure 3</span>
    <span class="fig-title">Survey of the best known attacks on symmetric ciphers and hash functions</span>
    <span class="fig-hint">Click column headers to sort</span>
  </figcaption>
{ciphers_tbl}
{hashes_tbl}
  <div class="table-legend">
    <span><strong>Key/Blk &amp; Bits:</strong> key/block bits (ciphers) or digest size in bits (hashes)</span>
    <span><strong>cpb:</strong> cycles per byte <a class="cite cite-note" href="#note-star" data-cite="note-star">[*]</a></span>
    <span><strong>comp:</strong> approximate computation required</span>
    <span><strong>mem:</strong> approximate memory required</span>
  </div>
</figure>
"""


def render_html_notes(data: dict[str, Any], refs: dict[str, Any], notes: dict[str, Any]) -> str:
    items = []
    for n in data["notes"]:
        body = _inline_to_html(n["text"], refs, notes)
        items.append(
            f'<div class="note-item" id="note-{n["id"]}">'
            f'<div class="note-badge">[{html.escape(n["symbol"])}]</div>'
            f'<div><strong class="note-label">{html.escape(n["label"])}:</strong> {body}</div>'
            f'</div>'
        )
    return f"""
<section class="notes-section" id="notes">
  <h3>Notes</h3>
  <div class="notes-list">{''.join(items)}</div>
</section>
"""


def render_html_references(data: dict[str, Any]) -> str:
    items = []
    for r in data["references"]:
        label = html.escape(r["label"])
        url = r.get("url")
        if url:
            u = html.escape(url, quote=True)
            link = f'<a href="{u}" target="_blank" rel="noopener">{label}</a> <span class="ref-url">{u}</span>'
        else:
            link = f'<span>{label}</span>'
        items.append(f'<li id="ref-{r["id"]}"><span class="ref-num">[{r["id"]}]</span> <span class="ref-body">{link}</span></li>')
    return f"""
<section class="refs-section" id="references">
  <h2>References</h2>
  <ol class="refs-list">{''.join(items)}</ol>
</section>
"""


def build_html(data: dict[str, Any], blocks: list[dict[str, Any]]) -> str:
    refs = {r["id"]: r for r in data["references"]}
    notes = {n["id"]: n for n in data["notes"]}
    meta = data["meta"]

    toc_items: list[tuple[str, str, int]] = []
    body_parts: list[str] = []

    for blk in blocks:
        btype = blk["type"]
        if btype == "h2":
            toc_items.append((blk["id"], blk["title"].replace("*", ""), 2))
            body_parts.append(f'<h2 id="{blk["id"]}">{_inline_to_html(blk["title"], refs, notes)}</h2>')
        elif btype == "h3":
            toc_items.append((blk["id"], blk["title"].replace("*", ""), 3))
            body_parts.append(f'<h3 id="{blk["id"]}">{_inline_to_html(blk["title"], refs, notes)}</h3>')
        elif btype == "p":
            body_parts.append(f'<p>{_inline_to_html(blk["text"], refs, notes)}</p>')
        elif btype == "placeholder":
            ph = blk["name"]
            if ph == "{{FIGURE_0}}":
                toc_items.append(("figure-0", "Figure 0: Digital signatures", 3))
                body_parts.append(render_html_figure0(data))
            elif ph == "{{TIMELINE}}":
                toc_items.append(("interactive-timeline", "Figures 1 & 2: Timeline", 3))
                body_parts.append(render_html_timeline_shell(data))
            elif ph == "{{FIGURE_3}}":
                toc_items.append(("figure-3", "Figure 3: Attack survey", 3))
                body_parts.append(render_html_figure3(data, refs, notes))
            elif ph == "{{NOTES}}":
                toc_items.append(("notes", "Notes", 3))
                body_parts.append(render_html_notes(data, refs, notes))
            elif ph == "{{REFERENCES}}":
                toc_items.append(("references", "References", 2))
                body_parts.append(render_html_references(data))

    toc_html = "\n".join(
        f'<a class="toc-link toc-l{lvl}" href="#{tid}">{html.escape(label)}</a>'
        for tid, label, lvl in toc_items
    )

    affils = " and ".join(
        f'<a href="{html.escape(a["url"], quote=True)}" target="_blank" rel="noopener">{html.escape(a["name"])}</a>'
        for a in meta["affiliations"]
    )

    # Embedded JSON payload for interactive client-side timeline & citation popovers
    client_payload = {
        "timeline_start": meta["timeline_start"],
        "timeline_end": meta["timeline_end"],
        "hashes": data["hashes"],
        "lineages": data.get("lineages", []),
        "references": refs,
        "notes": notes,
    }
    safe_json = json.dumps(client_payload, ensure_ascii=False).replace("</", "<\\/")

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{html.escape(meta["title"])}</title>
  <meta name="description" content="{html.escape(meta["subtitle"])}">
  <style>
    :root {{
      --bg: #f8f8f5;
      --surface: #ffffff;
      --surface-alt: #f3f4f6;
      --ink: #1c1917;
      --ink-muted: #57534e;
      --border: #e5e5e0;
      --accent: #1d4ed8;
      --accent-soft: #eff6ff;
      --lineage: #3b3b8f;
      --safe: #dfe6dc;
      --width: #edd3a7;
      --theory: #d4914a;
      --broken: #9e2a2b;
      --green: #5f7d58;
      --green-bg: #e5ede2;
      --green-ink: #273824;
      --orange: #b88a44;
      --orange-bg: #f4e4c7;
      --orange-ink: #4d3510;
      --yellow: #a86424;
      --yellow-bg: #efd2b4;
      --yellow-ink: #4a2709;
      --red: #9e2a2b;
      --red-bg: #f5dada;
      --red-ink: #681617;
      --font-serif: "Iowan Old Style", "Palatino Linotype", Palatino, Georgia, "Times New Roman", serif;
      --font-sans: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
      --font-mono: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
      --radius: 10px;
      --shadow: 0 1px 3px rgba(0, 0, 0, 0.06), 0 1px 2px rgba(0, 0, 0, 0.04);
    }}
    *, *::before, *::after {{ box-sizing: border-box; }}
    html {{ scroll-behavior: smooth; scroll-padding-top: 5.2rem; }}
    body {{
      margin: 0;
      background: var(--bg);
      color: var(--ink);
      font-family: var(--font-sans);
      font-size: 16px;
      line-height: 1.65;
      -webkit-font-smoothing: antialiased;
    }}
    a {{ color: var(--accent); text-decoration: none; }}
    a:hover {{ text-decoration: underline; }}

    /* Top bar */
    .topbar {{
      position: sticky;
      top: 0;
      z-index: 40;
      background: rgba(255, 255, 255, 0.92);
      backdrop-filter: blur(8px);
      border-bottom: 1px solid var(--border);
    }}
    .topbar-inner {{
      max-width: 1460px;
      margin: 0 auto;
      padding: 0.65rem 1.25rem;
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 1rem;
      flex-wrap: wrap;
    }}
    .brand {{
      font-weight: 700;
      font-size: 0.95rem;
      color: var(--ink);
      display: flex;
      align-items: center;
      gap: 0.5rem;
    }}
    .brand-short {{ display: none; }}
    .brand-tag {{
      font-size: 0.72rem;
      font-weight: 600;
      text-transform: uppercase;
      letter-spacing: 0.05em;
      padding: 0.15rem 0.45rem;
      border-radius: 999px;
      background: var(--surface-alt);
      color: var(--ink-muted);
      border: 1px solid var(--border);
    }}
    .topbar-actions {{
      display: flex;
      align-items: center;
      gap: 0.6rem;
      flex-wrap: wrap;
    }}
    .btn {{
      display: inline-flex;
      align-items: center;
      gap: 0.4rem;
      font-size: 0.85rem;
      font-weight: 600;
      padding: 0.42rem 0.85rem;
      border-radius: 7px;
      border: 1px solid var(--border);
      background: var(--surface);
      color: var(--ink);
      cursor: pointer;
      transition: background 0.15s, border-color 0.15s;
    }}
    .btn:hover {{ background: var(--surface-alt); text-decoration: none; }}
    .btn-primary {{
      background: var(--ink);
      color: #ffffff;
      border-color: var(--ink);
    }}
    .btn-primary:hover {{ background: #27272a; color: #ffffff; }}

    /* Layout */
    .layout {{
      max-width: 1460px;
      margin: 0 auto;
      padding: 1.75rem 1.25rem 4rem;
      display: grid;
      grid-template-columns: 205px minmax(0, 1fr);
      gap: 1.75rem;
      align-items: start;
    }}
    .sidebar {{
      position: sticky;
      top: 4.5rem;
      max-height: calc(100vh - 5.5rem);
      overflow-y: auto;
      padding-right: 0.5rem;
    }}
    .toc-title {{
      font-size: 0.72rem;
      font-weight: 700;
      text-transform: uppercase;
      letter-spacing: 0.08em;
      color: var(--ink-muted);
      margin: 0 0 0.65rem 0.5rem;
    }}
    .toc-link {{
      display: block;
      font-size: 0.85rem;
      line-height: 1.35;
      color: var(--ink-muted);
      padding: 0.3rem 0.6rem;
      border-left: 2px solid transparent;
      border-radius: 0 6px 6px 0;
      margin-bottom: 0.1rem;
    }}
    .toc-link:hover {{ color: var(--ink); background: rgba(0, 0, 0, 0.03); text-decoration: none; }}
    .toc-link.active {{
      color: var(--accent);
      font-weight: 600;
      border-left-color: var(--accent);
      background: var(--accent-soft);
    }}
    .toc-l3 {{ padding-left: 1.2rem; font-size: 0.8rem; }}

    /* Main paper */
    .paper {{
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 14px;
      padding: 2.5rem 2.75rem 3rem;
      box-shadow: var(--shadow);
      min-width: 0;
    }}
    .paper-header {{
      border-bottom: 1px solid var(--border);
      padding-bottom: 1.5rem;
      margin-bottom: 1.75rem;
    }}
    h1 {{
      font-family: var(--font-serif);
      font-size: clamp(1.85rem, 3vw, 2.45rem);
      line-height: 1.18;
      letter-spacing: -0.02em;
      margin: 0 0 0.75rem;
      color: #09090b;
    }}
    .byline {{
      color: var(--ink-muted);
      font-size: 0.98rem;
      margin: 0 0 1rem;
    }}
    .notice {{
      background: #fffbeb;
      border: 1px solid #fde68a;
      color: #78350f;
      border-radius: 8px;
      padding: 0.75rem 1rem;
      font-size: 0.88rem;
      line-height: 1.5;
    }}
    .notice strong {{ color: #92400e; }}

    h2 {{
      font-family: var(--font-serif);
      font-size: 1.5rem;
      line-height: 1.25;
      margin: 2.25rem 0 0.8rem;
      padding-bottom: 0.35rem;
      border-bottom: 1px solid var(--border);
      scroll-margin-top: 4.5rem;
    }}
    h3 {{
      font-size: 1.12rem;
      font-weight: 700;
      margin: 1.6rem 0 0.6rem;
      scroll-margin-top: 4.5rem;
    }}
    p {{ margin: 0 0 1rem; max-width: 74ch; }}
    code {{
      font-family: var(--font-mono);
      font-size: 0.88em;
      background: var(--surface-alt);
      padding: 0.1rem 0.35rem;
      border-radius: 4px;
    }}
    .cite {{
      font-family: var(--font-mono);
      font-size: 0.8em;
      font-weight: 600;
      padding: 0 0.14rem;
      color: var(--accent);
      white-space: nowrap;
    }}
    .cite-note {{ color: #57534e; }}

    /* Cards & Figures */
    .card {{
      margin: 1.75rem 0;
      border: 1px solid var(--border);
      border-radius: var(--radius);
      background: #ffffff;
      overflow: hidden;
      scroll-margin-top: 5.2rem;
    }}
    .fig-head {{
      display: flex;
      align-items: baseline;
      gap: 0.65rem;
      flex-wrap: wrap;
      padding: 0.85rem 1.1rem;
      background: #fafafa;
      border-bottom: 1px solid var(--border);
    }}
    .fig-num {{
      font-size: 0.75rem;
      font-weight: 700;
      text-transform: uppercase;
      letter-spacing: 0.06em;
      background: var(--ink);
      color: #ffffff;
      padding: 0.18rem 0.5rem;
      border-radius: 5px;
    }}
    .fig-title {{ font-weight: 700; font-size: 0.98rem; color: var(--ink); }}
    .fig-hint {{ margin-left: auto; font-size: 0.78rem; color: var(--ink-muted); }}

    /* Pills & Swatches */
    .pill {{
      display: inline-block;
      font-size: 0.76rem;
      font-weight: 700;
      padding: 0.14rem 0.52rem;
      border-radius: 999px;
      line-height: 1.35;
      white-space: nowrap;
    }}
    .pill-g {{ background: var(--green-bg); color: var(--green-ink); border: 1px solid #c2d1bc; }}
    .pill-y {{ background: var(--yellow-bg); color: var(--yellow-ink); border: 1px solid #e2ca82; }}
    .pill-o {{ background: var(--orange-bg); color: var(--orange-ink); border: 1px solid #deb089; }}
    .pill-r {{ background: var(--red-bg); color: var(--red-ink); border: 1px solid #dfa6a6; }}

    .legend-row {{
      display: flex;
      gap: 1.25rem;
      flex-wrap: wrap;
      padding: 0.75rem 1.1rem;
      background: #fcfcfb;
      border-bottom: 1px solid var(--border);
      font-size: 0.84rem;
      color: var(--ink-muted);
    }}
    .legend-item {{ display: inline-flex; align-items: center; gap: 0.45rem; }}

    .tufte-legend {{
      padding: 0.65rem 1.1rem;
      background: #fcfcfb;
      border-bottom: 1px solid var(--border);
      font-size: 0.81rem;
      color: var(--ink-muted);
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 0.75rem 1.25rem;
      flex-wrap: wrap;
    }}
    .tufte-key-row {{
      display: flex;
      align-items: center;
      gap: 1.1rem;
      flex-wrap: wrap;
    }}
    .tufte-key-item {{
      display: inline-flex;
      align-items: center;
      gap: 0.38rem;
      color: var(--ink);
    }}
    .legend-details summary {{
      cursor: pointer;
      font-size: 0.76rem;
      color: var(--ink-muted);
      user-select: none;
    }}
    .legend-defs {{
      margin-top: 0.45rem;
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(260px, 1fr));
      gap: 0.35rem 1rem;
      font-size: 0.77rem;
      line-height: 1.45;
      color: var(--ink-muted);
    }}
    .swatch {{
      width: 14px;
      height: 12px;
      border-radius: 2px;
      flex: 0 0 14px;
      display: inline-block;
    }}
    .swatch-g {{ background: var(--safe); border: 1px solid #b8c7b3; }}
    .swatch-y {{ background: var(--theory); border: 1px solid #cba749; }}
    .swatch-o {{ background: var(--width); border: 1px solid #b36e36; }}
    .swatch-r {{ background: var(--broken); border: 1px solid #7d1f20; }}

    /* Quiet Tufte lineage strip & structural group headers */
    .lineage-strip {{
      padding: 0.55rem 1.1rem;
      background: #fafafe;
      border-bottom: 1px solid var(--border);
      border-left: 3px solid var(--lineage);
      font-size: 0.8rem;
      color: var(--ink-muted);
      display: flex;
      align-items: baseline;
      gap: 0.45rem 0.7rem;
      flex-wrap: wrap;
    }}
    .lin-kicker {{
      font-variant: all-small-caps;
      letter-spacing: 0.06em;
      font-weight: 700;
      color: var(--lineage);
    }}
    .lineage-chain {{ display: inline-flex; align-items: center; gap: 0.25rem; flex-wrap: wrap; }}
    .lin-node {{
      border: none;
      background: transparent;
      color: var(--lineage);
      font-weight: 700;
      font-size: 0.8rem;
      padding: 0.08rem 0.28rem;
      border-radius: 4px;
      cursor: pointer;
    }}
    .lin-node:hover {{ background: #ededf9; text-decoration: underline; }}
    .lin-node.active {{ background: var(--lineage); color: #ffffff; }}
    .lin-node.active .lin-meta {{ color: #d8d8f5; }}
    .lin-meta {{ font-size: 0.7rem; font-weight: 400; color: var(--ink-muted); font-family: var(--font-mono); }}
    .lin-arrow {{ font-size: 0.85rem; color: #8c8cc4; }}
    .lineage-desc {{ font-size: 0.76rem; color: var(--ink-muted); }}
    .cipher-note {{
      padding: 0.5rem 1.1rem; background: #fcfcfb; border-bottom: 1px solid var(--border);
      font-size: 0.78rem; color: var(--ink-muted);
    }}
    .kind-badge {{
      display: inline-block; font-size: 0.62rem; font-weight: 700; text-transform: uppercase;
      letter-spacing: 0.04em; padding: 0.04rem 0.3rem; border-radius: 3px; vertical-align: middle;
    }}
    .kind-cipher {{ background: #f3f4f6; color: #3f3f46; border: 1px solid #d4d4d8; }}
    .kind-hash {{ display: none; }}
    .derived-tag {{
      font-family: var(--font-serif);
      font-style: italic;
      font-size: 0.67rem;
      font-weight: 400;
      color: #78716c;
      margin-left: 0.25rem;
    }}
    tr.lineage-row td:first-child {{ border-left: 2.5px solid var(--lineage); color: var(--lineage); }}
    .tl-row.lineage-row td.row-name {{ border-left: 2.5px solid var(--lineage); color: var(--lineage); }}
    tr.tl-group-row td {{
      background: #ffffff !important;
      font-family: var(--font-serif);
      font-variant: all-small-caps;
      letter-spacing: 0.09em;
      font-size: 0.76rem;
      font-weight: 700;
      color: #57534e;
      padding: 0.85rem 0 0.25rem 0.65rem !important;
      height: auto !important;
      border-bottom: 1px solid #d6d3d1 !important;
      text-align: left !important;
    }}
    .tl-table.compare-mode tr.tl-group-row {{
      background: transparent !important;
      box-shadow: none !important;
    }}
    .tl-table.compare-mode tr.tl-group-row td {{
      background: transparent !important;
    }}
    .tl-table th.col-hash {{ width: 258px; text-align: left; padding-left: 0.65rem; }}
    .tl-table.compare-mode th.col-hash {{ width: 258px; }}
    .tl-table th.col-bits {{ width: 64px; text-align: right; padding: 0 0.45rem; }}

    /* Interactive Controls */
    .controls-bar {{
      padding: 0.9rem 1.1rem;
      border-bottom: 1px solid var(--border);
      display: flex;
      flex-direction: column;
      gap: 0.75rem;
      background: #ffffff;
    }}
    .seg-group {{
      display: inline-flex;
      border: 1px solid var(--border);
      border-radius: 8px;
      overflow: hidden;
      align-self: flex-start;
      flex-wrap: wrap;
    }}
    .seg-btn {{
      border: none;
      background: #ffffff;
      color: var(--ink-muted);
      font-size: 0.83rem;
      font-weight: 600;
      padding: 0.45rem 0.85rem;
      cursor: pointer;
      border-right: 1px solid var(--border);
    }}
    .seg-btn:last-child {{ border-right: none; }}
    .seg-btn:hover {{ background: var(--surface-alt); color: var(--ink); }}
    .seg-btn.active {{ background: var(--ink); color: #ffffff; }}

    .filter-row {{
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 0.75rem;
      flex-wrap: wrap;
    }}
    .chip-group {{ display: flex; gap: 0.35rem; flex-wrap: wrap; }}
    .chip {{
      border: 1px solid var(--border);
      background: #ffffff;
      color: var(--ink-muted);
      font-size: 0.78rem;
      font-weight: 600;
      padding: 0.25rem 0.62rem;
      border-radius: 999px;
      cursor: pointer;
    }}
    .chip:hover {{ background: var(--surface-alt); color: var(--ink); }}
    .chip.active {{ background: var(--accent-soft); color: var(--accent); border-color: #93c5fd; }}
    .search-wrap input {{
      border: 1px solid var(--border);
      border-radius: 7px;
      padding: 0.34rem 0.65rem;
      font-size: 0.83rem;
      width: 190px;
    }}
    .sr-only {{
      position: absolute; width: 1px; height: 1px; padding: 0; margin: -1px;
      overflow: hidden; clip: rect(0,0,0,0); border: 0;
    }}

    .scrubber-bar {{
      display: flex;
      align-items: center;
      gap: 0.8rem;
      flex-wrap: wrap;
      padding: 0.55rem 0.75rem;
      background: #f8fafc;
      border: 1px solid var(--border);
      border-radius: 8px;
      font-size: 0.83rem;
    }}
    .play-btn {{
      border: 1px solid var(--border);
      background: #ffffff;
      color: var(--ink);
      font-size: 0.78rem;
      font-weight: 700;
      padding: 0.28rem 0.65rem;
      border-radius: 6px;
      cursor: pointer;
    }}
    .play-btn:hover {{ background: var(--surface-alt); }}
    .scrubber-label {{ white-space: nowrap; }}
    #year-slider {{ flex: 1 1 180px; accent-color: var(--accent); cursor: pointer; }}
    .year-stats {{ font-size: 0.8rem; color: var(--ink-muted); display: flex; gap: 0.55rem; flex-wrap: wrap; }}
    .stat-chip {{ font-weight: 700; padding: 0.1rem 0.42rem; border-radius: 5px; font-size: 0.76rem; }}

    /* Timeline Table & Dotted Ancestor-Descendant Connectors */
    .table-wrap {{ overflow-x: auto; }}
    .tl-canvas {{ position: relative; padding-top: 22px; }}
    .lineage-svg {{
      position: absolute;
      top: 0;
      left: 0;
      width: 100%;
      height: 100%;
      pointer-events: none;
      z-index: 2;
      overflow: visible;
    }}
    .anc-path {{
      fill: none;
      stroke: #78716c;
      stroke-width: 1.15;
      stroke-dasharray: 2 2.6;
      stroke-linecap: round;
      opacity: 0.72;
      transition: opacity 0.15s, stroke-width 0.15s;
    }}
    .anc-path.anc-arx {{
      stroke: var(--lineage);
      stroke-width: 1.65;
      stroke-dasharray: 2.2 2.6;
      opacity: 0.92;
    }}
    .anc-dot {{
      fill: #78716c;
      opacity: 0.85;
    }}
    .anc-dot.anc-arx {{
      fill: var(--lineage);
      opacity: 1;
    }}
    .tl-table {{
      width: 100%;
      border-collapse: collapse;
      font-size: 0.73rem;
      table-layout: fixed;
      min-width: 960px;
    }}
    .tl-table th, .tl-table td {{
      border-bottom: 1px solid #efefe9;
      padding: 0;
      height: 23px;
      vertical-align: middle;
    }}
    .tl-table thead th {{
      background: #fafafa;
      color: var(--ink-muted);
      font-weight: 600;
      font-size: 0.64rem;
      border-bottom: 1px solid #d6d3d1;
      text-align: center;
    }}
    .tl-table thead th.col-hash, .tl-table thead th.col-bits, .tl-table thead th.col-cpb {{
      font-variant: all-small-caps;
      letter-spacing: 0.05em;
      font-size: 0.7rem;
    }}
    .tl-table th.col-hash, .tl-table td.row-name {{
      position: sticky;
      left: 0;
      z-index: 3;
      background: #ffffff;
    }}
    .tl-table thead th.col-hash {{ background: #fafafa; z-index: 4; }}
    .tl-table th.col-cpb {{ width: 46px; text-align: right; padding-right: 1rem; }}
    .tl-table th.yr-hdr {{ cursor: pointer; transition: background 0.1s; color: #c7c3be; font-weight: 400; font-variant-numeric: tabular-nums; letter-spacing: -0.02em; }}
    .tl-table th.yr-hdr.yr-major {{ color: var(--ink); font-weight: 700; }}
    .tl-table th.yr-hdr:hover {{ background: var(--accent-soft); color: var(--accent); }}
    .tl-table thead th.yr-hdr.yr-selected {{
      color: var(--ink);
      font-weight: 700;
      box-shadow: inset 0 -2px 0 var(--ink);
    }}
    .tl-table thead th.yr-hdr.yr-selected:hover {{
      background: var(--accent-soft);
      color: var(--accent);
    }}
    .tl-table thead th.yr-hdr {{ position: relative; }}
    .tl-table thead th.yr-hdr.col-hover {{
      background: #1c1917 !important;
      color: #ffffff !important;
      font-weight: 700 !important;
      z-index: 6;
    }}
    .tl-table thead th.yr-hdr.col-hover::after {{
      content: attr(data-year);
      position: absolute;
      left: 50%;
      bottom: calc(100% + 2px);
      transform: translateX(-50%);
      background: #1c1917;
      color: #ffffff;
      font-family: var(--font-mono);
      font-size: 0.66rem;
      font-weight: 700;
      line-height: 1;
      padding: 0.2rem 0.36rem;
      border-radius: 3px;
      white-space: nowrap;
      box-shadow: 0 2px 6px rgba(0,0,0,0.22);
      pointer-events: none;
    }}
    .tl-table td.tl-cell.col-hover:not(.st-empty):not(.cmp-empty) {{
      box-shadow: inset 1.2px 0 0 rgba(28, 25, 23, 0.32), inset -1.2px 0 0 rgba(28, 25, 23, 0.32);
    }}
    .tl-table td.tl-cell.st-empty.col-hover,
    .tl-table td.tl-cell.cmp-empty.col-hover {{
      background: rgba(28, 25, 23, 0.055) !important;
      box-shadow: inset 1px 0 0 rgba(28, 25, 23, 0.16), inset -1px 0 0 rgba(28, 25, 23, 0.16);
    }}
    .tl-table td.tl-cell.cell-active {{
      box-shadow: inset 0 0 0 1.8px #1c1917 !important;
      z-index: 4;
    }}
    .tl-table tr.row-hover td.row-name {{
      background: #f3f2ec !important;
      color: #1c1917;
    }}
    .tl-table td.row-name {{
      padding: 0 0.35rem 0 0.6rem;
      font-weight: 600;
      font-size: 0.74rem;
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
      cursor: pointer;
    }}
    .tl-table td.row-name:hover {{ color: var(--accent); }}
    .tl-table td.row-bits {{
      text-align: right;
      padding: 0 0.45rem;
      font-family: var(--font-mono);
      font-variant-numeric: tabular-nums;
      font-size: 0.69rem;
      color: var(--ink-muted);
      white-space: nowrap;
    }}
    .tl-table td.row-cpb {{
      text-align: right;
      padding-right: 1rem;
      font-family: var(--font-mono);
      font-variant-numeric: tabular-nums;
      font-size: 0.69rem;
      color: #78716c;
    }}
    .tl-cell {{
      position: relative;
      text-align: center;
      border-left: none;
      cursor: pointer;
      transition: filter 0.1s;
    }}
    .tl-cell.st-empty.yr-tick {{ border-left: 1px solid rgba(28, 25, 23, 0.08); }}
    .tl-cell.is-trans {{ box-shadow: inset 1px 0 0 rgba(255, 255, 255, 0.75); }}
    .tl-cell:hover {{ filter: brightness(0.94); }}
    .tl-cell.st-g {{ background: var(--safe); color: #273824; }}
    .tl-cell.st-o {{ background: var(--width); color: #4d3510; }}
    .tl-cell.st-y {{ background: var(--theory); color: #381e06; }}
    .tl-cell.st-r {{ background: var(--broken); color: #ffffff; }}
    .tl-cell.is-sb {{ box-shadow: inset 0 0 0 1.6px #fde68a; }}
    .sb-tag {{
      display: inline-block;
      margin-left: 0.28rem;
      padding: 0 0.24rem;
      font-family: var(--font-mono);
      font-size: 0.58rem;
      font-weight: 700;
      line-height: 1.35;
      color: #9e2a2b;
      background: #fef9c3;
      border: 1px solid #d97706;
      border-radius: 2px;
      vertical-align: 1px;
    }}
    .mb-tag {{
      display: inline-block;
      margin-left: 0.28rem;
      padding: 0 0.24rem;
      font-family: var(--font-mono);
      font-size: 0.58rem;
      font-weight: 700;
      line-height: 1.35;
      color: #1e3a5f;
      background: #e2e8f0;
      border: 1px solid #94a3b8;
      border-radius: 2px;
      vertical-align: 1px;
    }}
    .sb-tag-key {{ margin-left: 0; vertical-align: middle; }}
    .tl-cell.st-empty {{ background: #ffffff; cursor: default; }}
    .tl-cell.after-cursor.st-g, .tl-cell.after-cursor .cmp-st-g {{ opacity: 0.35; }}
    .tl-cell.after-cursor.st-y, .tl-cell.after-cursor .cmp-st-y {{ opacity: 0.35; }}
    .tl-cell.after-cursor.st-o, .tl-cell.after-cursor .cmp-st-o {{ opacity: 0.35; }}
    .tl-cell.after-cursor.st-r, .tl-cell.after-cursor .cmp-st-r {{ opacity: 0.35; }}
    .tl-cell.at-cursor {{ box-shadow: inset 0 0 0 1.5px #1c1917; z-index: 2; }}
    .tl-cue {{ font-size: 0.6rem; font-weight: 700; opacity: 0.85; }}
    .tl-ev-dot {{
      display: inline-block;
      border: none;
      background: transparent;
      font-family: var(--font-mono);
      font-size: 0.6rem;
      font-weight: 700;
      line-height: 1;
      padding: 2px 0 2px 2.5px;
      border-radius: 2px;
      color: inherit;
      cursor: pointer;
      text-decoration: underline;
      text-decoration-color: currentColor;
      text-underline-offset: 1px;
      transition: transform 0.1s, background 0.1s;
    }}
    .tl-ev-dot:hover, .tl-ev-dot:focus-visible {{
      transform: scale(1.18);
      background: rgba(255, 255, 255, 0.92);
      color: #1c1917;
      box-shadow: 0 0 0 1.5px var(--accent);
      outline: none;
      position: relative;
      z-index: 5;
    }}
    .tl-row.selected-row td.row-name {{ background: var(--accent-soft); color: var(--accent); }}

    /* Floating Citation & Context Popover */
    .cite-popover {{
      position: fixed;
      z-index: 120;
      width: min(390px, calc(100vw - 24px));
      background: #ffffff;
      color: var(--ink);
      border: 1px solid #cbd5e1;
      border-radius: 10px;
      box-shadow: 0 14px 32px rgba(15, 23, 42, 0.18), 0 3px 8px rgba(15, 23, 42, 0.08);
      padding: 0.78rem 0.9rem;
      font-size: 0.83rem;
      line-height: 1.45;
      display: none;
    }}
    .cite-popover.open {{ display: block; }}
    .cite-popover.pinned {{ border-color: var(--accent); box-shadow: 0 16px 36px rgba(29, 78, 216, 0.2), 0 3px 8px rgba(15, 23, 42, 0.1); }}
    .pop-head {{
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 0.5rem;
      margin-bottom: 0.45rem;
      padding-bottom: 0.4rem;
      border-bottom: 1px solid #e4e4e7;
    }}
    .pop-title {{ font-weight: 700; font-size: 0.86rem; color: #09090b; display: flex; align-items: center; gap: 0.4rem; flex-wrap: wrap; }}
    .pop-close {{
      border: none;
      background: transparent;
      color: var(--ink-muted);
      font-size: 1.05rem;
      line-height: 1;
      padding: 0.1rem 0.3rem;
      border-radius: 4px;
      cursor: pointer;
    }}
    .pop-close:hover {{ background: var(--surface-alt); color: var(--ink); }}
    .pop-context {{
      margin: 0 0 0.55rem;
      color: #27272a;
      font-size: 0.82rem;
    }}
    .pop-refs {{
      display: flex;
      flex-direction: column;
      gap: 0.42rem;
    }}
    .pop-ref-item {{
      background: #f8fafc;
      border: 1px solid #e2e8f0;
      border-radius: 7px;
      padding: 0.45rem 0.6rem;
      font-size: 0.79rem;
    }}
    .pop-ref-item.pop-note-item {{
      background: #faf5ff;
      border-color: #ddd6fe;
    }}
    .pop-ref-label {{ color: #18181b; font-weight: 500; }}
    .pop-ref-links {{
      margin-top: 0.25rem;
      display: flex;
      align-items: center;
      gap: 0.7rem;
      flex-wrap: wrap;
      font-size: 0.74rem;
    }}
    .pop-cited-in {{
      margin-top: 0.45rem;
      padding-top: 0.4rem;
      border-top: 1px dashed #e4e4e7;
      font-size: 0.75rem;
      color: var(--ink-muted);
    }}
    .pop-foot {{
      margin-top: 0.45rem;
      font-size: 0.72rem;
      color: var(--ink-muted);
      display: flex;
      justify-content: space-between;
      gap: 0.5rem;
    }}

    /* Stacked Comparison — Tufte unified object per scheme (12px C + 1px gap + 4px P rail, 10px between schemes) */
    .tl-table.compare-mode {{
      border-collapse: separate;
      border-spacing: 0 10px;
      background: #ffffff;
    }}
    .tl-table.compare-mode thead th {{
      border-bottom: 1px solid #d6d3d1;
      background: #fafafa;
    }}
    .tl-table.compare-mode tbody tr.tl-row {{
      background: #ffffff;
    }}
    .tl-table.compare-mode tbody tr.tl-row:hover td.row-name {{
      color: var(--accent);
    }}
    .tl-table.compare-mode tbody td {{
      border-bottom: none;
      height: 22px;
      padding: 0;
    }}
    .tl-table.compare-mode td.row-name {{
      padding: 0 0.4rem 0 0.65rem;
    }}
    .tl-table.compare-mode td.row-bits {{ padding: 0 0.45rem !important; }}
    .tl-table.compare-mode td.row-cpb {{ padding-right: 1rem !important; }}
    .cmp-cell {{ padding: 2px 0 !important; background: #ffffff; border-left: none; }}
    .cmp-cell.cmp-empty.yr-tick {{ border-left: 1px solid rgba(28, 25, 23, 0.08); }}
    .cmp-stack {{
      display: flex;
      flex-direction: column;
      justify-content: center;
      height: 18px;
      gap: 2px;
    }}
    .cmp-top {{
      height: 8px;
    }}
    .cmp-bot {{
      height: 8px;
    }}
    .cmp-top.cmp-cap-l {{ border-top-left-radius: 2px; }}
    .cmp-bot.cmp-cap-l {{ border-bottom-left-radius: 2px; }}
    .cmp-top.cmp-cap-r {{ border-top-right-radius: 2px; }}
    .cmp-bot.cmp-cap-r {{ border-bottom-right-radius: 2px; }}
    .cmp-st-g {{ background: var(--safe); }}
    .cmp-st-y {{ background: var(--theory); }}
    .cmp-st-o {{ background: var(--width); }}
    .cmp-st-r {{ background: var(--broken); }}
    .cmp-bot.cmp-st-g {{ background: #cfd9cb; }}
    .cmp-st-empty {{ background: transparent; }}

    /* Inspector panel */
    .inspector {{
      padding: 1rem 1.15rem;
      background: #fafafa;
      border-top: 1px solid var(--border);
      font-size: 0.87rem;
    }}
    .inspector-hint {{ color: var(--ink-muted); font-style: italic; }}
    .insp-head {{
      display: flex;
      align-items: baseline;
      justify-content: space-between;
      flex-wrap: wrap;
      gap: 0.5rem;
      margin-bottom: 0.7rem;
    }}
    .insp-title {{ font-size: 1.05rem; font-weight: 700; color: var(--ink); }}
    .insp-meta {{ font-family: var(--font-mono); font-size: 0.8rem; color: var(--ink-muted); }}
    .insp-cols {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(280px, 1fr));
      gap: 1rem;
    }}
    .insp-box {{
      background: #ffffff;
      border: 1px solid var(--border);
      border-radius: 8px;
      padding: 0.75rem 0.9rem;
    }}
    .insp-box h4 {{
      margin: 0 0 0.45rem;
      font-size: 0.82rem;
      text-transform: uppercase;
      letter-spacing: 0.05em;
      color: var(--ink-muted);
      display: flex;
      align-items: center;
      justify-content: space-between;
    }}
    .insp-events {{ margin: 0; padding-left: 1.1rem; }}
    .insp-events li {{ margin-bottom: 0.35rem; line-height: 1.45; }}

    /* Standard Data Tables (Figure 0 & Figure 3) */
    .data-table {{
      width: 100%;
      border-collapse: collapse;
      font-size: 0.85rem;
    }}
    .data-table th, .data-table td {{
      padding: 0.52rem 0.65rem;
      border-bottom: 1px solid #ececee;
      text-align: left;
      vertical-align: middle;
    }}
    .data-table thead th {{
      background: #fafafa;
      font-size: 0.77rem;
      font-weight: 700;
      color: var(--ink-muted);
      border-bottom: 1px solid var(--border);
      white-space: nowrap;
    }}
    .data-table tbody tr:hover {{ background: #f8fafc; }}
    .group-header th {{
      text-align: center;
      font-size: 0.72rem;
      text-transform: uppercase;
      letter-spacing: 0.06em;
      padding: 0.4rem 0.5rem;
      border-bottom: 1px solid var(--border);
    }}
    .group-coll {{ background: #fef2f2 !important; color: #991b1b !important; }}
    .group-pre {{ background: #f0fdf4 !important; color: #166534 !important; }}
    .num {{ text-align: right !important; font-family: var(--font-mono); font-variant-numeric: tabular-nums; white-space: nowrap; }}
    .cell-center {{ text-align: center !important; }}
    .muted {{ color: #64748b; }}
    .row-refs {{ font-weight: 400; margin-left: 0.25rem; }}
    th.sortable {{ cursor: pointer; user-select: none; }}
    th.sortable:hover {{ color: var(--ink); background: #f1f5f9; }}
    .sort-ind {{ font-size: 0.7rem; margin-left: 0.15rem; color: var(--accent); }}
    .table-legend {{
      padding: 0.65rem 1.1rem;
      background: #fafafa;
      border-top: 1px solid var(--border);
      font-size: 0.8rem;
      color: var(--ink-muted);
      display: flex;
      gap: 1.25rem;
      flex-wrap: wrap;
    }}

    /* Notes & References */
    .notes-section {{ margin: 1.5rem 0; }}
    .notes-list {{ display: flex; flex-direction: column; gap: 0.7rem; }}
    .note-item {{
      display: flex;
      gap: 0.75rem;
      padding: 0.75rem 0.95rem;
      background: #fafaf9;
      border: 1px solid var(--border);
      border-left: 3px solid #78716c;
      border-radius: 7px;
      font-size: 0.88rem;
      scroll-margin-top: 5rem;
    }}
    .note-badge {{
      font-family: var(--font-mono);
      font-weight: 700;
      color: #57534e;
      flex: 0 0 auto;
    }}
    .refs-list {{
      list-style: none;
      padding: 0;
      margin: 0.75rem 0 0;
      display: grid;
      grid-template-columns: 1fr;
      gap: 0.42rem;
      font-size: 0.84rem;
    }}
    .refs-list li {{
      display: flex;
      gap: 0.6rem;
      padding: 0.32rem 0.5rem;
      border-radius: 6px;
      scroll-margin-top: 5rem;
    }}
    .ref-num {{
      font-family: var(--font-mono);
      font-weight: 700;
      color: var(--ink-muted);
      min-width: 2.3rem;
      flex: 0 0 auto;
    }}
    .ref-body {{ overflow-wrap: anywhere; }}
    .ref-url {{
      display: block;
      font-family: var(--font-mono);
      font-size: 0.75rem;
      color: var(--ink-muted);
    }}
    .target-flash {{
      animation: flash 2s ease-out;
    }}
    @keyframes flash {{
      0% {{ background: #dbeafe; }}
      100% {{ background: transparent; }}
    }}

    /* Footer */
    .paper-footer {{
      margin-top: 2.5rem;
      padding-top: 1.25rem;
      border-top: 1px solid var(--border);
      font-size: 0.83rem;
      color: var(--ink-muted);
      display: flex;
      justify-content: space-between;
      flex-wrap: wrap;
      gap: 0.75rem;
    }}

    /* Responsive */
    .toc-details > summary {{ display: none; }}
    @media (max-width: 980px) {{
      html {{ scroll-padding-top: 1rem; }}
      .topbar {{ position: static; background: #ffffff; backdrop-filter: none; }}
      .layout {{ grid-template-columns: 1fr; padding: 0.75rem 0.65rem 3rem; gap: 0.75rem; }}
      .sidebar {{ position: static; max-height: none; padding: 0; }}
      .toc-title {{ display: none; }}
      .toc-details {{
        background: #ffffff;
        border: 1px solid var(--border);
        border-radius: 10px;
        padding: 0.55rem 0.8rem;
      }}
      .toc-details > summary {{
        display: flex;
        align-items: center;
        justify-content: space-between;
        font-size: 0.85rem;
        font-weight: 700;
        color: var(--ink);
        cursor: pointer;
        list-style: none;
        min-height: 28px;
      }}
      .toc-details > summary::-webkit-details-marker {{ display: none; }}
      .toc-details > summary::after {{ content: "▾"; font-size: 0.9rem; color: var(--ink-muted); }}
      .toc-details[open] > summary::after {{ content: "▴"; }}
      .toc-links-wrap {{
        display: flex;
        flex-wrap: wrap;
        gap: 0.4rem;
        margin-top: 0.6rem;
        padding-top: 0.6rem;
        border-top: 1px solid var(--border);
      }}
      .toc-link {{
        border-left: none;
        border: 1px solid var(--border);
        border-radius: 8px;
        padding: 0.42rem 0.7rem;
        min-height: 36px;
        display: inline-flex;
        align-items: center;
        background: #fafaf8;
        font-size: 0.82rem;
      }}
      .toc-l3 {{ padding-left: 0.7rem; }}
      .paper {{ padding: 1.25rem 1rem 1.75rem; border-radius: 10px; }}
    }}

    @media (max-width: 720px) {{
      .topbar-inner {{ padding: 0.55rem 0.75rem; gap: 0.5rem; flex-wrap: nowrap; }}
      .brand {{ font-size: 0.88rem; white-space: nowrap; }}
      .brand-full {{ display: none; }}
      .brand-short {{ display: inline; }}
      .brand-tag {{ display: none; }}
      .topbar-actions {{ gap: 0.28rem; flex-wrap: nowrap; }}
      .topbar-actions .btn-hide-mob {{ display: none; }}
      .topbar-actions .btn {{ padding: 0.32rem 0.48rem; font-size: 0.74rem; white-space: nowrap; }}
      .paper-header h1 {{ font-size: 1.45rem; line-height: 1.2; }}
      .controls-bar {{ padding: 0.75rem; gap: 0.6rem; }}
      .seg-group {{ width: 100%; display: grid; grid-template-columns: repeat(3, 1fr); }}
      .seg-btn {{ padding: 0.5rem 0.35rem; font-size: 0.76rem; min-height: 38px; text-align: center; }}
      .chip {{ padding: 0.4rem 0.65rem; font-size: 0.78rem; min-height: 36px; }}
      .search-box {{ width: 100%; min-height: 38px; font-size: 0.86rem; }}
      .lineage-strip {{ font-size: 0.78rem; padding: 0.6rem 0.75rem; gap: 0.35rem; }}
      .lin-node {{ padding: 0.25rem 0.48rem; font-size: 0.74rem; min-height: 30px; }}
      .tufte-legend {{ padding: 0.65rem 0.75rem; }}
      .tufte-key-row {{ gap: 0.45rem 0.75rem; font-size: 0.76rem; }}
      .table-wrap {{
        -webkit-overflow-scrolling: touch;
        overflow-x: auto;
        position: relative;
      }}
      .tl-table {{ min-width: 1320px; }}
      .tl-table th.col-bits, .tl-table td.row-bits,
      .tl-table th.col-cpb, .tl-table td.row-cpb {{ display: none; }}
      .tl-table th.col-hash, .tl-table.compare-mode th.col-hash {{ width: 108px; min-width: 108px; padding-left: 0.45rem; }}
      .tl-table td.row-name {{ font-size: 0.74rem; padding: 0 0.3rem 0 0.45rem; border-right: 1px solid #d6d3d1; background: #ffffff; z-index: 6; }}
      .tl-table td.row-name .lin-sub {{ display: none; }}
      .tl-table tbody td {{ height: 30px; }}
      .tl-table.compare-mode tbody td {{ height: 30px; }}
      .tl-table thead th {{ height: 28px; font-size: 0.68rem; background: #fafafa; }}
      .tl-table thead th.col-hash {{ z-index: 8; background: #fafafa; }}
      .tl-table tr.tl-group-row td {{ font-size: 0.72rem; color: #292524; background: #ffffff; position: relative; z-index: 4; }}
      .tl-group-label {{ position: sticky; left: 0.45rem; display: inline-block; }}
      .tl-ev-dot {{ font-size: 0.68rem; padding: 4px 2px; }}
      .sb-tag {{ font-size: 0.62rem; color: #7c2d12; border-color: #b45309; }}
      .mb-tag {{ font-size: 0.62rem; }}
      .cite-popover {{
        left: 8px !important;
        right: 8px !important;
        bottom: 8px !important;
        top: auto !important;
        width: auto !important;
        max-width: none !important;
        max-height: 46vh;
        overflow-y: auto;
        border-radius: 12px;
        box-shadow: 0 -6px 28px rgba(0, 0, 0, 0.22);
      }}
    }}

    @media print {{
      .topbar, .sidebar, .controls-bar, .inspector, .fig-hint {{ display: none !important; }}
      body {{ background: #ffffff; }}
      .layout {{ display: block; padding: 0; }}
      .paper {{ border: none; box-shadow: none; padding: 0; }}
    }}
  </style>
</head>
<body>
  <header class="topbar">
    <div class="topbar-inner">
      <div class="brand">
        <span class="brand-full">Symmetric Cryptography Survey</span>
        <span class="brand-short">Symmetric Crypto Survey</span>
        <span class="brand-tag">Servil Software Factory</span>
      </div>
      <div class="topbar-actions">
        <a class="btn" href="#interactive-timeline">Timeline</a>
        <a class="btn btn-hide-mob" href="#figure-3">Attack Table</a>
        <a class="btn btn-primary" href="{html.escape(meta["pdf_filename"], quote=True)}">PDF</a>
        <a class="btn" href="{html.escape(meta["repo_url"], quote=True)}" target="_blank" rel="noopener">GitHub</a>
      </div>
    </div>
  </header>

  <div class="layout">
    <nav class="sidebar" aria-label="Table of contents">
      <div class="toc-title">Contents</div>
      <details class="toc-details" id="toc-details" open>
        <summary>Contents</summary>
        <div class="toc-links-wrap">
          {toc_html}
        </div>
      </details>
    </nav>

    <main class="paper">
      <header class="paper-header">
        <h1>{html.escape(meta["title"])}</h1>
        <p class="byline">by {html.escape(meta["byline_author"])}, {affils} &middot; Original draft {html.escape(meta["date"])} &middot; Revised {html.escape(meta["revision"])}</p>
        <div class="notice">
          <strong>Work-in-progress notice:</strong> {html.escape(meta["status_notice"])}
          <br><span>{html.escape(meta["draft_warning"]).replace("—Zooko", '<span style="white-space:nowrap">—&nbsp;Zooko</span>')}</span>
        </div>
      </header>

      {''.join(body_parts)}

      <footer class="paper-footer">
        <div>
          <strong>Author:</strong> {html.escape(meta["author"])} ({html.escape(meta["contact"])}) &middot;
          <strong>Revision:</strong> {html.escape(meta["revision"])}
        </div>
        <div>
          <strong>License:</strong> <a href="{html.escape(meta["license"]["url"], quote=True)}" target="_blank" rel="noopener">{html.escape(meta["license"]["name"])}</a>
        </div>
      </footer>
    </main>
  </div>

  <script id="survey-data" type="application/json">{safe_json}</script>
  <script>
  (function () {{
    const DATA = JSON.parse(document.getElementById('survey-data').textContent);
    const T_START = DATA.timeline_start;
    const T_END = DATA.timeline_end;
    const YEARS = [];
    for (let y = T_START; y <= T_END; y++) YEARS.push(y);

    const STATUS_WORD = {{
      g: 'Safe (yes)',
      y: 'Theoretical attack / warning (maybe)',
      o: 'Small output width (maybe)',
      r: 'Broken (no)'
    }};
    const NOTE_SYM = {{ star: '*', dagger: '†', ddagger: '‡', sect: '§' }};

    let state = {{
      mode: 'collision',   // 'collision' | 'preimage' | 'compare'
      filter: 'all',
      search: '',
      year: T_END,
      selectedId: null,
      playTimer: null
    }};

    function esc(s) {{
      return String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
    }}

    function fmtComp(v) {{
      if (!v) return '—';
      return esc(v).replace(/2\\^(\\d+(?:\\.\\d+)?)/g, '2<sup>$1</sup>');
    }}

    function fmtRich(s) {{
      return esc(s).replace(/2\\^(\\d+(?:\\.\\d+)?)/g, '2<sup>$1</sup>');
    }}

    function resolveRow(events) {{
      const byYear = Object.create(null);
      for (const ev of events) byYear[ev.year] = ev;
      const out = Object.create(null);
      let cur = null;
      let latestEv = null;
      let sinceEv = null;
      for (const y of YEARS) {{
        const ev = byYear[y] || null;
        if (ev) {{
          if (ev.status !== cur) sinceEv = ev;
          cur = ev.status;
          latestEv = ev;
        }}
        if (cur) out[y] = {{ status: cur, event: ev, latestEvent: latestEv, sinceEvent: sinceEv }};
      }}
      return out;
    }}

    const RESOLVED = DATA.hashes.map(h => ({{
      h,
      collision: resolveRow(h.collision.events),
      preimage: resolveRow(h.preimage.events)
    }}));
    const RESOLVED_BY_ID = Object.fromEntries(RESOLVED.map(it => [it.h.id, it]));

    const LINEAGE_SET = new Set((DATA.lineages || []).flatMap(l => l.chain));
    const BY_ID = Object.fromEntries(DATA.hashes.map(h => [h.id, h]));

    function matchesFilter(item) {{
      const h = item.h;
      if (state.search && !h.name.toLowerCase().includes(state.search)) return false;
      const kind = state.mode === 'preimage' ? 'preimage' : 'collision';
      const st = h[kind].safe;
      if (state.filter === 'hash') return h.kind !== 'cipher';
      if (state.filter === 'cipher') return h.kind === 'cipher';
      if (state.filter === 'lineage') return LINEAGE_SET.has(h.id);
      if (state.filter === 'broken') return st === 'r';
      if (state.filter === 'maybe') return st === 'y' || st === 'o';
      if (state.filter === 'safe') return st === 'g';
      if (state.filter === 'pre2000') return h.year < 2000;
      if (state.filter === 'post2000') return h.year >= 2000;
      return true;
    }}

    function refLinks(tokens) {{
      return (tokens || []).map(tok => {{
        if (tok.startsWith('note:')) {{
          const nid = tok.slice(5);
          const sym = NOTE_SYM[nid] || '?';
          return `<a class="cite cite-note" href="#note-${{nid}}" data-cite="note-${{nid}}">[${{esc(sym)}}]</a>`;
        }}
        return `<a class="cite" href="#ref-${{tok}}" data-cite="ref-${{tok}}">[${{tok}}]</a>`;
      }}).join(' ');
    }}

    function renderStats() {{
      const y = state.year;
      let cG = 0, cM = 0, cR = 0, pG = 0, pR = 0, total = 0;
      for (const item of RESOLVED) {{
        const cCell = item.collision[y];
        const pCell = item.preimage[y];
        if (!cCell) continue;
        total++;
        if (cCell.status === 'g') cG++;
        else if (cCell.status === 'r') cR++;
        else cM++;
        if (pCell && pCell.status === 'r') pR++;
        else pG++;
      }}
      const el = document.getElementById('year-stats');
      el.innerHTML =
        `<span><strong>${{total}}</strong> primitives designed by ${{y}}:</span>` +
        `<span class="stat-chip pill-r">Fig. 1 broken: ${{cR}}</span>` +
        `<span class="stat-chip pill-y">Maybe: ${{cM}}</span>` +
        `<span class="stat-chip pill-g">Safe: ${{cG}}</span>` +
        `<span class="stat-chip pill-g">Fig. 2 safe: ${{pG}}/${{total}}</span>`;
    }}

    function renderInspector(hashId) {{
      const box = document.getElementById('inspector');
      const item = RESOLVED.find(x => x.h.id === hashId);
      if (!item) {{
        box.innerHTML = '<div class="inspector-hint">Click any primitive or colored cell above to inspect its attack timeline, complexity, and citations.</div>';
        return;
      }}
      const h = item.h;
      const c = h.collision;
      const p = h.preimage;
      const parent = h.derived_from ? BY_ID[h.derived_from] : null;
      const linInfo = parent ? ` &middot; Derived from <strong>${{esc(parent.name)}}</strong>` : (LINEAGE_SET.has(h.id) ? ' &middot; <strong>Salsa20 → BLAKE3 lineage root</strong>' : '');
      const kindLabel = h.kind === 'cipher' ? 'Symmetric cipher' : 'Hash function';
      const fig1Heading = h.kind === 'cipher' ? 'Distinguisher / Birthday / Bias' : 'Collision Resistance';
      const fig2Heading = h.kind === 'cipher' ? 'Single-Key Recovery Resistance' : '(Second-)Pre-image Resistance';
      const yrDisp = h.display_year || h.year;
      const bitsDisp = h.bits_label || `${{h.bits}}-bit output`;
      const renderBlockBadge = (ev) => {{
        if (h.kind === 'cipher' || !ev || !ev.blocks || ev.blocks === 'birthday') return '';
        if (ev.blocks === '1') {{
          const lbl = ev.single_call ? '1B*' : '1B';
          const tip = ev.single_call ? 'Cryptanalytic attack inside 1 single padded compression call (<56 bytes)' : 'Cryptanalytic single-block attack (1 message block)';
          return ` <span class="sb-tag" title="${{tip}}">${{lbl}}</span>`;
        }}
        return ' <span class="mb-tag" title="Cryptanalytic multi-block attack (requires >= 2 message blocks)">MB</span>';
      }};
      const renderEvList = (evs) => evs.map(ev =>
        `<li><strong>${{ev.year}}</strong> <span class="pill pill-${{ev.status}}">${{esc(STATUS_WORD[ev.status])}}</span>${{renderBlockBadge(ev)}} — ${{esc(ev.summary)}} ${{refLinks(ev.refs)}}</li>`
      ).join('');

      box.innerHTML = `
        <div class="insp-head">
          <div class="insp-title">${{esc(h.name)}} ${{h.kind === 'cipher' ? '<span class="kind-badge kind-cipher">cipher</span>' : ''}} ${{refLinks(h.design_refs)}}</div>
          <div class="insp-meta">${{kindLabel}} &middot; Designed ${{esc(yrDisp)}} &middot; ${{esc(bitsDisp)}} &middot; ${{h.cpb === null ? '?' : h.cpb}} cpb${{linInfo}}</div>
        </div>
        <div class="insp-cols">
          <div class="insp-box">
            <h4>${{fig1Heading}} <span class="pill pill-${{c.safe}}">${{esc(STATUS_WORD[c.safe])}}</span></h4>
            <div>Best known: <strong>comp ${{fmtComp(c.comp)}}</strong>, <strong>mem ${{fmtComp(c.mem)}}</strong> ${{refLinks(c.refs)}}</div>
            <ul class="insp-events">${{renderEvList(c.events)}}</ul>
          </div>
          <div class="insp-box">
            <h4>${{fig2Heading}} <span class="pill pill-${{p.safe}}">${{esc(STATUS_WORD[p.safe])}}</span></h4>
            <div>Best known: <strong>comp ${{fmtComp(p.comp)}}</strong>, <strong>mem ${{fmtComp(p.mem)}}</strong> ${{refLinks(p.refs)}}</div>
            <ul class="insp-events">${{renderEvList(p.events)}}</ul>
          </div>
        </div>
      `;
    }}

    function renderTimeline() {{
      const mount = document.getElementById('timeline-mount');
      const visible = RESOLVED.filter(matchesFilter);
      const yrHeaders = YEARS.map(y => {{
        const major = (y === T_START || y % 5 === 0 || y === T_END) ? 'yr-major' : '';
        const sel = (state.year < T_END && y === state.year) ? 'yr-selected' : '';
        const lbl = (y === T_START) ? `'${{String(y).slice(2)}}` : String(y).slice(2);
        return `<th class="yr-hdr ${{major}} ${{sel}}" data-year="${{y}}" title="Set snapshot year to ${{y}}">${{lbl}}</th>`;
      }}).join('');

      function renderRow(item) {{
        const h = item.h;
        const selClass = state.selectedId === h.id ? 'selected-row' : '';
        const linClass = LINEAGE_SET.has(h.id) ? 'lineage-row' : '';
        const parent = h.derived_from ? BY_ID[h.derived_from] : null;
        const linSub = parent
          ? `<span class="derived-tag">(${{esc(parent.name)}})</span>`
          : '';
        const modeEvents = (state.mode === 'preimage'
          ? (h.preimage.events || [])
          : (h.collision.events || [])).filter(e => e.year <= state.year);
        let sbTag = '';
        if (state.mode !== 'compare' && h.kind !== 'cipher') {{
          const redEvs = modeEvents.filter(e => e.status === 'r' && e.blocks);
          const atkEvs = redEvs.length ? redEvs : modeEvents.filter(e => e.status === 'y' && e.blocks);
          const sbEv = atkEvs.find(e => e.blocks === '1');
          const mbEv = atkEvs.find(e => e.blocks === 'multi');
          if (sbEv) {{
            sbTag = `<span class="sb-tag" title="${{sbEv.single_call ? 'Single-block attack fitting inside 1 single padded compression call (<56 bytes)' : 'Single-block attack (1 message block)'}}">${{sbEv.single_call ? '1B*' : '1B'}}</span>`;
          }} else if (mbEv) {{
            sbTag = `<span class="mb-tag" title="Multi-block only (requires >= 2 message blocks)">MB</span>`;
          }}
        }}
        const bitsTxt = h.bits_label || h.bits;
        let cellsHtml = '';
        if (state.mode === 'compare') {{
          cellsHtml = YEARS.map((y, idx) => {{
            const c = item.collision[y];
            const p = item.preimage[y];
            const prevY = idx > 0 ? YEARS[idx - 1] : null;
            const nextY = idx + 1 < YEARS.length ? YEARS[idx + 1] : null;
            const prevC = prevY ? item.collision[prevY] : null;
            const prevP = prevY ? item.preimage[prevY] : null;
            const after = y > state.year ? 'after-cursor' : '';
            const at = (state.year < T_END && y === state.year) ? 'at-cursor' : '';
            const tick = (y % 5 === 0) ? 'yr-tick' : '';
            const emptyCls = (!c && !p) ? 'cmp-empty' : '';
            const cCls = c ? 'cmp-st-' + c.status : 'cmp-st-empty';
            const pCls = p ? 'cmp-st-' + p.status : 'cmp-st-empty';
            const cCapL = c && !prevC ? 'cmp-cap-l' : '';
            const pCapL = p && !prevP ? 'cmp-cap-l' : '';
            const cCapR = c && (!nextY || !item.collision[nextY]) ? 'cmp-cap-r' : '';
            const pCapR = p && (!nextY || !item.preimage[nextY]) ? 'cmp-cap-r' : '';
            const hasData = Boolean(c || p);
            const popAttr = hasData ? ' data-pop-cell="1"' : '';
            return `<td class="tl-cell cmp-cell ${{emptyCls}} ${{tick}} ${{after}} ${{at}}" data-id="${{esc(h.id)}}" data-year="${{y}}"${{popAttr}}><div class="cmp-stack"><div class="cmp-top ${{cCls}} ${{cCapL}} ${{cCapR}}"></div><div class="cmp-bot ${{pCls}} ${{pCapL}} ${{pCapR}}"></div></div></td>`;
          }}).join('');
        }} else {{
          const map = state.mode === 'preimage' ? item.preimage : item.collision;
          cellsHtml = YEARS.map((y, idx) => {{
            const cell = map[y];
            const prevY = idx > 0 ? YEARS[idx - 1] : null;
            const prevCell = prevY ? map[prevY] : null;
            const after = y > state.year ? 'after-cursor' : '';
            const at = (state.year < T_END && y === state.year) ? 'at-cursor' : '';
            const tick = (y % 5 === 0) ? 'yr-tick' : '';
            if (!cell) {{
              return `<td class="tl-cell st-empty ${{tick}} ${{after}} ${{at}}" data-id="${{esc(h.id)}}" data-year="${{y}}"></td>`;
            }}
            const ev = cell.event;
            const isTrans = prevCell && prevCell.status !== cell.status ? 'is-trans' : '';
            const isSb = (ev && ev.single_block && ev.status === 'r') ? 'is-sb' : '';
            let badge = '';
            if (ev && ev.refs && ev.refs.length) {{
              const first = ev.refs[0];
              const lbl = first.startsWith('note:') ? (NOTE_SYM[first.slice(5)] || '*') : first;
              badge = `<button type="button" class="tl-ev-dot" data-pop-event="1" data-id="${{esc(h.id)}}" data-year="${{y}}" data-kind="${{state.mode}}" aria-label="${{esc(h.name)}} ${{y}} citation [${{esc(lbl)}}]">${{esc(lbl)}}</button>`;
            }} else if (cell.status === 'r' && (!prevCell || prevCell.status !== 'r')) {{
              badge = `<span class="tl-cue">×</span>`;
            }}
            return `<td class="tl-cell st-${{cell.status}} ${{tick}} ${{isTrans}} ${{isSb}} ${{after}} ${{at}}" data-id="${{esc(h.id)}}" data-year="${{y}}" data-pop-cell="1">${{badge}}</td>`;
          }}).join('');
        }}
        return `<tr class="tl-row ${{selClass}} ${{linClass}}" data-id="${{esc(h.id)}}">` +
          `<td class="row-name" data-id="${{esc(h.id)}}">${{esc(h.name)}}${{sbTag}}${{linSub}}</td>` +
          `<td class="row-bits">${{esc(bitsTxt)}}</td>` +
          `<td class="row-cpb">${{h.cpb === null ? '–' : h.cpb}}</td>` +
          cellsHtml +
          `</tr>`;
      }}

      // Group structurally into Symmetric Ciphers vs Hash Functions, each labeled with its own security property
      const ciphers = visible.filter(it => it.h.kind === 'cipher');
      const hashes = visible.filter(it => it.h.kind !== 'cipher');
      const colSpanAll = YEARS.length + 3;
      const cipherProp = state.mode === 'preimage'
        ? 'Key Recovery'
        : (state.mode === 'compare' ? 'Upper: Distinguishers · Lower: Key Recovery' : 'Distinguishers & Birthday');
      const hashProp = state.mode === 'preimage'
        ? 'Pre-images'
        : (state.mode === 'compare' ? 'Upper: Collisions · Lower: Pre-images' : 'Collisions');
      let rowsHtml = '';
      if (ciphers.length) {{
        rowsHtml += `<tr class="tl-group-row"><td colspan="${{colSpanAll}}"><span class="tl-group-label" style="position:relative;z-index:3;background:#ffffff;padding-right:6px;">Symmetric Ciphers (${{ciphers.length}}) — ${{cipherProp}}</span></td></tr>` + ciphers.map(renderRow).join('');
      }}
      if (hashes.length) {{
        rowsHtml += `<tr class="tl-group-row"><td colspan="${{colSpanAll}}"><span class="tl-group-label" style="position:relative;z-index:3;background:#ffffff;padding-right:6px;">Hash Functions (${{hashes.length}}) — ${{hashProp}}</span></td></tr>` + hashes.map(renderRow).join('');
      }}

      const subNote = state.mode === 'compare'
        ? '<div style="padding:0.45rem 0.85rem;font-size:0.76rem;color:#57534e;background:#fcfcfb;border-bottom:1px solid #e5e5e0;">Hover any cell to see why each bar is that color (click to pin). Equal-height paired bars: each group banner names its own upper (Fig. 1) and lower (Fig. 2) security property.</div>'
        : '<div style="padding:0.4rem 0.85rem;font-size:0.75rem;color:#57534e;background:#fcfcfb;border-bottom:1px solid #e5e5e0;">Hover any colored cell to see why it is that color (click to pin &amp; open sources). Dotted elbow lines trace each descendant’s birth back to its ancestor (indigo = <strong>Salsa20 → BLAKE3</strong> ARX lineage).</div>';

      const tblCls = state.mode === 'compare' ? 'tl-table compare-mode' : 'tl-table';
      mount.innerHTML = subNote +
        `<div class="tl-canvas" id="tl-canvas">` +
        `<table class="${{tblCls}}"><thead><tr>` +
        `<th class="col-hash">Primitive</th><th class="col-bits">Bits</th><th class="col-cpb">cpb</th>${{yrHeaders}}` +
        `</tr></thead><tbody>${{rowsHtml || `<tr><td colspan="${{colSpanAll}}" style="padding:1rem;text-align:center;color:#78716c;">No primitives match the current filter.</td></tr>`}}</tbody></table>` +
        `<svg class="lineage-svg" id="lineage-svg" aria-hidden="true"></svg>` +
        `</div>`;

      renderStats();
      drawAncestorLines();
    }}

    function drawAncestorLines() {{
      const canvas = document.getElementById('tl-canvas');
      const svg = document.getElementById('lineage-svg');
      if (!canvas || !svg) return;
      const cRect = canvas.getBoundingClientRect();
      if (!cRect.width || !cRect.height) return;
      svg.setAttribute('viewBox', `0 0 ${{cRect.width}} ${{cRect.height}}`);
      svg.setAttribute('width', cRect.width);
      svg.setAttribute('height', cRect.height);

      const parts = [];
      // Track coincident ancestor birth years (non-chain siblings like MD4 & RIPEMD in 1990) to offset cleanly
      const seenAncYear = Object.create(null);
      for (const h of DATA.hashes) {{
        if (!h.derived_from) continue;
        const anc = BY_ID[h.derived_from];
        if (!anc) continue;
        const dCell = canvas.querySelector(`tr[data-id="${{h.id}}"] td[data-year="${{h.year}}"]`);
        const aCell = canvas.querySelector(`tr[data-id="${{anc.id}}"] td[data-year="${{anc.year}}"]`);
        if (!dCell || !aCell) continue;

        const dr = dCell.getBoundingClientRect();
        const ar = aCell.getBoundingClientRect();
        const isArx = LINEAGE_SET.has(h.id) && LINEAGE_SET.has(anc.id);
        const cls = isArx ? 'anc-arx' : '';

        // Snap directly to left birth edge of ancestor's birth column; offset only *distinct* same-section sibling ancestors (e.g. MD4 & RIPEMD in 1990), while children of the same ancestor (e.g. DES -> 3DES & DES -> Rabin) share one clean vertical trunk!
        let xShift = 0;
        if (!isArx) {{
          const k = `${{anc.kind || 'hash'}}:${{anc.year}}`;
          if (!seenAncYear[k]) seenAncYear[k] = [];
          let idx = seenAncYear[k].indexOf(anc.id);
          if (idx === -1) {{
            idx = seenAncYear[k].length;
            seenAncYear[k].push(anc.id);
          }}
          if (idx > 0) xShift = -Math.max(9, ar.width * 0.62) * idx;
        }}
        const ancEdgeX = ar.left - cRect.left;
        const turnX = ancEdgeX + xShift;
        const startX = dr.left - cRect.left;
        const startY = dr.top + dr.height / 2 - cRect.top;
        const ancMidY = ar.top + ar.height / 2 - cRect.top;

        let dPath = '';
        if (anc.year < h.year) {{
          const r = Math.min(4.5, Math.max(1.5, (startX - turnX) * 0.35), Math.abs(startY - ancMidY) * 0.35);
          dPath = `M ${{startX.toFixed(1)}} ${{startY.toFixed(1)}} H ${{(turnX + r).toFixed(1)}} Q ${{turnX.toFixed(1)}} ${{startY.toFixed(1)}} ${{turnX.toFixed(1)}} ${{(startY - r).toFixed(1)}} V ${{ancMidY.toFixed(1)}}`;
          if (xShift !== 0) dPath += ` H ${{ancEdgeX.toFixed(1)}}`;
        }} else {{
          dPath = `M ${{turnX.toFixed(1)}} ${{startY.toFixed(1)}} V ${{ancMidY.toFixed(1)}}`;
        }}
        parts.push(`<path class="anc-path ${{cls}}" d="${{dPath}}" />`);
        parts.push(`<circle class="anc-dot ${{cls}}" cx="${{ancEdgeX.toFixed(1)}}" cy="${{ancMidY.toFixed(1)}}" r="${{isArx ? 2.4 : 1.9}}" />`);
      }}
      svg.innerHTML = parts.join('');
    }}

    // Bind timeline controls
    document.querySelectorAll('.seg-btn').forEach(btn => {{
      btn.addEventListener('click', () => {{
        document.querySelectorAll('.seg-btn').forEach(b => {{ b.classList.remove('active'); b.setAttribute('aria-selected', 'false'); }});
        btn.classList.add('active');
        btn.setAttribute('aria-selected', 'true');
        state.mode = btn.dataset.mode;
        renderTimeline();
      }});
    }});

    document.querySelectorAll('.chip').forEach(chip => {{
      chip.addEventListener('click', () => {{
        document.querySelectorAll('.chip').forEach(c => c.classList.remove('active'));
        chip.classList.add('active');
        state.filter = chip.dataset.filter;
        renderTimeline();
      }});
    }});

    document.getElementById('tl-search').addEventListener('input', e => {{
      state.search = e.target.value.trim().toLowerCase();
      renderTimeline();
    }});

    const slider = document.getElementById('year-slider');
    const readout = document.getElementById('year-readout');
    const playBtn = document.getElementById('year-play');

    function setYear(y) {{
      state.year = Math.max(T_START, Math.min(T_END, Number(y)));
      slider.value = state.year;
      readout.textContent = state.year;
      renderTimeline();
    }}

    slider.addEventListener('input', e => setYear(e.target.value));

    function stopPlay() {{
      if (state.playTimer) {{
        clearInterval(state.playTimer);
        state.playTimer = null;
        playBtn.textContent = '▶ Play';
      }}
    }}

    playBtn.addEventListener('click', () => {{
      if (state.playTimer) {{ stopPlay(); return; }}
      if (state.year >= T_END) setYear(T_START);
      playBtn.textContent = '⏸ Pause';
      state.playTimer = setInterval(() => {{
        if (state.year >= T_END) {{ stopPlay(); return; }}
        setYear(state.year + 1);
      }}, 350);
    }});

    document.querySelectorAll('.lin-node').forEach(btn => {{
      btn.addEventListener('click', () => {{
        const id = btn.dataset.linId;
        state.selectedId = id;
        document.querySelectorAll('.lin-node').forEach(b => b.classList.toggle('active', b.dataset.linId === id));
        renderTimeline();
        renderInspector(id);
      }});
    }});

    document.getElementById('timeline-mount').addEventListener('click', e => {{
      const evBtn = e.target.closest('button.tl-ev-dot');
      if (evBtn) {{
        e.stopPropagation();
        const td = evBtn.closest('td.tl-cell');
        state.selectedId = evBtn.dataset.id;
        document.querySelectorAll('.tl-table tr.selected').forEach(r => r.classList.remove('selected'));
        const tr = evBtn.closest('tr');
        if (tr) tr.classList.add('selected');
        renderInspector(state.selectedId);
        if (td) setCrosshair(td);
        openPopoverForEvent(evBtn, true);
        return;
      }}
      const hdr = e.target.closest('th.yr-hdr');
      if (hdr) {{ stopPlay(); setYear(hdr.dataset.year); return; }}
      const cellTd = e.target.closest('td.tl-cell');
      if (cellTd) {{
        e.stopPropagation();
        state.selectedId = cellTd.dataset.id;
        document.querySelectorAll('.tl-table tr.selected').forEach(r => r.classList.remove('selected'));
        const tr = cellTd.closest('tr');
        if (tr) tr.classList.add('selected');
        renderInspector(state.selectedId);
        if (cellTd.dataset.popCell === '1') {{
          if (popPinned && popAnchor === cellTd) {{ closePopover(); }}
          else {{ setCrosshair(cellTd); openPopoverForCell(cellTd, true); }}
        }} else {{
          if (popPinned) closePopover();
          setCrosshair(cellTd);
        }}
        return;
      }}
      const target = e.target.closest('[data-id]');
      if (target) {{
        state.selectedId = target.dataset.id;
        renderTimeline();
        renderInspector(state.selectedId);
      }}
    }});

    // Floating Citation & Context Popover (hover + click on timeline icons & inline .cite badges)
    const popover = document.createElement('div');
    popover.id = 'cite-popover';
    popover.className = 'cite-popover';
    popover.setAttribute('role', 'dialog');
    popover.setAttribute('aria-label', 'Citation and context');
    document.body.appendChild(popover);

    let popPinned = false;
    let popAnchor = null;
    let popHideTimer = null;

    // Reverse index: token -> list of primitive/year contexts where it appears
    const CITE_CONTEXTS = Object.create(null);
    function addCiteCtx(tok, label) {{
      if (!CITE_CONTEXTS[tok]) CITE_CONTEXTS[tok] = [];
      if (!CITE_CONTEXTS[tok].includes(label)) CITE_CONTEXTS[tok].push(label);
    }}
    for (const h of DATA.hashes) {{
      for (const tok of (h.design_refs || [])) addCiteCtx(tok, `${{h.name}} (${{h.year}} design)`);
      for (const kind of ['collision', 'preimage']) {{
        const kLbl = kind === 'collision' ? 'collision/stream' : 'pre-image/key';
        for (const ev of (h[kind].events || [])) {{
          for (const tok of (ev.refs || [])) addCiteCtx(tok, `${{h.name}} (${{ev.year}}, ${{kLbl}})`);
        }}
      }}
    }}

    function cancelPopHide() {{
      if (popHideTimer) {{ clearTimeout(popHideTimer); popHideTimer = null; }}
    }}

    function schedulePopHide() {{
      if (popPinned) return;
      cancelPopHide();
      popHideTimer = setTimeout(() => {{
        popover.classList.remove('open', 'pinned');
        popAnchor = null;
      }}, 200);
    }}

    function closePopover() {{
      cancelPopHide();
      popPinned = false;
      popAnchor = null;
      popover.classList.remove('open', 'pinned');
      clearCrosshair();
    }}

    let activeColYear = null;
    let activeRowId = null;
    let activeCellEl = null;

    function clearCrosshair() {{
      if (activeColYear !== null) {{
        document.querySelectorAll('.tl-table .col-hover').forEach(el => el.classList.remove('col-hover'));
        activeColYear = null;
      }}
      if (activeRowId !== null) {{
        document.querySelectorAll('.tl-table tr.row-hover').forEach(el => el.classList.remove('row-hover'));
        activeRowId = null;
      }}
      if (activeCellEl) {{
        activeCellEl.classList.remove('cell-active');
        activeCellEl = null;
      }}
    }}

    function setCrosshair(td) {{
      if (!td) {{ clearCrosshair(); return; }}
      const yr = td.dataset.year;
      const id = td.dataset.id;
      if (activeColYear !== yr) {{
        document.querySelectorAll('.tl-table .col-hover').forEach(el => el.classList.remove('col-hover'));
        if (yr) {{
          document.querySelectorAll(`.tl-table [data-year="${{yr}}"]`).forEach(el => el.classList.add('col-hover'));
        }}
        activeColYear = yr;
      }}
      if (activeRowId !== id) {{
        document.querySelectorAll('.tl-table tr.row-hover').forEach(el => el.classList.remove('row-hover'));
        if (id) {{
          const tr = document.querySelector(`.tl-table tr[data-id="${{id}}"]`);
          if (tr) tr.classList.add('row-hover');
        }}
        activeRowId = id;
      }}
      if (activeCellEl !== td) {{
        if (activeCellEl) activeCellEl.classList.remove('cell-active');
        td.classList.add('cell-active');
        activeCellEl = td;
      }}
    }}

    // Collapse Contents disclosure by default on mobile/tablet so article starts above the fold
    (function() {{
      const tocDetails = document.getElementById('toc-details');
      if (tocDetails && window.innerWidth <= 980) tocDetails.open = false;
      if (tocDetails) {{
        tocDetails.addEventListener('click', e => {{
          if (window.innerWidth <= 980 && e.target.closest('a.toc-link')) tocDetails.open = false;
        }});
      }}
    }})();

    function positionPopover(anchor) {{
      popover.classList.add('open');
      if (window.innerWidth <= 720) {{
        // Mobile bottom-sheet handled cleanly via CSS @media (max-width: 720px)
        popover.style.left = '';
        popover.style.top = '';
        return;
      }}
      const rect = anchor.getBoundingClientRect();
      popover.style.left = '-9999px';
      popover.style.top = '-9999px';
      const pw = popover.offsetWidth;
      const ph = popover.offsetHeight;
      const vw = window.innerWidth;
      const vh = window.innerHeight;
      const pad = 12;
      let minLeft = pad;
      let maxRight = vw - pad;
      let theadFloor = pad;
      const tlCard = anchor.closest('#timeline-mount');
      if (tlCard) {{
        const cr = tlCard.getBoundingClientRect();
        minLeft = Math.max(pad, cr.left + 8);
        maxRight = Math.min(vw - pad, cr.right - 8);
        const thead = tlCard.querySelector('.tl-table thead');
        if (thead) theadFloor = Math.max(pad, thead.getBoundingClientRect().bottom + 6);
      }}

      let left = rect.left + rect.width / 2 - pw / 2;
      let top = rect.bottom + 10;

      if (top + ph <= vh - pad) {{
        // Fits cleanly below the cell without covering the year header
        left = Math.max(minLeft, Math.min(maxRight - pw, left));
      }} else if (rect.top - ph - 10 >= theadFloor) {{
        // Fits above the cell WITHOUT covering the sticky year header band
        top = rect.top - ph - 10;
        left = Math.max(minLeft, Math.min(maxRight - pw, left));
      }} else {{
        // Place beside the hovered cell (left or right of the active column) so year header + vertical guide stay unobstructed!
        if (rect.left - pw - 14 >= minLeft) {{
          left = rect.left - pw - 14;
        }} else if (rect.right + 14 + pw <= maxRight) {{
          left = rect.right + 14;
        }} else {{
          left = Math.max(minLeft, Math.min(maxRight - pw, left));
        }}
        top = Math.max(theadFloor, Math.min(vh - ph - pad, rect.top - 16));
      }}
      popover.style.left = `${{Math.round(left)}}px`;
      popover.style.top = `${{Math.round(top)}}px`;
    }}

    function renderRefCard(tok) {{
      if (tok.startsWith('note:')) {{
        const nid = tok.slice(5);
        const note = DATA.notes[nid];
        if (!note) return '';
        return `
          <div class="pop-ref-item pop-note-item">
            <div class="pop-ref-label"><strong>[${{esc(note.symbol)}}] ${{esc(note.label)}}:</strong> ${{esc(note.text)}}</div>
            <div class="pop-ref-links">
              <a href="#note-${{esc(nid)}}" class="pop-jump">Jump to Notes ↓</a>
            </div>
          </div>`;
      }}
      const r = DATA.references[tok];
      if (!r) return '';
      const ext = r.url
        ? `<a href="${{esc(r.url)}}" target="_blank" rel="noopener">Open source ↗</a>`
        : '';
      return `
        <div class="pop-ref-item">
          <div class="pop-ref-label"><strong>[${{esc(tok)}}]</strong> ${{esc(r.label)}}</div>
          <div class="pop-ref-links">
            ${{ext}}
            <a href="#ref-${{esc(tok)}}" class="pop-jump">Jump to References ↓</a>
          </div>
        </div>`;
    }}

    function showPopover(anchor, htmlBody, pin) {{
      cancelPopHide();
      if (pin) popPinned = true;
      popAnchor = anchor;
      popover.innerHTML = htmlBody;
      popover.classList.toggle('pinned', popPinned);
      positionPopover(anchor);
    }}

    function openPopoverForCell(td, pin) {{
      const id = td.dataset.id;
      const yr = Number(td.dataset.year);
      const item = RESOLVED_BY_ID[id];
      if (!item) return;
      const h = item.h;

      if (state.mode === 'compare') {{
        const cCell = item.collision[yr];
        const pCell = item.preimage[yr];
        if (!cCell && !pCell) return;
        const cLabel = h.kind === 'cipher' ? 'Distinguisher / birthday' : 'Collisions';
        const pLabel = h.kind === 'cipher' ? 'Single-key recovery' : '(Second-)pre-images';
        const parts = [];
        const refToks = [];
        if (cCell) {{
          const ev = cCell.event || cCell.latestEvent;
          const since = cCell.sinceEvent;
          const when = since ? (since.year === yr ? `in ${{yr}}` : `since ${{since.year}}`) : '';
          parts.push(
            `<p class="pop-context"><span class="pill pill-${{cCell.status}}">${{esc(STATUS_WORD[cCell.status])}}</span> <strong>${{esc(cLabel)}}</strong> ${{when ? `(${{when}})` : ''}}: ${{fmtRich(ev ? ev.summary : '')}}</p>`
          );
          if (ev && ev.refs) for (const r of ev.refs) if (!refToks.includes(r)) refToks.push(r);
        }}
        if (pCell) {{
          const ev = pCell.event || pCell.latestEvent;
          const since = pCell.sinceEvent;
          const when = since ? (since.year === yr ? `in ${{yr}}` : `since ${{since.year}}`) : '';
          parts.push(
            `<p class="pop-context"><span class="pill pill-${{pCell.status}}">${{esc(STATUS_WORD[pCell.status])}}</span> <strong>${{esc(pLabel)}}</strong> ${{when ? `(${{when}})` : ''}}: ${{fmtRich(ev ? ev.summary : '')}}</p>`
          );
          if (ev && ev.refs) for (const r of ev.refs) if (!refToks.includes(r)) refToks.push(r);
        }}
        const cards = refToks.map(renderRefCard).join('');
        const body = `
          <div class="pop-head">
            <div class="pop-title"><span>${{esc(h.name)}} &middot; ${{yr}}</span></div>
            <button type="button" class="pop-close" aria-label="Close pop-up">&times;</button>
          </div>
          ${{parts.join('')}}
          <div class="pop-refs">${{cards}}</div>
          <div class="pop-foot">
            <span>${{pin ? 'Pinned — Esc or click outside to close' : 'Click cell to pin pop-up'}}</span>
          </div>`;
        showPopover(td, body, pin);
        return;
      }}

      const kind = state.mode === 'preimage' ? 'preimage' : 'collision';
      const cell = item[kind][yr];
      if (!cell) return;
      const ev = cell.event || cell.latestEvent;
      const since = cell.sinceEvent || ev;
      if (!ev) return;

      const kindTitle = kind === 'preimage'
        ? (h.kind === 'cipher' ? 'Single-key recovery' : '(Second-)pre-image')
        : (h.kind === 'cipher' ? 'Distinguisher / birthday' : 'Collision');
      let whyLabel = '';
      if (cell.event && since && since.year === yr) {{
        whyLabel = `${{kindTitle}} (${{yr}})`;
      }} else if (cell.event && since && since.year < yr) {{
        whyLabel = `${{kindTitle}} (status since ${{since.year}}; milestone in ${{yr}})`;
      }} else if (since && ev.year !== since.year) {{
        whyLabel = `Why this color (since ${{since.year}}; updated ${{ev.year}})`;
      }} else if (since) {{
        whyLabel = `Why this color (since ${{since.year}})`;
      }} else {{
        whyLabel = kindTitle;
      }}

      const refSet = [];
      for (const r of (ev.refs || [])) if (!refSet.includes(r)) refSet.push(r);
      if (since && since !== ev) {{
        for (const r of (since.refs || [])) if (!refSet.includes(r)) refSet.push(r);
      }}
      const cards = refSet.map(renderRefCard).join('');
      const sbEv = cell.event && cell.event.single_block ? cell.event : (ev.single_block ? ev : null);
      const sbBadge = sbEv
        ? `<span class="sb-tag">${{sbEv.single_call ? '1B* · 1 compression call' : '1B · 1 message block'}}</span>`
        : '';
      const sinceExtra = (since && since !== ev && !cell.event)
        ? `<p class="pop-context" style="margin-top:0.35rem;font-size:0.74rem;color:#57534e;"><strong>First turned ${{esc(STATUS_WORD[cell.status])}} in ${{since.year}}:</strong> ${{fmtRich(since.summary)}}</p>`
        : '';
      const body = `
        <div class="pop-head">
          <div class="pop-title">
            <span>${{esc(h.name)}} &middot; ${{yr}}</span>
            <span class="pill pill-${{cell.status}}">${{esc(STATUS_WORD[cell.status])}}</span>
            ${{sbBadge}}
          </div>
          <button type="button" class="pop-close" aria-label="Close pop-up">&times;</button>
        </div>
        <p class="pop-context"><strong>${{esc(whyLabel)}}:</strong> ${{fmtRich(ev.summary)}}</p>
        ${{sinceExtra}}
        <div class="pop-refs">${{cards}}</div>
        <div class="pop-foot">
          <span>${{pin ? 'Pinned — Esc or click outside to close' : 'Click cell to pin pop-up'}}</span>
        </div>`;
      showPopover(td, body, pin);
    }}

    function openPopoverForEvent(btn, pin) {{
      const td = btn.closest('td[data-pop-cell="1"]');
      if (td) {{ openPopoverForCell(td, pin); return; }}
    }}

    function openPopoverForCite(link, pin) {{
      const raw = link.dataset.cite || (link.getAttribute('href') || '').slice(1);
      if (!raw) return;
      let tok = null;
      let header = '';
      if (raw.startsWith('note-')) {{
        const nid = raw.slice(5);
        tok = 'note:' + nid;
        const note = DATA.notes[nid];
        header = note ? `Note [${{esc(note.symbol)}}] &middot; ${{esc(note.label)}}` : 'Note';
      }} else if (raw.startsWith('ref-')) {{
        tok = raw.slice(4);
        header = `Citation [${{esc(tok)}}]`;
      }}
      if (!tok) return;
      const card = renderRefCard(tok);
      if (!card) return;
      const ctxs = (CITE_CONTEXTS[tok] || []).slice(0, 5);
      const ctxHtml = ctxs.length
        ? `<div class="pop-cited-in"><strong>Referenced in timeline:</strong> ${{esc(ctxs.join(' · '))}}</div>`
        : '';
      const body = `
        <div class="pop-head">
          <div class="pop-title">${{header}}</div>
          <button type="button" class="pop-close" aria-label="Close pop-up">&times;</button>
        </div>
        <div class="pop-refs">${{card}}</div>
        ${{ctxHtml}}
        <div class="pop-foot">
          <span>${{pin ? 'Pinned — Esc or click outside to close' : 'Click badge to pin pop-up'}}</span>
        </div>`;
      showPopover(link, body, pin);
    }}

    // Strip redundant browser tooltips from .cite badges so custom pop-up is clean
    document.querySelectorAll('a.cite[title]').forEach(a => a.removeAttribute('title'));

    document.addEventListener('mouseover', e => {{
      if (popPinned) return;
      const anyCell = e.target.closest('td.tl-cell');
      if (anyCell) setCrosshair(anyCell);
      const evBtn = e.target.closest('button.tl-ev-dot');
      if (evBtn) {{ openPopoverForEvent(evBtn, false); return; }}
      const cellTd = e.target.closest('td[data-pop-cell="1"]');
      if (cellTd) {{ openPopoverForCell(cellTd, false); return; }}
      if (anyCell) {{ schedulePopHide(); return; }}
      const cite = e.target.closest('a.cite');
      if (cite && !popover.contains(cite)) {{ clearCrosshair(); openPopoverForCite(cite, false); return; }}
    }});

    document.addEventListener('mouseout', e => {{
      if (popPinned) return;
      const fromCell = e.target.closest('td.tl-cell');
      if (fromCell) {{
        const to = e.relatedTarget;
        if (to && (popover.contains(to) || to.closest && to.closest('td.tl-cell'))) return;
        clearCrosshair();
        schedulePopHide();
        return;
      }}
      const from = e.target.closest('button.tl-ev-dot, a.cite');
      if (from) {{
        const to = e.relatedTarget;
        if (to && (popover.contains(to) || from.contains(to))) return;
        schedulePopHide();
      }}
    }});

    document.addEventListener('touchstart', e => {{
      const anyCell = e.target.closest('td.tl-cell');
      if (anyCell) setCrosshair(anyCell);
    }}, {{ passive: true }});

    document.addEventListener('focusin', e => {{
      if (popPinned) return;
      const evBtn = e.target.closest('button.tl-ev-dot');
      if (evBtn) {{ setCrosshair(evBtn.closest('td.tl-cell')); openPopoverForEvent(evBtn, false); return; }}
      const cite = e.target.closest('a.cite');
      if (cite && !popover.contains(cite)) {{ openPopoverForCite(cite, false); return; }}
    }});

    popover.addEventListener('mouseenter', cancelPopHide);
    popover.addEventListener('mouseleave', () => {{
      if (!popPinned) clearCrosshair();
      schedulePopHide();
    }});

    popover.addEventListener('click', e => {{
      if (e.target.closest('.pop-close')) {{ closePopover(); return; }}
      const jump = e.target.closest('a.pop-jump');
      if (jump) {{
        closePopover();
        const target = document.getElementById(jump.getAttribute('href').slice(1));
        if (target) {{
          target.classList.remove('target-flash');
          void target.offsetWidth;
          target.classList.add('target-flash');
        }}
      }}
    }});

    document.addEventListener('click', e => {{
      if (popover.contains(e.target)) return;
      const cite = e.target.closest('a.cite');
      if (cite) {{
        e.preventDefault();
        if (popPinned && popAnchor === cite) {{ closePopover(); }}
        else {{ clearCrosshair(); openPopoverForCite(cite, true); }}
        return;
      }}
      const evBtn = e.target.closest('button.tl-ev-dot');
      if (evBtn) {{
        const td = evBtn.closest('td.tl-cell');
        if (td) setCrosshair(td);
        return;
      }}
      const cellTd = e.target.closest('td[data-pop-cell="1"]');
      if (cellTd) {{
        if (popPinned && popAnchor === cellTd) {{ closePopover(); }}
        else {{ setCrosshair(cellTd); openPopoverForCell(cellTd, true); }}
        return;
      }}
      const emptyCell = e.target.closest('td.tl-cell');
      if (emptyCell) {{
        if (popPinned) closePopover();
        setCrosshair(emptyCell);
        return;
      }}
      if (popPinned) {{
        closePopover();
      }} else {{
        clearCrosshair();
      }}
    }});

    document.addEventListener('keydown', e => {{
      if (e.key === 'Escape') closePopover();
    }});

    window.addEventListener('scroll', () => {{
      if (popover.classList.contains('open') && popAnchor) positionPopover(popAnchor);
    }}, {{ passive: true }});
    window.addEventListener('resize', () => {{
      if (popover.classList.contains('open') && popAnchor) positionPopover(popAnchor);
      drawAncestorLines();
    }});

    // Sortable Figure 3 tables (independent sorting for Ciphers and Hash Functions)
    document.querySelectorAll('.survey-table').forEach(surveyTable => {{
      let sortKey = null, sortDir = 1;
      surveyTable.querySelectorAll('th.sortable').forEach(th => {{
        th.addEventListener('click', () => {{
          const key = th.dataset.sort;
          const type = th.dataset.type;
          if (sortKey === key) sortDir = -sortDir;
          else {{ sortKey = key; sortDir = 1; }}
          surveyTable.querySelectorAll('.sort-ind').forEach(el => el.textContent = '');
          th.querySelector('.sort-ind').textContent = sortDir === 1 ? '▲' : '▼';
          const tbody = surveyTable.querySelector('tbody');
          const rows = Array.from(tbody.querySelectorAll('tr'));
          rows.sort((a, b) => {{
            const av = a.dataset[key], bv = b.dataset[key];
            if (type === 'num') return (Number(av) - Number(bv)) * sortDir;
            return av.localeCompare(bv) * sortDir;
          }});
          rows.forEach(r => tbody.appendChild(r));
        }});
      }});
    }});

    // Flash target citation/note when clicked
    document.addEventListener('click', e => {{
      const a = e.target.closest('a[href^="#ref-"], a[href^="#note-"]');
      if (!a) return;
      const target = document.getElementById(a.getAttribute('href').slice(1));
      if (!target) return;
      target.classList.remove('target-flash');
      void target.offsetWidth;
      target.classList.add('target-flash');
    }});

    // Scroll-spy for sidebar TOC
    const tocLinks = Array.from(document.querySelectorAll('.toc-link'));
    const observed = tocLinks.map(a => document.getElementById(a.getAttribute('href').slice(1))).filter(Boolean);
    if ('IntersectionObserver' in window && observed.length) {{
      const io = new IntersectionObserver(entries => {{
        for (const entry of entries) {{
          if (entry.isIntersecting) {{
            tocLinks.forEach(a => a.classList.toggle('active', a.getAttribute('href') === '#' + entry.target.id));
          }}
        }}
      }}, {{ rootMargin: '-15% 0px -75% 0px' }});
      observed.forEach(el => io.observe(el));
    }}

    renderTimeline();
  }})();
  </script>
</body>
</html>
"""


# ---------------------------------------------------------------------------
# Typst PDF generator (publication-grade PDF via typst)
# ---------------------------------------------------------------------------

def _typst_ref_tokens(tokens: list[str]) -> str:
    parts = []
    for tok in tokens:
        if tok.startswith("note:"):
            nid = tok.split(":", 1)[1]
            sym = NOTE_ID_TO_SYM[nid]
            parts.append(f'#link(<note-{nid}>)[#text(fill: rgb("#57534e"), size: 7.5pt)[\\[{_typst_escape(sym)}\\]]]')
        else:
            parts.append(f'#link(<ref-{tok}>)[#text(fill: rgb("#1d4ed8"), size: 7.5pt)[\\[{tok}\\]]]')
    return " ".join(parts)


def _typst_comp(val: str | None) -> str:
    if not val:
        return '#text(fill: rgb("#52525b"))[—]'
    return re.sub(r"2\^(\d+)", r"2#super[\1]", _typst_escape(val))


def _typst_pill(status: str, label: str) -> str:
    m = STATUS_META[status]
    return (
        f'#box(fill: rgb("{m["bg"]}"), inset: (x: 4pt, y: 1.5pt), radius: 3pt)['
        f'#text(size: 7.2pt, weight: "bold", fill: rgb("{m["ink"]}"))[{_typst_escape(label)}]]'
    )


def render_typst_figure0(data: dict[str, Any]) -> str:
    rows = []
    for s in data["signatures"]:
        label = _typst_escape(s["type"])
        if s.get("link_text") and s.get("link_url"):
            lt = _typst_escape(s["link_text"])
            lu = s["link_url"].replace('"', '\\"')
            label = label.replace(lt, f'#link("{lu}")[{lt}]', 1)
        cells = [f"[{label}]"]
        for col in ("today", "quantum", "asymmetric_break", "hash_preimages"):
            st = s[col]
            cells.append(f"[{_typst_pill(st, STATUS_META[st]['sig'])}]")
        rows.append("  " + ", ".join(cells) + ",")

    sig_note = data.get("signatures_note", "")
    note_typ = (
        f'\n  #v(3pt)\n  #text(size: 7.5pt, fill: rgb("#52525b"))[{_typst_escape(sig_note)}]'
        if sig_note
        else ""
    )

    return f"""
#block(breakable: false, spacing: 10pt)[
  #text(weight: "bold", size: 9.5pt)[Figure 0: Safety of digital signature algorithms]
  #v(3pt)
  #text(size: 8pt, fill: rgb("#52525b"))[
    Color key (is relying on this safe?): {_typst_pill("g", "safe")} No reason to believe relying on this makes you vulnerable; {_typst_pill("r", "unsafe")} You can be exploited if you rely on this.
  ]
  #v(4pt)
  #table(
    columns: (3.0fr, 0.75fr, 1.0fr, 1.25fr, 1.0fr),
    align: (left, center, center, center, center),
    inset: 4.5pt,
    stroke: 0.4pt + rgb("#d4d4d8"),
    fill: (x, y) => if y == 0 {{ rgb("#f4f4f5") }} else {{ white }},
    table.header(
      [*Digital signature type*], [*Today*], [*Quantum*], [*Asymmetric break*], [*Hash pre-images*]
    ),
{chr(10).join(rows)}
  ){note_typ}
]
"""


def render_typst_lineage_box(data: dict[str, Any]) -> str:
    by_id = {h["id"]: h for h in data["hashes"]}
    blocks = []
    for lin in data.get("lineages", []):
        parts = []
        for idx, cid in enumerate(lin["chain"]):
            h = by_id[cid]
            yr = h.get("display_year", str(h["year"]))
            if idx > 0:
                parts.append('#text(fill: rgb("#8c8cc4"))[ → ]')
            parts.append(
                f'#text(size: 7.4pt, weight: "bold", fill: rgb("#3b3b8f"))[{_typst_escape(h["name"])}]'
                f'#text(size: 6.5pt, fill: rgb("#57534e"))[ ({_typst_escape(yr)})]'
            )
        blocks.append(
            f'#block(breakable: false, inset: (left: 6pt, y: 2pt), stroke: (left: 1.8pt + rgb("#3b3b8f")), width: 100%, spacing: 4pt)[\n'
            f'  #text(size: 7.2pt, weight: "bold", fill: rgb("#3b3b8f"))[#smallcaps[ARX lineage:]] {"".join(parts)} #h(6pt) #text(size: 6.8pt, fill: rgb("#57534e"))[{_typst_escape(lin["description"])}]\n'
            f']\n'
        )
    return "".join(blocks)


def _typst_timeline_columns(data: dict[str, Any]) -> list[tuple[str, int, int]]:
    """Build PDF year columns, collapsing interior contiguous >=4-year stretches with zero events into one labeled bridge."""
    t_start = data["meta"]["timeline_start"]
    t_end = data["meta"]["timeline_end"]
    active_years: set[int] = set()
    for h in data["hashes"]:
        for kind in ("collision", "preimage"):
            for ev in h[kind]["events"]:
                active_years.add(ev["year"])

    cols: list[tuple[str, int, int]] = []
    y = t_start
    while y <= t_end:
        if y in active_years:
            cols.append((f"'{str(y)[2:]}", y, y))
            y += 1
        else:
            run_end = y
            while run_end + 1 <= t_end and (run_end + 1) not in active_years:
                run_end += 1
            if run_end - y + 1 >= 4 and run_end < t_end:
                cols.append((f"'{str(y)[2:]}–'{str(run_end)[2:]}", y, run_end))
            else:
                for yy in range(y, run_end + 1):
                    cols.append((f"'{str(yy)[2:]}", yy, yy))
            y = run_end + 1
    return cols


def render_typst_timeline(data: dict[str, Any], kind: str, fig_label: str, title: str, show_legend: bool = False) -> str:
    t_start = data["meta"]["timeline_start"]
    t_end = data["meta"]["timeline_end"]
    cols = _typst_timeline_columns(data)
    by_id = {h["id"]: h for h in data["hashes"]}
    lineage_ids = {cid for lin in data.get("lineages", []) for cid in lin["chain"]}
    status_ink = {"g": "#273824", "o": "#4d3510", "y": "#381e06", "r": "#ffffff"}
    status_fill = {"g": "#dfe6dc", "o": "#edd3a7", "y": "#d4914a", "r": "#9e2a2b"}
    major_years = {1977, 1978, 1987, 1989, t_end}

    hdr_cells = [
        'table.cell(align: left)[#text(size: 6.4pt, weight: "bold", fill: rgb("#57534e"))[#smallcaps[Primitive]]]',
        'table.cell(align: right)[#text(size: 6.2pt, weight: "bold", fill: rgb("#57534e"))[#smallcaps[Bits]]]',
        'table.cell(align: right, inset: (right: 5pt))[#text(size: 6.2pt, weight: "bold", fill: rgb("#57534e"))[#smallcaps[cpb]]]',
    ]
    col_widths: list[str] = ["118pt", "34pt", "20pt"]
    for lbl, y0, y1 in cols:
        if y1 > y0:
            hdr_cells.append(f'table.cell(fill: rgb("#f0f0ea"))[#text(size: 4.8pt, weight: "bold", fill: rgb("#57534e"))[{_typst_escape(lbl)}]]')
            col_widths.append("1.6fr")
        else:
            is_maj = (y0 % 5 == 0) or (y0 in major_years)
            c_ink = '#1c1917' if is_maj else '#a8a29e'
            wt = '"bold"' if is_maj else '"regular"'
            hdr_cells.append(f'[#text(size: 5.2pt, weight: {wt}, fill: rgb("{c_ink}"))[{_typst_escape(lbl)}]]')
            col_widths.append("1fr")

    def emit_row(h: dict[str, Any]) -> str:
        resolved = resolve_timeline(h[kind]["events"], t_start, t_end)
        in_lin = h["id"] in lineage_ids
        parent_id = h.get("derived_from")
        if parent_id:
            p_name = _typst_escape(by_id[parent_id]["name"])
            lin_sub = f' #text(size: 5.2pt, style: "italic", fill: rgb("#78716c"))[({p_name})]'
        else:
            lin_sub = ""
        sb_mark = ""
        if h.get("kind") != "cipher":
            red_evs = [e for e in h[kind]["events"] if e.get("status") == "r" and e.get("blocks")]
            atk_evs = red_evs if red_evs else [e for e in h[kind]["events"] if e.get("status") == "y" and e.get("blocks")]
            sb_ev = next((e for e in atk_evs if e.get("blocks") == "1"), None)
            mb_ev = next((e for e in atk_evs if e.get("blocks") == "multi"), None)
            if sb_ev:
                sb_lbl = r"1B\*" if sb_ev.get("single_call") else "1B"
                sb_mark = f' #box(fill: rgb("#fef9c3"), stroke: 0.45pt + rgb("#d97706"), radius: 1pt, inset: (x: 1.6pt, y: 0.5pt))[#text(size: 4.7pt, weight: "bold", fill: rgb("#9e2a2b"))[{sb_lbl}]]'
            elif mb_ev:
                sb_mark = ' #box(fill: rgb("#e2e8f0"), stroke: 0.45pt + rgb("#94a3b8"), radius: 1pt, inset: (x: 1.6pt, y: 0.5pt))[#text(size: 4.7pt, weight: "bold", fill: rgb("#1e3a5f"))[MB]]'
        name_ink = '#3b3b8f' if in_lin else '#1c1917'
        name_stroke = '(left: 1.8pt + rgb("#3b3b8f"), bottom: 0.35pt + rgb("#ecece6"), top: none, right: none)' if in_lin else '(bottom: 0.35pt + rgb("#ecece6"), x: none, top: none)'
        bits_disp = _typst_escape(h.get("bits_label", str(h["bits"])))
        row_cells = [
            f'table.cell(align: left, fill: white, stroke: {name_stroke}, inset: (x: 3.5pt, y: 1.6pt))[#text(size: 6.4pt, weight: "bold", fill: rgb("{name_ink}"))[{_typst_escape(h["name"])}]{sb_mark}{lin_sub}]',
            f'table.cell(align: right, fill: white, stroke: (bottom: 0.35pt + rgb("#ecece6"), x: none, top: none), inset: (right: 3.5pt))[#text(size: 5.8pt, fill: rgb("#57534e"))[{bits_disp}]]',
            f'table.cell(align: right, fill: white, stroke: (bottom: 0.35pt + rgb("#ecece6"), x: none, top: none), inset: (right: 5pt))[#text(size: 5.8pt, fill: rgb("#78716c"))[{_typst_escape(fmt_cpb(h["cpb"]))}]]',
        ]
        prev_status: str | None = None
        for _lbl, y0, y1 in cols:
            entry = resolved.get(y0)
            is_tick = (y0 % 5 == 0) or (y1 > y0)
            if entry is None:
                fill_empty = 'rgb("#f4f4ef")' if y1 > y0 else 'white'
                st_str = '(left: 0.35pt + rgb("#e5e5e0"), bottom: 0.35pt + rgb("#efefe9"), right: none, top: none)' if is_tick else '(bottom: 0.35pt + rgb("#efefe9"), x: none, top: none)'
                row_cells.append(f'table.cell(fill: {fill_empty}, stroke: {st_str})[]')
            elif y1 > y0:
                st = entry["status"]
                col = status_fill[st]
                ink = status_ink[st]
                row_cells.append(f'table.cell(fill: rgb("{col}"), stroke: (left: 0.6pt + white, right: 0.6pt + white, bottom: 1.2pt + white, top: none))[#text(size: 5.2pt, weight: "bold", fill: rgb("{ink}"))[\\/\\/]]')
                prev_status = st
            else:
                st = entry["status"]
                col = status_fill[st]
                ink = status_ink[st]
                ev = entry["event"]
                is_sb = bool(ev and ev.get("single_block") and ev.get("status") == "r")
                is_trans = (prev_status is not None and prev_status != st)
                if is_sb:
                    cell_stroke = '1.05pt + rgb("#fde68a")'
                else:
                    left_b = '0.6pt + white' if is_trans else 'none'
                    cell_stroke = f'(left: {left_b}, bottom: 1.2pt + white, right: none, top: none)'
                mark = ""
                if ev and ev.get("refs"):
                    first = ev["refs"][0]
                    lbl = NOTE_ID_TO_SYM[first.split(":", 1)[1]] if first.startswith("note:") else first
                    mark = f'#text(size: 5.1pt, weight: "bold", fill: rgb("{ink}"))[{_typst_escape(lbl)}]'
                elif st == "r" and prev_status != "r":
                    mark = f'#text(size: 5.6pt, weight: "bold", fill: rgb("{ink}"))[×]'
                row_cells.append(f'table.cell(fill: rgb("{col}"), stroke: {cell_stroke})[{mark}]')
                prev_status = st
        return "    " + ", ".join(row_cells) + ","

    ciphers = [h for h in data["hashes"] if h.get("kind") == "cipher"]
    hashes = [h for h in data["hashes"] if h.get("kind") != "cipher"]
    ncols = len(col_widths)
    cipher_prop = "Key Recovery" if kind == "preimage" else "Distinguishers"
    hash_prop = "Pre-images" if kind == "preimage" else "Collisions"
    rows: list[str] = []
    rows.append(
        f'    table.cell(colspan: {ncols}, align: left, fill: white, stroke: (bottom: 0.5pt + rgb("#a8a29e"), x: none, top: none), inset: (left: 3.5pt, top: 4pt, bottom: 2pt))[#text(size: 6.6pt, weight: "bold", fill: rgb("#57534e"))[#smallcaps[Symmetric Ciphers ({len(ciphers)}) — {cipher_prop}]]],'
    )
    rows.extend(emit_row(h) for h in ciphers)
    rows.append(
        f'    table.cell(colspan: {ncols}, align: left, fill: white, stroke: (bottom: 0.5pt + rgb("#a8a29e"), x: none, top: none), inset: (left: 3.5pt, top: 6pt, bottom: 2pt))[#text(size: 6.6pt, weight: "bold", fill: rgb("#57534e"))[#smallcaps[Hash Functions ({len(hashes)}) — {hash_prop}]]],'
    )
    rows.extend(emit_row(h) for h in hashes)

    legend_block = (render_typst_timeline_legend(data) + "\n  #v(2pt)\n") if show_legend else ""
    col_spec = "(" + ", ".join(col_widths) + ")"

    # Compute exact vector coordinates (in pt) for dotted elbow ancestor->descendant lines on the Typst table!
    # Page width = 11in = 792pt; x margins = 0.34in * 2 = 48.96pt -> table width = 743.04pt
    # Left fixed columns: 118 + 34 + 20 = 172pt -> remaining = 571.04pt
    fixed_left_pt = 118.0 + 34.0 + 20.0
    rem_pt = 792.0 - 2.0 * (0.34 * 72.0) - fixed_left_pt
    fr_weights = [1.6 if y1 > y0 else 1.0 for (_lbl, y0, y1) in cols]
    total_fr = sum(fr_weights)
    col_x: dict[int, tuple[float, float]] = {}  # year -> (left_pt, width_pt)
    cur_x = fixed_left_pt
    for (_lbl, y0, y1), w_fr in zip(cols, fr_weights):
        w_pt = rem_pt * (w_fr / total_fr)
        for yy in range(y0, y1 + 1):
            col_x[yy] = (cur_x, w_pt)
        cur_x += w_pt

    # Row vertical positions (matching rows: (13pt, 13pt, ..9.8pt*C, 14pt, ..9.8pt*H))
    row_y: dict[str, tuple[float, float]] = {}  # id -> (top_pt, height_pt)
    cy = 13.0 + 13.0
    for h in ciphers:
        row_y[h["id"]] = (cy, 9.8)
        cy += 9.8
    cy += 14.0
    for h in hashes:
        row_y[h["id"]] = (cy, 9.8)
        cy += 9.8

    line_overlays: list[str] = []
    seen_anc_year: dict[tuple[str, int], list[str]] = {}
    for h in ciphers + hashes:
        anc_id = h.get("derived_from")
        if not anc_id or anc_id not in row_y or h["id"] not in row_y:
            continue
        anc = by_id[anc_id]
        if h["year"] not in col_x or anc["year"] not in col_x:
            continue
        is_arx = (h["id"] in lineage_ids) and (anc_id in lineage_ids)
        paint = 'rgb("#3b3b8f")' if is_arx else 'rgb("#78716c")'
        thick = "1.05pt" if is_arx else "0.75pt"
        dot_r = "1.5pt" if is_arx else "1.15pt"

        dx_l, _dw = col_x[h["year"]]
        ax_l, aw = col_x[anc["year"]]
        dy_t, dh = row_y[h["id"]]
        ay_t, ah = row_y[anc_id]
        x_shift = 0.0
        if not is_arx:
            key = (anc.get("kind", "hash"), anc["year"])
            anc_list = seen_anc_year.setdefault(key, [])
            if anc_id in anc_list:
                idx = anc_list.index(anc_id)
            else:
                idx = len(anc_list)
                anc_list.append(anc_id)
            if idx > 0:
                x_shift = -max(7.5, aw * 0.62) * idx

        turn_x = ax_l + x_shift
        start_x = dx_l
        start_y = dy_t + dh * 0.5
        anc_mid_y = ay_t + ah * 0.5

        if anc["year"] < h["year"]:
            stub = f', curve.line(({ax_l:.2f}pt, {anc_mid_y:.2f}pt))' if x_shift != 0.0 else ''
            geom = (
                f'curve.move(({start_x:.2f}pt, {start_y:.2f}pt)), '
                f'curve.line(({turn_x:.2f}pt, {start_y:.2f}pt)), '
                f'curve.line(({turn_x:.2f}pt, {anc_mid_y:.2f}pt)){stub}'
            )
        else:
            geom = (
                f'curve.move(({turn_x:.2f}pt, {start_y:.2f}pt)), '
                f'curve.line(({turn_x:.2f}pt, {anc_mid_y:.2f}pt))'
            )
        line_overlays.append(
            f'    #place(top + left, curve(stroke: (paint: {paint}, thickness: {thick}, dash: ("dot", 1.8pt)), {geom}))'
        )
        line_overlays.append(
            f'    #place(top + left, dx: {ax_l:.2f}pt - {dot_r}, dy: {anc_mid_y:.2f}pt - {dot_r}, circle(radius: {dot_r}, fill: {paint}))'
        )

    overlay_str = ("\n" + "\n".join(line_overlays)) if line_overlays else ""
    return f"""
#block(breakable: false, spacing: 4pt)[
  #text(weight: "bold", size: 9.2pt)[{fig_label}: {_typst_escape(title)} ({t_start}–{t_end})]
  #v(2pt)
  {legend_block}#box[
    #table(
      columns: {col_spec},
      rows: (13pt, 13pt, ..((9.8pt,) * {len(ciphers)}), 14pt, ..((9.8pt,) * {len(hashes)})),
      align: center + horizon,
      inset: (x: 0.35pt, y: 0pt),
      stroke: none,
      fill: (x, y) => if y == 0 {{ rgb("#fafaf8") }} else {{ white }},
      table.header(
        {", ".join(hdr_cells)}
      ),
{chr(10).join(rows)}
    ){overlay_str}
  ]
]
"""


def render_typst_timeline_legend(data: dict[str, Any]) -> str:
    fills = {"g": "#dfe6dc", "o": "#edd3a7", "y": "#d4914a", "r": "#9e2a2b"}
    by_code = {item["code"]: item for item in data["legend_hash"]}
    items = []
    for c in ("g", "o", "y", "r"):
        item = by_code[c]
        items.append(
            f'#box(width: 8pt, height: 6pt, fill: rgb("{fills[c]}"), radius: 1pt) #h(2pt)'
            f'#text(size: 7.2pt, weight: "bold")[{_typst_escape(item["label"])}] '
            f'#text(size: 6.9pt, fill: rgb("#57534e"))[({_typst_escape(item["short"])})]'
        )
    return (
        "#block(breakable: false, spacing: 2pt)[\n"
        "  " + " #h(7pt) ".join(items)
        + ' #h(7pt) #box(fill: rgb("#fef9c3"), stroke: 0.45pt + rgb("#d97706"), radius: 1pt, inset: (x: 1.8pt, y: 0.5pt))[#text(size: 5.8pt, weight: "bold", fill: rgb("#9e2a2b"))[1B]] #h(1.5pt)#text(size: 6.4pt, fill: rgb("#57534e"))[1-block (1B\\* = 1 call)]'
        + ' #h(5pt) #box(fill: rgb("#e2e8f0"), stroke: 0.45pt + rgb("#94a3b8"), radius: 1pt, inset: (x: 1.8pt, y: 0.5pt))[#text(size: 5.8pt, weight: "bold", fill: rgb("#1e3a5f"))[MB]] #h(1.5pt)#text(size: 6.4pt, fill: rgb("#57534e"))[multi-block (≥2 blk)]'
        + ' #h(7pt) #text(size: 6.2pt, fill: rgb("#78716c"))[\\/\\/ 1980–86]\n'
        "]\n"
    )


def render_typst_figure3(data: dict[str, Any]) -> str:
    by_id = {h["id"]: h for h in data["hashes"]}
    lineage_ids = {cid for lin in data.get("lineages", []) for cid in lin["chain"]}

    def emit_f3_row(h: dict[str, Any]) -> str:
        c = h["collision"]
        p = h["preimage"]
        nrefs = _typst_ref_tokens(h["fig3_name_refs"])
        in_lin = h["id"] in lineage_ids
        parent_id = h.get("derived_from")
        lin_sub = f' #text(size: 5.8pt, style: "italic", fill: rgb("#78716c"))[(from {_typst_escape(by_id[parent_id]["name"])})]' if parent_id else ""
        n_ink = '#3b3b8f' if in_lin else '#1c1917'
        name_cell = f'#text(weight: "bold", fill: rgb("{n_ink}"))[{_typst_escape(h["name"])}]' + (f" {nrefs}" if nrefs else "") + lin_sub
        c_trefs = _typst_ref_tokens(c["refs"]) or '#text(fill: rgb("#78716c"))[–]'
        p_trefs = _typst_ref_tokens(p["refs"]) or '#text(fill: rgb("#78716c"))[–]'
        yr_disp = _typst_escape(h.get("display_year", str(h["year"])))
        bits_disp = _typst_escape(h.get("bits_label", str(h["bits"])))
        n_stroke = '(left: 1.8pt + rgb("#3b3b8f"), rest: 0.35pt + rgb("#e5e5e0"))' if in_lin else '0.35pt + rgb("#e5e5e0")'
        name_td = f'table.cell(fill: white, stroke: {n_stroke})[{name_cell}]'
        cells = [
            name_td,
            f"[{yr_disp}]",
            f"[{bits_disp}]",
            f"[{_typst_escape(fmt_cpb(h['cpb']))}]",
            f"[{_typst_pill(c['safe'], STATUS_META[c['safe']]['label'])}]",
            f"[{_typst_comp(c['comp'])}]",
            f"[{_typst_comp(c['mem'])}]",
            f"[{c_trefs}]",
            f"[{_typst_pill(p['safe'], STATUS_META[p['safe']]['label'])}]",
            f"[{_typst_comp(p['comp'])}]",
            f"[{_typst_comp(p['mem'])}]",
            f"[{p_trefs}]",
        ]
        return "    " + ", ".join(cells) + ","

    ciphers = [h for h in data["hashes"] if h.get("kind") == "cipher"]
    hashes = [h for h in data["hashes"] if h.get("kind") != "cipher"]
    cipher_rows = [emit_f3_row(h) for h in ciphers]
    hash_rows = [emit_f3_row(h) for h in hashes]

    def typ_table(heading: str, name_col: str, bits_col: str, g1: str, g2: str, trows: list[str]) -> str:
        return f"""  #table(
    columns: (2.45fr, 0.50fr, 0.64fr, 0.42fr, 0.66fr, 0.58fr, 0.44fr, 0.68fr, 0.66fr, 0.58fr, 0.44fr, 0.68fr),
    align: (left, right, right, right, center, right, right, center, center, right, right, center),
    inset: 2.6pt,
    stroke: 0.35pt + rgb("#e5e5e0"),
    fill: (x, y) => if y == 0 {{ rgb("#f5f5f0") }} else if y == 1 {{ rgb("#fafaf8") }} else {{ white }},
    table.header(
      table.cell(colspan: 4, align: center)[*{heading}*],
      table.cell(colspan: 4, align: center, fill: rgb("#f7ecec"))[*{g1}*],
      table.cell(colspan: 4, align: center, fill: rgb("#eef3ec"))[*{g2}*],
      [*{name_col}*], [*Year*], [*{bits_col}*], [*cpb* #link(<note-star>)[\\[\\*\\]]],
      [*Safe?*], [*comp*], [*mem*], [*ref*],
      [*Safe?*], [*comp*], [*mem*], [*ref*],
    ),
{chr(10).join(trows)}
  )"""

    c_tbl = typ_table(f"Symmetric Ciphers ({len(ciphers)})", "Cipher", "Key/Blk", "Distinguisher / Birthday / Bias", "Single-Key Recovery", cipher_rows)
    h_tbl = typ_table(f"Hash Functions ({len(hashes)})", "Hash Function", "Bits", "Collision Resistance", "(Second-)Pre-image Resistance", hash_rows)

    return f"""
#block(spacing: 8pt)[
  #text(weight: "bold", size: 9.5pt)[Figure 3: Survey of the best known attacks on symmetric ciphers and hash functions]
  #v(4pt)
  #set text(size: 7.2pt)
{c_tbl}
  #v(6pt)
{h_tbl}
  #v(3pt)
  #text(size: 7.4pt, fill: rgb("#57534e"))[
    *Legend:* *Key/Blk & Bits* = key/block bits (ciphers) or digest size (hashes); *cpb* = cycles per byte #link(<note-star>)[\\[\\*\\]]#text[;] *comp* = approximate computation; *mem* = approximate memory. Indigo names trace the *Salsa20 → ChaCha20 → Blake → BLAKE2 → BLAKE3* lineage.
  ]
]
"""


def render_typst_notes(data: dict[str, Any]) -> str:
    parts = ["=== Notes <notes>"]
    for n in data["notes"]:
        parts.append(
            f'#block(inset: (left: 8pt, y: 3pt), stroke: (left: 2pt + rgb("#a8a29e")))[\n'
            f'  #text(size: 8.5pt)[#text(weight: "bold", fill: rgb("#57534e"))[\\[{_typst_escape(n["symbol"])}\\]] '
            f'*{_typst_escape(n["label"])}:* {_inline_to_typst(n["text"])}] <note-{n["id"]}>\n'
            f']'
        )
    return "\n".join(parts) + "\n"


def render_typst_references(data: dict[str, Any]) -> str:
    rows = []
    for r in data["references"]:
        rid = r["id"]
        lbl = _typst_escape(r["label"])
        url = r.get("url")
        if url:
            u = url.replace('"', '\\"')
            # Allow clean wrapping inside long URLs by inserting zero-width spaces after / & ? =
            wrapped = _typst_escape(url).replace("/", "/\u200b").replace("&", "&\u200b").replace("?", "?\u200b")
            entry = (
                f'#link("{u}")[{lbl}] \\ '
                f'#text(fill: rgb("#52525b"), size: 7.2pt)[{wrapped}]'
            )
        else:
            entry = lbl
        rows.append(
            f'  [#text(weight: "bold", fill: rgb("#3f3f46"))[\\[{rid}\\]] <ref-{rid}>], [{entry}],'
        )
    return (
        "== References <references>\n"
        "#set text(size: 8.3pt)\n"
        "#set par(leading: 0.52em)\n"
        "#grid(\n"
        "  columns: (24pt, 1fr),\n"
        "  column-gutter: 6pt,\n"
        "  row-gutter: 4.0pt,\n"
        + "\n".join(rows)
        + "\n)\n"
    )


def build_typst(data: dict[str, Any], blocks: list[dict[str, Any]]) -> str:
    meta = data["meta"]
    affils = " and ".join(
        f'#link("{a["url"].replace(chr(34), chr(92)+chr(34))}")[{_typst_escape(a["name"])}]'
        for a in meta["affiliations"]
    )

    body: list[str] = []
    for blk in blocks:
        btype = blk["type"]
        if btype == "h2":
            body.append(f'\n== {_inline_to_typst(blk["title"])} <sec-{blk["id"]}>\n')
        elif btype == "h3":
            body.append(f'\n=== {_inline_to_typst(blk["title"])} <sec-{blk["id"]}>\n')
        elif btype == "p":
            body.append(f'{_inline_to_typst(blk["text"])}\n')
        elif btype == "placeholder":
            ph = blk["name"]
            if ph == "{{FIGURE_0}}":
                body.append(render_typst_figure0(data))
            elif ph == "{{TIMELINE}}":
                body.append(
                    "\n#page(flipped: true, margin: (x: 0.34in, y: 0.34in))[\n"
                    + render_typst_timeline(data, "collision", "Figure 1", "Chronological view of distinguisher / birthday / bias attacks (ciphers) and collision attacks (hashes)", show_legend=True)
                    + "\n#v(3pt)\n"
                    + render_typst_lineage_box(data)
                    + "\n]\n"
                    + "#page(flipped: true, margin: (x: 0.34in, y: 0.34in))[\n"
                    + render_typst_timeline(data, "preimage", "Figure 2", "Chronological view of single-key recovery attacks (ciphers) and (second-)pre-image attacks (hashes)", show_legend=True)
                    + '\n#v(3pt)\n#text(size: 7.0pt, fill: rgb("#57534e"))[*Separate properties per group:* Symmetric ciphers and hash functions are shown under their own security properties — in *Figure 1*, ciphers track distinguisher, keystream-bias, and block-birthday breaks while hashes track collision resistance; in *Figure 2*, ciphers track single-key recovery while hashes track (second\u2011)pre\u2011image resistance. Indigo names mark the *Salsa20 → ChaCha20 → Blake → BLAKE2 → BLAKE3* ARX lineage.]\n'
                    + "\n]\n"
                )
            elif ph == "{{FIGURE_3}}":
                body.append(render_typst_figure3(data))
            elif ph == "{{NOTES}}":
                body.append(render_typst_notes(data))
            elif ph == "{{REFERENCES}}":
                body.append(render_typst_references(data))

    return f"""#set document(
  title: "{meta["title"].replace('"', '\\"')}",
  author: "{meta["author"].replace('"', '\\"')}",
)
#set page(
  paper: "us-letter",
  margin: (x: 0.65in, y: 0.72in),
  header: context {{
    if counter(page).get().first() > 1 [
      #set text(size: 7.5pt, fill: rgb("#71717a"))
      {_typst_escape(meta["title"])} #h(1fr) {_typst_escape(meta["revision"])}
    ]
  }},
  footer: context [
    #set text(size: 7.5pt, fill: rgb("#71717a"))
    #link("{meta["repo_url"]}")[servil-software-factory/hash-function-survey]
    #h(1fr)
    Page #counter(page).display("1 of 1", both: true)
  ],
)
#set text(font: "Libertinus Serif", size: 9.5pt, fill: rgb("#18181b"))
#set par(justify: false, leading: 0.65em, spacing: 0.85em)
#show heading.where(level: 2): it => {{
  v(8pt)
  text(size: 12.5pt, weight: "bold", fill: rgb("#09090b"))[#it]
  v(2pt)
  line(length: 100%, stroke: 0.5pt + rgb("#d4d4d8"))
  v(3pt)
}}
#show heading.where(level: 3): it => {{
  v(6pt)
  text(size: 10.5pt, weight: "bold", fill: rgb("#18181b"))[#it]
  v(2pt)
}}
#show link: set text(fill: rgb("#1d4ed8"))

// Title block
#align(left)[
  #text(size: 18pt, weight: "bold", fill: rgb("#09090b"))[{_typst_escape(meta["title"])}]
  #v(4pt)
  #text(size: 9.5pt, fill: rgb("#52525b"))[
    by {_typst_escape(meta["byline_author"])}, {affils} #sym.dot.c Original draft {_typst_escape(meta["date"])} #sym.dot.c Revised {_typst_escape(meta["revision"])}
  ]
  #v(6pt)
  #box(
    width: 100%,
    fill: rgb("#fffbeb"),
    stroke: 0.6pt + rgb("#f59e0b"),
    inset: 7pt,
    radius: 4pt,
  )[
    #text(size: 8.2pt, fill: rgb("#78350f"))[
      *Work-in-progress notice:* {_typst_escape(meta["status_notice"])} \\
      {_typst_escape(meta["draft_warning"])}
    ]
  ]
]

#v(6pt)
#block(fill: rgb("#fafafa"), stroke: 0.4pt + rgb("#e4e4e7"), inset: 8pt, radius: 4pt, width: 100%)[
  #text(size: 8.5pt, weight: "bold")[Contents]
  #v(2pt)
  #set text(size: 8.2pt)
  #outline(title: none, indent: 1em, depth: 2)
]

{"".join(body)}

#v(10pt)
#line(length: 100%, stroke: 0.5pt + rgb("#d4d4d8"))
#text(size: 7.8pt, fill: rgb("#52525b"))[
  *Author:* {_typst_escape(meta["author"])} ({_typst_escape(meta["contact"])}) #sym.dot.c
  *Revision:* {_typst_escape(meta["revision"])} #sym.dot.c
  *License:* #link("{meta["license"]["url"]}")[{_typst_escape(meta["license"]["name"])}]
]
"""


def build(skip_pdf: bool = False) -> None:
    errors = validate(DATA_PATH, ESSAY_PATH)
    if errors:
        for e in errors:
            print(f"VALIDATION ERROR: {e}", file=sys.stderr)
        raise SystemExit(1)

    data = json.loads(DATA_PATH.read_text(encoding="utf-8"))
    essay = ESSAY_PATH.read_text(encoding="utf-8")
    blocks = parse_essay_blocks(essay)

    SITE_DIR.mkdir(parents=True, exist_ok=True)
    BUILD_DIR.mkdir(parents=True, exist_ok=True)

    html_out = SITE_DIR / "index.html"
    html_out.write_text(build_html(data, blocks), encoding="utf-8")
    print(f"Wrote {html_out.relative_to(ROOT)} ({html_out.stat().st_size:,} bytes)")

    typ_out = BUILD_DIR / "survey.typ"
    typ_out.write_text(build_typst(data, blocks), encoding="utf-8")
    print(f"Wrote {typ_out.relative_to(ROOT)} ({typ_out.stat().st_size:,} bytes)")

    if not skip_pdf:
        typst_bin = shutil.which("typst")
        if not typst_bin:
            print("ERROR: `typst` binary not found in PATH (pass --html-only to skip PDF)", file=sys.stderr)
            raise SystemExit(1)
        pdf_out = SITE_DIR / data["meta"]["pdf_filename"]
        subprocess.run([typst_bin, "compile", str(typ_out), str(pdf_out)], check=True)
        print(f"Wrote {pdf_out.relative_to(ROOT)} ({pdf_out.stat().st_size:,} bytes)")
        legacy_pdf = SITE_DIR / "history-of-hash-function-attacks.pdf"
        if legacy_pdf != pdf_out:
            shutil.copy2(pdf_out, legacy_pdf)
            print(f"Copied legacy alias {legacy_pdf.relative_to(ROOT)}")


def main() -> int:
    ap = argparse.ArgumentParser(description="Build interactive HTML and Typst PDF.", allow_abbrev=False)
    ap.add_argument("--html-only", action="store_true", help="Build HTML and .typ source without invoking typst")
    args = ap.parse_args()
    build(skip_pdf=args.html_only)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

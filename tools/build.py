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
    "g": {"label": "yes", "sig": "safe", "word": "Safe", "hex": "#16a34a", "bg": "#dcfce7", "ink": "#14532d", "cell": "#22c55e"},
    "y": {"label": "maybe", "sig": "maybe", "word": "Theoretical / warning", "hex": "#ca8a04", "bg": "#fef9c3", "ink": "#713f12", "cell": "#facc15"},
    "o": {"label": "maybe", "sig": "maybe", "word": "Small output width", "hex": "#ea580c", "bg": "#ffedd5", "ink": "#7c2d12", "cell": "#fb923c"},
    "r": {"label": "no", "sig": "unsafe", "word": "Broken", "hex": "#dc2626", "bg": "#fee2e2", "ink": "#7f1d1d", "cell": "#ef4444"},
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
        return "?"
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
            out.append(f'#link(<note-{nid}>)[#text(fill: rgb("#7c3aed"), size: 8.5pt)[\\[{_typst_escape(sym)}\\]]]')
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
    cues = {"r": "×", "y": "?", "o": "!", "g": "✓"}
    legend = "".join(
        f'<div class="legend-card">'
        f'<span class="swatch swatch-{item["code"]}" aria-hidden="true">{cues[item["code"]]}</span>'
        f'<div><strong>{html.escape(item["label"])}</strong> '
        f'<span class="legend-short">({html.escape(item["short"])})</span> — '
        f'{html.escape(item["description"])}</div>'
        f'</div>'
        for item in data["legend_hash"]
    )
    by_id = {h["id"]: h for h in data["hashes"]}
    lineage_cards = []
    for lin in data.get("lineages", []):
        nodes = []
        for idx, cid in enumerate(lin["chain"]):
            h = by_id[cid]
            k = h.get("kind", "hash")
            yr = h.get("display_year", str(h["year"]))
            if idx > 0:
                nodes.append('<span class="lin-arrow" aria-hidden="true">→</span>')
            nodes.append(
                f'<button type="button" class="lin-node" data-lin-id="{html.escape(cid)}">'
                f'<strong>{html.escape(h["name"])}</strong>'
                f'<span class="lin-meta">{html.escape(yr)} · {html.escape(k)}</span>'
                f'</button>'
            )
        lineage_cards.append(
            f'<div class="lineage-banner">'
            f'<div class="lineage-head"><span class="lin-tag">Lineage</span> <strong>{html.escape(lin["title"])}</strong></div>'
            f'<div class="lineage-chain">{"".join(nodes)}</div>'
            f'<div class="lineage-desc">{html.escape(lin["description"])}</div>'
            f'</div>'
        )
    cipher_count = sum(1 for h in data["hashes"] if h.get("kind") == "cipher")
    cipher_note = (
        '<div class="cipher-note">'
        '<span class="kind-badge kind-cipher">cipher</span> '
        'Symmetric ciphers (DES, 3DES, RC4, A5/1, GOST 28147-89, CAST5, AES, Salsa20, ChaCha20) are placed on the same two axes for design lineage and historical comparison: '
        '<strong>Figure 1</strong> tracks whether real-world use is broken (<em>collisions</em> for hashes; <em>confidentiality, distinguisher, or block-birthday breaks</em> for ciphers), while '
        '<strong>Figure 2</strong> tracks full inversion (<em>(second-)pre-images</em> for hashes; <em>single-key recovery</em> for ciphers).'
        '</div>'
    )
    t_start = data["meta"]["timeline_start"]
    t_end = data["meta"]["timeline_end"]
    return f"""
<figure class="card figure-block" id="interactive-timeline">
  <figcaption class="fig-head">
    <span class="fig-num">Figures 1 &amp; 2</span>
    <span class="fig-title">Interactive chronological history of attacks ({t_start}–{t_end})</span>
  </figcaption>
  <div class="legend-grid">{legend}</div>
  {"".join(lineage_cards)}
  {cipher_note}

  <div class="controls-bar" role="region" aria-label="Timeline controls">
    <div class="seg-group" role="tablist" aria-label="Attack class view">
      <button type="button" class="seg-btn active" data-mode="collision" role="tab" aria-selected="true">Figure 1: Collisions &amp; Confidentiality</button>
      <button type="button" class="seg-btn" data-mode="preimage" role="tab" aria-selected="false">Figure 2: (Second-)Pre-images &amp; Key Recovery</button>
      <button type="button" class="seg-btn" data-mode="compare" role="tab" aria-selected="false">Stacked Comparison</button>
    </div>

    <div class="filter-row">
      <div class="chip-group" role="group" aria-label="Filter primitives">
        <button type="button" class="chip active" data-filter="all">All ({len(data["hashes"])})</button>
        <button type="button" class="chip" data-filter="lineage">Salsa20 → BLAKE3</button>
        <button type="button" class="chip" data-filter="cipher">Ciphers ({cipher_count})</button>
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
    rows_html = []
    status_rank = {"r": 0, "y": 1, "o": 2, "g": 3}
    by_id = {h["id"]: h for h in data["hashes"]}
    lineage_ids = {cid for lin in data.get("lineages", []) for cid in lin["chain"]}
    for h in data["hashes"]:
        name_refs = _html_ref_tokens(h["fig3_name_refs"], refs, notes)
        kind = h.get("kind", "hash")
        kind_badge = ' <span class="kind-badge kind-cipher">cipher</span>' if kind == "cipher" else ""
        parent_id = h.get("derived_from")
        if parent_id:
            parent_name = html.escape(by_id[parent_id]["name"])
            lineage_sub = f'<div class="derived-tag">↳ derived from {parent_name}</div>'
        elif h["id"] in lineage_ids:
            lineage_sub = '<div class="derived-tag">● Salsa20 → BLAKE3 root</div>'
        else:
            lineage_sub = ""
        name_cell = (
            f'<strong>{html.escape(h["name"])}</strong>{kind_badge}'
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
        row_cls = ' class="lineage-row"' if h["id"] in lineage_ids else ""
        year_disp = html.escape(h.get("display_year", str(h["year"])))
        bits_disp = html.escape(h.get("bits_label", str(h["bits"])))
        rows_html.append(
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

    return f"""
<figure class="card figure-block" id="figure-3">
  <figcaption class="fig-head">
    <span class="fig-num">Figure 3</span>
    <span class="fig-title">Survey of the best known attacks on secure hash functions</span>
    <span class="fig-hint">Click column headers to sort</span>
  </figcaption>
  <div class="table-wrap">
    <table class="data-table survey-table" id="survey-table">
      <thead>
        <tr class="group-header">
          <th colspan="4">Primitive</th>
          <th colspan="4" class="group-coll">Collisions / Confidentiality</th>
          <th colspan="4" class="group-pre">(Second-)Pre-images / Key Recovery</th>
        </tr>
        <tr>
          <th class="sortable" data-sort="name" data-type="str">Primitive <span class="sort-ind"></span></th>
          <th class="sortable num" data-sort="year" data-type="num">Year <span class="sort-ind"></span></th>
          <th class="sortable num" data-sort="bits" data-type="num">Bits <span class="sort-ind"></span></th>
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
        {''.join(rows_html)}
      </tbody>
    </table>
  </div>
  <div class="table-legend">
    <span><strong>bits:</strong> output size in bits</span>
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
      --ink: #18181b;
      --ink-muted: #52525b;
      --border: #e4e4e7;
      --accent: #1d4ed8;
      --accent-soft: #eff6ff;
      --green: #16a34a;
      --green-bg: #dcfce7;
      --green-ink: #14532d;
      --yellow: #ca8a04;
      --yellow-bg: #fef9c3;
      --yellow-ink: #713f12;
      --orange: #ea580c;
      --orange-bg: #ffedd5;
      --orange-ink: #7c2d12;
      --red: #dc2626;
      --red-bg: #fee2e2;
      --red-ink: #7f1d1d;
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
      max-width: 1320px;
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
      max-width: 1320px;
      margin: 0 auto;
      padding: 2rem 1.25rem 4rem;
      display: grid;
      grid-template-columns: 240px minmax(0, 1fr);
      gap: 2.25rem;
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
      font-size: 0.84em;
      font-weight: 600;
      padding: 0.08rem 0.3rem;
      border-radius: 4px;
      background: var(--accent-soft);
      color: var(--accent);
      white-space: nowrap;
    }}
    .cite-note {{ background: #f3e8ff; color: #6d28d9; }}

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
    .pill-g {{ background: var(--green-bg); color: var(--green-ink); border: 1px solid #86efac; }}
    .pill-y {{ background: var(--yellow-bg); color: var(--yellow-ink); border: 1px solid #fde047; }}
    .pill-o {{ background: var(--orange-bg); color: var(--orange-ink); border: 1px solid #fdba74; }}
    .pill-r {{ background: var(--red-bg); color: var(--red-ink); border: 1px solid #fca5a5; }}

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

    .legend-grid {{
      display: grid;
      grid-template-columns: repeat(2, minmax(0, 1fr));
      gap: 0.7rem 1rem;
      padding: 0.9rem 1.1rem;
      background: #fcfcfb;
      border-bottom: 1px solid var(--border);
      font-size: 0.82rem;
      line-height: 1.45;
      color: var(--ink-muted);
    }}
    @media (max-width: 720px) {{
      .legend-grid {{ grid-template-columns: 1fr; }}
    }}
    .legend-card {{ display: flex; align-items: flex-start; gap: 0.55rem; }}
    .legend-short {{ color: var(--ink); font-weight: 600; }}
    .swatch {{
      width: 18px;
      height: 18px;
      border-radius: 4px;
      flex: 0 0 18px;
      margin-top: 1px;
      display: inline-flex;
      align-items: center;
      justify-content: center;
      font-size: 0.72rem;
      font-weight: 800;
      line-height: 1;
    }}
    .swatch-g {{ background: #22c55e; border: 1px solid #15803d; color: #052e16; }}
    .swatch-y {{ background: #facc15; border: 1px solid #a16207; color: #422006; }}
    .swatch-o {{ background: #fb923c; border: 1px solid #c2410c; color: #431407; }}
    .swatch-r {{ background: #dc2626; border: 1px solid #991b1b; color: #ffffff; }}

    /* Lineage banner & badges */
    .lineage-banner {{
      padding: 0.8rem 1.1rem;
      background: #eef2ff;
      border-bottom: 1px solid #c7d2fe;
      display: flex;
      flex-direction: column;
      gap: 0.45rem;
    }}
    .lineage-head {{ font-size: 0.86rem; color: #312e81; display: flex; align-items: center; gap: 0.45rem; flex-wrap: wrap; }}
    .lin-tag {{
      font-size: 0.7rem; font-weight: 700; text-transform: uppercase; letter-spacing: 0.05em;
      background: #4f46e5; color: #ffffff; padding: 0.1rem 0.42rem; border-radius: 4px;
    }}
    .lineage-chain {{ display: flex; align-items: center; gap: 0.45rem; flex-wrap: wrap; }}
    .lin-node {{
      display: inline-flex; flex-direction: column; align-items: flex-start;
      background: #ffffff; border: 1.5px solid #818cf8; border-radius: 8px;
      padding: 0.3rem 0.65rem; cursor: pointer; color: #1e1b4b;
      transition: background 0.15s, border-color 0.15s, transform 0.1s;
    }}
    .lin-node:hover {{ background: #e0e7ff; border-color: #4f46e5; transform: translateY(-1px); }}
    .lin-node.active {{ background: #4f46e5; color: #ffffff; border-color: #3730a3; }}
    .lin-node.active .lin-meta {{ color: #e0e7ff; }}
    .lin-meta {{ font-size: 0.7rem; color: #4338ca; font-family: var(--font-mono); }}
    .lin-arrow {{ font-size: 1.05rem; font-weight: 800; color: #4f46e5; }}
    .lineage-desc {{ font-size: 0.78rem; color: #3730a3; line-height: 1.4; }}
    .cipher-note {{
      padding: 0.55rem 1.1rem; background: #f8fafc; border-bottom: 1px solid var(--border);
      font-size: 0.79rem; color: var(--ink-muted);
    }}
    .kind-badge {{
      display: inline-block; font-size: 0.65rem; font-weight: 700; text-transform: uppercase;
      letter-spacing: 0.04em; padding: 0.06rem 0.34rem; border-radius: 4px; vertical-align: middle;
    }}
    .kind-cipher {{ background: #e0e7ff; color: #3730a3; border: 1px solid #a5b4fc; }}
    .derived-tag {{
      font-size: 0.7rem; font-weight: 600; color: #4338ca; margin-top: 1px; line-height: 1.15;
    }}
    tr.lineage-row td:first-child {{ border-left: 3.5px solid #4f46e5; background: #f5f7ff; }}
    .tl-row.lineage-row td.row-name {{ border-left: 3.5px solid #4f46e5; background: #f5f7ff; }}
    .tl-table th.col-hash {{ width: 158px; text-align: left; padding-left: 0.65rem; }}
    .tl-table.compare-mode th.col-hash {{ width: 184px; }}
    .tl-table th.col-bits {{ width: 54px; }}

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

    /* Timeline Table */
    .table-wrap {{ overflow-x: auto; }}
    .tl-table {{
      width: 100%;
      border-collapse: collapse;
      font-size: 0.74rem;
      table-layout: fixed;
      min-width: 1460px;
    }}
    .tl-table th, .tl-table td {{
      border-bottom: 1px solid #e4e4e7;
      padding: 0;
      height: 31px;
      vertical-align: middle;
    }}
    .tl-table thead th {{
      background: #fafafa;
      color: var(--ink-muted);
      font-weight: 700;
      font-size: 0.71rem;
      border-bottom: 1px solid var(--border);
      text-align: center;
    }}
    .tl-table th.col-hash, .tl-table td.row-name {{
      position: sticky;
      left: 0;
      z-index: 3;
      background: #ffffff;
      box-shadow: 1px 0 0 #e4e4e7;
    }}
    .tl-table thead th.col-hash {{ background: #fafafa; z-index: 4; }}
    .tl-table th.col-cpb {{ width: 34px; }}
    .tl-table th.yr-hdr {{ cursor: pointer; transition: background 0.1s; }}
    .tl-table th.yr-hdr:hover {{ background: var(--accent-soft); color: var(--accent); }}
    .tl-table thead th.yr-hdr.yr-selected {{
      background: var(--ink);
      color: #ffffff;
    }}
    .tl-table thead th.yr-hdr.yr-selected:hover {{
      background: #27272a;
      color: #ffffff;
    }}
    .tl-table td.row-name {{
      padding: 0 0.35rem 0 0.65rem;
      font-weight: 600;
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
      cursor: pointer;
    }}
    .tl-table td.row-name:hover {{ color: var(--accent); }}
    .tl-table td.row-bits {{
      text-align: center;
      font-family: var(--font-mono);
      font-size: 0.72rem;
    }}
    .tl-table td.row-bits.bits-o {{ background: var(--orange-bg); color: var(--orange-ink); font-weight: 700; }}
    .tl-table td.row-cpb {{
      text-align: center;
      font-family: var(--font-mono);
      font-size: 0.72rem;
      color: var(--ink-muted);
    }}
    .tl-cell {{
      position: relative;
      text-align: center;
      border-left: 1px solid rgba(255, 255, 255, 0.35);
      cursor: pointer;
      transition: filter 0.1s;
    }}
    .tl-cell:hover {{ filter: brightness(0.92); }}
    .tl-cell.st-g {{ background: #22c55e; color: #052e16; }}
    .tl-cell.st-y {{ background: #facc15; color: #422006; }}
    .tl-cell.st-o {{ background: #fb923c; color: #431407; }}
    .tl-cell.st-r {{ background: #dc2626; color: #ffffff; }}
    .tl-cell.st-empty {{ background: #f9fafb; cursor: default; }}
    .tl-cell.after-cursor.st-g, .tl-cell.after-cursor .cmp-st-g {{ background: #bbf7d0; color: #14532d; }}
    .tl-cell.after-cursor.st-y, .tl-cell.after-cursor .cmp-st-y {{ background: #fef08a; color: #713f12; }}
    .tl-cell.after-cursor.st-o, .tl-cell.after-cursor .cmp-st-o {{ background: #fed7aa; color: #7c2d12; }}
    .tl-cell.after-cursor.st-r, .tl-cell.after-cursor .cmp-st-r {{ background: #fecaca; color: #991b1b; }}
    .tl-cell.at-cursor {{ box-shadow: inset 0 0 0 2px #111827; z-index: 2; }}
    .tl-cue {{ font-size: 0.68rem; font-weight: 800; opacity: 0.85; }}
    .tl-ev-dot {{
      display: inline-block;
      border: 1px solid rgba(15, 23, 42, 0.18);
      font-family: var(--font-mono);
      font-size: 0.64rem;
      font-weight: 700;
      line-height: 1.05;
      padding: 1px 3px;
      border-radius: 3px;
      background: rgba(255, 255, 255, 0.96);
      color: #111827;
      box-shadow: 0 1px 2px rgba(0,0,0,0.16);
      cursor: pointer;
      transition: transform 0.1s, background 0.1s, box-shadow 0.1s;
    }}
    .tl-ev-dot:hover, .tl-ev-dot:focus-visible {{
      transform: scale(1.14);
      background: #ffffff;
      box-shadow: 0 0 0 2px #1d4ed8, 0 2px 4px rgba(0,0,0,0.22);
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

    /* Side-by-side comparison dual strip — distinct shapes + whitespace between schemes */
    .tl-table.compare-mode {{
      border-collapse: separate;
      border-spacing: 0 7px;
      background: #f8fafc;
    }}
    .tl-table.compare-mode thead th {{
      border-bottom: 1px solid #cbd5e1;
      background: #fafafa;
    }}
    .tl-table.compare-mode tbody tr.tl-row {{
      background: #ffffff;
      box-shadow: 0 1px 0 #cbd5e1, 0 -1px 0 #e2e8f0;
    }}
    .tl-table.compare-mode tbody tr.tl-row:hover {{
      box-shadow: 0 0 0 1.5px #3b82f6;
    }}
    .tl-table.compare-mode tbody td {{
      border-bottom: none;
      height: 32px;
      padding: 0;
    }}
    .tl-table.compare-mode td.row-name {{
      padding: 0 0.25rem 0 0.65rem;
    }}
    .cmp-name-flex {{
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 0.3rem;
      height: 32px;
    }}
    .cmp-name-main {{
      min-width: 0;
      overflow: hidden;
      text-overflow: ellipsis;
    }}
    .cmp-key-stack {{
      display: flex;
      flex-direction: column;
      justify-content: space-between;
      flex: 0 0 auto;
      height: 28px;
      font-family: var(--font-mono);
      font-size: 0.56rem;
      font-weight: 800;
      line-height: 1;
      text-align: center;
    }}
    .cmp-key-c {{
      height: 16px;
      width: 14px;
      display: flex;
      align-items: center;
      justify-content: center;
      background: #fef2f2;
      color: #991b1b;
      border: 1px solid #fecaca;
      border-radius: 3px 3px 0 0;
    }}
    .cmp-key-p {{
      height: 11px;
      width: 14px;
      display: flex;
      align-items: center;
      justify-content: center;
      background: #f0fdf4;
      color: #166534;
      border: 1px solid #bbf7d0;
      border-radius: 0 0 3px 3px;
    }}
    .cmp-cell {{ padding: 2px 0 !important; background: #ffffff; border-left: 1px solid rgba(226, 232, 240, 0.7); }}
    .cmp-stack {{
      display: flex;
      flex-direction: column;
      height: 28px;
      gap: 1px;
    }}
    .cmp-top {{
      height: 16px;
      display: flex;
      align-items: center;
      justify-content: center;
      font-size: 0.68rem;
      font-weight: 800;
      line-height: 1;
    }}
    .cmp-bot {{
      height: 11px;
      display: flex;
      align-items: center;
      justify-content: center;
      font-size: 0.56rem;
      font-weight: 800;
      line-height: 1;
      box-shadow: inset 0 1px 0 rgba(0, 0, 0, 0.08);
    }}
    .cmp-top.cmp-cap-l {{ border-top-left-radius: 4px; }}
    .cmp-bot.cmp-cap-l {{ border-bottom-left-radius: 4px; }}
    .cmp-top.cmp-cap-r {{ border-top-right-radius: 4px; }}
    .cmp-bot.cmp-cap-r {{ border-bottom-right-radius: 4px; }}
    .cmp-st-g {{ background: #22c55e; color: #052e16; }}
    .cmp-st-y {{ background: #facc15; color: #422006; }}
    .cmp-st-o {{ background: #fb923c; color: #431407; }}
    .cmp-st-r {{ background: #dc2626; color: #ffffff; }}
    .cmp-bot.cmp-st-g {{ background-image: repeating-linear-gradient(-45deg, rgba(255,255,255,0.22) 0 2px, transparent 2px 5px); }}
    .cmp-bot.cmp-st-y {{ background-image: repeating-linear-gradient(-45deg, rgba(255,255,255,0.28) 0 2px, transparent 2px 5px); }}
    .cmp-bot.cmp-st-o {{ background-image: repeating-linear-gradient(-45deg, rgba(255,255,255,0.24) 0 2px, transparent 2px 5px); }}
    .cmp-bot.cmp-st-r {{ background-image: repeating-linear-gradient(-45deg, rgba(255,255,255,0.24) 0 2px, transparent 2px 5px); }}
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
      border-left: 3px solid #7c3aed;
      border-radius: 7px;
      font-size: 0.88rem;
      scroll-margin-top: 5rem;
    }}
    .note-badge {{
      font-family: var(--font-mono);
      font-weight: 700;
      color: #6d28d9;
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
    @media (max-width: 980px) {{
      .layout {{ grid-template-columns: 1fr; padding: 1.25rem 0.85rem 3rem; }}
      .sidebar {{ position: static; max-height: none; display: flex; flex-wrap: wrap; gap: 0.25rem; padding: 0; }}
      .toc-title {{ width: 100%; margin: 0 0 0.25rem; }}
      .toc-link {{ border-left: none; border: 1px solid var(--border); border-radius: 999px; padding: 0.2rem 0.65rem; background: #ffffff; }}
      .toc-l3 {{ padding-left: 0.65rem; }}
      .paper {{ padding: 1.5rem 1.25rem 2rem; }}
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
        <span>Hash Function Survey</span>
        <span class="brand-tag">Servil Software Factory</span>
      </div>
      <div class="topbar-actions">
        <a class="btn" href="#interactive-timeline">Interactive Timeline</a>
        <a class="btn" href="#figure-3">Attack Table</a>
        <a class="btn btn-primary" href="{html.escape(meta["pdf_filename"], quote=True)}">Download PDF</a>
        <a class="btn" href="{html.escape(meta["repo_url"], quote=True)}" target="_blank" rel="noopener">Source</a>
      </div>
    </div>
  </header>

  <div class="layout">
    <nav class="sidebar" aria-label="Table of contents">
      <div class="toc-title">Contents</div>
      {toc_html}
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
      return esc(v).replace(/2\\^(\\d+)/g, '2<sup>$1</sup>');
    }}

    function resolveRow(events) {{
      const byYear = Object.create(null);
      for (const ev of events) byYear[ev.year] = ev;
      const out = Object.create(null);
      let cur = null;
      for (const y of YEARS) {{
        const ev = byYear[y] || null;
        if (ev) cur = ev.status;
        if (cur) out[y] = {{ status: cur, event: ev }};
      }}
      return out;
    }}

    const RESOLVED = DATA.hashes.map(h => ({{
      h,
      collision: resolveRow(h.collision.events),
      preimage: resolveRow(h.preimage.events)
    }}));

    const LINEAGE_SET = new Set((DATA.lineages || []).flatMap(l => l.chain));
    const BY_ID = Object.fromEntries(DATA.hashes.map(h => [h.id, h]));

    function matchesFilter(item) {{
      const h = item.h;
      if (state.search && !h.name.toLowerCase().includes(state.search)) return false;
      const kind = state.mode === 'preimage' ? 'preimage' : 'collision';
      const st = h[kind].safe;
      if (state.filter === 'lineage') return LINEAGE_SET.has(h.id);
      if (state.filter === 'cipher') return h.kind === 'cipher';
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
      const fig1Heading = h.kind === 'cipher' ? 'Confidentiality / Birthday / Distinguisher' : 'Collision Resistance';
      const fig2Heading = h.kind === 'cipher' ? 'Single-Key Recovery Resistance' : '(Second-)Pre-image Resistance';
      const yrDisp = h.display_year || h.year;
      const bitsDisp = h.bits_label || `${{h.bits}}-bit output`;
      const renderEvList = (evs) => evs.map(ev =>
        `<li><strong>${{ev.year}}</strong> <span class="pill pill-${{ev.status}}">${{esc(STATUS_WORD[ev.status])}}</span> — ${{esc(ev.summary)}} ${{refLinks(ev.refs)}}</li>`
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
      const yrHeaders = YEARS.map(y =>
        `<th class="yr-hdr ${{y === state.year ? 'yr-selected' : ''}}" data-year="${{y}}" title="Set snapshot year to ${{y}}">'${{String(y).slice(2)}}</th>`
      ).join('');

      const rowsHtml = visible.map(item => {{
        const h = item.h;
        const selClass = state.selectedId === h.id ? 'selected-row' : '';
        const linClass = LINEAGE_SET.has(h.id) ? 'lineage-row' : '';
        const bitsClass = (state.mode !== 'preimage' && h.bits_collision_risk === 'o') ? 'bits-o' : '';
        const parent = h.derived_from ? BY_ID[h.derived_from] : null;
        const kBadge = h.kind === 'cipher' ? ' <span class="kind-badge kind-cipher">cipher</span>' : '';
        const linSub = parent
          ? `<div class="derived-tag">↳ from ${{esc(parent.name)}}</div>`
          : (LINEAGE_SET.has(h.id) ? '<div class="derived-tag">● lineage root</div>' : '');
        const bitsTxt = h.bits_label || h.bits;
        let cellsHtml = '';
        if (state.mode === 'compare') {{
          const SYM = {{ g: '✓', y: '?', o: '!', r: '×' }};
          cellsHtml = YEARS.map((y, idx) => {{
            const c = item.collision[y];
            const p = item.preimage[y];
            const prevY = idx > 0 ? YEARS[idx - 1] : null;
            const nextY = idx + 1 < YEARS.length ? YEARS[idx + 1] : null;
            const after = y > state.year ? 'after-cursor' : '';
            const at = y === state.year ? 'at-cursor' : '';
            const cCls = c ? 'cmp-st-' + c.status : 'cmp-st-empty';
            const pCls = p ? 'cmp-st-' + p.status : 'cmp-st-empty';
            const cCapL = c && (!prevY || !item.collision[prevY]) ? 'cmp-cap-l' : '';
            const pCapL = p && (!prevY || !item.preimage[prevY]) ? 'cmp-cap-l' : '';
            const cCapR = c && (!nextY || !item.collision[nextY]) ? 'cmp-cap-r' : '';
            const pCapR = p && (!nextY || !item.preimage[nextY]) ? 'cmp-cap-r' : '';
            const cMark = c ? SYM[c.status] : '';
            const pMark = p ? SYM[p.status] : '';
            const title = c ? `${{h.name}} (${{y}}) — Top (Collisions/Confidentiality): ${{STATUS_WORD[c.status]}}; Bottom (Pre-images/Key Recovery): ${{STATUS_WORD[p.status]}}` : `${{h.name}} not yet published in ${{y}}`;
            return `<td class="tl-cell cmp-cell ${{after}} ${{at}}" data-id="${{esc(h.id)}}" data-year="${{y}}" title="${{esc(title)}}"><div class="cmp-stack"><div class="cmp-top ${{cCls}} ${{cCapL}} ${{cCapR}}">${{cMark}}</div><div class="cmp-bot ${{pCls}} ${{pCapL}} ${{pCapR}}">${{pMark}}</div></div></td>`;
          }}).join('');
        }} else {{
          const SYM = {{ g: '✓', y: '?', o: '!', r: '×' }};
          const map = state.mode === 'preimage' ? item.preimage : item.collision;
          cellsHtml = YEARS.map(y => {{
            const cell = map[y];
            const after = y > state.year ? 'after-cursor' : '';
            const at = y === state.year ? 'at-cursor' : '';
            if (!cell) {{
              return `<td class="tl-cell st-empty ${{after}} ${{at}}" data-id="${{esc(h.id)}}" data-year="${{y}}"></td>`;
            }}
            const ev = cell.event;
            let badge = '';
            if (ev && ev.refs && ev.refs.length) {{
              const first = ev.refs[0];
              const lbl = first.startsWith('note:') ? (NOTE_SYM[first.slice(5)] || '*') : first;
              badge = `<button type="button" class="tl-ev-dot" data-pop-event="1" data-id="${{esc(h.id)}}" data-year="${{y}}" data-kind="${{state.mode}}" aria-label="${{esc(h.name)}} ${{y}} citation [${{esc(lbl)}}]">${{esc(lbl)}}</button>`;
            }} else if (SYM[cell.status]) {{
              badge = `<span class="tl-cue">${{SYM[cell.status]}}</span>`;
            }}
            const cellTitle = (ev && ev.refs && ev.refs.length)
              ? ''
              : ` title="${{esc(`${{h.name}} (${{y}}): ${{STATUS_WORD[cell.status]}}` + (ev ? ` — ${{ev.summary}}` : ''))}}"`;
            return `<td class="tl-cell st-${{cell.status}} ${{after}} ${{at}}" data-id="${{esc(h.id)}}" data-year="${{y}}"${{cellTitle}}>${{badge}}</td>`;
          }}).join('');
        }}
        const nameInner = state.mode === 'compare'
          ? `<div class="cmp-name-flex"><div class="cmp-name-main">${{esc(h.name)}}${{kBadge}}${{linSub}}</div><div class="cmp-key-stack" aria-hidden="true"><span class="cmp-key-c" title="Top bar: Collisions / Confidentiality">C</span><span class="cmp-key-p" title="Bottom rail: Pre-images / Key Recovery">P</span></div></div>`
          : `${{esc(h.name)}}${{kBadge}}${{linSub}}`;
        return `<tr class="tl-row ${{selClass}} ${{linClass}}" data-id="${{esc(h.id)}}">` +
          `<td class="row-name" data-id="${{esc(h.id)}}">${{nameInner}}</td>` +
          `<td class="row-bits ${{bitsClass}}">${{esc(bitsTxt)}}</td>` +
          `<td class="row-cpb">${{h.cpb === null ? '?' : h.cpb}}</td>` +
          cellsHtml +
          `</tr>`;
      }}).join('');

      const subNote = state.mode === 'compare'
        ? '<div style="padding:0.48rem 0.85rem;font-size:0.78rem;color:#52525b;background:#fafafa;border-bottom:1px solid #e4e4e7;">Each separated band is one scheme: <strong>C (taller solid top bar)</strong> = Collisions / Confidentiality, <strong>P (slimmer striped bottom rail)</strong> = (Second-)Pre-images / Single-Key Recovery.</div>'
        : '<div style="padding:0.4rem 0.8rem;font-size:0.76rem;color:#52525b;background:#fafafa;border-bottom:1px solid #e4e4e7;">Hover or click any numbered citation icon inside the timeline (or inline) for a citation &amp; context pop-up. Scroll horizontally to view all years from <strong>' + T_START + '</strong> to <strong>' + T_END + '</strong>.</div>';

      const tblCls = state.mode === 'compare' ? 'tl-table compare-mode' : 'tl-table';
      mount.innerHTML = subNote +
        `<table class="${{tblCls}}"><thead><tr>` +
        `<th class="col-hash">Primitive</th><th class="col-bits">Bits</th><th class="col-cpb">cpb</th>${{yrHeaders}}` +
        `</tr></thead><tbody>${{rowsHtml || `<tr><td colspan="${{YEARS.length + 3}}" style="padding:1rem;text-align:center;color:#71717a;">No primitives match the current filter.</td></tr>`}}</tbody></table>`;

      renderStats();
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
        state.selectedId = evBtn.dataset.id;
        renderInspector(state.selectedId);
        openPopoverForEvent(evBtn, true);
        return;
      }}
      const hdr = e.target.closest('th.yr-hdr');
      if (hdr) {{ stopPlay(); setYear(hdr.dataset.year); return; }}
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
    }}

    function positionPopover(anchor) {{
      const rect = anchor.getBoundingClientRect();
      popover.style.left = '-9999px';
      popover.style.top = '-9999px';
      popover.classList.add('open');
      const pw = popover.offsetWidth;
      const ph = popover.offsetHeight;
      const vw = window.innerWidth;
      const vh = window.innerHeight;
      const pad = 12;
      let left = rect.left + rect.width / 2 - pw / 2;
      left = Math.max(pad, Math.min(vw - pw - pad, left));
      let top = rect.bottom + 8;
      if (top + ph > vh - pad && rect.top - ph - 8 >= pad) {{
        top = rect.top - ph - 8;
      }} else {{
        top = Math.max(pad, Math.min(vh - ph - pad, top));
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

    function openPopoverForEvent(btn, pin) {{
      const h = BY_ID[btn.dataset.id];
      const yr = Number(btn.dataset.year);
      const kind = btn.dataset.kind === 'preimage' ? 'preimage' : 'collision';
      if (!h) return;
      const ev = (h[kind].events || []).find(e => e.year === yr);
      if (!ev) return;
      const kindTitle = kind === 'preimage'
        ? (h.kind === 'cipher' ? 'Single-key recovery' : '(Second-)pre-image')
        : (h.kind === 'cipher' ? 'Confidentiality / birthday' : 'Collision');
      const cards = (ev.refs || []).map(renderRefCard).join('');
      const body = `
        <div class="pop-head">
          <div class="pop-title">
            <span>${{esc(h.name)}} &middot; ${{yr}}</span>
            <span class="pill pill-${{ev.status}}">${{esc(STATUS_WORD[ev.status])}}</span>
          </div>
          <button type="button" class="pop-close" aria-label="Close pop-up">&times;</button>
        </div>
        <p class="pop-context"><strong>${{esc(kindTitle)}}:</strong> ${{esc(ev.summary)}}</p>
        <div class="pop-refs">${{cards}}</div>
        <div class="pop-foot">
          <span>${{pin ? 'Pinned — Esc or click outside to close' : 'Click icon to pin pop-up'}}</span>
        </div>`;
      showPopover(btn, body, pin);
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
      const evBtn = e.target.closest('button.tl-ev-dot');
      if (evBtn) {{ openPopoverForEvent(evBtn, false); return; }}
      const cite = e.target.closest('a.cite');
      if (cite && !popover.contains(cite)) {{ openPopoverForCite(cite, false); return; }}
    }});

    document.addEventListener('mouseout', e => {{
      if (popPinned) return;
      const from = e.target.closest('button.tl-ev-dot, a.cite');
      if (from) {{
        const to = e.relatedTarget;
        if (to && (popover.contains(to) || from.contains(to))) return;
        schedulePopHide();
      }}
    }});

    document.addEventListener('focusin', e => {{
      if (popPinned) return;
      const evBtn = e.target.closest('button.tl-ev-dot');
      if (evBtn) {{ openPopoverForEvent(evBtn, false); return; }}
      const cite = e.target.closest('a.cite');
      if (cite && !popover.contains(cite)) {{ openPopoverForCite(cite, false); return; }}
    }});

    popover.addEventListener('mouseenter', cancelPopHide);
    popover.addEventListener('mouseleave', schedulePopHide);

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
        else {{ openPopoverForCite(cite, true); }}
        return;
      }}
      if (popPinned && !e.target.closest('button.tl-ev-dot')) {{
        closePopover();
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
    }});

    // Sortable Figure 3 table
    const surveyTable = document.getElementById('survey-table');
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
            parts.append(f'#link(<note-{nid}>)[#text(fill: rgb("#6d28d9"), size: 7.5pt)[\\[{_typst_escape(sym)}\\]]]')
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
            k = h.get("kind", "hash")
            if idx > 0:
                parts.append('#h(4pt)#text(weight: "bold", size: 9pt, fill: rgb("#4f46e5"))[→]#h(4pt)')
            parts.append(
                f'#box(fill: white, stroke: 0.7pt + rgb("#818cf8"), inset: (x: 5pt, y: 2.5pt), radius: 3pt)['
                f'#text(size: 7.4pt, weight: "bold", fill: rgb("#1e1b4b"))[{_typst_escape(h["name"])}] '
                f'#text(size: 6.4pt, fill: rgb("#4338ca"))[({_typst_escape(yr)}, {_typst_escape(k)})]]'
            )
        blocks.append(
            f'#block(breakable: false, fill: rgb("#eef2ff"), stroke: 0.6pt + rgb("#818cf8"), inset: 6pt, radius: 4pt, width: 100%, spacing: 5pt)[\n'
            f'  #text(size: 7.8pt, weight: "bold", fill: rgb("#312e81"))[{_typst_escape(lin["title"])}]\n'
            f'  #v(2pt)\n'
            f'  {"".join(parts)}\n'
            f'  #v(2pt)\n'
            f'  #text(size: 7pt, fill: rgb("#3730a3"))[{_typst_escape(lin["description"])}]\n'
            f']\n'
        )
    return "".join(blocks)


def _typst_timeline_columns(data: dict[str, Any]) -> list[tuple[str, int, int]]:
    """Build PDF year columns, collapsing contiguous >=4-year stretches with zero events into one labeled bridge."""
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


def render_typst_timeline(data: dict[str, Any], kind: str, fig_label: str, title: str) -> str:
    t_start = data["meta"]["timeline_start"]
    t_end = data["meta"]["timeline_end"]
    cols = _typst_timeline_columns(data)
    by_id = {h["id"]: h for h in data["hashes"]}
    lineage_ids = {cid for lin in data.get("lineages", []) for cid in lin["chain"]}
    status_cue = {"g": "✓", "y": "?", "o": "!", "r": "×"}
    status_ink = {"g": "#14532d", "y": "#422006", "o": "#7c2d12", "r": "#ffffff"}
    status_fill = {"g": "#22c55e", "y": "#facc15", "o": "#fb923c", "r": "#dc2626"}

    hdr_cells = ["[*Primitive*]", "[*Bits*]", "[*cpb*]"]
    col_widths: list[str] = ["114pt", "32pt", "17pt"]
    for lbl, y0, y1 in cols:
        if y1 > y0:
            hdr_cells.append(f'table.cell(fill: rgb("#e4e4e7"))[#text(size: 4.5pt, weight: "bold", fill: rgb("#52525b"))[{_typst_escape(lbl)}]]')
            col_widths.append("1.45fr")
        else:
            hdr_cells.append(f'[#text(size: 5.0pt, weight: "bold")[{_typst_escape(lbl)}]]')
            col_widths.append("1fr")

    rows: list[str] = []
    for h in data["hashes"]:
        resolved = resolve_timeline(h[kind]["events"], t_start, t_end)
        bits_fill = 'rgb("#ffedd5")' if (kind == "collision" and h.get("bits_collision_risk") == "o") else "white"
        in_lin = h["id"] in lineage_ids
        parent_id = h.get("derived_from")
        k_tag = ' #text(size: 4.6pt, weight: "bold", fill: rgb("#4338ca"))[\\[cipher\\]]' if h.get("kind") == "cipher" else ""
        if parent_id:
            p_name = _typst_escape(by_id[parent_id]["name"])
            lin_sub = f' #text(size: 4.8pt, fill: rgb("#4338ca"))[(from {p_name})]'
        elif in_lin:
            lin_sub = ' #text(size: 4.8pt, fill: rgb("#4338ca"))[(lineage root)]'
        else:
            lin_sub = ""
        name_fill = 'rgb("#eef2ff")' if in_lin else "white"
        name_stroke = '(left: 2.2pt + rgb("#4f46e5"), rest: 0.35pt + rgb("#d4d4d8"))' if in_lin else '0.35pt + rgb("#d4d4d8")'
        bits_disp = _typst_escape(h.get("bits_label", str(h["bits"])))
        row_cells = [
            f'table.cell(align: left, fill: {name_fill}, stroke: {name_stroke}, inset: (x: 2.8pt, y: 0.9pt))[#text(size: 5.9pt, weight: "bold")[{_typst_escape(h["name"])}]{k_tag}{lin_sub}]',
            f'table.cell(fill: {bits_fill})[#text(size: 5.4pt)[{bits_disp}]]',
            f'[#text(size: 5.4pt, fill: rgb("#52525b"))[{_typst_escape(fmt_cpb(h["cpb"]))}]]',
        ]
        for _lbl, y0, y1 in cols:
            entry = resolved.get(y0)
            if entry is None:
                fill_empty = 'rgb("#f4f4f5")' if y1 > y0 else 'rgb("#fafafa")'
                row_cells.append(f'table.cell(fill: {fill_empty})[]')
            elif y1 > y0:
                st = entry["status"]
                col = status_fill[st]
                ink = status_ink[st]
                row_cells.append(f'table.cell(fill: rgb("{col}"))[#text(size: 5.2pt, weight: "bold", fill: rgb("{ink}"))[···]]')
            else:
                st = entry["status"]
                col = status_fill[st]
                ev = entry["event"]
                if ev and ev.get("refs"):
                    first = ev["refs"][0]
                    lbl = NOTE_ID_TO_SYM[first.split(":", 1)[1]] if first.startswith("note:") else first
                    cue = status_cue[st]
                    txt = f"{cue}{lbl}"
                    mark = (
                        f'#box(fill: rgb("#ffffffeb"), inset: (x: 0.8pt, y: 0.35pt), radius: 1.2pt)['
                        f'#text(size: 4.5pt, weight: "bold", fill: rgb("#111827"))[{_typst_escape(txt)}]]'
                    )
                else:
                    ink = status_ink[st]
                    mark = f'#text(size: 5.3pt, weight: "bold", fill: rgb("{ink}"))[{_typst_escape(status_cue[st])}]'
                row_cells.append(f'table.cell(fill: rgb("{col}"))[{mark}]')
        rows.append("    " + ", ".join(row_cells) + ",")

    col_spec = "(" + ", ".join(col_widths) + ")"
    return f"""
#block(breakable: false, spacing: 4pt)[
  #text(weight: "bold", size: 8.5pt)[{fig_label}: {_typst_escape(title)} ({t_start}–{t_end})]
  #v(1.5pt)
  #table(
    columns: {col_spec},
    align: center + horizon,
    inset: (x: 0.4pt, y: 0.75pt),
    stroke: 0.35pt + rgb("#d4d4d8"),
    fill: (x, y) => if y == 0 {{ rgb("#f4f4f5") }} else {{ white }},
    table.header(
      {", ".join(hdr_cells)}
    ),
{chr(10).join(rows)}
  )
]
"""


def render_typst_timeline_legend(data: dict[str, Any]) -> str:
    cues = {"r": "×", "y": "?", "o": "!", "g": "✓"}
    cells = []
    for item in data["legend_hash"]:
        c = item["code"]
        pill = _typst_pill(c, f'{cues[c]} {item["label"]} ({item["short"]})')
        cells.append(f"[{pill} #text(size: 7.5pt, fill: rgb(\"#3f3f46\"))[{_typst_escape(item['description'])}]]")
    return (
        "#block(breakable: false, spacing: 6pt)[\n"
        "  #grid(columns: (1fr, 1fr), column-gutter: 12pt, row-gutter: 4pt,\n"
        "    " + ",\n    ".join(cells) + "\n"
        "  )\n"
        "]\n"
    )


def render_typst_figure3(data: dict[str, Any]) -> str:
    by_id = {h["id"]: h for h in data["hashes"]}
    lineage_ids = {cid for lin in data.get("lineages", []) for cid in lin["chain"]}
    rows = []
    for h in data["hashes"]:
        c = h["collision"]
        p = h["preimage"]
        nrefs = _typst_ref_tokens(h["fig3_name_refs"])
        in_lin = h["id"] in lineage_ids
        k_tag = ' #text(size: 6pt, weight: "bold", fill: rgb("#4338ca"))[\\[cipher\\]]' if h.get("kind") == "cipher" else ""
        parent_id = h.get("derived_from")
        if parent_id:
            lin_sub = f' #text(size: 6pt, fill: rgb("#4338ca"))[(from {_typst_escape(by_id[parent_id]["name"])})]'
        elif in_lin:
            lin_sub = ' #text(size: 6pt, fill: rgb("#4338ca"))[(lineage root)]'
        else:
            lin_sub = ""
        name_cell = f'*{_typst_escape(h["name"])}*{k_tag}' + (f" {nrefs}" if nrefs else "") + lin_sub
        c_trefs = _typst_ref_tokens(c["refs"]) or '#text(fill: rgb("#52525b"))[—]'
        p_trefs = _typst_ref_tokens(p["refs"]) or '#text(fill: rgb("#52525b"))[—]'
        yr_disp = _typst_escape(h.get("display_year", str(h["year"])))
        bits_disp = _typst_escape(h.get("bits_label", str(h["bits"])))
        name_td = (
            f'table.cell(fill: rgb("#eef2ff"), stroke: (left: 2.2pt + rgb("#4f46e5"), rest: 0.35pt + rgb("#d4d4d8")))[{name_cell}]'
            if in_lin else f"[{name_cell}]"
        )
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
        rows.append("    " + ", ".join(cells) + ",")

    return f"""
#block(spacing: 8pt)[
  #text(weight: "bold", size: 9.5pt)[Figure 3: Survey of the best known attacks on secure hash functions and reference ciphers]
  #v(4pt)
  #set text(size: 7.2pt)
  #table(
    columns: (2.25fr, 0.54fr, 0.68fr, 0.45fr, 0.72fr, 0.62fr, 0.48fr, 0.58fr, 0.72fr, 0.62fr, 0.48fr, 0.52fr),
    align: (left, right, right, right, center, right, right, center, center, right, right, center),
    inset: 2.8pt,
    stroke: 0.35pt + rgb("#d4d4d8"),
    fill: (x, y) => if y == 0 {{ rgb("#f4f4f5") }} else if y == 1 {{ rgb("#fafafa") }} else {{ white }},
    table.header(
      table.cell(colspan: 4, align: center)[*Primitive*],
      table.cell(colspan: 4, align: center, fill: rgb("#fef2f2"))[*Collisions / Confidentiality*],
      table.cell(colspan: 4, align: center, fill: rgb("#f0fdf4"))[*Pre-images / Key Recovery*],
      [*Name*], [*Year*], [*Bits*], [*cpb* #link(<note-star>)[\\[\\*\\]]],
      [*Safe?*], [*comp*], [*mem*], [*ref*],
      [*Safe?*], [*comp*], [*mem*], [*ref*],
    ),
{chr(10).join(rows)}
  )
  #v(3pt)
  #text(size: 7.4pt, fill: rgb("#52525b"))[
    *Legend:* *bits* = digest size (hashes) or block/key bits (ciphers); *cpb* = cycles per byte #link(<note-star>)[\\[\\*\\]]#text[;] *comp* = approximate computation; *mem* = approximate memory. Indigo-highlighted rows trace the *Salsa20 → ChaCha20 → Blake → BLAKE2 → BLAKE3* design lineage.
  ]
]
"""


def render_typst_notes(data: dict[str, Any]) -> str:
    parts = ["=== Notes <notes>"]
    for n in data["notes"]:
        parts.append(
            f'#block(inset: (left: 8pt, y: 3pt), stroke: (left: 2pt + rgb("#7c3aed")))[\n'
            f'  #text(size: 8.5pt)[#text(weight: "bold", fill: rgb("#6d28d9"))[\\[{_typst_escape(n["symbol"])}\\]] '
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
                    "\n#page(flipped: true, margin: (x: 0.34in, y: 0.36in))[\n"
                    + render_typst_lineage_box(data)
                    + render_typst_timeline_legend(data)
                    + render_typst_timeline(data, "collision", "Figure 1", "Chronological view of collisions (hashes) & confidentiality / distinguisher / birthday attacks (ciphers)")
                    + "\n]\n"
                    + "#page(flipped: true, margin: (x: 0.34in, y: 0.36in))[\n"
                    + render_typst_timeline(data, "preimage", "Figure 2", "Chronological view of (second-)pre-images (hashes) & single-key recovery attacks (ciphers)")
                    + '\n#v(3pt)\n#text(size: 7.2pt, fill: rgb("#52525b"))[*Note on ciphers:* Entries marked *\\[cipher\\]* (DES, 3DES, RC4, A5/1, GOST 28147-89, CAST5, AES, Salsa20, ChaCha20) are placed on the same two axes for design lineage and historical comparison: *Figure 1* tracks whether real-world use is broken (collisions for hashes; confidentiality, keystream-distinguisher, or block-birthday breaks for ciphers), while *Figure 2* tracks full inversion ((second-)pre-images for hashes; single-key recovery for ciphers). Indigo-highlighted rows mark the *Salsa20 → ChaCha20 → Blake → BLAKE2 → BLAKE3* lineage.]\n'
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


def main() -> int:
    ap = argparse.ArgumentParser(description="Build interactive HTML and Typst PDF.", allow_abbrev=False)
    ap.add_argument("--html-only", action="store_true", help="Build HTML and .typ source without invoking typst")
    args = ap.parse_args()
    build(skip_pdf=args.html_only)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

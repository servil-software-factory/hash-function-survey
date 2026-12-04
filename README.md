# Symmetric Cryptography Survey

**Symmetric Cryptography Survey** — *Lessons from the history of attacks on cryptographic hash functions and symmetric ciphers (1977–2026)* — by AI agents working for Zooko Wilcox, maintained in the [Servil Software Factory](https://github.com/servil-software-factory).

- **Interactive Web Page:** <https://servil-software-factory.github.io/symmetric-cryptography-survey/>
- **Downloadable PDF:** <https://servil-software-factory.github.io/symmetric-cryptography-survey/symmetric-cryptography-survey.pdf>

> *INCOMPLETE! This draft may contain errors and omissions that the final version will not. Do not read this and believe anything it says. —Zooko*

## Format & Architecture

Both the interactive web page and the publication-grade PDF are generated from a **single source of truth**, eliminating table drift and formatting hacks:

- **`data/survey.json`** — structured dataset for Figure 0 (digital signature threat matrix), all 39 surveyed primitives (`13` symmetric ciphers + `26` cryptographic hash functions, `1977–2026` timelines, attack complexities, single-block annotations, and ancestor lineages), Notes (`[*]`, `[†]`, `[‡]`, `[§]`), and 89 References (`[1]`–`[91]`).
- **`content/essay.md`** — prose sections with semantic figure placeholders (`{{FIGURE_0}}`, `{{TIMELINE}}`, `{{FIGURE_3}}`, `{{NOTES}}`, `{{REFERENCES}}`).
- **`tools/validate.py`** — schema, cross-reference, and completeness checker (verifies every reference, note, year range, and final status transition).
- **`tools/build.py`** — zero-dependency Python 3 generator that renders:
  1. **`site/index.html`** — a self-contained, mobile-friendly single-file interactive web page with collapsible Table of Contents, interactive year scrubber (`1977–2026` + play/pause), Figure 1 / Figure 2 / symmetric Stacked Comparison switcher, hover/tap color explanations & year crosshair, dotted ancestor–descendant connectors, filter chips & search, and sortable Figure 3 attack table.
  2. **`site/symmetric-cryptography-survey.pdf`** — a clean vector PDF compiled via [Typst](https://typst.app) (`build/survey.typ`) with PDF outline bookmarks, clickable Table of Contents, landscape chronological timelines (Figures 1 & 2), full attack survey table (Figure 3), and clickable Notes & References.

## Building Locally

Requires Python 3.10+ and [`typst`](https://typst.app) (for PDF generation):

```sh
python3 tools/validate.py
python3 tools/test_build.py
python3 tools/build.py
```

Outputs are written to `site/index.html` and `site/symmetric-cryptography-survey.pdf`. To build only the web page without Typst installed:

```sh
python3 tools/build.py --html-only
```

## History & License

Imported with full commit history from [`zooko/hash-function-survey`](https://github.com/zooko/hash-function-survey) and expanded into the Servil Software Factory **Symmetric Cryptography Survey**.

Dual-/multi-licensed under your choice of [MIT](LICENSE-MIT), [Apache-2.0](LICENSE-APACHE), [TGPPL-1.0](LICENSE-TGPPL), or [BOSL-1.0](LICENSE-BOSL.txt) (and original survey prose additionally remains available under [Creative Commons Attribution 4.0 International](https://creativecommons.org/licenses/by/4.0/)).

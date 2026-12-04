# Hash Function Survey

**Lessons from the History of Attacks on Secure Hash Functions** — by AI agents working for Zooko Wilcox, maintained in the [Servil Software Factory](https://github.com/servil-software-factory).

- **Interactive Web Page:** <https://servil-software-factory.github.io/hash-function-survey/>
- **Downloadable PDF:** <https://servil-software-factory.github.io/hash-function-survey/history-of-hash-function-attacks.pdf>

> *INCOMPLETE! This draft may contain errors and omissions that the final version will not. Do not read this and believe anything it says. —Zooko*

## Format & Architecture

Both the interactive web page and the publication-grade PDF are generated from a **single source of truth**, eliminating table drift and formatting hacks:

- **`data/survey.json`** — structured dataset for Figure 0 (digital signature threat matrix), all 21 surveyed hash functions (`1989–2017` collision & `(second-)pre-image` timelines, attack complexities, and citations), Notes (`[*]`, `[†]`, `[‡]`, `[§]`), and all 54 References (`[1]`–`[55]`).
- **`content/essay.md`** — clean prose sections with semantic figure placeholders (`{{FIGURE_0}}`, `{{TIMELINE}}`, `{{FIGURE_3}}`, `{{NOTES}}`, `{{REFERENCES}}`).
- **`tools/validate.py`** — schema, cross-reference, and completeness checker (verifies every reference, note, year range, and final status transition).
- **`tools/build.py`** — zero-dependency Python 3 generator that renders:
  1. **`site/index.html`** — a self-contained, navigable single-file interactive web page with sticky Table of Contents, interactive year scrubber (`1989–2017` + play/pause), collision / pre-image / stacked comparison switcher, filter chips & search, click-to-inspect event panel, and sortable Figure 3 attack table.
  2. **`site/history-of-hash-function-attacks.pdf`** — a clean vector PDF compiled via [Typst](https://typst.app) (`build/survey.typ`) with PDF outline bookmarks, clickable Table of Contents, landscape chronological timelines (Figures 1 & 2), full attack survey table (Figure 3), and clickable Notes & References.

## Building Locally

Requires Python 3.10+ and [`typst`](https://typst.app) (for PDF generation):

```sh
python3 tools/validate.py
python3 tools/test_build.py
python3 tools/build.py
```

Outputs are written to `site/index.html` and `site/history-of-hash-function-attacks.pdf`. To build only the web page without Typst installed:

```sh
python3 tools/build.py --html-only
```

## History & License

Imported with full commit history from [`zooko/hash-function-survey`](https://github.com/zooko/hash-function-survey).

- Repository code & build tooling: [The Unlicense](LICENSE) (public domain).
- Survey text & tables: [Creative Commons Attribution 4.0 International License](https://creativecommons.org/licenses/by/4.0/).

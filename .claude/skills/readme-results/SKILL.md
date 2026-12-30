---
name: readme-results
description: Rules for the paper's headline results in README.md and the figures drawn from them (results_overview.py, teaser.py). Use before editing README results, the line under the badges, docs/assets figures, or deciding whether run outputs may be committed.
---

No run outputs in the repository: transcripts, rows, streams, figures rendered from runs and
tables derived from them stay out of git (`.gitignore`), except the trimmed, scrubbed agent
sessions under `tests/fixtures/` that the readers are tested on.

The one exception is the paper's headline results in `README.md` (the line under the badges, the
Results section, and the teaser's closing results, which read `docs/assets/results_overview.py`'s
`ROWS`; that script also draws `results_overview.*`, which the README no longer shows): quoted
from the paper's Table 1 and attributed to it.

- Change them only with the paper.
- Redraw both figures with `python docs/assets/results_overview.py` and
  `python docs/assets/teaser.py --plex FONTS` (its docstring says where to get IBM Plex).
- The teaser's middle act is a schematic with made-up sessions and no numbers.

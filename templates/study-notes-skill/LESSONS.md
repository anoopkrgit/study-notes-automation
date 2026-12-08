# Lessons

Accumulated defects and what now prevents each one. `retro.py` proposes additions after
every run; add accepted items here so the next run starts from them.

A lesson only belongs here if it is **prevented by code**, or if it is a judgement call
that cannot be. "Remember to be careful" is not a lesson.

## Quality is the fixed point

The reference build is `Circles_Class9_Study_Notes.docx` — approved for accuracy,
diagram clarity, content organisation, presentation and worked-example quality. Its
measurements are in `quality/baseline.json` and enforced by `tools/baseline.py`.

**No optimisation, and no self-learning change, may lower a baseline gate.** Token and
time savings all push toward less: fewer figures, shorter prose, fewer checks. Each
looks like a win alone; together they are how the document gets worse. Any proposed
change must be rejected if `baseline.py` fails after it.

## Prevented by code

| # | Defect (first production run) | Now prevented by |
|---|---|---|
| 1 | Labels overprinting the sector wedge | `figlib` auto-placement + `CollisionError` |
| 2 | Centre label sitting on the circumcentre dot | same |
| 3 | Chords stacked too close, pointless dotted chord | declarative spec; geometry is solved |
| 4 | Secant endpoints not collinear with P | `ray_circle()` solver |
| 5 | Heading colliding with the circle; point clipped | collision check + canvas gates |
| 6 | Vertex label over the explanation text | collision check |
| 7 | Five figures built by eye — degenerate geometry | `foot/tangent_pts/circumcenter` constructors |
| 8 | Recap map implied a hierarchy that does not exist | judgement — no code can catch this |
| 9 | `A(...table())` — table() returns one object | schema; callers cannot spread |
| 10 | Divisions written inline with `÷` | `{"frac":[n,d]}`; no parser exists to be wrong |
| 11 | `d² + L/2²` — ambiguous exponent | `{"sup":[{"frac":[..]},2]}` |
| 12 | "Solution 19" widowed at a page foot | `cantSplit` in `qabox`, asserted by `qa.py` |
| 13 | Board wrote θ=18° where (180−160)/2=10 | `verify.py` recomputes every answer |
| 14 | A `table` block immediately followed by a `callout`/`wex` block (both render as OOXML `Table`s) put two `<w:tbl>` elements back-to-back with no `<w:p>` between them — Word merged/mis-rendered them (worked examples visibly crammed inside the preceding table's cell) and very likely aborted pagination outright partway through a real chapter; LibreOffice tolerated the same file, just wrong, which is why it wasn't caught by `qa.py`'s page-count/collision checks | `flat()` inserts a minimal empty paragraph between any two adjacent rendered `Table`s |
| 15 | An unconditional `pagebreak` block landed right where the previous content already ended at a page boundary, producing a genuinely blank page in both Word and LibreOffice | `h1` block's `pageBreakBefore` option (paragraph property, idempotent — no-op if already at the top of a page) preferred over a `pagebreak` block before a heading, except the one transition `invariants.py` structurally checks for a literal `pagebreak` |
| 16 | `"5 cm/s"` and `"odd/even split"` false-positived as inline divisions | `SLASH_OK` widened to a general `{c,k,m,''}m/{s,h}` unit pattern plus `odd/even`/`even/odd` |

## Found while building this skill

| Defect | Prevented by |
|---|---|
| Collision check missed one-letter labels ("P" is ~3 samples wide) | size-relative core test, not an absolute hit count |
| `ImageRun` without `type` wrote `word/media/*.undefined` | `type:'png'` + `qa.py` guard |
| Margin check flagged the header/footer, which legitimately sit in the margin | header/footer bands excised; guard set at 0.45in from measured data |
| Widow check looked at the second-to-last line | checks last and second-to-last |
| `npm --prefix <skill>/lib install` silently does nothing (skill dir is read-only) | install into the working folder, `NODE_PATH` |
| Verbose `{"t":...}` JSON was 9% *more* expensive than the JS it replaced | terse positional form, measured at −3% vs JS |
| A lone `/` from "Minor / major arc" failed the reference document | tight-slash rule: `(?<=\S)/(?=\S)` |
| `panels` and `objectives` had no block type, so part7 used raw docx | `D.panels()`, `D.objectives()` |
| All 40 figures re-rendered on every correction round | spec+figlib hash cache; one edit costs ~2s not ~34s |
| Absolute size floors (words, figure count) were meaningless across chapters of different scope | density ratios + source coverage; no absolute totals |
| Every test checked a tool, none checked that the pipeline still reproduces the approved document | `tools/regress.py` rebuilds a verbatim reference section and compares |
| `f02_symmetry`: four mirror lines cross at the centre, so no default slot for the "O" label is clear | `prefer:[22], r:0.30` - recorded here because auto-placement cannot solve a genuinely occupied centre |

## From the Section-5 regeneration

| Finding | Now prevented by |
|---|---|
| Angle labels can claim values the drawn geometry does not have | diagram-truth gate: labels vs measured geometry, ±1.5° |
| Worked-example steps stated *what* but not *why* | `wex` block; build rejects steps without reasons |
| A construction point (E) landed 5° from an existing point (B) — readable, confusing | no gate catches near-coincidence yet; LOOK at one render of any proof figure |
| Three numeric labels in a six-chord figure cannot be placed cleanly | equality marks + one number in a boxed callout; the crowding was the design's fault, not the placer's |
| Long callout leader-lines crossing a figure add noise | numeric labels in-figure; callouts only for genuine asides |

## Figure style — the user prefers the reference look; match it

| Finding | Rule now |
|---|---|
| Collision gate can be passed by DELETING decoration; the result is a sparse, poorer figure | when a collision fires: enlarge canvas, move labels, split into panels — never strip bands/callouts/notes |
| Parallel cases (Case 1/2/3) belong in ONE multi-panel figure with per-panel sub-captions | figbuild `"panels":[...]`; a single-case figure where the reference used three silently downgrades the design |
| Theorem figures use SYMBOLIC labels (θ, 2θ) — they generalise; concrete numbers belong in worked examples | prefer symbols in theorem figures; numeric instances get the diagram-truth check |
| Arc bands: bold (lw 6-7), saturated, minor=orange / major=green; both arc values labelled incl. the reflex one | copied from the reference palette |
| Summary note INSIDE the figure ("minor + major = 360°"); callouts at edges with short leaders | long leader lines crossing a figure add noise |
| Text→figure coherence: prose said "through X" after X was dropped from the redesign | the linkage gate checks figure→text only; when redesigning a figure, grep the prose for its point names |

## From the Physics-Ch5-Optics run (`retro.py`, 2026-08-05)

`retro.py`'s own tally: 35 label-on-geometry collisions and 5 label-on-label collisions
across one chapter's figure set, several figures needing 3-6 rebuild attempts each
(worst: 6 attempts). None of this is a defect a check can fully prevent — collision
detection is already catching every one of these before shipping — but the volume is
pure correction-round overhead, avoidable by starting more generously instead of
iterating into it:

- **Start each new figure's canvas bigger than feels necessary**, especially for
  figures with >4 labels or any angle mark — narrow-angle `arcmark` labels in
  particular (see the reference `f16`-style minimum-mirror-length proof: two `i`/`r`
  angle marks sharing a vertex at a ~19° angle need visibly different `tr` values, or
  their bisectors sit too close together to avoid overlapping even at a generous `r`).
  Shrinking a canvas after it passes is free; growing one after a collision costs a
  full rebuild-and-recheck round.
- **Set `prefer=` directions up front for labels near a figure's busiest region**
  (where the most rays/segments converge — an intersection, an angle vertex, a
  mirror-hit point) rather than waiting for `figbuild` to reject the default placement.
- This is exactly the class of issue `SKILL.md`'s "Sources" section's transcript-topic
  checklist advice mirrors for content: catching it before the first render is free,
  catching it via the collision gate after costs a round every time.

## From the Physics Ch 6/7/8 runs (2026-12-08) — tool bugs

Each item below is a bug in the skill's own tools, found while building three chapters.
The first three are fixed in code (regression tests in `tests/test_skill_tools.py`);
the workarounds are no longer needed. The `fx` item is still open.

- **`figlib` false collisions from every axes patch.** `_geometry_points()` samples
  patches via `Path.cleaned()`, which appends a STOP vertex at display (0, 0). That
  adds a phantom line from each patch's last vertex to the figure's bottom-left
  corner; any text on that ray "collides". This hits closed Polygons, open Polygons,
  FancyArrowPatch heads and Circles alike, so text far from any drawn shape fails.
  Diagnose by listing which artist's samples land in the text's core box.
  *Workaround:* draw fills as a `PolyCollection` with `offsets=[(1e4, 1e4)]` and
  `offset_transform=Affine2D().scale(0)` (sampled off-canvas, drawn in place, z-order
  kept); draw outlines and arrow shafts as lines so they are still checked.
  Figure-level fills (`fig.add_artist`) also pass but break occlusion — lines show
  through discs. *Fixed:* `_geometry_points` splits each path at MOVETO/STOP and
  closes CLOSEPOLY on the subpath start. Found on the way: patches were sampled
  through `get_patch_transform()` twice, so Circles, Ellipses and Rectangles were
  checked at the wrong size and place, and their overlaps were missed. Collections
  other than scatter are now sampled by their real paths, not just their offsets.
- **`invariants.py` misses topics in plain-string paragraphs.** `all_text()` iterates
  `runs`; when a terse `["p", "…"]` gives runs as a string, it iterates characters, so
  a topic phrase there is never found. It reports a false "transcript topic absent"
  (retro.py then mis-files it as a coverage gap). *Workaround:* put every transcript
  topic in an h2/h3 heading, or write the paragraph as `["p", ["…"]]`.
  *Fixed:* a string `runs` is taken as one part.
- **`ingest.py` skipped files whose names contain `[ ]`** (glob metacharacters), and
  **squashed very tall single-page PDFs** (a ~17,000 pt whiteboard export) into one
  unreadable image. *Workaround:* copy or rename to drop the brackets; slice tall pages
  into overlapping tiles (~1400 px tall, ~120 px overlap) before the transcript
  subagent reads them. *Fixed:* existing paths are taken literally and rendered
  pages are globbed with `glob.escape`; pages taller than 2x their width are cut
  into `p-N_tNN.png` tiles automatically.
- **`fx` tokens are a flat list** (still open). `["fx", true, [["F = ", {"frac": …}]]]` (nested)
  fails with `bad token`; write `["fx", true, ["F = ", {"frac": …}]]`.

## From the Chemistry-Ch3-Ionic-Equilibrium run (2026-12-08, hand run on Windows)

| Defect | Now prevented by |
|---|---|
| Every Python tool died with `UnicodeDecodeError` (cp1252) reading UTF-8 JSON, and with `UnicodeEncodeError` printing ⁺ ₂ etc. to a pipe, unless `PYTHONUTF8=1` happened to be set | every text-mode `open()` passes `encoding='utf-8'`; every tool reconfigures stdout and stderr to UTF-8 at import |
| `validate.py` rejected every terse block (`["p", …]` is "not of type object"), so on a terse chapter the structural gate was pure noise and got skipped. The schema also lacked `wex`, `panels` and `objectives`, and a `content.d` part failed for having no `meta` | `validate.py` normalises terse content through `build.js --check` (the one normaliser, so no drift); the schema knows the three block types; parts may omit `meta` |
| `npm install docx` into a Google Drive output folder gave `ERR_INVALID_PACKAGE_CONFIG`: the sync client serves `node_modules/*/package.json` in a state node cannot read | SKILL.md installs into a local folder (`$LOCALAPPDATA` or `~/.cache`) and only when `require('docx')` fails, so the unattended pipeline's global install is untouched |

## From the Maths-Ch5-Straight-Lines run (2026-12-08, hand run on Windows)

| Defect | Now prevented by |
|---|---|
| Topic coverage matched the transcript's exact phrase, so 28 of 37 topics the notes taught in full failed ("condition for parallel lines" vs a "Parallel Lines" section) until transcript wording was pasted in as headings - the gate rewarded copying, not coverage | `tools/_topics.py`, shared by `invariants.py` and `baseline.py`: covered = exact phrase anywhere OR every key word (stop-words dropped, plural `s` stemmed) inside ONE h1 section |
| Two correction rounds on `verify.py` "could not evaluate" for tuple answers and `zip`/`sorted` | SKILL.md: one number per check, and which functions are available |

Judgement, for coordinate-geometry figures (16 label collisions on one chapter):

- `ray` extends past BOTH endpoints, so a label just beyond either end sits on the line.
  Label free ends with `"prefer"` pointing away from the line's direction, or use `seg`.
- A point where three or more lines meet (an intersection, a foot of a perpendicular
  on a crowded figure, a midpoint with ticks) never has a clear slot. Set its label to
  `{"text": ""}` (keeps the dot) and write the name as a `notes` entry in open space
  inside one wedge between the lines. That rule would have avoided ~12 of the 16.
- Axes are two `arrow` items; put the `x` / `y` names in `notes`, not on points.

## Judgement calls no tool will catch

- A diagram can be geometrically perfect and still teach the wrong idea (defect 8).
  Ask what the arrows imply, not just whether they overlap.
- Completeness against the transcript. `invariants.py` compares topic strings, which
  catches omissions but not shallow treatment.
- Whether an analogy actually helps a 13-year-old. The reference used goats, cinema
  screens, bicycle wheels and pizza; abstraction dressed as analogy is worse than none.
- Whether the source is internally contradictory. Say so in one line, state your
  interpretation, proceed.

## Speed

The first run took ~40 minutes. Compute was a small part of that: 20 figures render in
~11s, LibreOffice converts in seconds. The time was ~45 sequential model turns with a
context that grew past 150k tokens.

So speed and token cost have the same lever: **fewer turns, smaller context.**
- prebuilt scripts — nothing to re-derive
- fail-fast validation — one round trip per class of error, with block indices
- incremental figures — a fix round re-renders what changed
- `content.d/` parts — a rejection re-emits one section, not the chapter
- `--patch` — a revision costs a few hundred tokens, not ~28,000
- transcript subagent — images never enter the main context

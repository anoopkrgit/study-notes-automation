---
name: study-notes
description: >
  Generate a complete, print-ready .docx study-notes document for a single school
  chapter (Physics, Chemistry, or Mathematics), written so a 13-year-old can self-study
  it alone. Use when the user asks for study notes, class notes, or a self-study document
  for a named chapter, optionally attaching a class transcript, textbook scans, a prepared
  summary, or a draft to improve. Produces dark-blue-headed, A4, 12pt Calibri Word docs
  with annotated matplotlib diagrams, stacked-fraction formulae, colour-coded callouts,
  worked examples, a decision guide, common-mistakes section, formula reference card,
  15+ ramped practice problems (questions then solutions), and a one-page cheat sheet.
---

# Study Notes Generator

Produce ONE chapter's self-study notes as a `.docx`. Work silently, one pass, deliver the
file with one or two sentences. No progress narration, no mid-task confirmation.

**You write data, not code.** The mechanics — page setup, OMML fractions, callout boxes,
figure geometry, label placement, page-break safety — all live in `lib/`. Writing
matplotlib or `docx` calls by hand is how the first version of this skill burned ~150k
tokens per document and still shipped 13 layout defects. Author two JSON files and run
five commands.

All paths below are relative to this SKILL.md. Never hardcode an absolute skill path;
the location changes every session.

## Pipeline

**The skill directory is read-only.** Work in your own output folder, but install the
`docx` module into a LOCAL, non-synced folder. `npm --prefix <skill>/lib install` silently
does nothing; installing into a Google Drive / OneDrive / Dropbox folder breaks with
`ERR_INVALID_PACKAGE_CONFIG` (the sync client serves node_modules files in a state node
cannot read).

```bash
cd <your working folder>                     # output folder - may be on a synced drive
if ! node -e "require('docx')" 2>/dev/null; then    # the unattended pipeline already has it
  N="${LOCALAPPDATA:-$HOME/.cache}/study-notes-node" # local, never a synced drive
  [ -d "$N/node_modules/docx" ] || (mkdir -p "$N" && cd "$N" && npm install --silent --no-audit --no-fund docx@9.7.1)
  export NODE_PATH="$N/node_modules"
fi
export PYTHONUTF8=1 PYTHONIOENCODING=utf-8   # Windows Python otherwise reads files as cp1252
S=<absolute path of this skill directory>

python3 $S/tools/ingest.py   <sources>/*.pdf --out sources/  # 1. sources -> text / cropped pages
python3 $S/tools/validate.py content.json                    # 2. structural gate; one content.d part at a time is fine
                                                             #    terse blocks are normalised via build.js --check
python3 $S/tools/validate.py figures.json
python3 $S/lib/figbuild.py   figures.json --out figs/        # 3. figures; FAILS on collisions
python3 $S/tools/verify.py   content.json                    # 4. recompute every answer
node    $S/lib/build.js      content.json --figs figs -o "<Name>.docx"
python3 $S/tools/qa.py       "<Name>.docx" --content content.json --figs figs --pdf   # 5. QA
```

Figures and the .docx land in your working folder, node_modules in the local folder
above; nothing is ever written back into the skill.

Fix whatever the reports name, rerun. Every message carries a block index or figure id.
`$S/example/content.json` and `$S/example/figures.json` are a working reference — read them
before authoring your own.

### Revising after a failed gate — use `--patch`, never a scratch script

A gate rejection is a *correction round*, not a rebuild. Two supported ways to make one,
both cheap:

```bash
node $S/lib/build.js content.json --patch patch.json -o "<Name>.docx"   # targeted edit
python3 $S/tools/validate.py content.d/07_boyle.json                     # or edit ONE part
```

**Never write a throwaway Python script that rewrites `content.json`.** Hand-rolled
`_fix_slashes.py` / `_insert_figs.py` / `_add_crossref.py` files are the single most
expensive habit measured on a real run: 16 of them in one chapter, `--patch` used zero
times, and every one of them cost a full write-run-revalidate round on a context that was
already 400k tokens. `--patch` costs a few hundred tokens; re-emitting `content.json`
costs ~28,000. If a fix feels too fiddly for `--patch`, edit the single `content.d/<part>.json`
that owns it and rebuild — a rejection then re-emits one section, not the chapter.

The same rule applies to figures: change the spec in `figures.json` and re-run
`figbuild.py` (it hash-caches, so one edit costs ~2s, not ~34s). Do not post-process PNGs.

## Step 1 — sources

`ingest.py` splits sources automatically:

- **Text-layer PDFs** (textbook chapters) → `pdftotext`. Cheap. Read directly.
- **Image-only PDFs** (whiteboard captures, photographed boards) → written to
  `sources/<name>_pages/`, with the resolution chosen automatically: `ingest.py`
  measures the ink stroke width on a probe page and picks the lowest dpi that keeps
  strokes ~2.8px, capped by the 1568px long-edge limit past which extra dpi is
  discarded anyway. Do not pass `--dpi` unless you have a reason; the right value
  varies by more than 2x between sources (measured: 70 dpi for a marker-on-board
  capture, 142 dpi for handwriting over printed notes). Pages are then autocropped
  to the ink bounding box (17-42% saving, source-dependent), and everything is
  cached on the file's SHA-256, so a re-run or a revision costs **zero**.

  If ingest prints a thin-stroke WARNING, look at one page before trusting the
  transcription — fine print and ruled lines drag the measure down, and the page is
  often still perfectly readable.

  A very tall page (taller than 2x its width — some whiteboard apps export a whole
  lecture as one page) is cut into tiles `p-N_t01.png`, `p-N_t02.png`, … with ~120 px
  overlap. Have the subagent read them in order as one page and drop the line repeated
  at each tile seam.

### Reading image pages — use a subagent

**Never read transcript page images in the main thread.** Context is re-billed on every
turn: 27 pages read at turn 6 are still being paid for at turn 45. Spawn a subagent:

> Read every PNG in `sources/<name>_pages/` in order. Return ONLY JSON, no commentary:
> `{"pages":[{"n":1,"topics":[...],"statements":["∠BAQ = ∠BCA", ...],`
> `"diagrams":[{"desc":"circle, chord AB, tangent PQ at A","labels":["A","B","P","Q"]}],`
> `"worked_examples":[{"given":"...","asked":"...","steps":[...],"answer":"..."}],`
> `"board_errors":["step 3 says θ=18°, but (180−160)/2 = 10°"]}]}`
> Transcribe what is on the board. Do not solve, improve, or reorder anything.
> Each `topics` entry is ONE atomic concept, short enough to be a section heading —
> never a comma-joined list ("beam types: convergent, divergent, parallel" is THREE
> topics, not one). `invariants.py --transcript` checks each topic is covered: its
> exact phrase anywhere, or all of its key words inside one h1 section. A compound
> topic is much easier to half-cover and fail that check than three small ones.

Save the result as `sources/transcript.json`. The main thread reads that, never the images.

Before authoring `content.json`, skim the flattened `topics` list from every page as a
checklist and note, per topic, which section will cover it — catching a gap here is
free; catching the same gap via `invariants.py --transcript` after a full build costs a
correction round.

**Do not OCR handwritten boards.** They are cursive on a dark ground mixed with hand-drawn
geometry and notation. OCR fails on the handwriting, fails worse on the maths, and returns
nothing for the diagrams — which carry about half the information. It also fails
*confidently*, and a corrupted transcript yields a polished, wrong, 56-page document.
Use `--calibrate` if you suspect the dpi is higher than the handwriting needs.

## Step 2 — content.json

Schema: `$S/schema/content.schema.json`. Blocks: `title h1 h2 h3 p bullets steps formula
figure table callout question solution toc pagebreak spacer`.

Runs are strings or `{b}` bold, `{i}` italic, `{f}` formula, `{frac:[n,d]}`, `{sqrt:…}`,
`{sup:[base,exp]}`.

- **Divisions are `{"frac":[n,d]}`, always.** A `/` in visible prose is rejected by the
  builder. Declaring fractions structurally is why there is no fraction parser here, and
  therefore no fraction-parser bug.
- A fraction carrying an exponent needs explicit brackets:
  `["r² = d² + (", {"frac":["L","2"]}, ")²"]`.
- Real symbols (√ ² × ≈ θ π ∴ ⇒), never ASCII. Chemistry gets real sub/superscripts
  (H₃PO₄, MnO₄⁻), never H3PO4, never LaTeX.
- Every worked example and practice answer needs a `checks` entry. This is the check that
  caught a real board arithmetic slip on the first run; it is not ceremony.
- **One number per check.** `verify.py` evaluates `expr` and `expect` to a single float
  with no builtins beyond `math` functions plus `abs round min max sum`. A tuple answer
  or `zip`/`sorted` fails as "could not evaluate". Check a pair as two entries, or as
  `abs(x1 - a) + abs(x2 - b)` with `expect` 0.

### Worked examples are structured, not prose

Use the `wex` block: `["wex","5.1",{"given":…,"find":…,"steps":[[do, why],…],
"answer":…,"check":{"expr":…,"expect":…}}]`. The build REJECTS any step whose `why`
is missing — a bare calculation teaches imitation, not understanding. The `check` is
recomputed by `verify.py` automatically. Ceilings: ≤8 steps, ≤420 words per example.

### Diagrams must not lie

`figbuild` measures the drawn geometry against every numeric claim: an angle labelled
`"80°"` must measure 80° ±1.5, segments sharing tick marks must be equal, right-angle
marks must sit on 90° corners. A figure that is readable but WRONG mis-teaches with
total confidence, so it fails the build. Use `"reflex": true` on an angle item to
draw and label the >180° arc. Prefer equality marks (`"n": 2`) over repeating the same
number in a crowded figure — state the number once in a boxed callout instead.

### Figure style — match the reference, and never fix collisions by deleting

The reference look: bold arc bands (lw 6–7, minor=orange, major=green), both arc values
labelled including the reflex one, symbolic θ/2θ in theorem figures, a summary note
inside the figure, callouts at the edges with short leaders. Parallel cases go in ONE
figure via `"panels": [...]` with per-panel `subtitle`. When the collision gate fires,
add space (canvas, panels, label radius) — stripping bands or callouts passes the gate
by making the figure worse, which is the one trade this skill must never make. After
redesigning any figure, grep the prose for its point names: the text may reference
points the new design no longer has.

### Conciseness is enforced, not hoped for

`pedagogy.py` sets ceilings — ≤2,000 words per section, ≤420 per worked example — and
floors: an analogy per ~2 teaching sections, a recall prompt (redraw / try it / check
for yourself) per 3, every figure's labels discussed by the prose around it. Quality
gates push the document up, these push it down; the target is the band between.

## Step 3 — figures.json

Schema: `$S/schema/figures.schema.json`.

**Declare points by construction, never by typed coordinate:**

```json
"points": {
  "O": [0, 0],
  "A": {"on": "c", "deg": 200},
  "B": {"on": "c", "deg": -20},
  "M": {"foot": ["O", "A", "B"]},
  "T": {"tangent": ["P", "c"], "pick": 0},
  "X": {"secant": ["P", "Q", "c"], "pick": 1}
}
```

Constructors: `on/deg, foot, mid, along, inter, reflect, tangent, secant, circum,
incenter, offset`. A literal `[x,y]` is for genuinely free points only, such as a centre.
Guessing coordinates by eye produced degenerate and non-collinear figures on the first
run; the solver makes that impossible.

**Never hand-tune label offsets.** `"labels": "auto"` places every label by collision
scoring. Nudge with `"prefer": [90]` (compass degrees) if you want a specific side.
`figbuild.py` **fails the build** if any label still overprints geometry or another
label — you do not need to look at the figure to know it is clean.

**Escape hatch:** genuinely bespoke figures (concept maps, cheat-sheet grids) stay as
hand-written Python importing `$S/lib/figlib.py`. Declare them as
`{"id": "...", "script": "figs_custom.py"}`. A schema you cannot escape is worse than one
you occasionally bypass.

## Quality is the fixed point — read this before optimising anything

The reference build is `Circles_Class9_Study_Notes.docx`, approved for accuracy, diagram
clarity, content organisation, presentation and worked-example quality. Its measurements
are in `$S/quality/baseline.json`; `tools/baseline.py` enforces them.

There are **no absolute size targets**. Document size follows the scope of the chapter,
so a word or figure count would either fail a legitimately short chapter or mean nothing
for a long one. Quality is expressed two ways only:

```
DENSITY (scale-invariant - a 6-page and a 60-page chapter both obey these)
  words per figure      <= 525    (reference 420)
  figures per section   >= 1.2    (reference 2.22)
  annotations per figure>= 5.0    (reference 6.5 - labels, callouts, arcs, ticks)
  words per sentence    <= 18     (reference 15.0)
  callout kinds used    >= 4 of 5 (reference used all five)
  checks per answer     >= 1.0    (reference 48 checks for 41 answers)
  inline slashes         = 0

COVERAGE (the SOURCE sets the scope, not a fixed target)
  every transcript topic present in the notes
  worked examples in the notes >= worked examples in the source
                                  (reference reproduced 1.24x)

FROM THE BRIEF (the only fixed number, and it is a stated requirement)
  practice problems >= 15
```

**A build that fails `baseline.py` does not ship.** Every token and time saving pushes
toward less — fewer figures, thinner prose, fewer checks. Individually each looks like
efficiency; together they are how the document gets worse. This gate is what makes that
trade impossible rather than merely discouraged.

`invariants.py` separately enforces the document skeleton: required sections, >=15
practice problems, every question matched to a solution, all questions before a page
break before all solutions, a difficulty ramp with hard problems in the final third, a
`checks` entry per numeric answer, and — when given `--transcript` — that every topic
the class covered reached the notes.

## Audience and content

Reader is 13, studying alone, no teacher. No JEE/NEET/IIT framing. Define terms on first
use. Short sentences. Every abstract concept gets a real-world analogy (cricket, phone
batteries, elevators, marbles). For every formula: what each symbol means and why it is
shaped that way.

When the source is above level (JEE-foundation transcripts often are): keep the content
complete but do the work to make it self-studiable — strip exam branding, add scaffolding
and analogies where the concept is hardest. Softening tone alone is not enough.

**Sources, in priority order.** Transcript → extract every concept, worked problem and
aside; mark "(from class)"; completeness against the transcript is non-negotiable.
Summary/skeleton → optional spine to expand; its absence is not a gap. Textbook scans →
match terminology, notation and sign conventions; on conflict follow the textbook and say
so. Draft attached → review task: keep what works, fix what is wrong, report
kept/changed/dropped in one line. Research the web for depth, where depth means more
explanation (never harder prose) and a wider variety of problem types — like every other
source here, web research may only enrich a topic the transcript already teaches, never
introduce a subtopic the transcript never covered.

**Web research, when the WebSearch/WebFetch tools are available.** Search only
`ncert.nic.in`, `hyperphysics.phy-astr.gsu.edu`, `chem.libretexts.org`,
`khanacademy.org`, `byjus.com` — pass this same list as `allowed_domains` on every
`WebSearch` call as a courtesy (the actual boundary is enforced at the tool-permission
level: `WebFetch` on any other domain will simply fail). Budget is a handful of searches
for the whole chapter, not per-section — spend them on the concepts that most need a
sharper analogy or an extra problem type, not on double-checking what the transcript
already states plainly. If neither tool is available, proceed on transcripts/supporting
material alone; this is normal, not a failure. Mention in the one-line delivery summary
whether web research was used.

If a source is internally contradictory, say so in one line, state your interpretation,
and proceed. Do not stop; do not resolve it silently. If the class board made an
arithmetic error, ship the correct value and teach the discrepancy in a WATCH OUT box.

**Structure.** Numbered sections, sub-sections 1.1/1.2. Per section: explanation → analogy
→ boxed formula → derivation with a reason for each step → 1–2 worked examples → "watch
out". Where a chapter has parallel cases, each gets its own diagram and fully worked
problem. Include: title block; What You Will Learn box (12pt); opening hook (2–3 paras, no
formulas); TOC; decision guide; Common Mistakes; Master Formula Reference Card; One-Page
Recap; 15+ practice problems colour-coded by difficulty and ramped to the top of the class
range; single-page A4 cheat sheet. All questions first, then a page break, then all
solutions fully worked.

**Visuals are core, not garnish.** More than ~½ page of prose needs one. Callout colours:
`analogy` yellow, `key` blue, `example` green, `pitfall` red, `note` purple (from class).
Tables for anything comparative. Never render trees or concept maps as ASCII art.

## Delivery

Ship when `verify.py` and `qa.py` both report 0 failed. Those two cover math correctness,
OOXML integrity, stacked fractions, figure presence and captioning, label collisions,
page-break safety, margin overflow and widowed headings.

Reserve looking at rendered pages for something a text check genuinely cannot express, and
then look at the two or three pages the reports flagged — not all of them. `qa.py --pdf`
renders with Microsoft Word when it is installed and falls back to LibreOffice only when
it is not (the report line says which). LibreOffice drops OMML and substitutes Carlito
for Calibri, so its render lies about fractions and glyph metrics; the OOXML checks are
the authority, not the PDF.

Target is MS Word. Optimise for print: fewest pages without cramping.

## After delivery — retrospective and self-improvement

Every tool appends what it rejected to `.study-notes/run.jsonl`. After the document
ships, run:

```bash
python3 $S/tools/retro.py
```

It reports correction rounds per stage, where the tokens went, figures that failed more
than once, and candidate skill changes derived from the failures actually logged. It
proposes; it never edits the skill.

Run it **only once the document has been handed over**, never mid-task.

Then:

1. **Present the candidates briefly** — one line each, most-observed first. Add anything
   from the session the log could not see: workarounds no tool caught, checks that fired
   as false positives, whether the transcript subagent was used.
2. **Ask for approval.** Do not rebuild the skill unasked.
3. **Before accepting any change, run `tools/regress.py`.** It rebuilds a verbatim
   section of the approved reference document through the current pipeline and compares
   callout kinds, callout count, figures, tables, headings, bullets, word count,
   sentence length and annotation density against what that section actually contains.
   Every other test checks that a tool behaves; this is the only one that checks the
   pipeline still produces the document the user approved.

   A change that fails `regress.py`, or lowers a `baseline.py` gate, is rejected
   regardless of what it saves. If a proposal trades quality for tokens or speed, say so
   plainly and recommend against it.
4. **On approval**, add each accepted item to `LESSONS.md`, apply the code change,
   re-run `regress.py` + the full pipeline on the example, and only then repackage the
   `.skill` bundle for reinstallation.

A false-positive check costs more than it saves — it burns a correction round on nothing.
If `retro.py` reports a check that was wrong, prefer loosening it over adding another.

Read `$S/LESSONS.md` at the start of a run. It is the accumulated defect list and what
prevents each one.

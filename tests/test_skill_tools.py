"""
Regression tests for bugs found in the study-notes skill's own tools on the
Physics Ch 6/7/8 runs (see templates/study-notes-skill/LESSONS.md).
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

SKILL = Path(__file__).resolve().parent.parent / "templates" / "study-notes-skill"


def _load(name: str, rel: str):
    path = SKILL / rel
    sys.path.insert(0, str(path.parent))
    try:
        spec = importlib.util.spec_from_file_location(name, path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    finally:
        sys.path.remove(str(path.parent))
    return mod


# ---------------------------------------------------------------- figlib

@pytest.fixture(scope="module")
def fig_env():
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    return plt, _load("skill_figlib", "lib/figlib.py")


def _flagged(fig_env, add, text_xy):
    plt, figlib = fig_env
    fig, ax = plt.subplots(figsize=(4, 4))
    ax.set_xlim(0, 10)
    ax.set_ylim(0, 10)
    ax.axis("off")
    add(ax)
    ax.text(*text_xy, "LABEL TEXT", ha="center", va="center", fontsize=10)
    try:
        return bool(figlib.check_collisions(fig, "t"))
    finally:
        plt.close(fig)


def _far_cases():
    from matplotlib.collections import PolyCollection
    from matplotlib.patches import Circle, FancyArrowPatch, Polygon
    tri = [(8, 8), (9.5, 8), (9, 9.5)]
    return {
        "closed polygon": (lambda ax: ax.add_patch(Polygon(tri, closed=True)), (4.5, 4.5)),
        "open polygon": (lambda ax: ax.add_patch(Polygon(tri, closed=False)), (4.5, 4.5)),
        "circle": (lambda ax: ax.add_patch(Circle((9, 9), 0.5)), (4.5, 4.5)),
        "arrow": (lambda ax: ax.add_patch(FancyArrowPatch(
            (7, 9), (9.5, 9), arrowstyle="-|>", mutation_scale=15)), (4.5, 4.5)),
        "polycollection": (lambda ax: ax.add_collection(
            PolyCollection([tri], transform=ax.transData)), (0.8, 0.4)),
    }


def _hit_cases():
    from matplotlib.collections import LineCollection, PolyCollection
    from matplotlib.patches import Circle
    return {
        "circle outline": (lambda ax: ax.add_patch(Circle((5, 5), 2, fill=False)), (5, 7)),
        "polycollection outline": (lambda ax: ax.add_collection(PolyCollection(
            [[(2, 5), (8, 5), (8, 9), (2, 9)]], facecolors="none", edgecolors="k",
            transform=ax.transData)), (5, 5)),
        "linecollection": (lambda ax: ax.add_collection(
            LineCollection([[(1, 5), (9, 5)]], transform=ax.transData)), (5, 5)),
        "scatter": (lambda ax: ax.scatter([5] * 12, [4.9 + 0.02 * i for i in range(12)],
                                          s=200), (5, 5)),
    }


@pytest.mark.parametrize("case", list(_far_cases()))
def test_figlib_text_far_from_shape_is_not_a_collision(fig_env, case):
    # Path.cleaned() appends a STOP vertex at display (0, 0); sampling it drew a
    # phantom ray to the corner, and text on that ray "collided".
    add, xy = _far_cases()[case]
    assert not _flagged(fig_env, add, xy)


@pytest.mark.parametrize("case", list(_hit_cases()))
def test_figlib_text_on_shape_is_a_collision(fig_env, case):
    # Circles were sampled through the patch transform twice; non-scatter
    # collections were sampled only at their offsets. Both missed real overlaps.
    add, xy = _hit_cases()[case]
    assert _flagged(fig_env, add, xy)


# ---------------------------------------------------------------- invariants

def test_invariants_all_text_reads_plain_string_runs():
    inv = _load("skill_invariants", "tools/invariants.py")
    txt = inv.all_text([
        {"t": "p", "runs": "The mass of an electron is tiny."},
        {"t": "p", "runs": ["Charge on an electron", {"b": " is -e"}]},
    ]).lower()
    assert "mass of an electron" in txt
    assert "charge on an electron" in txt


# ---------------------------------------------------------------- topic coverage

@pytest.fixture(scope="module")
def topics():
    return _load("skill_topics", "tools/_topics.py")


def test_topic_covered_by_key_words_in_one_section(topics):
    secs = ["Parallel lines have equal slopes. This is the condition we use.",
            "Perpendicular lines: slopes multiply to minus one."]
    assert topics.missing(["condition for parallel lines"], " ".join(secs), secs) == []


def test_topic_words_scattered_across_sections_are_not_covered(topics):
    secs = ["Here is a condition.", "Parallel lines appear later."]
    assert topics.missing(["condition for parallel lines"], " ".join(secs), secs) == [
        "condition for parallel lines"]


def test_topic_exact_phrase_still_counts(topics):
    assert topics.missing(["slope (gradient) of a line"],
                          "the slope (gradient) of a line is", []) == []


def test_section_texts_split_at_h1(topics):
    blocks = [{"t": "h1", "text": "A"}, {"t": "p", "runs": "x"},
              {"t": "h1", "text": "B"}, {"t": "p", "runs": "y"}]
    secs = topics.section_texts(blocks, lambda bs: " ".join(b.get("text") or b.get("runs") for b in bs))
    assert secs == ["A x", "B y"]


# ---------------------------------------------------------------- ingest

@pytest.fixture(scope="module")
def ingest():
    return _load("skill_ingest", "tools/ingest.py")


def test_ingest_takes_bracketed_filenames_literally(ingest, tmp_path):
    f = tmp_path / "Lec12-Page-1-[1790262153972].pdf"
    f.write_bytes(b"%PDF-1.4\n")
    assert ingest.expand_inputs([str(f), str(f)]) == [str(f)]
    assert ingest._rendered(str(tmp_path / "Lec12-Page-1-[1790262153972]"), ".pdf") \
        == [str(f)]


def test_ingest_tile_tops_cover_page_and_end_flush(ingest):
    assert ingest._tile_tops(1000, 1400, 120) == [0]
    tops = ingest._tile_tops(10000, 1400, 120)
    assert tops[0] == 0 and tops[-1] == 10000 - 1400
    assert all(b - a <= 1400 - 120 for a, b in zip(tops, tops[1:]))


def test_ingest_tile_tall_cuts_tall_pages_only(ingest, tmp_path):
    from PIL import Image
    wide = tmp_path / "p-1.png"
    Image.new("L", (1000, 1500), 255).save(wide)
    assert ingest.tile_tall(str(wide)) == [str(wide)]

    tall = tmp_path / "p-2.png"
    Image.new("L", (1000, 6000), 255).save(tall)
    tiles = ingest.tile_tall(str(tall))
    assert len(tiles) > 1 and not tall.exists()
    assert [Path(t).name for t in tiles][:2] == ["p-2_t01.png", "p-2_t02.png"]
    for t in tiles:
        with Image.open(t) as im:
            assert im.size == (1000, 1400)

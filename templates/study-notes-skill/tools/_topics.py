"""_topics.py - transcript-topic coverage, shared by invariants.py and baseline.py.

A topic counts as covered when its exact phrase appears anywhere in the notes, OR
when every key word of the topic appears inside ONE h1 section. Exact-phrase-only
matching failed 28 of 37 topics on Maths Ch 5 (Straight Lines) that the notes
taught in full ("condition for parallel lines" vs a section titled "Parallel
Lines" stating m1 = m2), and the only way through was pasting transcript wording
in as headings - which rewards copying, not coverage. Requiring all key words in a
single section keeps the gate from passing on words scattered across the chapter.
"""
import re

STOP = {'a', 'an', 'the', 'of', 'to', 'for', 'and', 'or', 'in', 'on', 'at', 'with',
        'from', 'by', 'is', 'are', 'its', 'it', 'as', 'be', 'when', 'using', 'given',
        'through', 'into', 'than', 'that', 'this', 'one', 'two'}

_WORD = re.compile(r'\w+', re.UNICODE)


def _stem(w):
    # plural/verb-s only: "lines" ~ "line", "intercepts" ~ "intercept".
    if len(w) > 3 and w.endswith('s') and not w.endswith('ss'):
        return w[:-1]
    return w


def words(text):
    return {_stem(w) for w in _WORD.findall(text.lower())}


def key_words(topic):
    return {_stem(w) for w in _WORD.findall(topic.lower()) if w not in STOP}


def section_texts(blocks, text_fn):
    """Split top-level blocks at each h1 and return one text per section."""
    secs, cur = [], []
    for b in blocks or []:
        if isinstance(b, dict) and b.get('t') == 'h1' and cur:
            secs.append(text_fn(cur))
            cur = []
        cur.append(b)
    if cur:
        secs.append(text_fn(cur))
    return secs


def missing(topics, full_text, sections):
    """Topics neither present verbatim nor with all key words in one section."""
    low = full_text.lower()
    sec_words = [words(s) for s in sections]
    out = []
    for t in topics:
        if t in low:
            continue
        kw = key_words(t)
        if kw and any(kw <= sw for sw in sec_words):
            continue
        out.append(t)
    return sorted(out)

"""Finds relevant passages with local embeddings and TF-IDF."""
import math
import re
from collections import Counter
from typing import List, Optional, Sequence, Set

from Backend.Documents import Embeddings, Store
from Backend.Documents.Store import Passage

MIN_COSINE = 0.30    # below this, embeddings do not count as evidence
MIN_COVERAGE = 0.45  # share of the query's weighted terms that a passage must contain
KEYWORD_BONUS = 0.2  # weight of the TF-IDF score next to the embedding score

_STOPWORDS = frozenset("""a about above after all also am an and any are as at be because been before
being between both but by can could did do does doing for from had has have having he her here him his
how i if in into is it its just me more most my no not of on one or other our out over please she should
so some such tell than that the their them then there these they this those to under until up us was we
were what when where which while who whom why will with would you your""".split())


def terms(text: str) -> List[str]:
    """Lower-case words without stopwords, reduced to a crude stem."""
    words = []
    for word in re.findall(r"[^\W_]+", text.lower()):
        if word in _STOPWORDS:
            continue
        for suffix in ("ing", "ies", "ed", "es", "s"):
            if word.endswith(suffix) and len(word) - len(suffix) >= 4:
                word = word[:-len(suffix)] + ("y" if suffix == "ies" else "")
                break
        words.append(word[:-1] if len(word) > 4 and word.endswith("e") else word)
    return words


def tfidf_scores(query: str, texts: Sequence[str]):
    """Return (cosine similarity, share of query weight covered) for each text."""
    counts = [Counter(terms(t)) for t in texts]
    frequency = Counter(term for c in counts for term in c)

    def idf(term):
        return math.log((1 + len(texts)) / (1 + frequency[term])) + 1

    wanted = {t: (1 + math.log(n)) * idf(t) for t, n in Counter(terms(query)).items()}
    query_norm = math.sqrt(sum(w * w for w in wanted.values()))
    total = sum(wanted.values())
    results = []
    for count in counts:
        weights = {t: (1 + math.log(n)) * idf(t) for t, n in count.items()}
        norm = math.sqrt(sum(w * w for w in weights.values()))
        dot = sum(w * weights.get(t, 0) for t, w in wanted.items())
        covered = sum(w for t, w in wanted.items() if t in weights)
        results.append((dot / (norm * query_norm) if dot else 0.0, covered / total if total else 0.0))
    return results


def rank(query: str, items: Sequence[Passage], cancel=None, mode: Optional[str] = None,
         gate: bool = True) -> List[Passage]:
    """Order passages by relevance, dropping those that are not evidence for the query.

    mode: "tfidf", "embedding" or "hybrid"; by default hybrid when embeddings work.
    """
    if not items or not terms(query):
        return []
    lexical = tfidf_scores(query, [p.text for p in items])
    evidence: Set[int] = {i for i, (_, covered) in enumerate(lexical) if covered >= MIN_COVERAGE}
    score = [cosine for cosine, _ in lexical]

    vectors = None if mode == "tfidf" else Store.vectors(items, cancel)
    question = Embeddings.embed([query], cancel) if vectors is not None else None
    if question is not None:
        similarity = (vectors @ question[0]).tolist()
        close = {i for i, value in enumerate(similarity) if value >= MIN_COSINE}
        if mode == "embedding":
            score, evidence = similarity, close
        else:  # meaning decides; shared words help with exact names, codes and numbers
            evidence |= close
            score = [a + KEYWORD_BONUS * b for a, b in zip(similarity, score)]
    order = sorted(range(len(items)), key=lambda i: -score[i])
    return [items[i] for i in order if not gate or i in evidence]


def limit(items: Sequence[Passage], count: int, chars: int) -> List[Passage]:
    """Keep the best passages that fit the budget, skipping near-duplicates."""
    chosen, used = [], 0
    for item in items:
        words = set(terms(item.text))
        if any(len(words & set(terms(c.text))) > 0.9 * max(1, len(words)) for c in chosen):
            continue
        if len(chosen) == count or used + len(item.text) > chars:
            break
        chosen.append(item)
        used += len(item.text)
    return chosen


def sample(items: Sequence[Passage], chars: int) -> List[Passage]:
    """Passages spread evenly over the text, for tasks that need the whole document."""
    if not items:
        return []
    average = sum(len(p.text) for p in items) / len(items)
    count = min(len(items), max(1, int(chars / average)))
    step = len(items) / count
    chosen, used = [], 0
    for i in range(count):
        item = items[int(i * step)]
        if chosen and used + len(item.text) > chars:
            break
        chosen.append(item)
        used += len(item.text)
    return chosen

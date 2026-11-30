"""Local Russian morphology, phrase matching and grouping."""

import re
import unicodedata
from collections import Counter
from functools import lru_cache

TOKEN = re.compile(r"[^\W_]+", re.UNICODE)
RUSSIAN = re.compile(r"[а-яё]+")
COMMON = frozenset("а и или в во на у по о об из за от до с со для к как это не".split())


def normalize(text):
    return " ".join(unicodedata.normalize("NFC", text).casefold().split())


@lru_cache(maxsize=1)
def _morph():
    from pymorphy3 import MorphAnalyzer

    return MorphAnalyzer()


@lru_cache(maxsize=20000)
def _lemma(token):
    return _morph().parse(token)[0].normal_form.replace("ё", "е") if RUSSIAN.fullmatch(token) else token


def lemmas(text):
    return tuple(_lemma(token) for token in TOKEN.findall(normalize(text)))


def contains(tokens, phrase):
    return bool(phrase) and any(tokens[index:index + len(phrase)] == phrase
                                for index in range(len(tokens) - len(phrase) + 1))


def _fields(data):
    yield "Title", [data.get("title", "")]
    yield "Description", [data.get("description", "")]
    for tag in ("h1", "h2", "h3"):
        yield tag.upper(), data.get("headings", {}).get(tag, [])
    yield "Текст", [data.get("text", "")]


def match_fields(phrase, data):
    needle = lemmas(phrase)
    return [name for name, values in _fields(data) if any(contains(lemmas(value), needle) for value in values)]


def coverage(keys, pages):
    """Read each page field once and match indexed phrases at word boundaries."""
    index = {}
    result = {key["id"]: [] for key in keys}
    for key in keys:
        phrase = lemmas(key["phrase"])
        if phrase:
            index.setdefault(phrase[0], []).append((key["id"], phrase))
    for page in pages:
        matches = {}
        for field, values in _fields(page["data"]):
            found = set()
            for value in values:
                tokens = lemmas(value)
                for position, token in enumerate(tokens):
                    for key_id, phrase in index.get(token, ()):
                        if key_id not in found and tokens[position:position + len(phrase)] == phrase:
                            found.add(key_id)
            for key_id in found:
                matches.setdefault(key_id, []).append(field)
        for key_id, fields in matches.items():
            result[key_id].append({"url": page["final_url"], "fields": fields})
    return result


def _rules(stop_words, minus_words):
    stops = COMMON | {token for word in stop_words for token in lemmas(word)}
    negatives = [phrase for word in minus_words if (phrase := lemmas(word))]
    return stops, negatives


def candidates(pages, stop_words, minus_words):
    stops, negatives = _rules(stop_words, minus_words)
    for page in pages:
        if not 200 <= (page["status_code"] or 0) < 300:
            continue
        scores, originals = Counter(), {}
        for field, values in _fields(page["data"]):
            for value in values:
                for chunk in re.split(r"[.!?;:\n]+", value[:30000]):
                    tokens = list(TOKEN.finditer(chunk))
                    bases = tuple(_lemma(normalize(token[0])) for token in tokens)
                    sizes = {2, 3}
                    if field != "Текст" and 1 <= len(tokens) <= 8:
                        sizes.add(len(tokens))
                    for size in sorted(sizes):
                        for i in range(len(tokens) - size + 1):
                            base = bases[i:i + size]
                            if (base[0] in stops or base[-1] in stops or
                                    not any(t.isalpha() for t in base) or any(contains(base, n) for n in negatives)):
                                continue
                            phrase = chunk[tokens[i].start():tokens[i + size - 1].end()]
                            key = normalize(phrase)
                            scores[key] += 1 if field == "Текст" else (8 if len(tokens) == size else 3)
                            originals.setdefault(key, phrase)
        for key, _ in scores.most_common(30):
            yield {"phrase": originals[key], "source_ref": page["final_url"]}


def similar(selected, keys):
    from rapidfuzz.fuzz import token_sort_ratio

    phrase = " ".join(lemmas(selected["phrase"]))
    rows = []
    for key in keys:
        if key["id"] != selected["id"]:
            score = token_sort_ratio(phrase, " ".join(lemmas(key["phrase"])))
            if score >= 75:
                rows.append((round(score), key))
    return sorted(rows, key=lambda row: (-row[0], row[1]["id"]))[:30]


def groups(keys, stop_words, minus_words):
    from sklearn.cluster import AgglomerativeClustering
    from sklearn.feature_extraction.text import TfidfVectorizer
    from sklearn.metrics.pairwise import cosine_distances

    stops, negatives = _rules(stop_words, minus_words)
    texts, eligible = [], []
    for key in keys:
        tokens = lemmas(key["phrase"])
        words = [token for token in tokens if token not in stops]
        if words and not any(contains(tokens, phrase) for phrase in negatives):
            eligible.append(key)
            texts.append(words)
    if len(texts) < 2:
        return []
    if len(texts) > 1500:
        raise ValueError("Для одного запуска автогруппировки оставьте до 1500 ключей без кластера.")
    vectors = TfidfVectorizer(analyzer=lambda tokens: tokens).fit_transform(texts)
    labels = AgglomerativeClustering(n_clusters=None, distance_threshold=0.48,
                                     metric="precomputed", linkage="average").fit_predict(cosine_distances(vectors))
    clusters = {}
    for key, label in zip(eligible, labels, strict=True):
        clusters.setdefault(label, []).append(key)
    return [members for members in clusters.values() if len(members) > 1]

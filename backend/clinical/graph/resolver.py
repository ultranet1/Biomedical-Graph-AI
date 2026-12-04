import logging
import re
import threading
import time
from dataclasses import dataclass

from .client import GraphQueryError
from .schema import FULLTEXT_INDEX, LABELS

logger = logging.getLogger(__name__)

LEXICON_TTL = 300  # seconds
WORD = re.compile(r"[^\W_]+")  # letters/digits in any script


@dataclass(frozen=True)
class Entity:
    id: str
    name: str
    label: str
    score: float = 1.0

    def as_dict(self):
        return {"id": self.id, "name": self.name, "label": self.label, "score": round(self.score, 3)}


def normalise(text):
    return " ".join(WORD.findall(text.lower()))


def lucene_query(text):
    # lower-cased so user text can't turn into Lucene operators (AND, OR, NOT, TO)
    tokens = [t.lower() for t in WORD.findall(text)]
    if not tokens:
        return ""
    fuzzy = [f"{t}~" if len(t) >= 4 else t for t in tokens]
    return f'"{" ".join(tokens)}"^4 OR ' + " OR ".join(fuzzy)


class EntityResolver:
    # maps "T2DM", "Glucophage", "Maria" or "P001" to nodes: exact names and synonyms from a
    # cached lexicon first, then Neo4j's fuzzy full-text index

    def __init__(self, graph):
        self.graph = graph
        self._lexicon = {}
        self._entities = {}
        self._loaded_at = 0.0
        self._lock = threading.Lock()

    def _load_lexicon(self):
        rows = self.graph.read(
            "MATCH (n) WHERE " + " OR ".join(f"n:{label}" for label in LABELS) + " "
            "RETURN n.id AS id, n.name AS name, labels(n)[0] AS label, coalesce(n.synonyms, []) AS synonyms"
        )
        lexicon, entities = {}, {}
        for row in rows:
            if not row.get("id") or not row.get("name"):
                continue
            entity = Entity(row["id"], row["name"], row["label"])
            entities[row["id"]] = entity
            keys = {normalise(row["id"]), normalise(row["name"]), *(normalise(s) for s in row["synonyms"] if s)}
            if row["label"] == "Patient":  # "Maria" or "Ferreira-Lind" on their own
                keys.update(normalise(part) for part in row["name"].split() if len(part) > 2)
            for key in filter(None, keys):
                lexicon.setdefault(key, []).append(entity)
        self._lexicon, self._entities, self._loaded_at = lexicon, entities, time.monotonic()

    def lexicon(self):
        with self._lock:
            if not self._lexicon or time.monotonic() - self._loaded_at > LEXICON_TTL:
                self._load_lexicon()
        return self._lexicon

    def by_id(self, node_id):
        self.lexicon()
        return self._entities.get(node_id) or self._entities.get(node_id.upper())

    def resolve(self, text, label=None, limit=5):
        text = (text or "").strip()
        if not text:
            return []
        lexicon = self.lexicon()

        direct = self._entities.get(text) or self._entities.get(text.upper())
        if direct and label in (None, direct.label):
            return [direct]
        exact = [e for e in lexicon.get(normalise(text), []) if label in (None, e.label)]
        if exact:
            return list(dict.fromkeys(exact))[:limit]

        query = lucene_query(text)
        if not query:
            return []
        try:
            rows = self.graph.read(
                f"CALL db.index.fulltext.queryNodes('{FULLTEXT_INDEX}', $q) YIELD node, score "
                "WHERE $label IS NULL OR $label IN labels(node) "
                "RETURN node.id AS id, node.name AS name, labels(node)[0] AS label, score "
                "ORDER BY score DESC LIMIT $limit",
                q=query, label=label, limit=limit,
            )
        except GraphQueryError as exc:  # e.g. index missing because the graph was never seeded
            logger.warning("full-text search failed, exact matches only: %s", exc)
            return []
        return [Entity(r["id"], r["name"], r["label"], float(r["score"])) for r in rows]

    def resolve_one(self, text, label=None):
        matches = self.resolve(text, label)
        return matches[0] if matches else None

    def find_mentions(self, text, max_ngram=5):
        """Entities mentioned in a sentence, in reading order. Longer phrases win ("heart failure" over "failure")."""
        lexicon = self.lexicon()
        original = WORD.findall(text)
        tokens = [t.lower() for t in original]
        used = [False] * len(tokens)
        found = []
        for size in range(min(max_ngram, len(tokens)), 0, -1):
            for start in range(len(tokens) - size + 1):
                if any(used[start:start + size]):
                    continue
                key = " ".join(tokens[start:start + size])
                # two-letter keys like AF or RA only count when written in capitals
                if len(key) < 3 and not (size == 1 and len(key) == 2 and original[start].isupper()):
                    continue
                if key in lexicon:
                    used[start:start + size] = [True] * size
                    found += [(start, e) for e in lexicon[key]]
        ordered = []
        for _, entity in sorted(found, key=lambda pair: pair[0]):
            if entity not in ordered:
                ordered.append(entity)
        return ordered


_resolver = None


def get_resolver():
    global _resolver
    if _resolver is None:
        from .client import get_graph
        _resolver = EntityResolver(get_graph())
    return _resolver


def reset_resolver():
    global _resolver
    _resolver = None

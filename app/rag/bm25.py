"""Small in-process BM25 index with CJK bigram tokenization."""

from __future__ import annotations

import math
import re
from collections import Counter

ASCII_TOKEN = re.compile(r"[a-z0-9_]+")
CJK_RUN = re.compile(r"[一-鿿]+")


def tokenize(text: str) -> list[str]:
    """Tokenize ASCII words/identifiers and CJK runs (bigrams + short terms)."""
    lowered = text.lower()
    tokens: list[str] = []
    for token in ASCII_TOKEN.findall(lowered):
        tokens.append(token)
        if "_" in token:
            tokens.extend(part for part in token.split("_") if part)
    for run in CJK_RUN.findall(lowered):
        if len(run) == 1:
            tokens.append(run)
        else:
            tokens.extend(run[index : index + 2] for index in range(len(run) - 1))
            if len(run) <= 4:
                tokens.append(run)
    return tokens


class BM25Index:
    def __init__(self, documents: dict[str, str], *, k1: float = 1.2, b: float = 0.75) -> None:
        self.k1 = k1
        self.b = b
        self.documents = documents
        self._tokens = {doc_id: tokenize(text) for doc_id, text in documents.items()}
        self._lengths = {doc_id: len(tokens) for doc_id, tokens in self._tokens.items()}
        self._avg_length = (
            sum(self._lengths.values()) / len(self._lengths) if self._lengths else 0.0
        )
        self._df: Counter[str] = Counter()
        for tokens in self._tokens.values():
            self._df.update(set(tokens))
        self._tf = {doc_id: Counter(tokens) for doc_id, tokens in self._tokens.items()}
        self._n = len(self._tokens)

    def score(self, query: str, doc_id: str) -> float:
        query_terms = tokenize(query)
        if not query_terms or doc_id not in self._tokens:
            return 0.0
        length = self._lengths[doc_id]
        tf = self._tf[doc_id]
        score = 0.0
        for term in query_terms:
            frequency = tf.get(term, 0)
            if frequency == 0:
                continue
            df = self._df.get(term, 0)
            idf = math.log(1 + (self._n - df + 0.5) / (df + 0.5))
            denominator = frequency + self.k1 * (
                1 - self.b + self.b * (length / self._avg_length if self._avg_length else 0)
            )
            score += idf * frequency * (self.k1 + 1) / denominator
        return score

    def search(self, query: str, *, top_k: int = 20) -> list[tuple[str, float]]:
        if not query.strip():
            return []
        scored = [(doc_id, self.score(query, doc_id)) for doc_id in self.documents]
        scored = [item for item in scored if item[1] > 0]
        scored.sort(key=lambda item: (-item[1], item[0]))
        return scored[:top_k]

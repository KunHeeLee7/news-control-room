"""언론 기사 제목 중 확실히 사건이 아닌 것을 Gemma보다 먼저 가려내는 작은 분류기.

임베딩 모델이 제목을 벡터로 바꾸고, 학습된 가중치와 곱한 값이 기준보다 낮으면 버릴 글로 본다.
언론 기사 제목으로만 배웠다. 공식 발표와 기업 공시에 쓰면 필요한 소식을 버리므로 부르지 않는다.

NEWS_PREFILTER
- record(기본): 판단만 기록하고 모든 기사를 지금처럼 Gemma가 분류한다.
- filter: 버릴 글을 Gemma에게 묻지 않고 제외한다. 20개 중 1개는 점검하려고 그대로 보낸다.
- off: 임베딩도 부르지 않는다.
"""

import json
import math
import os
from functools import cache
from pathlib import Path

from dotenv import dotenv_values

from .rngd import ENV_FILE, RngdError

WEIGHTS = Path(__file__).with_name("prefilter.json")
MODES = ("off", "record", "filter")
BATCH = 16  # One embedding request covers this many waiting titles.
KEEP = 2000
AUDIT_EVERY = 20


def mode():
    value = os.environ.get("NEWS_PREFILTER")
    if value is None:
        value = dotenv_values(ENV_FILE, interpolate=False, encoding="utf-8-sig").get("NEWS_PREFILTER")
    value = (value or "record").strip().lower()
    if value not in MODES:
        raise ValueError("NEWS_PREFILTER must be off, record or filter")
    return value


class Prefilter:
    def __init__(self, data):
        self.version = data["version"]
        self.embedding_model, self.dimension = data["embedding_model"], data["dimension"]
        self.weights, self.bias, self.threshold = data["weights"], data["bias"], data["threshold"]
        if len(self.weights) != self.dimension or not all(
            math.isfinite(v) for v in (*self.weights, self.bias, self.threshold)
        ):
            raise ValueError("Damaged prefilter weights")
        self._scores = {}  # Title to score. The worker is rebuilt every round, this is not.

    def fits(self, settings):
        """Weights only mean something for the embedding model they were trained on."""
        return (settings.embedding_model, settings.dimension) == (self.embedding_model, self.dimension)

    def score(self, vector):
        norm = math.sqrt(sum(x * x for x in vector))
        return sum(w * x for w, x in zip(self.weights, vector, strict=True)) / norm + self.bias

    def check(self, db, client, job):
        """Return the verdict for one claimed article, or None so that Gemma decides alone."""
        title = job["title"]
        if title not in self._scores:
            titles = list(dict.fromkeys([title, *self._waiting(db)]))[:BATCH]
            try:
                # Training used the title followed by an empty body.
                vectors = client.embed_batch([t + "\n" for t in titles])
            except RngdError:
                return None
            self._scores.update(zip(titles, map(self.score, vectors), strict=True))
            while len(self._scores) > KEEP:
                self._scores.pop(next(iter(self._scores)))
        value = self._scores[title]
        return {
            "version": self.version,
            "score": round(1 / (1 + math.exp(-max(-60, min(60, value)))), 4),
            "drop": value < self.threshold,
        }

    def _waiting(self, db):
        with db.transaction() as c:
            rows = c.execute(
                """SELECT title FROM articles WHERE state='pending' AND source_kind='news'
                   ORDER BY published_at DESC,id LIMIT 200"""
            ).fetchall()
        return [r[0] for r in rows if r[0].strip() and r[0] not in self._scores]


def audited(article_id):
    return article_id % AUDIT_EVERY == 0


@cache
def load():
    return Prefilter(json.loads(WEIGHTS.read_text(encoding="utf-8")))

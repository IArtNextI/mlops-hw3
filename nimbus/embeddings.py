"""Embedding providers.

``hashing`` (default): deterministic feature-hashing embeddings over word
unigrams/bigrams, crude Russian stems and character n-grams, L2-normalised.
It needs no model download, so the index is reproducible bit-for-bit offline;
the trade-off is weaker semantic matching than a neural encoder (documented in
the report). ``openai_compat`` calls a /embeddings endpoint instead.
"""
from __future__ import annotations

import hashlib
import math
import os
import re
from collections import Counter

import httpx

_WORD_RE = re.compile(r"[a-zа-я0-9]+")
STOPWORDS = frozenset("""
а без более бы был была были было быть в вам вас весь во вот все всего всех вы где да даже для до его ее ей
если есть еще же за здесь и из или им их к как ко когда кто ли либо мне может мы на над нам нас не него нее нет
ни них но ну о об однако он она они оно от очень по под при с со так также такой там те тем то того тоже той
только том ты у уже хотя чего чей чем что чтобы чье эта эти это я ли нибудь какой какая какие каков сколько
можно ли мой моя мое мои наш наша наше наши свой своя свое свои сейчас
the a an of to is are in on for and or
""".split())


def normalize(text: str) -> str:
    return text.lower().replace("ё", "е")


def words(text: str) -> list[str]:
    return _WORD_RE.findall(normalize(text))


def _features(text: str) -> Counter:
    feats: Counter = Counter()
    toks = [w for w in words(text) if w not in STOPWORDS]
    for w in toks:
        feats["w:" + w] += 1.0
        if len(w) > 5:
            feats["s:" + w[:5]] += 0.8
        padded = f"^{w}$"
        for n in (3, 4):
            for i in range(len(padded) - n + 1):
                feats["c:" + padded[i:i + n]] += 0.25
    for a, b in zip(toks, toks[1:]):
        feats["b:" + a[:6] + "_" + b[:6]] += 0.5
    return feats


def hashing_embed(text: str, dim: int = 512) -> list[float]:
    vec = [0.0] * dim
    for feat, weight in _features(text).items():
        h = int.from_bytes(hashlib.blake2b(feat.encode(), digest_size=8).digest(), "big")
        sign = 1.0 if (h >> 63) & 1 else -1.0
        vec[h % dim] += sign * (1.0 + math.log(weight)) if weight >= 1 else sign * weight
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [v / norm for v in vec]


class Embedder:
    def __init__(self, provider: str = "hashing", dim: int = 512, model: str | None = None,
                 base_url: str | None = None, api_key_env: str | None = None):
        self.provider, self.dim, self.model = provider, dim, model
        self.base_url, self.api_key_env = base_url, api_key_env

    @property
    def model_id(self) -> str:
        return f"hashing-ngram-v1-d{self.dim}" if self.provider == "hashing" else f"{self.provider}:{self.model}"

    async def embed(self, texts: list[str]) -> list[list[float]]:
        if self.provider == "hashing":
            return [hashing_embed(t, self.dim) for t in texts]
        key = os.environ.get(self.api_key_env or "", "")
        async with httpx.AsyncClient(timeout=20) as client:
            r = await client.post(f"{self.base_url}/embeddings", headers={"Authorization": f"Bearer {key}"},
                                  json={"model": self.model, "input": texts})
            r.raise_for_status()
            return [d["embedding"] for d in r.json()["data"]]


def vector_literal(vec: list[float]) -> str:
    return "[" + ",".join(f"{v:.6f}" for v in vec) + "]"

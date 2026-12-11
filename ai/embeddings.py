"""Optional loopback-only OpenAI-compatible embedding retrieval."""

from __future__ import annotations

import hashlib
import json
import logging
import math
from contextlib import closing
from http.client import HTTPConnection, HTTPException
from threading import Lock
from typing import Any

_cache_lock = Lock()
_vectors: dict[tuple[int, str, bytes], list[float]] = {}


def _embed(port: int, model: str, texts: list[str]) -> list[list[float]]:
    body = json.dumps({"model": model, "input": texts, "encoding_format": "float"})
    with closing(HTTPConnection("127.0.0.1", port, timeout=5)) as connection:
        connection.request("POST", "/v1/embeddings", body, {"Content-Type": "application/json"})
        response = connection.getresponse()
        if response.status != 200:
            raise ValueError("Embedding server returned an error")
        rows = json.loads(response.read())["data"]
    if not isinstance(rows, list) or len(rows) != len(texts):
        raise ValueError("Incomplete embedding response")
    vectors = []
    for index, row in enumerate(sorted(rows, key=lambda item: item["index"])):
        values = row["embedding"]
        if row["index"] != index or not isinstance(values, list):
            raise ValueError("Invalid embedding response")
        norm = math.hypot(*values)
        if not norm or not math.isfinite(norm):
            raise ValueError("Invalid embedding norm")
        vectors.append([value / norm for value in values])
    return vectors


def semantic_search(query: str, facts: list[dict[str, Any]], limit: int,
                    port: int, model: str) -> list[dict[str, Any]]:
    """Rank active records by cosine similarity. Empty results request lexical fallback."""
    if not facts or not query.strip() or not model.strip() or not limit:
        return []
    keys = [(port, model, hashlib.sha256(fact["text"].encode()).digest()) for fact in facts]
    with _cache_lock:
        available = {key: _vectors[key] for key in keys if key in _vectors}
    missing = {key: fact["text"] for key, fact in zip(keys, facts) if key not in available}
    try:
        pending = list(missing)
        for offset in range(0, len(pending), 32):
            batch = pending[offset:offset + 32]
            available.update(zip(batch, _embed(port, model, [missing[key] for key in batch])))
        target, = _embed(port, model, [query])
        scores = []
        for key, fact in zip(keys, facts):
            vector = available[key]
            if len(vector) != len(target):
                raise ValueError("Embedding dimensions changed")
            similarity = sum(a * b for a, b in zip(vector, target))
            if similarity > 0:
                scores.append((similarity, fact))
    except (HTTPException, OSError, ValueError, TypeError, KeyError, OverflowError, IndexError):
        with _cache_lock:
            _vectors.clear()
        logging.getLogger(__name__).warning("Local embeddings unavailable. Using keyword search.")
        return []
    with _cache_lock:
        _vectors.clear()
        _vectors.update(available)
    scores.sort(key=lambda pair: (pair[0], pair[1]["importance"], pair[1]["confidence"]), reverse=True)
    return [fact for _, fact in scores[:limit]]

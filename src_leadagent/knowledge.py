"""Company policies: every .md in settings.kb_dirs -> Chroma, embedded by OpenAI.

    ingest()    one chunk per `##` section, safe to re-run
    retrieve()  what the get_additional_context tool calls

    python -m src_leadagent.knowledge      re-ingest by hand (also runs at server start)
"""

import re
import time
from functools import cache
from pathlib import Path

import chromadb
from chromadb.utils.embedding_functions.openai_embedding_function import OpenAIEmbeddingFunction
from loguru import logger

from src_leadagent.config import settings

ROOT = Path(__file__).parent.parent


@cache
def _embedder():
    return OpenAIEmbeddingFunction(model_name=settings.embedding_model, api_key_env_var="OPENAI_API_KEY")


@cache
def _collection():
    client = chromadb.PersistentClient(path=str(ROOT / settings.chroma_path))
    return client.get_or_create_collection(settings.policy_collection, embedding_function=_embedder(),
                                           metadata={"hnsw:space": "cosine"})


def ingest() -> int:
    """Upserts by file + section title and deletes sections that no longer exist."""
    start = time.perf_counter()
    docs = {}
    for path in (p for d in settings.kb_dirs for p in sorted((ROOT / d).glob("*.md"))):
        if path.name not in settings.kb_skip:
            for title, body in re.findall(r"^## (.+)\n((?:(?!#).*\n?)*)", path.read_text(), re.M):
                docs[f"{path.stem}#{title}"] = f"{title}\n{body.strip()}"
    col = _collection()
    col.upsert(ids=list(docs), documents=list(docs.values()))
    if stale := set(col.get(include=[])["ids"]) - set(docs):
        col.delete(ids=list(stale))
    logger.info(f"[kb] ingested {len(docs)} sections in {(time.perf_counter() - start) * 1000:.0f} ms")
    return len(docs)


def retrieve(query: str, k: int = settings.policy_top_k) -> list[str]:
    """The policy sections closest to the question. Blocking: call it via asyncio.to_thread."""
    col = _collection()
    start = time.perf_counter()
    vector = _embedder()([query])  # the OpenAI call, timed apart from the local search
    embedded = time.perf_counter()
    r = col.query(query_embeddings=vector, n_results=k)
    done = time.perf_counter()
    hits = list(zip(r["documents"][0], r["distances"][0]))
    kept = [text for text, distance in hits if distance <= settings.policy_max_distance]
    # distances are logged for dropped sections too: that is what tunes policy_max_distance
    found = " | ".join(f"{distance:.2f} {text.splitlines()[0]}{'' if distance <= settings.policy_max_distance else ' (dropped)'}"
                       for text, distance in hits)
    logger.info(f"[kb] query={query!r} embed {(embedded - start) * 1000:.0f} ms, search {(done - embedded) * 1000:.0f} ms, "
                f"kept {len(kept)}/{len(hits)}: {found}")
    return kept


if __name__ == "__main__":
    print(f"{ingest()} policy sections ingested")

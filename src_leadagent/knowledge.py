"""Company policies: every .md in settings.kb_dirs -> Pinecone.

The index embeds the text itself (text-embedding-3-small on the chunk_text field),
so we send plain text, for both the sections and the questions.

    ingest()    neighbouring `##` sections of a file joined into one chunk, safe to re-run
    retrieve()  what the get_additional_context tool calls

    python -m src_leadagent.knowledge      re-ingest by hand (also runs at server start)
"""

import re
import time
from functools import cache
from hashlib import sha1
from pathlib import Path

from loguru import logger
from pinecone import Pinecone

from src_leadagent.config import settings

ROOT = Path(__file__).parent.parent


@cache
def _documents():
    return Pinecone(api_key=settings.pinecone_api_key).Index(settings.pinecone_index).documents


def pack(sections: list[str]) -> list[list[str]]:
    """Groups neighbouring sections into chunks: never splits one, aims for chunk_target_chars,
    and goes outside min..max only when a file leaves no other way."""
    best = [(0, [])]  # best[i] = (cost, chunks) for the first i sections
    for i in range(1, len(sections) + 1):
        options = []
        for j in range(i):
            size = len("\n\n".join(sections[j:i]))
            outside = not settings.chunk_min_chars <= size <= settings.chunk_max_chars
            cost = best[j][0] + (size - settings.chunk_target_chars) ** 2 + outside * 10**9
            options.append((cost, best[j][1] + [sections[j:i]]))
        best.append(min(options, key=lambda o: o[0]))
    return best[-1][1]


def ingest() -> int:
    """Upserts by file + section titles and deletes chunks that no longer exist."""
    start = time.perf_counter()
    docs = {}
    for path in (p for d in settings.kb_dirs for p in sorted((ROOT / d).glob("*.md"))):
        if path.name not in settings.kb_skip:
            found = re.findall(r"^## (.+)\n((?:(?!#).*\n?)*)", path.read_text(), re.M)
            for chunk in pack([f"{title}\n{body.strip()}" for title, body in found]):
                title = ", ".join(section.splitlines()[0] for section in chunk)
                # hashed because Pinecone ids must be ASCII
                docs[sha1(f"{path.stem}#{title}".encode()).hexdigest()] = (title, "\n\n".join(chunk))
    pc, namespace = _documents(), settings.pinecone_namespace
    chunks = [{"_id": i, "title": title, "chunk_text": text} for i, (title, text) in docs.items()]
    result = pc.batch_upsert(namespace=namespace, documents=chunks, batch_size=50, show_progress=False)
    if result.failed_items:  # batch_upsert reports failures instead of raising
        raise RuntimeError(f"{len(result.failed_items)} chunks not stored: {result.errors[0]}")
    if stale := [d.id for d in pc.list(namespace=namespace) if d.id not in docs]:
        pc.delete(namespace=namespace, ids=stale)
    logger.info(f"[kb] ingested {len(docs)} chunks into Pinecone '{settings.pinecone_index}' "
                f"in {(time.perf_counter() - start) * 1000:.0f} ms")
    return len(docs)


def retrieve(query: str, k: int = settings.policy_top_k) -> list[str]:
    """The policy chunks closest to the question. Blocking: call it via asyncio.to_thread."""
    start = time.perf_counter()
    r = _documents().search(namespace=settings.pinecone_namespace, top_k=k, include_fields=["title", "chunk_text"],
                            score_by=[{"type": "embed", "field": "chunk_text", "query": query}],
                            timeout=10)  # a caller is waiting for the answer
    took = (time.perf_counter() - start) * 1000
    # Pinecone returns cosine similarity; distance = 1 - similarity
    hits = [(m.chunk_text, 1 - m.score, m.title) for m in r.matches]
    kept = [text for text, distance, _ in hits if distance <= settings.policy_max_distance]
    # distances are logged for dropped chunks too: that is what tunes policy_max_distance
    found = " | ".join(f"{distance:.2f} [{title}]{'' if distance <= settings.policy_max_distance else ' (dropped)'}"
                       for _, distance, title in hits)
    logger.info(f"[kb] query={query!r} pinecone (embed + search) {took:.0f} ms, "
                f"kept {len(kept)}/{len(hits)}: {found}")
    return kept


if __name__ == "__main__":
    print(f"{ingest()} policy chunks ingested")

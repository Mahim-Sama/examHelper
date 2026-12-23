# src/ingestion/embedder.py
import time
from typing import Callable
from cohere.errors import TooManyRequestsError
from pinecone import ServerlessSpec
from pinecone.exceptions import NotFoundException
from .loader import Document
import config
from src import fakes
from src.clients import get_cohere, get_pinecone, get_index, get_bm25
from config import (
    COHERE_EMBED_MODEL, PINECONE_HYBRID_INDEX_NAME,
    PINECONE_CLOUD, PINECONE_REGION, EMBEDDING_DIMENSION
)
from rich import print
from rich.progress import track

_index_checked = False


def get_pinecone_index():
    """
    Create the hybrid Pinecone index if it doesn't exist, then return it.

    KEY DIFFERENCE from Phase 1: metric is now "dotproduct" instead of
    "cosine". Hybrid search (dense + sparse) requires dotproduct because
    Pinecone combines the two scores additively at query time. With cosine,
    the normalization step would break that addition.

    The existence check runs once per process, not on every upload.
    """
    global _index_checked
    if not _index_checked:
        pc = get_pinecone()
        if PINECONE_HYBRID_INDEX_NAME not in pc.list_indexes().names():
            print(f"Creating hybrid Pinecone index [cyan]{PINECONE_HYBRID_INDEX_NAME}[/cyan]...")
            pc.create_index(
                name      = PINECONE_HYBRID_INDEX_NAME,
                dimension = EMBEDDING_DIMENSION,
                metric    = "dotproduct",       # required for hybrid search
                spec      = ServerlessSpec(
                    cloud  = PINECONE_CLOUD,
                    region = PINECONE_REGION
                )
            )
            print("[green]Index created.[/green]")
        _index_checked = True
    return get_index()


def embed_and_store(
    chunks: list[Document],
    batch_size: int = 90,
    namespace: str = "",
    id_prefix: str | None = None,
    on_progress: Callable[[float], None] | None = None,
) -> None:
    """
    Embed each chunk with Cohere (dense) + BM25 (sparse) and upsert to Pinecone.

    Why two representations?
    - Dense (Cohere): captures semantic meaning. "eigenvalue decomposition" and
      "matrix factorization" will be nearby even if they share no words.
    - Sparse (BM25): captures exact keyword matches. If a student asks about
      "BPTT" and the notes say "BPTT", sparse will catch it even if the dense
      embeddings are far apart due to abbreviation inconsistency.

    BM25Encoder.default() is pre-trained on MS-MARCO (Microsoft's large-scale
    QA dataset). It provides reasonable IDF weights without needing to fit on
    your specific corpus. Good enough for academic notes.

    namespace:   Pinecone namespace to write into. The API uses one namespace
                 per course so students' material never mixes. "" is the
                 default namespace (used by the CLI).
    id_prefix:   Start of every vector ID. The API passes the material ID so
                 two files with the same name don't overwrite each other, and
                 so a material's vectors can be deleted by prefix. Defaults to
                 the source filename (old CLI behaviour).
    on_progress: Called with a fraction 0..1 after each batch. When given, the
                 terminal progress bar is not shown (used by background jobs).
    """
    if config.FAKE_SERVICES:
        fakes.embed_and_store(on_progress)
        return

    co    = get_cohere()
    index = get_pinecone_index()
    bm25  = get_bm25()

    # Track how many tokens have been sent in the current 60s window.
    TOKEN_LIMIT   = 90_000
    window_start  = time.monotonic()
    window_tokens = 0

    batch_starts = range(0, len(chunks), batch_size)
    if on_progress is None:
        batch_starts = track(batch_starts, description="Embedding and storing...")

    for batch_start in batch_starts:
        batch  = chunks[batch_start : batch_start + batch_size]
        texts  = [doc.text for doc in batch]

        # -- Sparse vectors (BM25) --------------------------------------------
        # encode_documents() returns a list of {"indices": [...], "values": [...]}
        # Each index maps to a token in BM25's vocabulary; the value is the
        # TF-IDF-style weight for that token in this specific document.
        # This is a sparse operation — most values are 0 and are omitted.
        sparse_vecs = bm25.encode_documents(texts)

        # -- Dense vectors (Cohere) --------------------------------------------
        batch_tokens = sum(len(t) // 4 for t in texts)

        elapsed = time.monotonic() - window_start
        if window_tokens + batch_tokens > TOKEN_LIMIT:
            sleep_for = max(0.0, 60.0 - elapsed)
            if sleep_for > 0:
                print(f"[cyan]Approaching token limit - pausing {sleep_for:.1f}s to reset window...[/cyan]")
                time.sleep(sleep_for)
            window_start  = time.monotonic()
            window_tokens = 0
        elif elapsed >= 60.0:
            window_start  = time.monotonic()
            window_tokens = 0

        for attempt in range(5):
            try:
                response = co.embed(
                    texts      = texts,
                    model      = COHERE_EMBED_MODEL,
                    input_type = "search_document",
                )
                break
            except TooManyRequestsError:
                wait = 60 * (attempt + 1)
                print(f"[yellow]Rate limit hit - waiting {wait}s before retry {attempt + 1}/5...[/yellow]")
                time.sleep(wait)
                window_start  = time.monotonic()
                window_tokens = 0
        else:
            raise RuntimeError("Cohere rate limit: all 5 retries exhausted.")

        window_tokens += batch_tokens
        dense_vecs = response.embeddings

        # -- Build and upsert vectors --------------------------------------------
        vectors = []
        for doc, dense, sparse in zip(batch, dense_vecs, sparse_vecs):
            prefix    = id_prefix or doc.metadata["source"]
            vector_id = f"{prefix}_p{doc.metadata['page']}_c{doc.metadata['chunk_index']}"
            vectors.append({
                "id":           vector_id,
                "values":       dense,          # 1024-d dense embedding
                "sparse_values": sparse,        # BM25 sparse encoding
                "metadata": {
                    **doc.metadata,
                    "text": doc.text,
                }
            })

        index.upsert(vectors=vectors, namespace=namespace, show_progress=False)

        if on_progress is not None:
            on_progress(min(1.0, (batch_start + len(batch)) / len(chunks)))

    print(f"[green]Successfully stored {len(chunks)} chunks in Pinecone (namespace '{namespace or 'default'}').[/green]")


def delete_vectors_by_prefix(prefix: str, namespace: str = "") -> None:
    """
    Delete every vector whose ID starts with prefix (e.g. one material's chunks).
    Serverless Pinecone can't delete by metadata filter, which is why the API
    puts the material ID at the start of each vector ID.
    """
    if config.FAKE_SERVICES:
        return
    index = get_index()
    try:
        for page in index.list(prefix=prefix, namespace=namespace):
            ids = [item.id for item in page.vectors]
            if ids:
                index.delete(ids=ids, namespace=namespace)
    except NotFoundException:
        pass  # namespace never created (e.g. nothing was ingested yet)


def delete_namespace(namespace: str) -> None:
    """Delete all vectors in a namespace (e.g. when a course is deleted)."""
    if not namespace:
        raise ValueError("Refusing to delete the default namespace.")
    if config.FAKE_SERVICES:
        return
    try:
        get_index().delete(delete_all=True, namespace=namespace)
    except NotFoundException:
        pass  # namespace never created

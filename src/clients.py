# src/clients.py
"""
Shared clients for external services, created once and reused.

Creating a Cohere client, a Pinecone connection or loading the BM25 model
takes time (BM25Encoder.default() even downloads a file). Doing it on every
request made each API call slower than necessary. lru_cache(maxsize=1)
turns each function into "create on first call, return the same object
afterwards".
"""
from functools import lru_cache
import cohere
from pinecone import Pinecone
from pinecone_text.sparse import BM25Encoder
import config


@lru_cache(maxsize=1)
def get_cohere() -> cohere.Client:
    return cohere.Client(api_key=config.COHERE_API_KEY)


@lru_cache(maxsize=1)
def get_pinecone() -> Pinecone:
    return Pinecone(api_key=config.PINECONE_API_KEY)


@lru_cache(maxsize=1)
def get_index():
    """Handle to the hybrid index. Use embedder.get_pinecone_index() to create it if missing."""
    return get_pinecone().Index(config.PINECONE_HYBRID_INDEX_NAME)


@lru_cache(maxsize=1)
def get_bm25() -> BM25Encoder:
    return BM25Encoder.default()

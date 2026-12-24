"""Retrieval-augmented generation for Saathi, implemented with NumPy only.

Exercise cards and clinician-manual passages are embedded with a local model and searched with
a hybrid of dense (cosine) and sparse (BM25 / TF-IDF) scoring; the best matches become a hidden
reference note added to the person's message. Everything runs offline.

    documents    Document, loading the knowledge index
    chunking     sentence-aware sliding-window chunker (used by the index builder)
    embeddings   Embedder (EmbeddingGemma via Ollama, with an LRU query cache)
    vectorstore  NumpyVectorStore (exact cosine top-k)
    sparse       BM25, TfidfIndex
    fusion       weighted score fusion, Reciprocal Rank Fusion
    mmr          Maximal Marginal Relevance
    retriever    HybridRetriever, RetrieverConfig
    query        contextual query building
    augment      the reference note and its sources
    pipeline     RAGPipeline (query -> retrieve -> augment)
    metrics      precision/recall/hit rate@k, MRR, nDCG
"""

from __future__ import annotations

from .augment import card_essentials, reference_note, sources_for
from .chunking import SentenceWindowChunker, chunk_pages
from .documents import Document, load_documents, read_index
from .embeddings import Embedder
from .fusion import reciprocal_rank_fusion, weighted_fusion
from .mmr import mmr_select
from .pipeline import RAGPipeline
from .query import build_query
from .retriever import DEFAULT_KEYWORD_WEIGHT, DEFAULT_THRESHOLDS, STRATEGIES, HybridRetriever, RetrieverConfig
from .sparse import BM25, TfidfIndex, tokenize
from .vectorstore import NumpyVectorStore

__all__ = [
    'BM25',
    'DEFAULT_KEYWORD_WEIGHT',
    'DEFAULT_THRESHOLDS',
    'STRATEGIES',
    'Document',
    'Embedder',
    'HybridRetriever',
    'NumpyVectorStore',
    'RAGPipeline',
    'RetrieverConfig',
    'SentenceWindowChunker',
    'TfidfIndex',
    'build_query',
    'card_essentials',
    'chunk_pages',
    'load_documents',
    'mmr_select',
    'read_index',
    'reciprocal_rank_fusion',
    'reference_note',
    'sources_for',
    'tokenize',
    'weighted_fusion',
]

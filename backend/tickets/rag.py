"""
RAG pipeline: PDF -> text extraction -> recursive chunking -> embeddings ->
storage -> similarity search.

Chunking is recursive/hierarchical (page -> section -> paragraph -> sentence ->
word), targeting ~500-800 tokens per chunk with ~75 tokens of overlap. Every
chunk keeps its provenance: document name, page number, section heading and
chunk index.

Embeddings come from the already-installed Ollama client (mxbai-embed-large),
so no extra ML dependency is needed.

PostgreSQL uses exact pgvector distance plus indexed full-text search. The
legacy JSON representation remains temporarily writable so deployments can
backfill and validate the new vector column before removing it.
"""
import os
import re
import hashlib
import uuid
from dataclasses import dataclass, field
from operator import mul
from typing import Dict, Iterable, List, Literal, Optional

import ollama
from django.conf import settings
from django.contrib.postgres.search import SearchQuery, SearchRank, SearchVector
from django.db import connection
from django.db.models import F, Q
from django.utils import timezone
from pypdf import PdfReader
from pgvector.django import CosineDistance

from .models import DocumentChunk, KnowledgeDocument
from .retrieval_text import lexical_terms


@dataclass(frozen=True)
class RetrievalResult:
    """A retrieval outcome that never conflates absence with infrastructure failure."""

    status: Literal['success', 'no_match', 'unavailable']
    chunks: List[Dict] = field(default_factory=list)
    detail: str = ''


class RetrievalUnavailable(RuntimeError):
    """Raised at the KB boundary so durable triage jobs retry transient failures."""

EMBED_MODEL = "mxbai-embed-large:latest"
EMBED_DIM = 1024

# Chunk sizing. No tokenizer is installed, so tokens are estimated at ~4 chars
# per token, which is close enough for English prose to keep chunks inside the
# 500-800 token target band.
CHARS_PER_TOKEN = 4
TARGET_TOKENS = 650      # what a chunk aims for
MAX_TOKENS = 800         # hard split limit before overlap is added
MIN_TOKENS = 40          # below this a chunk carries no useful signal
OVERLAP_TOKENS = 75

TARGET_CHARS = TARGET_TOKENS * CHARS_PER_TOKEN
MAX_CHARS = MAX_TOKENS * CHARS_PER_TOKEN
MIN_CHARS = MIN_TOKENS * CHARS_PER_TOKEN
OVERLAP_CHARS = OVERLAP_TOKENS * CHARS_PER_TOKEN
MAX_PARENT_CONTEXT_CHARS = 6000

# Separators tried in order: paragraph, line, sentence, word, character.
SEPARATORS = ["\n\n", "\n", ". ", " ", ""]

_PAGE_NUMBER_LINE = re.compile(r"^[\s\-—–|]*(?:page\s+)?\d+(?:\s*/\s*\d+)?[\s\-—–|]*$", re.I)
_HEADING = re.compile(r"^(?:\d+(?:\.\d+)*[.)]?\s+)?[A-Z0-9][^.!?]*$")


def estimate_tokens(text: str) -> int:
    """Approximate token count (~4 chars per token)."""
    return max(1, round(len(text) / CHARS_PER_TOKEN))


# --------------------------------------------------------------------------
# 1. Text extraction
# --------------------------------------------------------------------------

def extract_pages(pdf_path: str) -> List[str]:
    """Extract cleaned text for each page of a PDF. Index 0 == page 1."""
    reader = PdfReader(pdf_path)
    return [clean_text(page.extract_text() or "") for page in reader.pages]


def clean_text(text: str) -> str:
    """Undo PDF extraction artefacts: hyphen splits, running page numbers,
    ragged whitespace."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    # Re-join words broken across a line by a hyphen.
    text = re.sub(r"(\w)-\n(\w)", r"\1\2", text)
    lines = []
    for line in text.split("\n"):
        line = re.sub(r"[ \t ]+", " ", line).strip()
        if _PAGE_NUMBER_LINE.match(line):
            continue
        lines.append(line)
    text = "\n".join(lines)
    # Collapse runs of blank lines into a single paragraph break.
    return re.sub(r"\n{3,}", "\n\n", text).strip()


# --------------------------------------------------------------------------
# 2. Structure + recursive chunking
# --------------------------------------------------------------------------

def is_heading(line: str) -> bool:
    """Heuristic: short, capitalised, unpunctuated lines act as section titles."""
    line = line.strip().rstrip(":")
    if not line or len(line) > 80 or len(line.split()) > 12:
        return False
    if line.endswith((".", ",", ";")):
        return False
    if not _HEADING.match(line):
        return False
    # A line of prose that merely fits the length limit usually has lowercase
    # sentence shape; require title-ish casing or numbering.
    return line.isupper() or line[0].isdigit() or line.istitle() or _mostly_capitalised(line)


def _mostly_capitalised(line: str) -> bool:
    words = [w for w in re.split(r"\s+", line) if w[:1].isalpha()]
    if not words:
        return False
    capped = sum(1 for w in words if w[0].isupper())
    return capped / len(words) >= 0.6


def split_sections(page_text: str) -> List[Dict]:
    """Split one page into {'section': str, 'text': str} blocks on headings."""
    blocks, section, buf = [], "", []

    def flush():
        body = "\n".join(buf).strip()
        if body:
            blocks.append({"section": section, "text": body})

    for line in page_text.split("\n"):
        if is_heading(line):
            flush()
            buf = []
            section = line.strip().rstrip(":")
        else:
            buf.append(line)
    flush()
    return blocks


def _recursive_split(text: str, max_chars: int, separators: List[str]) -> List[str]:
    """Split text on the coarsest separator that gets pieces under max_chars."""
    if len(text) <= max_chars:
        return [text]
    if not separators:
        return [text[i:i + max_chars] for i in range(0, len(text), max_chars)]

    sep, rest = separators[0], separators[1:]
    if sep == "":
        return [text[i:i + max_chars] for i in range(0, len(text), max_chars)]

    pieces, buf = [], ""
    for part in text.split(sep):
        candidate = part if not buf else buf + sep + part
        if len(candidate) <= max_chars:
            buf = candidate
            continue
        if buf:
            pieces.append(buf)
            buf = ""
        if len(part) > max_chars:
            pieces.extend(_recursive_split(part, max_chars, rest))
        else:
            buf = part
    if buf:
        pieces.append(buf)
    return pieces


def _merge_to_target(pieces: List[str], target_chars: int) -> List[str]:
    """Glue small adjacent pieces together so chunks land near the target size
    instead of the splitter's arbitrary boundaries."""
    merged, buf = [], ""
    for piece in pieces:
        candidate = piece if not buf else buf + "\n" + piece
        if len(candidate) <= target_chars:
            buf = candidate
        else:
            if buf:
                merged.append(buf)
            buf = piece
    if buf:
        merged.append(buf)
    return merged


def _overlap_tail(text: str, overlap_chars: int) -> str:
    """Last ~overlap_chars of text, cut on a word boundary."""
    if len(text) <= overlap_chars:
        return text
    tail = text[-overlap_chars:]
    space = tail.find(" ")
    return tail[space + 1:] if space != -1 else tail


def chunk_pages(pages: Iterable[str], document_name: str,
                category: Optional[str] = None) -> List[Dict]:
    """Turn extracted page text into ordered, metadata-carrying chunks.

    Overlap is applied within a section only, so a chunk never leaks context
    from an unrelated heading or a different page.
    """
    chunks: List[Dict] = []
    for page_number, page_text in enumerate(pages, start=1):
        if not page_text:
            continue
        for block in split_sections(page_text):
            pieces = _merge_to_target(
                _recursive_split(block["text"], MAX_CHARS, SEPARATORS),
                TARGET_CHARS,
            )
            previous = ""
            for piece in pieces:
                content = piece if not previous else (
                    _overlap_tail(previous, OVERLAP_CHARS) + "\n" + piece)
                previous = piece
                if len(content.strip()) < MIN_CHARS:
                    continue
                chunks.append({
                    "document_name": document_name,
                    "page": page_number,
                    "section": block["section"],
                    "chunk_index": len(chunks),
                    "content": content.strip(),
                    "parent_content": block["text"].strip(),
                    "token_count": estimate_tokens(content),
                    "category": category,
                })
    return chunks


# --------------------------------------------------------------------------
# 3. Embeddings
# --------------------------------------------------------------------------

def _normalise(vector: List[float]) -> List[float]:
    norm = sum(v * v for v in vector) ** 0.5
    return [v / norm for v in vector] if norm else vector


def embed_texts(texts: List[str], model: str = None) -> List[List[float]]:
    """Embed texts with Ollama, returned as unit vectors so cosine similarity
    is a plain dot product (and so pgvector can use its cosine ops later)."""
    if not texts:
        return []
    token_counter = getattr(settings, 'RAG_EMBED_TOKEN_COUNTER', None)
    token_limit = getattr(settings, 'RAG_EMBED_MAX_TOKENS', None)
    if callable(token_counter) and token_limit:
        oversized = [index for index, text in enumerate(texts)
                     if int(token_counter(text)) > token_limit]
        if oversized:
            raise ValueError(
                f'Embedding inputs exceed the {token_limit}-token limit at indexes '
                f'{oversized}.')
    client = ollama.Client(host=settings.OLLAMA_HOST, timeout=60)
    response = client.embed(model=model or settings.OLLAMA_EMBED_MODEL, input=texts)
    vectors = response["embeddings"]
    if len(vectors) != len(texts):
        raise ValueError('Embedding service returned the wrong number of vectors.')
    if any(len(vector) != EMBED_DIM for vector in vectors):
        raise ValueError(f'Embedding service returned a vector with dimension other than {EMBED_DIM}.')
    return [_normalise(v) for v in vectors]


# --------------------------------------------------------------------------
# 4. Indexing
# --------------------------------------------------------------------------

def ingest_pdf(pdf_path: str, document_name: Optional[str] = None,
               category: Optional[str] = None, batch_size: int = 16,
               knowledge_document: Optional[KnowledgeDocument] = None) -> int:
    """Extract, chunk, embed and store a PDF. Re-ingesting a document replaces
    its existing chunks. Returns the number of chunks stored."""
    document_name = document_name or os.path.basename(pdf_path)
    pages = extract_pages(pdf_path)
    chunks = chunk_pages(pages, document_name, category)
    if not chunks:
        return 0

    if os.path.exists(pdf_path):
        with open(pdf_path, 'rb') as source_file:
            document_version = hashlib.sha256(source_file.read()).hexdigest()
    else:
        document_version = hashlib.sha256('\n\f\n'.join(pages).encode()).hexdigest()
    source_identifier = str(
        knowledge_document.source_identifier if knowledge_document
        else uuid.uuid5(uuid.NAMESPACE_URL, f'triagepilot:{document_name}'))

    rows = []
    for start in range(0, len(chunks), batch_size):
        batch = chunks[start:start + batch_size]
        vectors = embed_texts([_embedding_text(c) for c in batch])
        for chunk, vector in zip(batch, vectors):
            stable_chunk_id = hashlib.sha256(
                f"{source_identifier}:{document_version}:{chunk['chunk_index']}:{chunk['content']}"
                .encode()
            ).hexdigest()
            rows.append(DocumentChunk(
                knowledge_document=knowledge_document,
                source_identifier=source_identifier,
                document_version=document_version,
                stable_chunk_id=stable_chunk_id,
                embedding=vector,
                vector_embedding=vector,
                **chunk,
            ))

    # Preserve the last known-good index until every replacement vector exists.
    from django.db import transaction
    with transaction.atomic():
        DocumentChunk.objects.filter(source_identifier=source_identifier).delete()
        DocumentChunk.objects.bulk_create(rows, batch_size=200)
        if knowledge_document:
            knowledge_document.content_hash = document_version
            knowledge_document.ingestion_status = 'indexed'
            knowledge_document.ingestion_error = ''
            from django.utils import timezone
            knowledge_document.ingested_at = timezone.now()
            knowledge_document.chunk_count = len(rows)
            knowledge_document.save(update_fields=[
                'content_hash', 'ingestion_status', 'ingestion_error',
                'ingested_at', 'chunk_count'])
    return len(rows)


def _embedding_text(chunk: Dict) -> str:
    """Add compact provenance that disambiguates short, referential passages."""
    parts = [f"Document: {chunk['document_name']}"]
    if chunk.get('section'):
        parts.append(f"Section: {chunk['section']}")
    parts.extend(['', chunk['content']])
    return '\n'.join(parts)


# --------------------------------------------------------------------------
# 5. Similarity search
# --------------------------------------------------------------------------

def search_chunks(query: str, category: Optional[str] = None,
                  document_name: Optional[str] = None, max_results: int = 5,
                  min_score: float = 0.5) -> RetrievalResult:
    """Return an explicit success, no-match, or unavailable retrieval outcome."""
    queryset = DocumentChunk.objects.all()
    now = timezone.now()
    applicable_documents = (
        Q(knowledge_document__isnull=True)
        | (
            Q(knowledge_document__is_active=True)
            & (Q(knowledge_document__effective_from__isnull=True)
               | Q(knowledge_document__effective_from__lte=now))
            & (Q(knowledge_document__effective_until__isnull=True)
               | Q(knowledge_document__effective_until__gt=now))
        )
    )
    queryset = queryset.filter(applicable_documents)
    if document_name:
        queryset = queryset.filter(document_name=document_name)
    if not queryset.exists():
        return RetrievalResult(status='no_match')

    try:
        query_vector = embed_texts([query])[0]
    except Exception as exc:
        return RetrievalResult(
            status='unavailable', detail=f'{type(exc).__name__}: {exc}')

    if connection.vendor == 'postgresql':
        dense_queryset = queryset.filter(vector_embedding__isnull=False).annotate(
            distance=CosineDistance('vector_embedding', query_vector)
        ).order_by('distance')[:20]
        dense = [(1 - float(chunk.distance), chunk) for chunk in dense_queryset
                 if 1 - float(chunk.distance) >= min_score]
        search_query = SearchQuery(query, search_type='websearch', config='english')
        lexical_queryset = queryset.annotate(
            search_document=SearchVector('section', 'content', config='english'),
            search_rank=SearchRank(
                F('search_document'), search_query,
            )
        ).filter(search_document=search_query).order_by('-search_rank')[:20]
        lexical = [(float(chunk.search_rank), chunk) for chunk in lexical_queryset]
    else:
        candidates = list(queryset)
        dense = []
        for chunk in candidates:
            score = sum(map(mul, query_vector, chunk.embedding))
            if score >= min_score:
                dense.append((score, chunk))
        dense.sort(key=lambda pair: pair[0], reverse=True)

        query_terms = lexical_terms(query)
        lexical = [(_lexical_score(query_terms, chunk), chunk) for chunk in candidates]
        lexical = [pair for pair in lexical if pair[0] > 0]
        lexical.sort(key=lambda pair: pair[0], reverse=True)

    # Reciprocal rank fusion keeps scores from different retrieval methods
    # comparable without pretending cosine similarity and term rank share a scale.
    fused: Dict[int, tuple[float, DocumentChunk]] = {}
    for ranking in (dense[:20], lexical[:20]):
        for rank, (_, chunk) in enumerate(ranking, start=1):
            score, _ = fused.get(chunk.pk, (0.0, chunk))
            category_boost = 0.01 if category and chunk.category == category else 0.0
            fused[chunk.pk] = (score + 1 / (60 + rank) + category_boost, chunk)

    ranked = _mmr_rank(sorted(
        fused.values(), key=lambda pair: pair[0], reverse=True))
    selected = _deduplicate_results(ranked, max_results)
    chunks = [_as_result(chunk, min(1.0, score * 20)) for score, chunk in selected]
    return RetrievalResult(status='success' if chunks else 'no_match', chunks=chunks)


def _lexical_score(query_terms: set[str], chunk: DocumentChunk) -> float:
    if not query_terms:
        return 0.0
    haystack = lexical_terms(f'{chunk.section} {chunk.content}')
    matches = query_terms & haystack
    if not matches:
        return 0.0
    identifiers = {term for term in matches if any(c.isdigit() for c in term)}
    overlap = len(matches) / len(query_terms)
    if not identifiers and overlap < 0.25:
        return 0.0
    return overlap + len(identifiers) * 2


def _deduplicate_results(
        ranked: List[tuple[float, DocumentChunk]], limit: int
) -> List[tuple[float, DocumentChunk]]:
    selected = []
    seen_content = []
    section_counts: Dict[tuple[str, str], int] = {}
    for score, chunk in ranked:
        section_key = (chunk.document_name, chunk.section)
        if section_counts.get(section_key, 0) >= 2:
            continue
        terms = lexical_terms(chunk.content)
        duplicate = any(
            terms and prior and len(terms & prior) / min(len(terms), len(prior)) >= 0.85
            for prior in seen_content
        )
        if duplicate:
            continue
        selected.append((score, chunk))
        seen_content.append(terms)
        section_counts[section_key] = section_counts.get(section_key, 0) + 1
        if len(selected) >= limit:
            break
    return selected


def _mmr_rank(ranked: List[tuple[float, DocumentChunk]]) -> List[tuple[float, DocumentChunk]]:
    """Diversify fused candidates with maximal marginal relevance."""
    if len(ranked) < 2:
        return ranked
    remaining = list(ranked)
    selected = [remaining.pop(0)]
    max_relevance = max(score for score, _ in ranked) or 1.0
    while remaining:
        def mmr(candidate):
            relevance, chunk = candidate
            vector = _chunk_vector(chunk)
            redundancy = max(
                _vector_similarity(vector, _chunk_vector(chosen))
                for _, chosen in selected
            )
            return 0.7 * (relevance / max_relevance) - 0.3 * redundancy

        best = max(remaining, key=mmr)
        selected.append(best)
        remaining.remove(best)
    return selected


def _vector_similarity(left: List[float], right: List[float]) -> float:
    if not left or len(left) != len(right):
        return 0.0
    return sum(map(mul, left, right))


def _chunk_vector(chunk: DocumentChunk) -> List[float]:
    vector = chunk.vector_embedding
    if vector is None:
        vector = chunk.embedding
    return list(vector) if vector is not None else []


def _bounded_parent_context(chunk: DocumentChunk) -> str:
    """Return a parent window that always contains the focused matched child."""
    parent = chunk.parent_content or chunk.content
    if len(parent) <= MAX_PARENT_CONTEXT_CHARS:
        return parent
    focused = chunk.content
    position = parent.find(focused)
    if position < 0:
        marker = focused[-min(240, len(focused)):]
        position = parent.find(marker)
    if position < 0:
        return f'{parent[:MAX_PARENT_CONTEXT_CHARS]}\n\nMatched passage:\n{focused}'
    half = max(0, (MAX_PARENT_CONTEXT_CHARS - len(focused)) // 2)
    start = max(0, position - half)
    end = min(len(parent), position + len(focused) + half)
    window = parent[start:end]
    if focused not in window:
        window = f'{window}\n\nMatched passage:\n{focused}'
    return window


def _as_result(chunk: DocumentChunk, score: float) -> Dict:
    """Shape a chunk like a KB article so agent prompts can cite it unchanged."""
    location = f"p. {chunk.page}"
    title = f"{chunk.document_name} — {chunk.section} ({location})" if chunk.section \
        else f"{chunk.document_name} ({location})"
    return {
        "id": (f"SRC-{chunk.stable_chunk_id[:16]}" if chunk.stable_chunk_id
               else f"DOC{chunk.pk}"),
        "title": title,
        "content": chunk.content,
        "generation_content": _bounded_parent_context(chunk),
        "category": chunk.category or "general",
        "relevance_score": round(score * 100),
        "document_name": chunk.document_name,
        "page": chunk.page,
        "section": chunk.section,
        "chunk_index": chunk.chunk_index,
        "source_identifier": chunk.source_identifier,
        "document_version": chunk.document_version,
        "chunk_identifier": chunk.stable_chunk_id or f"legacy-{chunk.pk}",
    }

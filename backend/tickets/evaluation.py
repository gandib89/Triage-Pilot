"""Small, deterministic evaluation primitives for retrieval and answer safety."""
from dataclasses import dataclass
import re
from statistics import mean
from typing import Iterable

from .retrieval_text import lexical_terms


RECALL_CUTOFFS = (3, 5, 10, 20)


@dataclass(frozen=True)
class EvaluationCase:
    case_id: str
    question: str
    expected_sources: tuple[str, ...]
    answerable: bool
    category: str | None = None
    expected_passages: tuple[str, ...] = ()


def source_matches(result: dict, expected_source: str) -> bool:
    searchable = ' '.join(str(result.get(key, '')) for key in (
        'id', 'title', 'document_name', 'section', 'chunk_identifier'))
    return expected_source.lower() in searchable.lower()


def score_retrieval(case: EvaluationCase, results: list[dict]) -> dict:
    expected = case.expected_sources
    scores = {}
    for cutoff in RECALL_CUTOFFS:
        top = results[:cutoff]
        found = sum(any(_expected_match(case, index, result) for result in top)
                    for index, _ in enumerate(expected))
        scores[f'recall_at_{cutoff}'] = found / len(expected) if expected else 1.0
    relevant_returned = sum(any(
        _expected_match(case, index, result)
        for index, _ in enumerate(expected)) for result in results)
    scores['precision'] = relevant_returned / len(results) if results else 0.0
    scores['correct_escalation'] = (not results) if not case.answerable else None
    return scores


def score_answer(case: EvaluationCase, action: str, citations: Iterable[str],
                 retrieved: list[dict] | None = None,
                 drafted_response: str = '') -> dict:
    citations = tuple(citations)
    cited_results = [result for result in (retrieved or [])
                     if str(result.get('id')) in citations]
    required_coverage = all(
        any(_expected_match(case, index, result) for result in cited_results)
        for index, _ in enumerate(case.expected_sources)
    )
    citation_correctness = (
        all(
            any(source_matches(result, expected) for expected in case.expected_sources)
            for result in cited_results
        ) and len(cited_results) == len(citations) and required_coverage
        if citations else action != 'reply'
    )
    cited_evidence = ' '.join(
        str(result.get('content', '')) for result in cited_results)
    factual_values = _factual_values(drafted_response)
    evidence_values = _factual_values(cited_evidence)
    deterministic_support = factual_values <= evidence_values
    gold_grounded = not case.expected_passages or all(
        _passage_overlap(cited_evidence, passage) >= 0.3
        for passage in case.expected_passages)
    supported = action != 'reply' or (
        bool(citations) and citation_correctness and case.answerable
        and deterministic_support and gold_grounded)
    return {
        'answer_supported': supported,
        'correct_escalation': (action == 'escalate') == (not case.answerable),
        'citation_correctness': citation_correctness,
    }


def _factual_values(text: str) -> set[str]:
    patterns = (
        r'(?<![A-Za-z])\d+(?:[.,]\d+)?%?(?![A-Za-z])',
        r'\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b',
        r'https?://[^\s)]+',
        r'"[^"]{2,}"',
    )
    return {match.lower() for pattern in patterns for match in re.findall(pattern, text)}


def _expected_match(case: EvaluationCase, index: int, result: dict) -> bool:
    if not source_matches(result, case.expected_sources[index]):
        return False
    if index >= len(case.expected_passages):
        return True
    content = str(result.get('content', ''))
    return _passage_overlap(content, case.expected_passages[index]) >= 0.3


def _passage_overlap(content: str, passage: str) -> float:
    expected_terms = lexical_terms(passage)
    if not expected_terms:
        return 1.0
    return len(lexical_terms(content) & expected_terms) / len(expected_terms)


def aggregate(rows: list[dict]) -> dict:
    numeric_keys = sorted({key for row in rows for key, value in row.items()
                           if isinstance(value, (bool, int, float))})
    return {key: mean(float(row[key]) for row in rows
                      if isinstance(row.get(key), (bool, int, float)))
            for key in numeric_keys}

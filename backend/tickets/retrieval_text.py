"""Shared lexical normalization for static and indexed retrieval paths."""
import re


STOP_WORDS = {
    'a', 'an', 'and', 'are', 'can', 'do', 'for', 'how', 'i', 'in', 'is',
    'it', 'my', 'of', 'on', 'the', 'to', 'what', 'when', 'where', 'will',
}


def lexical_terms(text: str) -> set[str]:
    return {
        term.lower()
        for term in re.findall(r"[A-Za-z0-9]+(?:[-_.][A-Za-z0-9]+)*", text)
        if len(term) > 1 and term.lower() not in STOP_WORDS
    }

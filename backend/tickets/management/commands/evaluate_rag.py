import json
import time
from pathlib import Path
from types import SimpleNamespace

from django.core.management.base import BaseCommand, CommandError

from tickets.agent import categorize_ticket
from tickets.evaluation import EvaluationCase, aggregate, score_answer, score_retrieval
from tickets.knowledge_base import search_knowledge_base


class Command(BaseCommand):
    help = 'Evaluate retrieval against a versioned JSONL support-question collection.'

    def add_arguments(self, parser):
        parser.add_argument(
            '--dataset',
            default='tickets/evaluation_data/support_questions.jsonl')
        parser.add_argument(
            '--with-agent', action='store_true',
            help='Also score answer support, escalation, and citation correctness.')
        parser.add_argument('--static-only', action='store_true')
        parser.add_argument(
            '--legacy-static', action='store_true',
            help='Reproduce the pre-change category-filtered keyword baseline.')
        parser.add_argument('--summary-only', action='store_true')

    def handle(self, *args, **options):
        path = Path(options['dataset'])
        if not path.is_absolute():
            path = Path.cwd() / path
        if not path.exists():
            raise CommandError(f'Evaluation dataset does not exist: {path}')

        gold_path = path.with_name('gold_passages.json')
        gold = json.loads(gold_path.read_text(encoding='utf-8')) if gold_path.exists() else {}
        rows = []
        for line in path.read_text(encoding='utf-8').splitlines():
            if not line.strip():
                continue
            raw = json.loads(line)
            case = EvaluationCase(
                case_id=raw['id'], question=raw['question'],
                expected_sources=tuple(raw['expected_sources']),
                answerable=raw['answerable'], category=raw.get('category'),
                expected_passages=tuple(
                    gold[source] for source in raw['expected_sources'] if source in gold))
            started = time.perf_counter()
            if options['legacy_static']:
                chunks = _legacy_static_search(case.question, case.category, 20)
                from tickets.rag import RetrievalResult
                retrieval = RetrievalResult(
                    status='success' if chunks else 'no_match', chunks=chunks)
            elif options['static_only']:
                from tickets.knowledge_base import _search_static_articles
                from tickets.rag import RetrievalResult
                chunks = _search_static_articles(case.question, case.category, 20)
                retrieval = RetrievalResult(
                    status='success' if chunks else 'no_match', chunks=chunks)
            else:
                retrieval = search_knowledge_base(
                    case.question, category=case.category, max_results=20)
            latency_ms = (time.perf_counter() - started) * 1000
            row = {
                'id': case.case_id, 'status': retrieval.status,
                'latency_ms': round(latency_ms, 2),
                **score_retrieval(case, retrieval.chunks),
            }
            if options['with_agent']:
                agent_started = time.perf_counter()
                decision = categorize_ticket(SimpleNamespace(
                    subject=case.question, body=''))
                row.update(score_answer(
                    case, decision['action'], decision['sources_cited'],
                    retrieval.chunks, decision['drafted_response']))
                row['answer_latency_ms'] = round(
                    (time.perf_counter() - agent_started) * 1000, 2)
            rows.append(row)

        report = {'cases': len(rows), 'metrics': aggregate(rows)}
        if not options['summary_only']:
            report['results'] = rows
        self.stdout.write(json.dumps(report, indent=2))


def _legacy_static_search(query, category, max_results):
    """Exact reproduction of the static search at fixed point 06c99ed."""
    from tickets.knowledge_base import KB_ARTICLES
    query_words = set(query.lower().split())
    results = []
    for article in KB_ARTICLES:
        if category and article['category'] != category:
            continue
        score = (
            len(query_words & set(article['tags'])) * 3
            + len(query_words & set(article['title'].lower().split())) * 2
            + sum(word in article['content'].lower() for word in query_words)
        )
        if score > 0:
            results.append({
                'id': article['id'], 'title': article['title'],
                'content': article['content'], 'category': article['category'],
                'relevance_score': score,
            })
    return sorted(
        results, key=lambda result: result['relevance_score'], reverse=True
    )[:max_results]

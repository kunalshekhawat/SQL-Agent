"""Resumable Spider 1.0 easy/medium single-database execution evaluation.
"""
import argparse
import asyncio
import hashlib
import json
import os
import random
import re
import sqlite3
import sys
import time
from collections import Counter, defaultdict
from contextlib import closing
from dataclasses import asdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def sha256(path):
    with Path(path).open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def atomic_json(path, obj):
    path = Path(path)
    tmp = path.with_suffix(path.suffix + '.tmp')
    with tmp.open('w', encoding='utf-8') as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def read_json(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def load_spider(root, classifier):
    all_q = read_json(root / 'dev.json')
    counts = Counter()
    selected = []
    for index, q in enumerate(all_q):
        difficulty = classifier.eval_hardness(q['sql'])
        counts[difficulty] += 1
        if difficulty in ('easy', 'medium'):
            selected.append({**q, 'question_id': index, 'difficulty': difficulty})
    print('Dev distribution:', dict(counts))
    if len(all_q) != 1034 or counts['easy'] != 248 or counts['medium'] != 446:
        raise RuntimeError('Unexpected Spider split/difficulty counts; verify the dataset release.')
    return selected


def database_path(root, db_id):
    p = (root / 'database' / db_id / f'{db_id}.sqlite').resolve()
    if not p.is_file():
        raise FileNotFoundError(p)
    return p


def execute_readonly(path, sql, timeout=30):
    """Full, untruncated SQLite result; only read operations are authorized."""
    allowed = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION, sqlite3.SQLITE_RECURSIVE}
    def authorize(action, arg1, arg2, database, trigger):
        if action not in allowed:
            return sqlite3.SQLITE_DENY
        if action == sqlite3.SQLITE_FUNCTION and str(arg2).lower() in {'load_extension', 'writefile', 'readfile'}:
            return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK
    with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)) as conn:
        conn.text_factory = lambda b: b.decode("utf-8", errors="ignore")
        conn.execute('PRAGMA query_only = ON')
        conn.set_authorizer(authorize)
        deadline = time.monotonic() + timeout
        conn.set_progress_handler(lambda: int(time.monotonic() >= deadline), 1000)
        cursor = conn.execute(sql)
        if cursor.description is None:
            raise sqlite3.DatabaseError('Expected a result-producing query')
        return len(cursor.description), cursor.fetchall()


def same_result(gold, pred, ordered, result_eq):
    if gold[0] != pred[0]:
        return False  # distinguish empty results with different column counts
    random_state = random.getstate()
    try:
        random.seed(7)  # official comparator samples constraints on wide result sets
        return bool(result_eq(gold[1], pred[1], order_matters=ordered))
    finally:
        random.setstate(random_state)


PROVIDER_PATTERN = re.compile(
    r'\b(?:429|503|502|504|401|403)\b|resource[_ ]exhausted|rate[_ -]?limit|'
    r'quota exceeded|quotaexceeded|too many requests|service unavailable|'
    r'api key (?:not valid|invalid|expired)|permission denied|unauthenticated|'
    r'provider[_ ](?:rate[_ ]limit|failure|error)|deadline[_ ]exceeded', re.I)


def provider_error(value):
    return bool(PROVIDER_PATTERN.search(str(value or '')))


def safe_error(value):
    # Do not persist credentials or long provider response bodies.
    s = str(value or '')
    for name in ('GOOGLE_API_KEY', 'GEMINI_API_KEY'):
        key = os.getenv(name)
        if key:
            s = s.replace(key, '[redacted]')
    return s[:500]


def case_path(out, qid):
    return out / f'case_{qid:04d}.json'


def load_records(out, questions):
    expected = {q['question_id']: q for q in questions}
    records = {}
    for path in out.glob('case_*.json'):
        r = read_json(path)
        qid = r['question_id']
        if qid not in expected or path != case_path(out, qid) or qid in records:
            raise RuntimeError(f'Invalid checkpoint: {path.name}')
        q = expected[qid]
        if (r['db_id'], r['difficulty']) != (q['db_id'], q['difficulty']):
            raise RuntimeError(f'Checkpoint identity mismatch: {path.name}')
        records[qid] = r
    return records


def manifest_for(args, questions, settings):
    # Deliberately exclude API keys and batch size; include all model settings.
    source_dir = ROOT / 'src' / 'sql_agent'
    source_files = {str(p.relative_to(ROOT)): sha256(p) for p in sorted(source_dir.rglob('*.py'))}
    settings_dict = {k: v for k, v in asdict(settings).items()
                     if not any(x in k.lower() for x in ('key', 'secret', 'token', 'password'))}
    db_ids = sorted({q['db_id'] for q in questions})
    return {
        'protocol': 'spider-1.0-dev-easy-medium-single-db-ex-v1',
        'dev_sha256': sha256(args.spider_dir / 'dev.json'),
        'database_sha256': {d: sha256(database_path(args.spider_dir, d)) for d in db_ids},
        'official_code_sha256': {n: sha256(args.official_dir / n) for n in ('evaluation.py', 'exec_eval.py', 'parse.py', 'process_sql.py')},
        'agent_source_sha256': source_files,
        'runner_sha256': sha256(Path(__file__)),
        'lock_sha256': sha256(ROOT / 'uv.lock') if (ROOT / 'uv.lock').exists() else None,
        'settings': settings_dict,
        'question_ids': [q['question_id'] for q in questions],
        'synthesize': False,
        'gold_values_supplied': False,
        'scoring_timeout_s': args.sql_timeout,
    }


def ensure_manifest(out, manifest):
    out.mkdir(parents=True, exist_ok=True)
    p = out / 'manifest.json'
    if p.exists():
        if read_json(p) != manifest:
            raise RuntimeError('Run configuration changed. Restore it or use a NEW --out directory.')
    elif any(out.glob('case_*.json')):
        raise RuntimeError('Checkpoints without a manifest; cannot resume safely.')
    else:
        atomic_json(p, manifest)


def report(out, questions):
    records = load_records(out, questions)
    summary = {}
    for label in ('easy', 'medium', 'overall'):
        items = [q for q in questions if label == 'overall' or q['difficulty'] == label]
        rs = [records[q['question_id']] for q in items if q['question_id'] in records]
        n = len(rs)
        correct = sum(r['correct'] for r in rs)
        entry = {'total': len(items), 'completed': n, 'pending': len(items)-n, 'correct': correct,
                 'execution_accuracy_pct': round(100*correct/n, 2) if n else None,
                 'final_error_rate_pct': round(100*sum(bool(r['error']) for r in rs)/n, 2) if n else None,
                 'avg_latency_s': round(sum(r['latency_s'] for r in rs)/n, 2) if n else None}
        summary[label] = entry
        print(f'{label:8} {n}/{len(items)} done | EX={entry["execution_accuracy_pct"]}% | '
              f'errors={entry["final_error_rate_pct"]}% | avg latency={entry["avg_latency_s"]}s')
    summary['complete'] = summary['overall']['pending'] == 0
    atomic_json(out / 'summary.json', summary)
    if not summary['complete']:
        print('PARTIAL results only: do not report as the full easy+medium score.')
    return summary


async def run(args, questions, result_eq):
    from langchain_core.callbacks import BaseCallbackHandler
    from sql_agent.graph.build import build_graph
    from sql_agent.llm import get_llm
    from sql_agent.mcp_client import MCPDatabase

    class ProviderMonitor(BaseCallbackHandler):
        def __init__(self):
            self.failed = False
        def on_llm_error(self, error, **kwargs):
            if provider_error(error):
                self.failed = True

    done = load_records(args.out, questions)
    by_db = defaultdict(list)
    for q in questions:
        if q['question_id'] not in done:
            by_db[q['db_id']].append(q)
    if not by_db:
        return
    llm = get_llm()
    processed = 0
    for db_id, items in by_db.items():
        path = database_path(args.spider_dir, db_id)
        url = f'sqlite:///{path.as_posix()}'
        async with MCPDatabase(url, max_rows=100_000, docs_dir='') as db:
            graph = build_graph(db, llm, synthesize=False)
            for q in items:
                qid = q['question_id']
                monitor = ProviderMonitor()
                t0 = time.perf_counter()
                try:
                    state = await graph.ainvoke({'question': q['question'], 'hint': ''},
                                                config={'callbacks': [monitor]})
                except Exception as exc:
                    if monitor.failed or provider_error(exc):
                        print(f'Provider unavailable at ID {qid}; saved results retained. Resume later.')
                        return
                    raise  # unexpected infrastructure/implementation error: do not score
                latency = round(time.perf_counter() - t0, 3)
                pred = state.get('result') or {}
                sql = state.get('sql') or ''
                error = state.get('error') or pred.get('error') or state.get('blocked') or ''
                executed = bool(sql and 'rows' in pred and not pred.get('error') and not error)
                if not executed and (monitor.failed or provider_error(error)):
                    print(f'Provider unavailable at ID {qid}; this question remains pending.')
                    return
                correct = False
                if executed:
                    # Gold stays entirely outside the agent; gold failures stop the run.
                    gold = execute_readonly(path, q['query'], args.sql_timeout)
                    try:
                        prediction = execute_readonly(path, sql, args.sql_timeout)
                    except sqlite3.Error as exc:
                        error = f'Scoring execution failed: {safe_error(exc)}'
                    else:
                        correct = same_result(gold, prediction, bool(q['sql']['orderBy']), result_eq)
                elif not error:
                    error = 'Agent returned no successfully executed SQL result'
                record = {'question_id': qid, 'db_id': db_id, 'difficulty': q['difficulty'],
                          'question': q['question'], 'sql': sql, 'gold_sql': q['query'],
                          'correct': correct, 'attempts': state.get('attempts', 0),
                          'error': safe_error(error), 'latency_s': latency}
                atomic_json(case_path(args.out, qid), record)
                processed += 1
                print(f'[{len(done)+processed}/{len(questions)}] ID={qid} {q["difficulty"]} EX={int(correct)}', flush=True)
                if args.max_questions and processed >= args.max_questions:
                    return
                await asyncio.sleep(args.sleep)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--spider-dir', type=Path, default=ROOT / 'data' / 'spider')
    p.add_argument('--official-dir', type=Path, default=ROOT / 'data' / 'spider-official-eval')
    p.add_argument('--out', type=Path, default=ROOT / 'evals' / 'results' / 'spider_easy_medium')
    p.add_argument('--max-questions', type=int, default=100, help='Maximum new questions this session; 0 = all pending')
    p.add_argument('--sleep', type=float, default=2.0, help='Extra delay between questions; does not set request-level quota')
    p.add_argument('--sql-timeout', type=float, default=30)
    mode = p.add_mutually_exclusive_group()
    mode.add_argument('--prepare', action='store_true', help='Validate all gold queries without using Gemini')
    mode.add_argument('--report-only', action='store_true', help='Summarize saved checkpoints without calling Gemini')
    args = p.parse_args()
    if args.max_questions < 0 or args.sleep < 0 or args.sql_timeout <= 0:
        p.error('Invalid batch size, delay or timeout')
    args.spider_dir = args.spider_dir.resolve()
    args.official_dir = args.official_dir.resolve()
    args.out = args.out.resolve()
    sys.path.insert(0, str(args.official_dir))
    from evaluation import Evaluator
    from exec_eval import result_eq
    from sql_agent.config import settings
    questions = load_spider(args.spider_dir, Evaluator())
    if settings.provider != 'gemini' or settings.model != 'gemini-3.5-flash-lite':
        raise RuntimeError('Set SQL_AGENT_PROVIDER=gemini and SQL_AGENT_MODEL=gemini-3.5-flash-lite')
    manifest = manifest_for(args, questions, settings)
    if args.prepare:
        for q in questions:
            gold = execute_readonly(database_path(args.spider_dir, q['db_id']), q['query'], args.sql_timeout)
            assert same_result(gold, gold, bool(q['sql']['orderBy']), result_eq)
        print(f'Preflight passed: {len(questions)} gold SQL queries. No Gemini calls.')
        return
    if args.report_only and not (args.out / 'manifest.json').exists():
        raise FileNotFoundError('No evaluation run at this --out directory.')
    ensure_manifest(args.out, manifest)
    if not args.report_only:
        try:
            asyncio.run(run(args, questions, result_eq))
        except KeyboardInterrupt:
            print('Interrupted. All completed checkpoints retained.')
        finally:
            report(args.out, questions)
    else:
        report(args.out, questions)


if __name__ == '__main__':
    main()

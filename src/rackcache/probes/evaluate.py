"""Run a simple local cache-dependent integer score."""
from .contracts import Read


def read_slot(pages, slot, query):
    value = pages.get(str(slot))
    if value is None:
        return Read(slot, None, None)
    quantized = bytes.fromhex(value)
    score = sum(weight * item for weight, item in zip(query, quantized, strict=True))
    return Read(slot, value, score)


def evaluate(node, probe):
    reads = [read_slot(node.pages, slot, probe.query) for slot in probe.slots]
    hit_count = sum(read.value is not None for read in reads)
    complete = hit_count == len(reads)
    return {
        'job': probe.job,
        'node': node.name,
        'model': node.model,
        'revision': node.revision,
        'query': list(probe.query),
        'slots': list(probe.slots),
        'reads': [item.describe() for item in reads],
        'hits': hit_count,
        'misses': len(reads) - hit_count,
        'complete': complete,
        'combined_score': sum(item.score for item in reads) if complete else None,
    }


def compare(before, after):
    old = {row['slot']: row for row in before['reads']}
    added, lost, changed = [], [], []
    for row in after['reads']:
        slot = row['slot']
        prior = old[slot]
        if row['hit'] and not prior['hit']:
            added.append(slot)
        elif prior['hit'] and not row['hit']:
            lost.append(slot)
        elif prior['value'] != row['value']:
            changed.append(slot)
    return {'gained': added, 'lost': lost, 'changed': changed}


def summarize(results):
    if not results:
        return {
            'jobs': 0,
            'hits': 0,
            'misses': 0,
            'hit_rate': None,
            'revision_range': None,
        }
    hits = misses = 0
    min_revision = max_revision = results[0]['revision']
    for job in results:
        hits += job['hits']
        misses += job['misses']
        min_revision = min(min_revision, job['revision'])
        max_revision = max(max_revision, job['revision'])
    return {
        'jobs': len(results),
        'hits': hits,
        'misses': misses,
        'hit_rate': hits / (hits + misses),
        'revision_range': [min_revision, max_revision],
    }

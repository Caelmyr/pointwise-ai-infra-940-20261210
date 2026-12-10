"""Reconcile independently recorded full pages by slot and contents."""
import hashlib
import json
from collections import defaultdict
from dataclasses import dataclass, field

from .contracts import Finding


@dataclass(slots=True)
class SlotEvidence:
    first: str
    consistent: bool = True
    spans: list[tuple[int, int]] = field(default_factory=list)

    def record(self, row):
        self.consistent &= row['value'] == self.first
        self.spans.append((row['low'], row['high']))

    def finding(self, slot):
        return Finding(slot, self.first if self.consistent else None, tuple(self.spans))


def reconcile(records):
    slots = {}
    for row in records:
        slot = row['slot']
        if slot not in slots:
            slots[slot] = SlotEvidence(row['value'])
        slots[slot].record(row)
    return tuple(evidence.finding(slot) for slot, evidence in sorted(slots.items()))


def canonical(payload):
    return json.dumps(payload, sort_keys=True, separators=(',', ':'))


def fingerprint(payload):
    return hashlib.sha256(canonical(payload).encode('utf-8')).hexdigest()


def origin_by_slot(capture):
    return {str(finding.slot): [list(pair) for pair in finding.ranges]
            for finding in capture.findings if finding.value is not None}


def summarize(capture):
    counts = defaultdict(int)
    for finding in capture.findings:
        counts['conflicts' if finding.value is None else 'adopted'] += 1
    return {'adopted': counts['adopted'], 'conflicts': counts['conflicts'],
            'slot_count': len(capture.findings)}


def compare_findings(before, after):
    """Compare re-captures of the same model without comparing tape offsets."""
    previous = {finding.slot: finding for finding in before.findings}
    current = {finding.slot: finding for finding in after.findings}
    results = []
    for slot in sorted(previous.keys() | current.keys()):
        first, second = previous.get(slot), current.get(slot)
        baseline = first.report() if first else {'status': 'absent', 'value': None}
        revised = second.report() if second else {'status': 'absent', 'value': None}
        if (baseline['status'], baseline['value']) != (revised['status'], revised['value']):
            results.append({'slot': slot, 'before': baseline, 'after': revised})
    return results

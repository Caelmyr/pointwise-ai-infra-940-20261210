"""Reconcile full P pages and compressed F slices by slot and byte position."""
import hashlib
import json
from collections import defaultdict

from .contracts import Finding

PAGE_SIZE = 8


class SlotAssembly:
    """Accumulate byte contributions for one slot with provenance."""

    def __init__(self):
        self.bytes = {}          # page position -> byte value
        self.range_order = []     # distinct source ranges, first-seen order
        self.range_seen = set()
        self.clashes = []         # {'offset': p, 'values': [hex...]}

    def add(self, offset, data, source_range):
        lo, hi = source_range
        key = (lo, hi)
        if key not in self.range_seen:
            self.range_seen.add(key)
            self.range_order.append(key)
        observed = {}
        for pos, byte in enumerate(data, start=offset):
            previous = self.bytes.get(pos)
            if previous is None:
                self.bytes[pos] = byte
            elif previous != byte:
                if not any(clash['offset'] == pos for clash in self.clashes):
                    self.clashes.append({
                        'offset': pos,
                        'values': [f'{previous:02x}', f'{byte:02x}'],
                    })
                else:
                    clash = next(c for c in self.clashes if c['offset'] == pos)
                    token = f'{byte:02x}'
                    if token not in clash['values']:
                        clash['values'].append(token)
            observed[pos] = byte

    def finding(self, slot):
        ranges = tuple(self.range_order)
        if self.clashes:
            self.clashes.sort(key=lambda item: item['offset'])
            return Finding(slot, None, ranges, 'conflict', (), tuple(self.clashes))
        if len(self.bytes) == PAGE_SIZE and all(p in self.bytes for p in range(PAGE_SIZE)):
            value = bytes(self.bytes[p] for p in range(PAGE_SIZE)).hex()
            return Finding(slot, value, ranges, 'adopted')
        covered = self._covered_spans()
        return Finding(slot, None, ranges, 'incomplete', covered)

    def _covered_spans(self):
        positions = sorted(self.bytes)
        spans = []
        for pos in positions:
            if spans and pos == spans[-1][1]:
                spans[-1][1] = pos + 1
            else:
                spans.append([pos, pos + 1])
        return tuple((lo, hi) for lo, hi in spans)


def reconcile_contributions(contributions):
    """Merge normalized contributions.

    Each contribution is a mapping with ``slot``, ``offset`` (page start,
    zero for full P records), ``data`` (bytes) and ``range`` (``[low, high]``).
    """
    slots = {}
    for item in contributions:
        slot = item['slot']
        assembly = slots.setdefault(slot, SlotAssembly())
        assembly.add(item['offset'], item['data'], tuple(item['range']))
    return tuple(slots[slot].finding(slot) for slot in sorted(slots))


def contributions_from_rows(page_rows, slice_rows):
    """Build the global source-ordered contribution stream from journal rows."""
    contributions = []
    for row in page_rows:
        contributions.append({
            'order': (row['low'], -1),
            'slot': row['slot'],
            'offset': 0,
            'data': bytes.fromhex(row['value']),
            'range': [row['low'], row['high']],
        })
    for row in slice_rows:
        contributions.append({
            'order': (row['low'], row['line_no'] if 'line_no' in row.keys() else 0),
            'slot': row['slot'],
            'offset': row['offset'],
            'data': bytes.fromhex(row['value']),
            'range': [row['low'], row['high']],
        })
    contributions.sort(key=lambda item: item['order'])
    return [{key: value for key, value in item.items() if key != 'order'}
            for item in contributions]


def reconcile_tape(page_rows, slice_rows):
    return reconcile_contributions(contributions_from_rows(page_rows, slice_rows))


def reconcile(records):
    """Reconcile legacy full-page row streams (ordinary P tapes)."""
    slots = {}
    for row in records:
        assembly = slots.setdefault(row['slot'], SlotAssembly())
        assembly.add(0, bytes.fromhex(row['value']), (row['low'], row['high']))
    return tuple(slots[slot].finding(slot) for slot in sorted(slots))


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
        counts['conflicts' if finding.kind == 'conflict' else
               'incomplete' if finding.kind == 'incomplete' else 'adopted'] += 1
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

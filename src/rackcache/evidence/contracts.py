"""Immutable page findings and seal identity."""
from dataclasses import dataclass, field


@dataclass(frozen=True, slots=True)
class Finding:
    slot: int
    value: str | None
    ranges: tuple[tuple[int, int], ...]
    # adopted: all eight bytes covered with agreeing evidence
    # conflict: overlapping positions carry different bytes
    # incomplete: coverage does not yet span the whole page
    kind: str = 'adopted'
    covered: tuple[tuple[int, int], ...] = ()
    clashes: tuple[dict, ...] = ()

    def report(self):
        report = {
            'slot': self.slot,
            'value': self.value,
            'ranges': [list(pair) for pair in self.ranges],
            'status': self.kind,
        }
        if self.kind == 'incomplete':
            report['covered'] = [list(pair) for pair in self.covered]
            missing = [pos for lo, hi in self.covered for pos in range(lo, hi)]
            report['missing'] = [p for p in range(8) if p not in set(missing)]
        if self.kind == 'conflict' and self.clashes:
            report['clashes'] = [dict(item) for item in self.clashes]
        return report


@dataclass(frozen=True, slots=True)
class Capture:
    name: str
    tape: str
    model: str
    offset: int
    count: int
    findings: tuple[Finding, ...]
    quarantined: tuple[dict, ...] = field(default_factory=tuple)

    @property
    def adopted(self):
        return {str(item.slot): item.value for item in self.findings if item.value is not None}

    def payload(self):
        return {
            'tape': self.tape,
            'model': self.model,
            'offset': self.offset,
            'count': self.count,
            'findings': [item.report() for item in self.findings],
            'quarantined': [dict(item) for item in self.quarantined],
        }

    @classmethod
    def from_payload(cls, name, data):
        findings = []
        for item in data['findings']:
            status = item.get('status')
            if status is None:
                status = 'adopted' if item['value'] is not None else 'conflict'
            clashes = tuple(item.get('clashes', ()))
            covered = tuple(map(tuple, item.get('covered', ())))
            findings.append(Finding(
                item['slot'], item['value'], tuple(map(tuple, item['ranges'])),
                status, covered, clashes,
            ))
        quarantined = tuple(
            {'range': tuple(q['range']), 'outer_range': tuple(q.get('outer_range', q['range'])),
             'reason': q['reason']}
            for q in data.get('quarantined', ())
        )
        return cls(
            name=name,
            tape=data['tape'],
            model=data['model'],
            offset=data['offset'],
            count=data['count'],
            findings=tuple(findings),
            quarantined=quarantined,
        )

"""Immutable page findings and seal identity."""
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Finding:
    slot: int
    value: str | None
    ranges: tuple[tuple[int, int], ...]

    def report(self):
        return {
            'slot': self.slot,
            'value': self.value,
            'ranges': [list(pair) for pair in self.ranges],
            'status': 'conflict' if self.value is None else 'adopted',
        }


@dataclass(frozen=True, slots=True)
class Capture:
    name: str
    tape: str
    model: str
    offset: int
    count: int
    findings: tuple[Finding, ...]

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
        }

    @classmethod
    def from_payload(cls, name, data):
        findings = tuple(
            Finding(item['slot'], item['value'], tuple(map(tuple, item['ranges'])))
            for item in data['findings']
        )
        return cls(
            name=name,
            tape=data['tape'],
            model=data['model'],
            offset=data['offset'],
            count=data['count'],
            findings=findings,
        )

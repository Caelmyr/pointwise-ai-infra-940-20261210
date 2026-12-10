"""Dry-run inference requests and page values actually used."""
from dataclasses import dataclass

from ..wire.contracts import PAGE_SIZE, SLOT_COUNT
from ..bundles.service import slot_number

DEFAULT_QUERY = (1,) * PAGE_SIZE


@dataclass(frozen=True, slots=True)
class Probe:
    job: str
    node: str
    slots: tuple[int, ...]
    query: tuple[int, ...]

    def signature(self):
        return {
            'node': self.node,
            'slots': list(self.slots),
            'query': list(self.query),
        }


@dataclass(frozen=True, slots=True)
class Read:
    slot: int
    value: str | None
    score: int | None

    def describe(self):
        return {
            'slot': self.slot,
            'hit': self.value is not None,
            'value': self.value,
            'score': self.score,
        }


def request(job, node, slots, query=None):
    if not isinstance(slots, list) or not 1 <= len(slots) <= SLOT_COUNT:
        raise ValueError(f'slots must be an array of 1 to {SLOT_COUNT} cache positions')
    checked = tuple(slot_number(slot) for slot in slots)
    if len(set(checked)) != len(checked):
        raise ValueError('probe may read each requested slot once')
    if query is None:
        query = list(DEFAULT_QUERY)
    if (not isinstance(query, list) or len(query) != PAGE_SIZE
            or any(type(value) is not int or not -128 <= value <= 127 for value in query)):
        raise ValueError('query must be eight signed eight-bit weights')
    return Probe(job, node, checked, tuple(query))

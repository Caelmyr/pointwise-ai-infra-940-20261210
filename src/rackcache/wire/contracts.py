"""Checkpoint and source records for a KP1 upload."""
from dataclasses import dataclass, field

MAGIC = b'KP1\n'
MAX_LINE = 64
MAX_RECORDS = 65536
PAGE_SIZE = 8
SLOT_COUNT = 16


@dataclass(frozen=True, slots=True)
class PageRecord:
    slot: int
    value: str
    start: int
    end: int


@dataclass(slots=True)
class Checkpoint:
    offset: int = 0
    line_start: int = 0
    pending: bytes = b''
    phase: str = 'header'
    count: int = 0

    def validate(self):
        if self.phase not in {'header', 'records', 'sealed'}:
            raise ValueError('invalid persisted framing phase')
        if self.offset < self.line_start or self.line_start < 0:
            raise ValueError('invalid persisted byte range')
        if self.offset - self.line_start != len(self.pending):
            raise ValueError('pending bytes do not match persisted byte range')
        if len(self.pending) > MAX_LINE or b'\n' in self.pending:
            raise ValueError('invalid partial KP1 line')
        if not 0 <= self.count <= MAX_RECORDS:
            raise ValueError('invalid persisted record count')
        if self.phase == 'sealed' and self.pending:
            raise ValueError('sealed stream cannot have pending bytes')
        if self.phase == 'header' and (self.line_start != 0 or self.count != 0):
            raise ValueError('header phase cannot have previous records')

    def dump(self):
        return {
            'offset': self.offset,
            'line_start': self.line_start,
            'pending': self.pending.hex(),
            'phase': self.phase,
            'count': self.count,
        }

    @classmethod
    def load(cls, stored):
        state = cls(
            offset=stored['offset'],
            line_start=stored['line_start'],
            pending=bytes.fromhex(stored['pending']),
            phase=stored['phase'],
            count=stored['count'],
        )
        state.validate()
        return state


@dataclass(slots=True)
class Parsed:
    checkpoint: Checkpoint
    pages: list[PageRecord] = field(default_factory=list)

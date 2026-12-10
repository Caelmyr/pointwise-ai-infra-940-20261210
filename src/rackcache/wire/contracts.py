"""Checkpoint and source records for a KP1 upload.

Besides ordinary ``P`` page lines the stream carries compressed page-slice
members (``C`` records).  A ``C`` record is framed as
``C <n>\\n`` + exactly ``n`` zlib bytes + ``\\n``; the binary member may contain
LF bytes, so the incremental checkpoint keeps the member body and the C framing
stage explicitly.
"""
from dataclasses import dataclass, field

MAGIC = b'KP1\n'
MAX_LINE = 64
MAX_RECORDS = 65536
PAGE_SIZE = 8
SLOT_COUNT = 16

#: Declared compressed-member length field range (no leading zeroes).
MAX_C_BYTES = 512
#: A decompressed member may hold at most this many bytes.
MAX_DECOMPRESSED = 256
#: A page slice hex blob can cover at most the whole eight-byte page.
MAX_SLICE_BYTES = PAGE_SIZE


@dataclass(frozen=True, slots=True)
class PageRecord:
    slot: int
    value: str
    start: int
    end: int


@dataclass(frozen=True, slots=True)
class SliceRecord:
    """One trusted ``F`` line inside a trusted ``C`` member."""
    slot: int
    offset: int
    value: str
    start: int       # half-open range of the member's compressed content
    end: int
    line: int        # zero-based ordinal of the F line inside the member


@dataclass(frozen=True, slots=True)
class QuarantineRecord:
    """A complete outer ``C`` boundary whose member content was rejected."""
    start: int       # compressed content half-open interval
    end: int
    outer_start: int  # start of the ``C <n>\\n`` header line
    outer_end: int    # position just after the locating trailing LF
    reason: str

    def report(self):
        return {
            'range': [self.start, self.end],
            'outer_range': [self.outer_start, self.outer_end],
            'reason': self.reason,
        }


@dataclass(slots=True)
class Checkpoint:
    offset: int = 0
    line_start: int = 0
    pending: bytes = b''
    phase: str = 'header'          # header | records | sealed
    count: int = 0                # P records plus C records with complete outer boundary
    # C framing state (only meaningful while phase == 'records')
    c_stage: str = 'none'         # none | body | tail
    c_len: int = 0                # declared member length n
    c_left: int = 0               # member body bytes still to consume
    c_body: bytes = b''           # accumulated compressed member (<= MAX_C_BYTES)
    c_start: int = 0              # offset of the first member body byte
    c_outer_start: int = 0        # offset of the C header line start

    def validate(self):
        if self.phase not in {'header', 'records', 'sealed'}:
            raise ValueError('invalid persisted framing phase')
        if self.offset < self.line_start or self.line_start < 0:
            raise ValueError('invalid persisted byte range')
        if self.c_stage == 'none' and self.offset - self.line_start != len(self.pending):
            raise ValueError('pending bytes do not match persisted byte range')
        if self.c_stage != 'none' and self.pending:
            raise ValueError('line pending must be empty while reading a C member')
        if len(self.pending) > MAX_LINE or b'\n' in self.pending:
            raise ValueError('invalid partial KP1 line')
        if not 0 <= self.count <= MAX_RECORDS:
            raise ValueError('invalid persisted record count')
        if self.phase == 'sealed' and self.pending:
            raise ValueError('sealed stream cannot have pending bytes')
        if self.phase == 'header' and (self.line_start != 0 or self.count != 0):
            raise ValueError('header phase cannot have previous records')
        if self.c_stage not in {'none', 'body', 'tail'}:
            raise ValueError('invalid persisted C framing stage')
        if self.c_stage == 'none':
            if self.c_len or self.c_left or self.c_body or self.c_start or self.c_outer_start:
                raise ValueError('C framing state left behind')
        else:
            if self.phase != 'records':
                raise ValueError('C framing requires the records phase')
            if not 1 <= self.c_len <= MAX_C_BYTES:
                raise ValueError('invalid persisted C length')
            if not 0 <= len(self.c_body) <= self.c_len:
                raise ValueError('invalid persisted C member buffer')
            if self.c_start < 0 or self.c_outer_start < 0:
                raise ValueError('invalid persisted C byte positions')
            if self.offset != self.c_start + len(self.c_body):
                raise ValueError('C member cursor disagrees with persisted body')
            if self.c_stage == 'body':
                if self.c_left != self.c_len - len(self.c_body) or self.c_left <= 0:
                    raise ValueError('invalid persisted C body remainder')
            else:
                if self.c_left != 0 or len(self.c_body) != self.c_len:
                    raise ValueError('C tail stage must have a complete member')

    def dump(self):
        return {
            'offset': self.offset,
            'line_start': self.line_start,
            'pending': self.pending.hex(),
            'phase': self.phase,
            'count': self.count,
            'c_stage': self.c_stage,
            'c_len': self.c_len,
            'c_left': self.c_left,
            'c_body': self.c_body.hex(),
            'c_start': self.c_start,
            'c_outer_start': self.c_outer_start,
        }

    @classmethod
    def load(cls, stored):
        state = cls(
            offset=stored['offset'],
            line_start=stored['line_start'],
            pending=bytes.fromhex(stored['pending']),
            phase=stored['phase'],
            count=stored['count'],
            c_stage=stored.get('c_stage', 'none'),
            c_len=stored.get('c_len', 0),
            c_left=stored.get('c_left', 0),
            c_body=bytes.fromhex(stored.get('c_body', '')),
            c_start=stored.get('c_start', 0),
            c_outer_start=stored.get('c_outer_start', 0),
        )
        state.validate()
        return state


@dataclass(slots=True)
class Parsed:
    checkpoint: Checkpoint
    pages: list[PageRecord] = field(default_factory=list)
    slices: list[SliceRecord] = field(default_factory=list)
    quarantine: list[QuarantineRecord] = field(default_factory=list)

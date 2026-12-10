"""Validation of isolated ``C`` zlib members and their ``F`` page slices.

A member is exactly one zlib (RFC 1950) stream whose decompressed payload is
one or more ``F <slot> <start> <hex>\\n`` lines.  Every failure here isolates
the whole ``C`` content; outer framing errors live in :mod:`rackcache.wire.decoder`.
"""
import re
import zlib
from dataclasses import dataclass

from .contracts import MAX_DECOMPRESSED, MAX_SLICE_BYTES, PAGE_SIZE, SLOT_COUNT

_F_LINE = re.compile(rb'F (0|[1-9][0-9]?) (0|[1-9][0-9]?) ([0-9a-f]+)\n\Z')
_HEX_ONLY = re.compile(rb'[0-9a-f]*\Z')


class MemberRejected(ValueError):
    """The complete outer C boundary exists but its member content is bad."""

    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True, slots=True)
class FSlice:
    slot: int
    offset: int
    data: bytes
    value: str
    line: int


def bounded_inflate(member, limit=MAX_DECOMPRESSED):
    """Inflate one zlib member with an explicit output cap.

    Returns the decompressed bytes only when the input is exactly one complete
    zlib member with no trailing/second member bytes.  Raises
    :class:`MemberRejected` with an operator-facing reason otherwise.
    """
    if not isinstance(member, bytes) or not member:
        raise MemberRejected('compressed member is empty')
    decoder = zlib.decompressobj(wbits=zlib.MAX_WBITS)
    out = bytearray()
    pending = member
    try:
        while pending:
            room = limit + 1 - len(out)
            chunk = decoder.decompress(pending, max(1, room))
            out.extend(chunk)
            if len(out) > limit:
                raise MemberRejected(f'decompressed member exceeds {limit} bytes')
            pending = decoder.unconsumed_tail
            if decoder.eof:
                break
    except zlib.error as error:
        raise MemberRejected(f'zlib member checksum or stream failure: {error}') from error
    if not decoder.eof:
        raise MemberRejected('zlib member is truncated or its checksum is incomplete')
    if decoder.unused_data:
        raise MemberRejected('zlib member has trailing bytes or a second member')
    return bytes(out)


def parse_f_payload(raw):
    """Parse the decompressed F-line text into validated slices."""
    if not raw:
        raise MemberRejected('member decompressed to empty payload')
    try:
        raw.decode('ascii')
    except UnicodeDecodeError as error:
        raise MemberRejected('F payload is not ASCII text') from error
    lines = raw.split(b'\n')
    # A payload of complete `...\n` lines splits into [..., '']; anything else
    # (blank line, missing final LF, stray bytes) fails the anchored regex.
    if lines[-1] != b'':
        raise MemberRejected('F payload must end with a line feed')
    pieces = []
    for index, line in enumerate(lines[:-1]):
        match = _F_LINE.fullmatch(line + b'\n')
        if match is None:
            raise MemberRejected(f'illegal F record on line {index + 1}')
        slot = int(match[1])
        start = int(match[2])
        hex_blob = match[3]
        if slot >= SLOT_COUNT:
            raise MemberRejected(f'F slot {slot} is outside 0..{SLOT_COUNT - 1}')
        if len(hex_blob) == 0 or len(hex_blob) % 2:
            raise MemberRejected(f'F line {index + 1} has a non-empty even hex payload')
        if _HEX_ONLY.fullmatch(hex_blob) is None:
            raise MemberRejected(f'F line {index + 1} uses non-lowercase hex')
        data = bytes.fromhex(hex_blob.decode('ascii'))
        if len(data) > MAX_SLICE_BYTES or start + len(data) > PAGE_SIZE:
            raise MemberRejected(f'F line {index + 1} slice crosses the eight-byte page')
        pieces.append(FSlice(slot, start, data, data.hex(), index))
    if not pieces:
        raise MemberRejected('member contains no F records')
    return tuple(pieces)


def inspect_member(member):
    """Return the validated F slices of a trusted member."""
    raw = bounded_inflate(member)
    return parse_f_payload(raw)

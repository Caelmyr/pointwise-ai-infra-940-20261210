"""Incremental KP1 decoder with precise source positions.

The decoder is a pure function of a persisted :class:`Checkpoint` plus one
upload fragment.  Ordinary ``P`` lines stay line framed; ``C`` records are
framed by a declared byte length so their binary zlib body (which may contain
LF) is consumed exactly, followed by one locating LF.  Content failures inside
a complete ``C`` boundary are quarantined as records instead of aborting the
tape; only outer framing failures raise :class:`WireError` and roll the whole
fragment back.
"""
import re
from dataclasses import replace

from .compressed import MemberRejected, inspect_member
from .contracts import (
    MAGIC,
    MAX_C_BYTES,
    MAX_LINE,
    MAX_RECORDS,
    PAGE_SIZE,
    SLOT_COUNT,
    PageRecord,
    Parsed,
    QuarantineRecord,
    SliceRecord,
)

_PAGE = re.compile(rb'P (0|[1-9][0-9]?) ([0-9a-f]+)\n')
_SEAL = re.compile(rb'Z (0|[1-9][0-9]{0,5})\n')
_C_HEADER = re.compile(rb'C ([1-9][0-9]{0,2})\n')


class WireError(ValueError):
    def __init__(self, offset, reason):
        super().__init__(f'byte {offset}: {reason}')
        self.offset = offset
        self.reason = reason


def complete_header_line(state, line):
    start = state.line_start
    if line != MAGIC:
        raise WireError(start, 'expected KP1 header')
    state.phase = 'records'


def complete_record_line(state, line, parsed):
    """Complete one LF-terminated outer record in line mode."""
    start = state.line_start

    seal = _SEAL.fullmatch(line)
    if seal:
        if int(seal[1]) != state.count:
            raise WireError(start, 'seal count differs from outer record count')
        state.phase = 'sealed'
        return

    c_header = _C_HEADER.fullmatch(line)
    if c_header is not None:
        length = int(c_header[1])
        if length > MAX_C_BYTES:
            raise WireError(start, f'C length {length} exceeds {MAX_C_BYTES}')
        if state.count == MAX_RECORDS:
            raise WireError(start, 'outer record limit exceeded')
        # The header LF has just been consumed; state.offset is the body start.
        state.c_stage = 'body'
        state.c_len = length
        state.c_left = length
        state.c_body = b''
        state.c_start = state.offset
        state.c_outer_start = start
        return

    page = _PAGE.fullmatch(line)
    if page is None:
        raise WireError(start, 'unrecognized KP1 record')
    slot, value = int(page[1]), page[2]
    if slot >= SLOT_COUNT or len(value) != 2 * PAGE_SIZE:
        raise WireError(start, 'page does not fit the cache layout')
    if state.count == MAX_RECORDS:
        raise WireError(start, 'page record limit exceeded')
    parsed.pages.append(PageRecord(slot, value.decode('ascii'), start, state.offset))
    state.count += 1


def finalize_c(state, parsed):
    """The locating trailing LF was consumed; validate and emit C evidence."""
    body_start, body_end = state.c_start, state.c_start + state.c_len
    outer_end = state.offset  # includes the trailing LF just consumed
    member = state.c_body
    state.count += 1
    try:
        slices = inspect_member(member)
    except MemberRejected as error:
        parsed.quarantine.append(QuarantineRecord(
            body_start, body_end, state.c_outer_start, outer_end, error.reason,
        ))
    else:
        for piece in slices:
            parsed.slices.append(SliceRecord(
                slot=piece.slot,
                offset=piece.offset,
                value=piece.value,
                start=body_start,
                end=body_end,
                line=piece.line,
            ))
    state.c_stage = 'none'
    state.c_len = state.c_left = 0
    state.c_body = b''
    state.c_start = state.c_outer_start = 0
    state.line_start = state.offset


def decode(checkpoint, block):
    state = replace(checkpoint)
    parsed = Parsed(state)
    cursor = 0
    while cursor < len(block):
        if state.phase == 'sealed':
            raise WireError(state.offset, 'bytes after seal')

        if state.phase == 'header':
            newline = block.find(b'\n', cursor)
            end = len(block) if newline == -1 else newline + 1
            if len(state.pending) + end - cursor > MAX_LINE:
                raise WireError(state.line_start, 'line exceeds framing limit')
            state.pending += block[cursor:end]
            state.offset += end - cursor
            cursor = end
            if newline != -1:
                complete_header_line(state, state.pending)
                state.pending = b''
                state.line_start = state.offset
            continue

        if state.c_stage == 'body':
            take = min(state.c_left, len(block) - cursor)
            state.c_body += block[cursor:cursor + take]
            state.offset += take
            state.c_left -= take
            cursor += take
            if state.c_left == 0:
                state.c_stage = 'tail'
            continue

        if state.c_stage == 'tail':
            # Exactly one locating LF must sit at c_start + c_len.
            marker = state.c_start + state.c_len
            byte = block[cursor]
            state.offset += 1
            cursor += 1
            if byte != 0x0A:
                raise WireError(marker, 'C record locating line feed is missing')
            finalize_c(state, parsed)
            continue

        # Ordinary LF-framed outer line (P, C header, or Z).
        newline = block.find(b'\n', cursor)
        end = len(block) if newline == -1 else newline + 1
        if len(state.pending) + end - cursor > MAX_LINE:
            raise WireError(state.line_start, 'line exceeds framing limit')
        state.pending += block[cursor:end]
        state.offset += end - cursor
        cursor = end
        if newline != -1:
            complete_record_line(state, state.pending, parsed)
            state.pending = b''
            state.line_start = state.offset
    return parsed

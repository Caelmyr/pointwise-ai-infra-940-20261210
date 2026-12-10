"""Incremental plain KP1 decoder with precise source positions."""
import re
from dataclasses import replace

from .contracts import MAGIC, MAX_LINE, MAX_RECORDS, PAGE_SIZE, SLOT_COUNT, PageRecord, Parsed

_PAGE = re.compile(rb'P (0|[1-9][0-9]?) ([0-9a-f]+)\n')
_SEAL = re.compile(rb'Z (0|[1-9][0-9]{0,5})\n')


class WireError(ValueError):
    def __init__(self, offset, reason):
        super().__init__(f'byte {offset}: {reason}')
        self.offset = offset
        self.reason = reason


def complete_line(state, line, pages):
    start = state.line_start
    if state.phase == 'header':
        if line != MAGIC:
            raise WireError(start, 'expected KP1 header')
        state.phase = 'records'
        return

    seal = _SEAL.fullmatch(line)
    if seal:
        if int(seal[1]) != state.count:
            raise WireError(start, 'seal count differs from page record count')
        state.phase = 'sealed'
        return

    page = _PAGE.fullmatch(line)
    if page is None:
        raise WireError(start, 'unrecognized KP1 record')
    slot, value = int(page[1]), page[2]
    if slot >= SLOT_COUNT or len(value) != 2 * PAGE_SIZE:
        raise WireError(start, 'page does not fit the cache layout')
    if state.count == MAX_RECORDS:
        raise WireError(start, 'page record limit exceeded')
    pages.append(PageRecord(slot, value.decode('ascii'), start, state.offset))
    state.count += 1


def decode(checkpoint, block):
    state = replace(checkpoint)
    parsed = Parsed(state)
    cursor = 0
    while cursor < len(block):
        if state.phase == 'sealed':
            raise WireError(state.offset, 'bytes after seal')
        newline = block.find(b'\n', cursor)
        end = len(block) if newline == -1 else newline + 1
        if len(state.pending) + end - cursor > MAX_LINE:
            raise WireError(state.line_start, 'line exceeds framing limit')
        state.pending += block[cursor:end]
        state.offset += end - cursor
        cursor = end
        if newline != -1:
            complete_line(state, state.pending, parsed.pages)
            state.pending = b''
            state.line_start = state.offset
    return parsed

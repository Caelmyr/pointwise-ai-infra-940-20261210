"""Decode a fragment or inspect sealed stream metadata."""
from .contracts import Checkpoint, PAGE_SIZE, SLOT_COUNT
from .decoder import WireError, decode


def initial_checkpoint():
    return Checkpoint().dump()


def feed_full(checkpoint, block):
    """Decode one fragment and return ``(checkpoint_dict, Parsed)``."""
    if not isinstance(block, bytes):
        raise ValueError('upload fragments must be bytes')
    parsed = decode(Checkpoint.load(checkpoint), block)
    return parsed.checkpoint.dump(), parsed


def feed(checkpoint, block):
    """Backwards-compatible feed returning ``(checkpoint_dict, P records)``."""
    new_checkpoint, parsed = feed_full(checkpoint, block)
    return new_checkpoint, parsed.pages


def inspect(checkpoint):
    state = Checkpoint.load(checkpoint)
    return {
        'offset': state.offset,
        'phase': state.phase,
        'record_count': state.count,
        'pending_bytes': len(state.pending),
        'line_start': state.line_start,
    }


def require_sealed(checkpoint):
    state = Checkpoint.load(checkpoint)
    if state.phase != 'sealed':
        raise WireError(state.line_start, 'stream is missing its seal')
    return state.count


def encode(pages):
    lines = [b'KP1\n']
    for slot, value in pages:
        lines.append(f'P {slot} {value}\n'.encode('ascii'))
    lines.append(f'Z {len(lines) - 1}\n'.encode('ascii'))
    tape = b''.join(lines)
    state, _ = feed(initial_checkpoint(), tape)
    require_sealed(state)
    return tape


def layout():
    return {'page_size': PAGE_SIZE, 'slot_count': SLOT_COUNT}


def scan_blocks(blocks):
    """Measure a tape in one pass without accumulating its page records."""
    from hashlib import sha256
    from struct import pack

    checkpoint = initial_checkpoint()
    sources = sha256()
    slots = set()
    c_members = 0
    quarantined = 0
    largest_pending = 0
    for block in blocks:
        checkpoint, parsed = feed_full(checkpoint, block)
        largest_pending = max(largest_pending, len(checkpoint['pending']) // 2)
        for record in parsed.pages:
            slots.add(record.slot)
            sources.update(pack('>BII', record.slot, record.start, record.end))
            sources.update(bytes.fromhex(record.value))
        for piece in parsed.slices:
            slots.add(piece.slot)
            sources.update(pack('>BII', piece.slot, piece.start, piece.end))
            sources.update(bytes.fromhex(piece.value))
        c_members += len({piece.start for piece in parsed.slices})
        quarantined += len(parsed.quarantine)
    count = require_sealed(checkpoint)
    return {'records': count, 'bytes': checkpoint['offset'], 'slots': sorted(slots),
            'record_digest': sources.hexdigest(), 'max_pending': largest_pending,
            'c_members': c_members, 'quarantined': quarantined}


def inspect_file(file, width):
    if not isinstance(width, int) or not 1 <= width <= 16384:
        raise ValueError('chunk width must be within 1..16384')
    return scan_blocks(iter(lambda: file.read(width), b''))

"""Upload constraints and persistent reply records."""
from dataclasses import dataclass

MAX_CHUNK = 16 * 1024
MAX_UPLOAD = 3 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class Upload:
    name: str
    model: str
    checkpoint: dict


@dataclass(frozen=True, slots=True)
class Fragment:
    offset: int
    size: int
    digest: str


def block_offset(value):
    if type(value) is not int or not 0 <= value <= MAX_UPLOAD:
        raise ValueError('offset must be a nonnegative upload byte position')
    return value


def fragment(offset, block, digest):
    block_offset(offset)
    if not 1 <= len(block) <= MAX_CHUNK:
        raise ValueError(f'fragment must have 1 to {MAX_CHUNK} bytes')
    if offset + len(block) > MAX_UPLOAD:
        raise ValueError('upload size limit exceeded')
    return Fragment(offset, len(block), digest)

"""Transfer modes and validated cache page layouts."""
import re
from dataclasses import dataclass

from ..wire.contracts import PAGE_SIZE, SLOT_COUNT

MODES = ('image', 'overlay')
_PAGE = re.compile(rf'[0-9a-f]{{{2 * PAGE_SIZE}}}\Z')
_SLOT = re.compile(r'0|[1-9][0-9]?')


@dataclass(frozen=True, slots=True)
class Bundle:
    name: str
    model: str
    mode: str
    pages: dict[str, str]
    source: dict | None
    digest: str

    def describe(self):
        return {
            'bundle': self.name,
            'model': self.model,
            'mode': self.mode,
            'pages': self.pages,
            'source': self.source,
            'digest': self.digest,
            'page_count': len(self.pages),
            'payload_bytes': len(self.pages) * PAGE_SIZE,
        }


def slot_number(slot):
    if isinstance(slot, str) and _SLOT.fullmatch(slot):
        slot = int(slot)
    if type(slot) is not int or not 0 <= slot < SLOT_COUNT:
        raise ValueError('slot does not fit the model layout')
    return slot


def page_map(pages):
    if not isinstance(pages, dict):
        raise ValueError('pages must be an object indexed by slot')
    accepted = {}
    for key, value in pages.items():
        slot = str(slot_number(key))
        if slot in accepted:
            raise ValueError('duplicate cache slot')
        if not isinstance(value, str) or _PAGE.fullmatch(value) is None:
            raise ValueError('page must contain exactly eight bytes of lowercase hex')
        accepted[slot] = value
    return accepted


def transfer_mode(mode):
    if mode not in MODES:
        raise ValueError('mode must be image or overlay')
    return mode

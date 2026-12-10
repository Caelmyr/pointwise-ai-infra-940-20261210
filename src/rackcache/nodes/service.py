"""Mutate a node's actual resident cache and read its revisions."""
from ..bundles.service import page_map, slot_number
from . import inventory
from .contracts import profile_name

SCHEMA = inventory.SCHEMA


def lookup(db, node):
    found = inventory.find(db, node)
    if found is None:
        raise ValueError(f'unknown node {node}')
    return found


def register(db, node, model, profile, pages=None):
    profile_name(profile)
    pages = {} if pages is None else page_map(pages)
    current = inventory.find(db, node)
    if current is not None:
        raise ValueError(f'node {node} already registered')
    inventory.seed(db, node, model, profile, pages)
    return lookup(db, node).describe()


def show(db, node):
    return lookup(db, node).describe()


def evict(db, node, slot):
    current = lookup(db, node)
    slot = slot_number(slot)
    pages = current.pages.copy()
    evicted = pages.pop(str(slot), None)
    revision = current.revision
    if evicted is not None:
        revision = inventory.write_pages(db, current, pages)
        inventory.note(db, node, revision, 'evict', {'slot': slot})
    return {'node': node, 'slot': slot, 'evicted': evicted is not None, 'revision': revision}


def apply(db, current, pages, ticket, bundle, changes):
    revision = inventory.write_pages(db, current, pages)
    inventory.note(db, current.name, revision, 'install', {'ticket': ticket, 'bundle': bundle, **changes})
    return revision


def restore_page(db, current, slot, value, ticket, request):
    """Write one receipt-backed page without touching any other resident page."""
    pages = current.pages.copy()
    pages[str(slot)] = value
    revision = inventory.write_pages(db, current, pages)
    inventory.note(db, current.name, revision, 'repair',
                   {'ticket': ticket, 'request': request, 'slot': slot, 'value': value})
    return revision


def history(db, node, since=0, limit=100):
    current = lookup(db, node)
    if type(since) is not int or since < 0:
        raise ValueError('since must be a nonnegative revision')
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError('limit must be within 1..100')
    records = inventory.changes(db, node, since, limit)
    return {
        'node': node,
        'revision': current.revision,
        'changes': records,
        'next': records[-1]['revision'] + 1 if records else since,
    }


def status_set(db, node, slots):
    """Check cache residency at one node revision without running a probe."""
    current = lookup(db, node)
    numbers = normalize_slots(slots)
    return {
        'node': node,
        'model': current.model,
        'revision': current.revision,
        'resident': [slot for slot in numbers if str(slot) in current.pages],
        'absent': [slot for slot in numbers if str(slot) not in current.pages],
    }


def normalize_slots(slots):
    if not isinstance(slots, list) or not 1 <= len(slots) <= 16:
        raise ValueError('expected a nonempty slot list')
    numbers = [slot_number(slot) for slot in slots]
    if len(numbers) != len(set(numbers)):
        raise ValueError('duplicate cache slot')
    return numbers


def evict_many(db, node, slots, revision=None):
    """Remove a set of slots at a known revision in one transaction."""
    current = lookup(db, node)
    if revision is not None:
        if type(revision) is not int or revision < 0:
            raise ValueError('revision must be a nonnegative integer')
        if revision != current.revision:
            raise ValueError('eviction was prepared for a different node revision')
    numbers = normalize_slots(slots)
    removed = sorted(slot for slot in numbers if str(slot) in current.pages)
    after = current.revision
    if removed:
        pages = {slot: value for slot, value in current.pages.items() if int(slot) not in removed}
        after = inventory.write_pages(db, current, pages)
        inventory.note(db, node, after, 'evict-many', {'slots': removed})
    return {'node': node, 'evicted': removed, 'revision': after}

"""Install eligible manifests and issue idempotent transfer receipts."""
import re

from ..bundles import service as bundles
from ..nodes import service as nodes
from . import repairs, receipts
from .contracts import Receipt, Request, eligibility

SCHEMA = receipts.SCHEMA + '\n' + repairs.SCHEMA

_REQUEST = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,63}\Z')


def _request_id(value):
    if not isinstance(value, str) or _REQUEST.fullmatch(value) is None:
        raise ValueError('repair request must be a short ASCII identifier')
    return value


def compatibility(db, bundle, node):
    artifact = bundles.load(db, bundle)
    target = nodes.lookup(db, node)
    reason = eligibility(target, artifact)
    reply = {
        'bundle': bundle,
        'node': node,
        'revision': target.revision,
        'eligible': reason is None,
    }
    if reason is not None:
        return {**reply, 'reason': reason}
    _, effects = bundles.projected_pages(artifact, target.pages)
    return {**reply, 'effects': effects}


def install(db, ticket, bundle, node):
    request = Request(ticket, bundle, node)
    prior = receipts.find(db, ticket)
    if prior is not None:
        if not request.matches(prior):
            raise ValueError('ticket already bound to another install')
        return prior

    artifact = bundles.load(db, bundle)
    target = nodes.lookup(db, node)
    reason = eligibility(target, artifact)
    if reason is not None:
        raise ValueError(reason)
    pages, effects = bundles.projected_pages(artifact, target.pages)
    revision = nodes.apply(db, target, pages, ticket, bundle, effects)
    receipt = Receipt(
        request=request,
        model=target.model,
        profile=target.profile,
        mode=artifact.mode,
        digest=artifact.digest,
        before=target.revision,
        after=revision,
        effects=effects,
    )
    receipts.save(db, receipt)
    return receipt.describe()


def view(db, ticket):
    result = receipts.find(db, ticket)
    if result is None:
        raise ValueError(f'unknown install ticket {ticket}')
    return result


def history(db, node, after=0, limit=20):
    target = nodes.lookup(db, node)
    if type(after) is not int or after < 0:
        raise ValueError('after must be a nonnegative revision')
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError('limit must be within 1..100')
    records = receipts.records(db, node, after, limit)
    return {
        'node': node,
        'receipts': records,
        'revision': target.revision,
        'cursor': records[-1]['after'] if records else after,
    }


def check(db, ticket):
    """Inspect current residency against the pages written by an old receipt."""
    receipt = view(db, ticket)
    target = nodes.lookup(db, receipt['node'])
    artifact = bundles.load(db, receipt['bundle'])
    if artifact.digest != receipt['digest']:
        raise ValueError('installed manifest differs from its receipt')
    matching, missing, changed = [], [], []
    for number in receipt['installed']:
        slot = str(number)
        if slot not in target.pages:
            missing.append(number)
        elif target.pages[slot] == artifact.pages[slot]:
            matching.append(number)
        else:
            changed.append(number)
    return {
        'ticket': ticket,
        'node': target.name,
        'installed_revision': receipt['after'],
        'current_revision': target.revision,
        'matching': matching,
        'missing': missing,
        'changed': changed,
        'intact': not (missing or changed),
    }


def trace_bundle(db, node, bundle):
    target = nodes.lookup(db, node)
    artifact = bundles.load(db, bundle)
    return {
        'node': node,
        'bundle': bundle,
        'digest': artifact.digest,
        'revision': target.revision,
        'receipts': receipts.for_bundle(db, node, bundle),
    }


def repair(db, request, ticket, slot, node=None):
    """Restore one missing page using the exact bytes an install wrote.

    The repair is bound to the install receipt's own node and to slots listed
    in that receipt's ``installed`` set (the pages the artifact actually
    carried).  A slot that is still resident is never overwritten, and a page
    the receipt did not write (for example an overlay-retained warm page) is
    never touched.  The ``request`` id makes a repeated submission return the
    same durable result without a second rack revision.
    """
    request_id = _request_id(request)
    prior = repairs.find(db, request_id)
    if prior is not None:
        if (prior['ticket'], prior['slot'], prior['node']) != (ticket, slot, node or prior['node']):
            raise ValueError('repair request already bound to different arguments')
        return prior

    receipt = view(db, ticket)
    target = nodes.lookup(db, receipt['node'])
    if node is not None and node != receipt['node']:
        raise ValueError(
            f'receipt {ticket} is bound to node {receipt["node"]}; repair cannot rebind to {node}'
        )
    slot_number = nodes.slot_number(slot)
    if slot_number not in receipt['installed']:
        raise ValueError(
            f'slot {slot_number} was not written by receipt {ticket}; repair refuses pages outside the install'
        )
    artifact = bundles.load(db, receipt['bundle'])
    if artifact.digest != receipt['digest']:
        raise ValueError('installed manifest differs from its receipt')
    value = artifact.pages[str(slot_number)]
    if str(slot_number) in target.pages:
        raise ValueError(f'slot {slot_number} is still resident; repair does not overwrite live pages')

    before_revision = target.revision
    revision = nodes.restore_page(db, target, slot_number, value, ticket, request_id)
    record = {
        'request': request_id,
        'ticket': ticket,
        'node': target.name,
        'slot': slot_number,
        'value': value,
        'bundle': receipt['bundle'],
        'digest': receipt['digest'],
        'before_revision': before_revision,
        'revision': revision,
        'applied': True,
    }
    repairs.save(db, record)
    return record


def repair_view(db, request):
    result = repairs.find(db, _request_id(request))
    if result is None:
        raise ValueError(f'unknown repair request {request}')
    return result


def repair_history(db, ticket=None, node=None, limit=20):
    if ticket is not None:
        view(db, ticket)
    if node is not None:
        nodes.lookup(db, node)
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError('limit must be within 1..100')
    return {'repairs': repairs.records(db, ticket=ticket, node=node, limit=limit)}

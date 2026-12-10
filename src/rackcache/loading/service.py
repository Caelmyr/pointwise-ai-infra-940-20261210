"""Install eligible manifests and issue idempotent transfer receipts."""
from ..bundles import service as bundles
from ..nodes import service as nodes
from . import receipts
from .contracts import Receipt, Request, eligibility

SCHEMA = receipts.SCHEMA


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

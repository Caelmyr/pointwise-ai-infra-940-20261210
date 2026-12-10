"""Install requests, eligibility, and node revision receipts."""
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Request:
    ticket: str
    bundle: str
    node: str

    def matches(self, receipt):
        return self.bundle == receipt['bundle'] and self.node == receipt['node']


@dataclass(frozen=True, slots=True)
class Receipt:
    request: Request
    model: str
    profile: str
    mode: str
    digest: str
    before: int
    after: int
    effects: dict

    def describe(self):
        return {
            'ticket': self.request.ticket,
            'bundle': self.request.bundle,
            'node': self.request.node,
            'model': self.model,
            'profile': self.profile,
            'mode': self.mode,
            'digest': self.digest,
            'before': self.before,
            'after': self.after,
            **self.effects,
        }


def eligibility(node, bundle):
    if node.model != bundle.model:
        return 'bundle is for a different model'
    if not node.supports(bundle.mode):
        return f'{node.profile} node does not support {bundle.mode} bundles'
    return None

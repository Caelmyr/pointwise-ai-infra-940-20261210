"""Registered hardware profile and current page inventory."""
from dataclasses import dataclass

PROFILES = {'legacy': ('image',), 'modern': ('image', 'overlay')}


@dataclass(frozen=True, slots=True)
class RackNode:
    name: str
    model: str
    profile: str
    revision: int
    pages: dict[str, str]

    def supports(self, mode):
        return mode in PROFILES[self.profile]

    def capabilities(self):
        return list(PROFILES[self.profile])

    def describe(self):
        return {
            'node': self.name,
            'model': self.model,
            'profile': self.profile,
            'revision': self.revision,
            'pages': self.pages,
            'accepts': self.capabilities(),
            'resident_pages': len(self.pages),
        }


def profile_name(profile):
    if not isinstance(profile, str) or profile not in PROFILES:
        raise ValueError('profile must be legacy or modern')
    return profile

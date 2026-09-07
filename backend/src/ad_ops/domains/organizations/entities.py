from dataclasses import dataclass
from uuid import UUID


@dataclass(frozen=True, slots=True)
class Organization:
    id: UUID
    slug: str
    name: str
    timezone: str

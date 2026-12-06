from collections.abc import Iterator
from dataclasses import dataclass
from typing import Protocol


@dataclass
class RawItem:
    external_id: str
    payload: dict


class Source(Protocol):
    """Adding a data source means writing one class with this shape."""

    name: str

    def fetch(self) -> Iterator[RawItem]: ...

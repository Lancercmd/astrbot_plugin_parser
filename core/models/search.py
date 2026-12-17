"""Models shared by optional platform search capabilities."""

from dataclasses import asdict, dataclass, field


@dataclass(frozen=True, slots=True)
class SearchResult:
    """A normalized item returned by a parser's search implementation."""

    platform: str
    item_id: str
    title: str
    url: str
    subtitle: str = ""
    thumbnail: str = ""
    author: str = ""
    duration: str = ""
    play_count: int = 0
    thumbnail_via_server: bool = field(default=False, kw_only=True)

    def to_dict(self) -> dict[str, str | int]:
        """Return a JSON-serializable representation of the search result."""
        payload = asdict(self)
        del payload["thumbnail_via_server"]
        return payload


@dataclass(frozen=True, slots=True)
class SearchBatch:
    """Describe the platform batch returned by a fallback search."""

    results: list[SearchResult] = field(default_factory=list)
    platform: str = ""
    attempted_platforms: list[str] = field(default_factory=list)

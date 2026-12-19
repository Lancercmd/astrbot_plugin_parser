"""Define the novel preview metadata."""

from dataclasses import dataclass, replace


@dataclass(frozen=True)
class NovelMetadata:
    title: str = ""
    author: str = ""
    description: str = ""
    cover_url: str = ""
    avatar_url: str = ""
    status: str = ""
    categories: tuple[str, ...] = ()
    word_count: int | None = None
    chapter_count: int | None = None
    updated_at: int | None = None
    first_chapter_id: str = ""
    latest_chapter_id: str = ""
    latest_chapter_title: str = ""

    def with_fallback(self, fallback: "NovelMetadata") -> "NovelMetadata":
        return replace(
            self,
            title=self.title or fallback.title,
            author=self.author or fallback.author,
            description=self.description or fallback.description,
            cover_url=self.cover_url or fallback.cover_url,
        )

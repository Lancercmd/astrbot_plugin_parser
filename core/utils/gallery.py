"""Expand gallery entries for downstream consumers."""

from collections.abc import Iterable, Iterator

from ..models.content import Content, GalleryContent


def iter_content_items(contents: Iterable[Content]) -> Iterator[Content]:
    """Flatten galleries in place without changing the original content objects.

    Args:
        contents: Ordered post contents, including any galleries.

    Yields:
        Original content in reading order.
    """
    for content in contents:
        if isinstance(content, GalleryContent):
            yield from content.items
        else:
            yield content

"""Format numbered search candidates for chat."""

import asyncio
import math
from collections.abc import Mapping
from pathlib import Path

import blitz_py

from astrbot.api import logger

from ..config import PluginConfig
from ..models import MediaSource, Post
from ..utils.time import format_duration
from .images import read_image
from .theme import load_theme


class SearchCandidateRenderer:
    """Render search results in their original, numbered selection order."""

    MAX_THUMBNAIL_DIMENSION = 1024

    def __init__(self, config: PluginConfig) -> None:
        self.cfg = config
        self._font: bytes | None = None

    async def render(
        self,
        candidates: Mapping[int, Post],
        *,
        thumbnails: Mapping[MediaSource, Path],
        show_platform: bool = False,
    ) -> bytes:
        """Render a numbered grid from display fields and local thumbnails.

        Args:
            candidates: Candidate posts keyed by their displayed number.
            thumbnails: Local files by cover source.
            show_platform: Include the source platform in the card label.

        Returns:
            A JPEG containing the numbered thumbnail cards.

        Raises:
            ValueError: There are no candidates to render.
        """
        if not candidates:
            raise ValueError("Search results are empty")

        return await asyncio.to_thread(
            self._render_grid, candidates, thumbnails, show_platform
        )

    @staticmethod
    def render_text(
        candidates: Mapping[int, Post], *, show_platform: bool = False
    ) -> str:
        """Format a numbered list when the candidate image cannot be sent.

        Args:
            candidates: Candidate posts keyed by their displayed number.
            show_platform: Include the source platform in the candidate details.

        Returns:
            The numbered list as plain text.
        """
        lines = ["搜索结果"]
        for number, candidate in candidates.items():
            count = candidate.view_count or 0
            details = " · ".join(
                part
                for part in (
                    candidate.platform.display_name if show_platform else "",
                    candidate.author.name if candidate.author else "",
                    candidate.summary,
                    format_duration(candidate.duration),
                    f"{count:,} 次播放" if count > 0 else "",
                )
                if part
            )
            line = f"{number}. {candidate.title}"
            lines.append(f"{line}\n   {details}" if details else line)
        return "\n".join(lines)

    def _render_grid(
        self,
        candidates: Mapping[int, Post],
        thumbnails: Mapping[MediaSource, Path],
        show_platform: bool,
    ) -> bytes:
        template, css = load_theme(self.cfg.resource_dir, "search")
        if self._font is None:
            self._font = self.cfg.font_path.read_bytes()
        resources: dict[str, bytes] = {}
        cards = []
        for number, candidate in candidates.items():
            key = ""
            if (
                candidate.cover
                and (path := thumbnails.get(candidate.cover.source)) is not None
            ):
                try:
                    size = self.MAX_THUMBNAIL_DIMENSION
                    image = read_image(path, (size, size))
                    key = f"cover-{number}.png"
                    resources[key] = image.data
                except (OSError, ValueError) as exc:
                    logger.debug(f"Failed to decode search thumbnail: {exc}")
            count = max(0, candidate.view_count or 0)
            author = " · ".join(
                part
                for part in (
                    candidate.platform.display_name if show_platform else "",
                    candidate.author.name if candidate.author else "",
                )
                if part
            )
            plays = (
                f"{count / 10000:.1f}万"
                if count >= 10000
                else (f"{count / 1000:.1f}k" if count >= 1000 else str(count or ""))
            )
            cards.append(
                {
                    "number": number,
                    "title": candidate.title,
                    "subtitle": candidate.summary,
                    "author": author,
                    "cover": key,
                    "plays": plays,
                    "duration": format_duration(candidate.duration),
                }
            )
        document = template.render(cards=cards)
        options = {
            "fonts": [self._font],
            "default_font_family": "HYSongYunLangHeiW",
            "resources": resources,
            "css": css,
        }
        # The grid sizes to its contents, independently of the measuring viewport.
        layout = blitz_py.Template(document, width=1, height=1, **options)
        _, _, grid_width, grid_height = layout.get_box("search-grid")
        del layout
        width = math.ceil(grid_width)
        height = math.ceil(grid_height)
        return blitz_py.render_jpeg(
            document,
            width=width,
            height=height,
            scale=min(
                1, 16384 / max(width, height), math.sqrt(64_000_000 / (width * height))
            ),
            quality=78,
            **options,
        )

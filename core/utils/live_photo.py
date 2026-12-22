"""Build individual live photos and combined videos from their clips."""

from asyncio import TaskGroup
from collections.abc import Sequence
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING
from uuid import uuid4

from ..models import ImageContent, LivePhotoContent, MediaSource, VideoContent
from .transcode import concatenate_clips, write_mp4_with_aac_lc

if TYPE_CHECKING:
    from ..downloaders import AiohttpDownloader


def live_photo(
    downloader: "AiohttpDownloader",
    url: str,
    preview: ImageContent | None,
    *,
    headers: dict[str, str] | None = None,
    backup_urls: tuple[str, ...] = (),
    duration: float = 0.0,
) -> LivePhotoContent:
    """Build a deferred live photo with a playable clip and optional still.

    Args:
        downloader: The platform's media downloader.
        url: Primary clip URL.
        preview: Still image paired with the clip.
        headers: Optional media request headers.
        backup_urls: Alternate clip URLs in preference order.
        duration: Clip duration in seconds, or zero when unknown.

    Returns:
        Paired dynamic media. QuickTime clips are converted on demand.
    """
    source = downloader.download(
        url, default_suffix=".mp4", headers=headers, backup_urls=backup_urls
    )

    async def load_clip() -> Path:
        path = await source.get_path()
        if path.suffix.lower() != ".mov":
            return path
        output = path.with_name(f"{path.stem}-live.mp4")
        if not output.is_file():
            partial = output.with_name(f".{uuid4().hex}.part.mp4")
            try:
                streams = ("0:v:0", "0:a:0?")
                try:
                    await write_mp4_with_aac_lc(
                        path, partial, stream_maps=streams, encode_h264=True
                    )
                except RuntimeError:
                    # Some FFmpeg builds can remux but do not provide libx264.
                    await write_mp4_with_aac_lc(path, partial, stream_maps=streams)
                if not output.is_file():
                    partial.replace(output)
            finally:
                partial.unlink(missing_ok=True)
        return output

    return LivePhotoContent(
        MediaSource.from_url(url, load_clip), preview=preview, duration=duration
    )


def combine_live_photos(
    sources: Sequence[MediaSource],
    *,
    cache_dir: Path,
    cover: ImageContent | None = None,
    background_audio: MediaSource | None = None,
    background_start: float = 0,
) -> VideoContent:
    """Prepare a video from ordered live photo clips and an optional soundtrack.

    Args:
        sources: Deferred sources for the original clips.
        cache_dir: Directory for the combined video and temporary files.
        cover: Optional preview image.
        background_audio: Optional soundtrack to mix with the clips' original audio.
        background_start: Offset into the soundtrack in seconds.

    Returns:
        A deferred video. A loading or encoding error allows callers to use the clips.

    Raises:
        ValueError: No clips were provided.
    """
    if not sources:
        raise ValueError("At least one clip is required")
    clips = tuple(sources)
    preview = cover.source if cover is not None else None
    if len(clips) == 1 and background_audio is None:
        return VideoContent(clips[0], cover=preview)
    clip_keys = tuple(source.url or source.path for source in clips)
    audio_key = (
        (background_audio.url or background_audio.path)
        if background_audio is not None
        else None
    )
    cache_key = uuid4().hex
    if all(clip_keys) and (background_audio is None or audio_key):
        cache_key = sha256(
            repr((clip_keys, audio_key, background_start)).encode()
        ).hexdigest()
    output = cache_dir / f"live-{cache_key}.mp4"

    async def load_combined() -> Path:
        if output.is_file():
            return output
        async with TaskGroup() as tasks:
            videos = [tasks.create_task(clip.get_path()) for clip in clips]
            music = (
                tasks.create_task(background_audio.get_path())
                if background_audio is not None
                else None
            )
        with TemporaryDirectory(dir=cache_dir) as directory:
            joined = videos[0].result()
            if len(videos) > 1:
                joined = Path(directory) / "joined.mp4"
                await concatenate_clips([video.result() for video in videos], joined)
            finished = joined
            if music is not None:
                finished = Path(directory) / "mixed.mp4"
                await write_mp4_with_aac_lc(
                    joined,
                    finished,
                    background_audio=music.result(),
                    background_start=background_start,
                )
            if not output.is_file():
                finished.replace(output)
        return output

    return VideoContent(MediaSource(load_combined), cover=preview)

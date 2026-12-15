"""Test shared-file audio conversion safety under concurrent sends."""

import asyncio
from pathlib import Path

import pytest

from data.plugins.astrbot_plugin_parser.core.utils import transcode as transcode_mod


@pytest.mark.asyncio
async def test_concurrent_conversions_share_one_output_and_keep_source(
    tmp_path: Path, monkeypatch
):
    source = tmp_path / "clip.mp4"
    source.write_bytes(b"source")
    conversions = 0

    async def fake_probe(path: Path) -> str | None:
        return "he-aac"

    async def fake_write(src: Path, out: Path) -> None:
        nonlocal conversions
        conversions += 1
        await asyncio.sleep(0.05)
        out.write_bytes(b"transcoded")

    monkeypatch.setattr(transcode_mod, "_probe_audio_profile", fake_probe)
    monkeypatch.setattr(transcode_mod, "write_mp4_with_aac_lc", fake_write)

    results = await asyncio.gather(
        *(transcode_mod.transcode_video_audio_to_lc(source) for _ in range(5))
    )

    out = tmp_path / "clip_lc.mp4"
    assert all(result == out for result in results)
    assert conversions == 1
    assert source.is_file()
    assert out.read_bytes() == b"transcoded"


@pytest.mark.asyncio
async def test_converted_output_is_reused_for_later_sends(
    tmp_path: Path, monkeypatch
):
    source = tmp_path / "clip.mp4"
    source.write_bytes(b"source")
    conversions = 0

    async def fake_probe(path: Path) -> str | None:
        return "he-aac"

    async def fake_write(src: Path, out: Path) -> None:
        nonlocal conversions
        conversions += 1
        out.write_bytes(b"transcoded")

    monkeypatch.setattr(transcode_mod, "_probe_audio_profile", fake_probe)
    monkeypatch.setattr(transcode_mod, "write_mp4_with_aac_lc", fake_write)

    first = await transcode_mod.transcode_video_audio_to_lc(source)
    second = await transcode_mod.transcode_video_audio_to_lc(source)
    assert first == second == tmp_path / "clip_lc.mp4"
    assert conversions == 1
    assert source.is_file()


@pytest.mark.asyncio
async def test_lc_audio_returns_original_without_conversion(
    tmp_path: Path, monkeypatch
):
    source = tmp_path / "clip.mp4"
    source.write_bytes(b"source")

    async def fake_probe(path: Path) -> str | None:
        return "lc"

    async def fail_write(src: Path, out: Path) -> None:  # pragma: no cover
        raise AssertionError("conversion must be skipped")

    monkeypatch.setattr(transcode_mod, "_probe_audio_profile", fake_probe)
    monkeypatch.setattr(transcode_mod, "write_mp4_with_aac_lc", fail_write)

    assert await transcode_mod.transcode_video_audio_to_lc(source) == source
    assert source.is_file()
    assert not (tmp_path / "clip_lc.mp4").exists()

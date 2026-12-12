"""Inspect a storage-issued URL or local media path without logging signed URLs."""

import asyncio
import json
from dataclasses import dataclass
from urllib.parse import urlsplit


@dataclass(frozen=True)
class AudioProbe:
    audio_streams: int
    video_streams: int
    codec: str | None
    duration_ms: int
    format_name: str


class InvalidAudio(ValueError):
    """The file could not be measured."""


async def _run(*args: str) -> bytes:
    process = await asyncio.create_subprocess_exec(
        *args,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        output, _ = await process.communicate()
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()
    if process.returncode:
        raise InvalidAudio
    return output


async def probe_audio(source: str) -> AudioProbe:
    """Measure stored media, including streaming WebM without a duration header."""
    protocols = (
        "https,http,tcp,tls" if urlsplit(source).scheme in ("http", "https") else "file"
    )
    options = (
        "-v",
        "error",
        "-protocol_whitelist",
        protocols,
        "-format_whitelist",
        "matroska,webm,ogg,mov,mp4,m4a,3gp,3g2,mj2,aac,mp3,wav,flac",
        "-i",
        source,
    )
    async with asyncio.timeout(15):
        raw = await _run(
            "ffprobe",
            "-show_entries",
            "stream=codec_type,codec_name:format=duration,format_name",
            "-of",
            "json",
            *options,
        )
        try:
            data = json.loads(raw)
            audio = [s for s in data["streams"] if s["codec_type"] == "audio"]
            videos = sum(s["codec_type"] == "video" for s in data["streams"])
            fmt = data["format"]
            if "duration" in fmt:
                duration = round(float(fmt["duration"]) * 1000)
            else:
                # MediaRecorder emits unseekable WebM. Read packet timestamps
                # without decoding or buffering the recording in the API.
                progress = await _run(
                    "ffmpeg",
                    *options,
                    "-map",
                    "0:a:0",
                    "-c",
                    "copy",
                    "-progress",
                    "pipe:1",
                    "-f",
                    "null",
                    "-",
                )
                times = [
                    int(line.split(b"=")[1])
                    for line in progress.splitlines()
                    if line.startswith(b"out_time_us=")
                ]
                duration = round(max(times) / 1000)
            if duration <= 0:
                raise InvalidAudio
            return AudioProbe(
                len(audio),
                videos,
                audio[0].get("codec_name") if audio else None,
                duration,
                fmt["format_name"],
            )
        except (ValueError, KeyError, TypeError, OverflowError):  # fmt: skip
            raise InvalidAudio from None

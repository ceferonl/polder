"""Join the filmed segments of a video, burn in the AI label, add the subtitle track and write the files with it."""

from collections.abc import Mapping, Sequence
from datetime import date
from pathlib import Path

from player import player_page
from pydantic import BaseModel
from record_session import concat_list, media_duration, probe_argv, run_tool
from secret_guard import (
    MediaReport,
    SecretGuard,
    SecretLeakError,
    check_media_metadata,
    private_findings,
    raise_findings,
)
from subtitles import Narration, cue_table, place_cues, render_srt, render_vtt

LABEL_TEXT = "Gemaakt met AI"
LABEL_MARGIN_PIXELS = 24
# The last frame of a 25 fps video starts this long before the end.
LAST_FRAME_SECONDS = 0.04
ENCODE_TIMEOUT_SECONDS = 900
LIST_NAME = "segments.txt"
# The join of the segments, before the subtitle track is added.
JOINED_NAME = "joined.webm"
TABLE_NAME = "ondertitels.md"
REPORT_NAME = "rapport.txt"
FRAME_NAMES = ("begin.png", "midden.png", "einde.png")


class FilmSegment(BaseModel, frozen=True):
    """One filmed segment, its subtitle texts and the check that it showed."""

    path: Path
    seconds: float
    texts: tuple[str, ...]
    check: str


class FilmMeta(BaseModel, frozen=True):
    """Name, origin, maximum length and AI label image of one video."""

    name: str
    environment: str
    commit: str
    recorded_on: date
    limit_seconds: float
    label: Path


def label_page(svg: str) -> str:
    """Return the HTML page of the AI label.

    Args:
        svg: Content of the SVG icon.

    Returns:
        A page in which the element `#label` holds the icon and the text on an opaque light background.
    """
    return (
        '<!doctype html>\n<html lang="nl"><head><meta charset="utf-8"><title>label</title><style>\n'
        "body { margin: 0; }\n"
        "#label { display: inline-flex; align-items: center; gap: 12px; padding: 8px 16px 8px 8px;\n"
        "  background: #f5f5f5; color: #000; font: 700 24px/1 sans-serif; white-space: nowrap; }\n"
        "#label svg { display: block; width: 56px; height: 56px; }\n"
        "</style></head>\n"
        f'<body><div id="label"><span role="img" aria-label="AI">{svg}</span>{LABEL_TEXT}</div></body></html>\n'
    )


def labelled_concat_argv(list_file: Path, label: Path, output: Path) -> list[str]:
    """Return the `ffmpeg` call that joins the segments with the label top right, without audio and metadata."""
    return [
        "ffmpeg", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(list_file), "-i", str(label),
        "-filter_complex", f"overlay=main_w-overlay_w-{LABEL_MARGIN_PIXELS}:{LABEL_MARGIN_PIXELS}",
        "-c:v", "libvpx-vp9", "-crf", "32", "-b:v", "0", "-row-mt", "1", "-cpu-used", "4",
        "-an", "-map_metadata", "-1", "-fflags", "+bitexact", "-y", str(output),
    ]  # fmt: skip


def subtitled_argv(video: Path, vtt: Path, output: Path) -> list[str]:
    """Return the `ffmpeg` call that adds the Dutch subtitle track, on by default, without a second encode."""
    return [
        "ffmpeg", "-v", "error", "-i", str(video), "-i", str(vtt), "-map", "0:v", "-map", "1:s",
        "-c:v", "copy", "-c:s", "webvtt", "-metadata:s:s:0", "language=dut", "-disposition:s:0", "default",
        "-map_metadata", "-1", "-fflags", "+bitexact", "-y", str(output),
    ]  # fmt: skip


def frame_argv(video: Path, seconds: float, output: Path) -> list[str]:
    """Return the `ffmpeg` call that writes the frame at the given second as an image."""
    return ["ffmpeg", "-v", "error", "-ss", f"{seconds:.3f}", "-i", str(video), "-frames:v", "1", "-y", str(output)]


def _probe(video: Path) -> tuple[bytes, MediaReport]:
    output = run_tool(probe_argv(video), ENCODE_TIMEOUT_SECONDS)
    return output, MediaReport.model_validate_json(output)


def narrations(segments: Sequence[FilmSegment], limit_seconds: float) -> list[Narration]:
    """Measure the segment files, for `place_cues`.

    Args:
        segments: Filmed segments in video order.
        limit_seconds: Longest file that passes.

    Returns:
        The measured length and the subtitle texts of each segment.

    Raises:
        RuntimeError: ffprobe cannot read a file.
        ValueError: A file has no length.
        RecordingTooLongError: A file is longer than the limit.
    """
    return [
        Narration(seconds=media_duration(_probe(segment.path)[1], limit_seconds), texts=segment.texts)
        for segment in segments
    ]


def _report_text(meta: FilmMeta, seconds: float, video_name: str, segments: Sequence[FilmSegment]) -> str:
    lines = [
        f"omgeving: {meta.environment}",
        f"commit: {meta.commit}",
        f"opgenomen op: {meta.recorded_on.isoformat()}",
        f"duur: {seconds:.1f} seconden",
        f"bestand: {video_name}",
    ]
    lines.extend(f"segment {number}: {segment.check}" for number, segment in enumerate(segments, start=1))
    return "\n".join(lines) + "\n"


def _write_frames(video: Path, seconds: float, frames: Sequence[Path]) -> None:
    moments = (0.0, seconds / 2, seconds - LAST_FRAME_SECONDS)
    for frame, moment in zip(frames, moments, strict=True):
        run_tool(frame_argv(video, moment, frame), ENCODE_TIMEOUT_SECONDS)
        if not frame.is_file():
            msg = f"ffmpeg wrote no frame {frame.name} at {moment:.3f}s"
            raise RuntimeError(msg)


def _raise_on_leak(probe_output: bytes, video: Path, texts: Mapping[str, str], guard: SecretGuard) -> None:
    media = MediaReport.model_validate_json(probe_output)
    findings = [*check_media_metadata(media, guard), *guard.scan_bytes(probe_output, "ffprobe output")]
    findings.extend(guard.scan_bytes(video.read_bytes(), video.name))
    for place, text in texts.items():
        findings.extend([*guard.scan(text, place), *private_findings(text, place)])
    raise_findings(findings)


def finish_film(output_dir: Path, segments: Sequence[FilmSegment], meta: FilmMeta, guard: SecretGuard) -> Path:
    """Make the video, its subtitle file, its player page, three frames, the subtitle table and the report.

    The subtitle times follow the measured lengths of the segment files.
    Any error removes every file that this function wrote.
    A `SecretLeakError` also removes the segment files.

    Args:
        output_dir: Folder of the video.
        segments: Filmed segments in video order.
        meta: Name, origin, maximum length and AI label image of the video.
        guard: The guard that scans the video, the subtitles and the report.

    Returns:
        The video `<output_dir>/<name>.webm`, next to the player page `<name>.html`.

    Raises:
        SubtitleError: A subtitle breaks a limit or a segment is shorter than its subtitles.
        SecretLeakError: An output or the metadata holds a secret or an unknown tag, or the subtitles,
            the player page or the report hold private data.
        RecordingTooLongError: The video is longer than `meta.limit_seconds`.
        RuntimeError: An ffmpeg or ffprobe call failed, or wrote no frame.
    """
    video = output_dir / f"{meta.name}.webm"
    srt = output_dir / f"{meta.name}.srt"
    page, track = (output_dir / f"{meta.name}{suffix}" for suffix in (".html", ".vtt"))
    frames = [output_dir / name for name in FRAME_NAMES]
    names = (LIST_NAME, JOINED_NAME, TABLE_NAME, REPORT_NAME)
    list_file, joined, table, report = (output_dir / name for name in names)
    try:
        cues = place_cues(narrations(segments, meta.limit_seconds))
        list_file.write_text(concat_list([segment.path.absolute() for segment in segments]), encoding="utf-8")
        run_tool(labelled_concat_argv(list_file, meta.label, joined), ENCODE_TIMEOUT_SECONDS)
        list_file.unlink()
        vtt = render_vtt(cues)
        track.write_text(vtt, encoding="utf-8")
        run_tool(subtitled_argv(joined, track, video), ENCODE_TIMEOUT_SECONDS)
        joined.unlink()
        track.unlink()
        probe_output, media = _probe(video)
        seconds = media_duration(media, meta.limit_seconds)
        _write_frames(video, seconds, frames)
        srt.write_text(render_srt(cues), encoding="utf-8")
        page.write_text(player_page(video.name, vtt), encoding="utf-8")
        table.write_text(cue_table(cues), encoding="utf-8")
        report.write_text(_report_text(meta, seconds, video.name, segments), encoding="utf-8")
        texts = {path.name: path.read_text(encoding="utf-8") for path in (srt, page, report)}
        # The page holds the track as base64, so the scan also reads the text of the track.
        texts[f"subtitles of {page.name}"] = vtt
        _raise_on_leak(probe_output, video, texts, guard)
    except BaseException as error:
        written = [video, srt, page, track, *frames, list_file, joined, table, report]
        if isinstance(error, SecretLeakError):
            written.extend(segment.path for segment in segments)
        for path in written:
            path.unlink(missing_ok=True)
        raise
    return video

#!/usr/bin/env python
# coding=utf8

"""Parsers and serializers for SRT, WebVTT (.vtt), LRC (.lrc), ASS/SSA (.ass), and TXT."""

from datetime import timedelta
import os
import re
import srt
from srt_tools import text_utils

_RE_VTT_TS = re.compile(
    r"^\s*(?:(\d+):)?(\d{1,2}):(\d{2})[.,](\d{1,3})\s*-->\s*(?:(\d+):)?(\d{1,2}):(\d{2})[.,](\d{1,3})(.*)$"
)
_RE_VTT_INLINE_TAG = re.compile(r"</?(?:c(?:\.[^>\s]+)?|v(?:\s+[^>]*)?|lang(?:\s+[^>]*)?|ruby|rt|b|i|u)>|<\d{2}:\d{2}(?::\d{2})?\.\d{3}>")
_RE_VTT_CLEAN_TAG = re.compile(r"</?(?:c(?:\.[^>\s]+)?|v(?:\s+[^>]*)?|lang(?:\s+[^>]*)?)>|<\d{2}:\d{2}(?::\d{2})?\.\d{3}>")

_RE_LRC_TAG = re.compile(r"\[(?:(\d+):)?(\d{1,3}):(\d{2})(?:[.:](\d{1,3}))?\]")
_RE_LRC_META = re.compile(r"^\s*\[([a-zA-Z]+)\s*:\s*(.*?)\]\s*$")

_RE_ASS_TS = re.compile(r"^\s*(\d+):(\d{1,2}):(\d{2})[.:](\d{1,3})\s*$")


def _pad_ms(raw_ms):
    if not raw_ms:
        return 0
    if len(raw_ms) == 1:
        return int(raw_ms) * 100
    if len(raw_ms) == 2:
        return int(raw_ms) * 10
    return int(raw_ms[:3])


def _td_to_hms_ms(td):
    if td < timedelta(0):
        td = timedelta(0)
    hrs, rem = divmod(td.seconds, 3600)
    hrs += td.days * 24
    mins, secs = divmod(rem, 60)
    msecs = td.microseconds // 1000
    return hrs, mins, secs, msecs


def detect_format(path=None, text=None):
    """Detect subtitle/lyric format from file extension or text content."""
    if path and isinstance(path, str):
        ext = os.path.splitext(path)[1].lower().lstrip(".")
        if ext in ("srt", "vtt", "lrc", "ass", "ssa", "txt"):
            return "ass" if ext == "ssa" else ext

    if text:
        stripped = text.lstrip("\ufeff \t\r\n")
        head = stripped[:256]
        if head.startswith("WEBVTT"):
            return "vtt"
        if "[Script Info]" in head or "[Events]" in stripped[:2048] or "Dialogue:" in stripped[:2048]:
            return "ass"
        # Check if leading non-empty lines look like LRC timestamps
        lrc_hits = 0
        for line in stripped.splitlines()[:10]:
            if _RE_LRC_TAG.search(line):
                lrc_hits += 1
        if lrc_hits >= 1 and "-->" not in stripped[:1024]:
            return "lrc"

    return "srt"


def parse_vtt(text):
    """Parse WebVTT content into a list of :class:`srt.Subtitle` objects."""
    clean = text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    blocks = re.split(r"\n\s*\n", clean)
    subs = []
    idx = 0

    for block in blocks:
        lines = [ln for ln in block.split("\n") if ln.strip() != "" or len(block.split("\n")) > 1]
        if not lines:
            continue
        first = lines[0].strip()
        if first.startswith("WEBVTT") or first.startswith("NOTE") or first.startswith("STYLE") or first.startswith("REGION"):
            continue

        ts_line_idx = None
        for i, ln in enumerate(lines[:2]):
            if "-->" in ln:
                ts_line_idx = i
                break
        if ts_line_idx is None:
            continue

        match = _RE_VTT_TS.match(lines[ts_line_idx])
        if not match:
            continue

        h1, m1, s1, ms1, h2, m2, s2, ms2, settings = match.groups()
        start = timedelta(
            hours=int(h1) if h1 else 0,
            minutes=int(m1),
            seconds=int(s1),
            milliseconds=_pad_ms(ms1),
        )
        end = timedelta(
            hours=int(h2) if h2 else 0,
            minutes=int(m2),
            seconds=int(s2),
            milliseconds=_pad_ms(ms2),
        )

        content_lines = lines[ts_line_idx + 1 :]
        content = "\n".join(_RE_VTT_CLEAN_TAG.sub("", ln) for ln in content_lines).strip("\n")
        idx += 1
        subs.append(srt.Subtitle(index=idx, start=start, end=end, content=content, proprietary=settings.strip()))

    return subs


def compose_vtt(subtitles, reindex=True, strict=True, eol="\n"):
    """Serialize subtitles to WebVTT format."""
    if reindex:
        subtitles = srt.sort_and_reindex(subtitles)
    parts = ["WEBVTT", eol, eol]
    for sub in subtitles:
        sh, sm, ss, sms = _td_to_hms_ms(sub.start)
        eh, em, es, ems = _td_to_hms_ms(sub.end)
        content = srt.make_legal_content(sub.content) if strict else sub.content
        if eol != "\n":
            content = content.replace("\n", eol)
        parts.append(
            "%02d:%02d:%02d.%03d --> %02d:%02d:%02d.%03d%s%s%s%s"
            % (sh, sm, ss, sms, eh, em, es, ems, eol, content, eol, eol)
        )
    return "".join(parts)


def parse_lrc(text, default_duration=5.0):
    """Parse LRC synced lyrics into a list of :class:`srt.Subtitle` objects."""
    clean = text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    offset_ms = 0
    timed_entries = []

    for raw_line in clean.splitlines():
        line = raw_line.strip()
        if not line:
            continue

        tags = list(_RE_LRC_TAG.finditer(line))
        if not tags:
            meta = _RE_LRC_META.match(line)
            if meta and meta.group(1).lower() == "offset":
                try:
                    offset_ms = int(meta.group(2).strip())
                except ValueError:
                    pass
            continue

        lyric_text = _RE_LRC_TAG.sub("", line).strip()
        for m in tags:
            hrs, mins, secs, frac = m.groups()
            ms = _pad_ms(frac)
            if frac and len(frac) == 2:
                ms = int(frac) * 10
            td = timedelta(
                hours=int(hrs) if hrs else 0,
                minutes=int(mins),
                seconds=int(secs),
                milliseconds=ms,
            )
            timed_entries.append((td, lyric_text))

    if offset_ms:
        delta = timedelta(milliseconds=offset_ms)
        timed_entries = [(max(timedelta(0), ts + delta), txt) for ts, txt in timed_entries]

    timed_entries.sort(key=lambda item: item[0])
    fallback_td = timedelta(seconds=default_duration)

    subs = []
    idx = 0
    total = len(timed_entries)
    for i, (start, lyric_text) in enumerate(timed_entries):
        if not lyric_text:
            continue
        end = start + fallback_td
        if i + 1 < total:
            next_start = timed_entries[i + 1][0]
            if next_start > start:
                end = min(next_start, start + fallback_td) if default_duration > 0 else next_start
        idx += 1
        subs.append(srt.Subtitle(index=idx, start=start, end=end, content=lyric_text))

    return subs


def compose_lrc(subtitles, reindex=True, three_digit_ms=False, eol="\n"):
    """Serialize subtitles to LRC synced lyrics format."""
    if reindex:
        subtitles = srt.sort_and_reindex(subtitles)
    lines = []
    for sub in subtitles:
        hrs, mins, secs, msecs = _td_to_hms_ms(sub.start)
        total_mins = hrs * 60 + mins
        if three_digit_ms:
            ts = "[%02d:%02d.%03d]" % (total_mins, secs, msecs)
        else:
            ts = "[%02d:%02d.%02d]" % (total_mins, secs, msecs // 10)
        text = " / ".join(ln.strip() for ln in sub.content.splitlines() if ln.strip())
        if text:
            lines.append("%s%s" % (ts, text))
    return eol.join(lines) + (eol if lines else "")


def _parse_ass_ts(raw):
    m = _RE_ASS_TS.match(raw)
    if not m:
        raise ValueError("Invalid ASS timestamp: %r" % (raw,))
    hrs, mins, secs, frac = m.groups()
    ms = int(frac) * 10 if len(frac) <= 2 else int(frac[:3])
    return timedelta(hours=int(hrs), minutes=int(mins), seconds=int(secs), milliseconds=ms)


def parse_ass(text, strip_tags=True):
    """Parse ASS/SSA [Events] Dialogue lines into :class:`srt.Subtitle` objects."""
    clean = text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    in_events = False
    fields = ["Layer", "Start", "End", "Style", "Name", "MarginL", "MarginR", "MarginV", "Effect", "Text"]
    subs = []
    idx = 0

    for raw_line in clean.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("[") and line.endswith("]"):
            in_events = line.lower() == "[events]"
            continue
        if not in_events:
            continue
        if line.startswith("Format:"):
            fields = [f.strip() for f in line[7:].split(",")]
            continue
        if not line.startswith("Dialogue:"):
            continue

        payload = line[9:].lstrip()
        parts = payload.split(",", len(fields) - 1)
        if len(parts) < len(fields):
            continue
        row = dict(zip(fields, parts))
        start = _parse_ass_ts(row["Start"])
        end = _parse_ass_ts(row["End"])
        content = row["Text"].replace(r"\N", "\n").replace(r"\n", "\n").replace(r"\h", " ")
        if strip_tags:
            content = text_utils.strip_ass(content)
        content = content.strip("\n")
        idx += 1
        subs.append(srt.Subtitle(index=idx, start=start, end=end, content=content))

    return subs


def compose_ass(
    subtitles,
    reindex=True,
    font_name="Microsoft YaHei",
    font_size=54,
    eol="\n",
):
    """Serialize subtitles to UTF-8 ASS format with CJK-friendly defaults."""
    if reindex:
        subtitles = srt.sort_and_reindex(subtitles)

    header = [
        "[Script Info]",
        "ScriptType: v4.00+",
        "PlayResX: 1920",
        "PlayResY: 1080",
        "WrapStyle: 0",
        "ScaledBorderAndShadow: yes",
        "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
        "Style: Default,%s,%d,&H00FFFFFF,&H000000FF,&H00000000,&H64000000,0,0,0,0,100,100,0,0,1,2.5,1.0,2,40,40,48,1"
        % (font_name, font_size),
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]

    lines = list(header)
    for sub in subtitles:
        sh, sm, ss, sms = _td_to_hms_ms(sub.start)
        eh, em, es, ems = _td_to_hms_ms(sub.end)
        start_s = "%d:%02d:%02d.%02d" % (sh, sm, ss, sms // 10)
        end_s = "%d:%02d:%02d.%02d" % (eh, em, es, ems // 10)
        text = sub.content.replace("\n", r"\N")
        lines.append("Dialogue: 0,%s,%s,Default,,0,0,0,,%s" % (start_s, end_s, text))

    return eol.join(lines) + eol


def compose_txt(subtitles, reindex=True, with_timestamps=False, eol="\n"):
    """Serialize subtitles to readable plain text."""
    if reindex:
        subtitles = srt.sort_and_reindex(subtitles)
    blocks = []
    for sub in subtitles:
        content = sub.content.strip()
        if not content:
            continue
        if with_timestamps:
            sh, sm, ss, _ = _td_to_hms_ms(sub.start)
            blocks.append("[%02d:%02d:%02d] %s" % (sh, sm, ss, content.replace("\n", " ")))
        else:
            blocks.append(content.replace("\n", eol))
    sep = eol if with_timestamps else eol + eol
    return sep.join(blocks) + (eol if blocks else "")

#!/usr/bin/env python
# coding=utf8

"""Subtitle health checks and safe auto-repair helpers."""

from datetime import timedelta
import srt
from srt_tools import text_utils


def _effective_char_count(text):
    clean = text_utils.strip_ass(text_utils.strip_html(text))
    count = 0.0
    for ch in clean:
        if ch.isspace():
            continue
        count += 1.5 if text_utils.char_display_width(ch) >= 2 else 1.0
    return count


def check_subtitles(
    subs,
    min_ms=500,
    max_ms=7000,
    max_cps=20.0,
    max_width=42,
    dup_ms=5000,
):
    """Analyze *subs* and return a dict containing summary stats and issue list."""
    sub_list = list(subs)
    issues = []

    def add_issue(kind, index, start, message):
        issues.append(
            {
                "kind": kind,
                "index": index,
                "start": srt.timedelta_to_srt_timestamp(start) if start >= timedelta(0) else str(start),
                "message": message,
            }
        )

    prev_orig = None
    for pos, sub in enumerate(sub_list, start=1):
        idx = sub.index if sub.index is not None else pos
        if prev_orig is not None and sub.start < prev_orig.start:
            add_issue(
                "out_of_order",
                idx,
                sub.start,
                "starts earlier than previous subtitle (%s < %s)"
                % (
                    srt.timedelta_to_srt_timestamp(sub.start),
                    srt.timedelta_to_srt_timestamp(prev_orig.start),
                ),
            )
        prev_orig = sub

        if not sub.content.strip():
            add_issue("empty", idx, sub.start, "empty subtitle content")
        if sub.start < timedelta(0):
            add_issue("negative_time", idx, sub.start, "negative start time")
        if sub.start >= sub.end:
            add_issue("invalid_range", idx, sub.start, "start time >= end time")
            continue

        dur_ms = (sub.end - sub.start).total_seconds() * 1000.0
        if dur_ms < min_ms:
            add_issue("too_short", idx, sub.start, "duration %.0f ms < %d ms" % (dur_ms, min_ms))
        elif dur_ms > max_ms:
            add_issue("too_long", idx, sub.start, "duration %.0f ms > %d ms" % (dur_ms, max_ms))

        dur_s = dur_ms / 1000.0
        if dur_s > 0:
            cps = _effective_char_count(sub.content) / dur_s
            if cps > max_cps:
                add_issue("high_cps", idx, sub.start, "reading speed %.1f cps > %.1f" % (cps, max_cps))

        for line in sub.content.splitlines():
            w = text_utils.display_width(text_utils.strip_ass(text_utils.strip_html(line)))
            if w > max_width:
                add_issue("wide_line", idx, sub.start, "line width %d cols > %d" % (w, max_width))
                break

    sorted_subs = sorted(sub_list)
    prev_sorted = None
    dup_td = timedelta(milliseconds=dup_ms)
    for pos, sub in enumerate(sorted_subs, start=1):
        idx = sub.index if sub.index is not None else pos
        if prev_sorted is not None:
            if prev_sorted.end > sub.start:
                overlap_ms = (prev_sorted.end - sub.start).total_seconds() * 1000.0
                add_issue(
                    "overlap",
                    idx,
                    sub.start,
                    "overlaps previous cue by %.0f ms" % overlap_ms,
                )
            if (
                prev_sorted.content.strip()
                and prev_sorted.content.strip() == sub.content.strip()
                and (sub.start - prev_sorted.start) <= dup_td
            ):
                add_issue("duplicate", idx, sub.start, "duplicate text near previous cue")
        prev_sorted = sub

    total_duration = (
        srt.timedelta_to_srt_timestamp(sorted_subs[-1].end) if sorted_subs else "00:00:00,000"
    )
    counts = {}
    for item in issues:
        counts[item["kind"]] = counts.get(item["kind"], 0) + 1

    return {
        "cue_count": len(sub_list),
        "total_duration": total_duration,
        "issue_count": len(issues),
        "counts_by_kind": counts,
        "issues": issues,
    }


def fix_subtitles(subs, min_gap_ms=10, wrap_width=None, normalize_ws=False):
    """Repair safe subtitle issues: drop invalid/empty, normalize, sort, clamp overlaps, reindex."""
    cleaned = []
    for sub in subs:
        content = text_utils.normalize_whitespace(sub.content) if normalize_ws else sub.content
        if not content.strip() or sub.start < timedelta(0) or sub.start >= sub.end:
            continue
        if wrap_width:
            content = text_utils.wrap_display_width(content, wrap_width)
        cleaned.append(
            srt.Subtitle(
                index=sub.index,
                start=sub.start,
                end=sub.end,
                content=content,
                proprietary=sub.proprietary,
            )
        )

    cleaned.sort()
    gap = timedelta(milliseconds=min_gap_ms)
    min_dur = timedelta(milliseconds=1)

    for i in range(len(cleaned) - 1):
        cur = cleaned[i]
        nxt = cleaned[i + 1]
        if cur.end > nxt.start:
            target_end = nxt.start - gap
            if target_end > cur.start:
                cur.end = target_end
            elif nxt.start > cur.start + min_dur:
                cur.end = nxt.start - min_dur
            else:
                cur.end = nxt.start

    return list(srt.sort_and_reindex(cleaned, in_place=True))


def format_report(report, max_issues=50):
    """Render a human-readable diagnostic summary from :func:`check_subtitles`."""
    lines = [
        "Cues: %d | End: %s | Issues: %d"
        % (report["cue_count"], report["total_duration"], report["issue_count"])
    ]
    if report["counts_by_kind"]:
        breakdown = ", ".join(
            "%s=%d" % (k, v) for k, v in sorted(report["counts_by_kind"].items())
        )
        lines.append("Breakdown: %s" % breakdown)

    shown = report["issues"][:max_issues]
    for item in shown:
        lines.append(
            "  [#%s @ %s] %s: %s"
            % (item["index"], item["start"], item["kind"], item["message"])
        )
    if len(report["issues"]) > max_issues:
        lines.append("  ... and %d more issues" % (len(report["issues"]) - max_issues))

    return "\n".join(lines)

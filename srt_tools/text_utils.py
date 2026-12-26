#!/usr/bin/env python
# coding=utf8

"""Zero-dependency CJK/text utilities for subtitle filtering, cleanup, and wrapping."""

import re
import unicodedata

_RE_CHINESE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\U00020000-\U0002ebef]")
_RE_JAPANESE_KANA = re.compile(r"[\u3040-\u309f\u30a0-\u30ff\u31f0-\u31ff\uff65-\uff9f]")
_RE_KOREAN = re.compile(r"[\u1100-\u11ff\u3130-\u318f\uac00-\ud7af]")
_RE_CJK = re.compile(
    r"[\u1100-\u11ff\u3040-\u30ff\u3130-\u318f\u31f0-\u31ff\u3400-\u4dbf"
    r"\u4e00-\u9fff\uac00-\ud7af\uf900-\ufaff\uff65-\uff9f\U00020000-\U0002ebef]"
)
_RE_LATIN = re.compile(r"[A-Za-z\u00c0-\u024f]")

_RE_HTML_TAGS = re.compile(r"</?[A-Za-z][^>\n]*>")
_RE_ASS_TAGS = re.compile(r"\{\\[^}\n]*\}|\{[^}\n]*\}")
_RE_SDH_BRACKETS = re.compile(
    r"(?:\[[^\]\n]{1,60}\]|\([^)\n]{1,60}\)|【[^】\n]{1,60}】|（[^）\n]{1,60}）|♪[^♪\n]*♪|♪+)"
)
_RE_MULTI_SPACE = re.compile(r"[ \t]+")


def has_chinese(text):
    """Return True if *text* contains CJK Hanzi/ideographs."""
    return bool(_RE_CHINESE.search(text))


def has_japanese(text):
    """Return True if *text* contains Japanese Hiragana or Katakana."""
    return bool(_RE_JAPANESE_KANA.search(text))


def has_korean(text):
    """Return True if *text* contains Korean Hangul."""
    return bool(_RE_KOREAN.search(text))


def has_cjk(text):
    """Return True if *text* contains Chinese, Japanese, or Korean characters."""
    return bool(_RE_CJK.search(text))


def has_latin(text):
    """Return True if *text* contains Latin alphabet characters."""
    return bool(_RE_LATIN.search(text))


def char_display_width(ch):
    """Return terminal/subtitle display width of a single Unicode character."""
    if ord(ch) < 128:
        return 0 if ord(ch) < 32 else 1
    if unicodedata.combining(ch):
        return 0
    return 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1


def display_width(text):
    """Return approximate monospace/subtitle display width of *text*."""
    if text.isascii():
        return len(text)
    return sum(char_display_width(ch) for ch in text)


def _is_wide_char(ch):
    return ord(ch) >= 128 and unicodedata.east_asian_width(ch) in ("W", "F")


def _tokenize_for_wrap(line):
    """Split *line* into tokens preserving spaces for Latin words and splitting CJK chars."""
    tokens = []
    buf = []
    for ch in line:
        if ch.isspace():
            if buf:
                tokens.append("".join(buf))
                buf = []
            tokens.append(" ")
        elif _is_wide_char(ch):
            if buf:
                tokens.append("".join(buf))
                buf = []
            tokens.append(ch)
        else:
            buf.append(ch)
    if buf:
        tokens.append("".join(buf))
    return tokens


def wrap_display_width(text, max_width):
    """Wrap each line in *text* to *max_width* display columns (CJK-aware)."""
    if max_width <= 0:
        raise ValueError("max_width must be positive")

    wrapped_lines = []
    for raw_line in text.splitlines():
        if display_width(raw_line) <= max_width:
            wrapped_lines.append(raw_line)
            continue

        tokens = _tokenize_for_wrap(raw_line.strip())
        current = []
        current_w = 0

        for tok in tokens:
            tok_w = display_width(tok)
            if tok == " " and current_w == 0:
                continue

            if current_w + tok_w <= max_width:
                current.append(tok)
                current_w += tok_w
                continue

            if current:
                wrapped_lines.append("".join(current).rstrip())
                current = []
                current_w = 0

            if tok == " ":
                continue

            if tok_w <= max_width:
                current.append(tok)
                current_w = tok_w
            else:
                # Hard-split an oversized single non-space token by display width
                chunk = []
                chunk_w = 0
                for ch in tok:
                    cw = char_display_width(ch)
                    if chunk and chunk_w + cw > max_width:
                        wrapped_lines.append("".join(chunk))
                        chunk = [ch]
                        chunk_w = cw
                    else:
                        chunk.append(ch)
                        chunk_w += cw
                if chunk:
                    current = chunk
                    current_w = chunk_w

        if current:
            line_str = "".join(current).rstrip()
            if line_str:
                wrapped_lines.append(line_str)

    return "\n".join(wrapped_lines)


def strip_html(text):
    """Remove HTML-like subtitle markup tags such as <i>, <b>, <font ...>."""
    return _RE_HTML_TAGS.sub("", text)


def strip_ass(text):
    """Remove ASS/SSA override tags such as {\\an8} or {\\pos(x,y)}."""
    return _RE_ASS_TAGS.sub("", text)


def strip_sdh(text):
    """Remove common SDH / hearing-impaired annotations like [music] or (laughs)."""
    cleaned_lines = []
    for line in text.splitlines():
        cleaned = _RE_SDH_BRACKETS.sub("", line)
        cleaned = _RE_MULTI_SPACE.sub(" ", cleaned).strip()
        if cleaned:
            cleaned_lines.append(cleaned)
    return "\n".join(cleaned_lines)


def normalize_whitespace(text):
    """Collapse repeated spaces/tabs and trim each line while keeping line breaks."""
    lines = []
    for line in text.splitlines():
        cleaned = _RE_MULTI_SPACE.sub(" ", line.replace("\u3000", " ")).strip()
        if cleaned:
            lines.append(cleaned)
    return "\n".join(lines)

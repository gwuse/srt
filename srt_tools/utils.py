#!/usr/bin/env python

import argparse
import codecs
import itertools
import logging
import os
import shutil
import srt
import sys
import tempfile

try:
    from collections.abc import MutableSequence
except ImportError:
    from collections import MutableSequence

PROG_NAME = os.path.basename(sys.argv[0]).replace("-", " ", 1)

STDIN_BYTESTREAM = getattr(sys.stdin, "buffer", sys.stdin)
STDOUT_BYTESTREAM = getattr(sys.stdout, "buffer", sys.stdout)

DASH_STREAM_MAP = {"input": STDIN_BYTESTREAM, "output": STDOUT_BYTESTREAM}

AUTO_ENCODINGS = (
    "utf-8-sig",
    "gb18030",
    "big5",
    "shift_jis",
    "euc_kr",
    "cp1252",
)

try:  # Python 2
    range = xrange  # pytype: disable=name-error
except NameError:
    pass

log = logging.getLogger(__name__)


def noop(stream):
    """
    Used when we didn't explicitly specify a stream to avoid using
    codecs.get{reader,writer}
    """
    return stream


def dash_to_stream(arg, arg_type):
    if arg == "-":
        return DASH_STREAM_MAP[arg_type]
    return arg


def _score_decoded_text(text, encoding):
    """Heuristic score to disambiguate overlapping legacy CJK/Windows encodings."""
    score = 0
    for ch in text:
        code = ord(ch)
        if code < 128:
            if code < 32 and ch not in "\r\n\t":
                score -= 10
            else:
                score += 1
        elif 0x3040 <= code <= 0x30FF:  # Japanese Hiragana / Katakana
            score += 4
        elif 0xAC00 <= code <= 0xD7AF:  # Korean Hangul
            score += 4
        elif 0x4E00 <= code <= 0x9FFF:  # CJK Unified Ideographs
            if encoding == "gb18030":
                try:
                    ch.encode("gb2312")
                    score += 3
                except UnicodeEncodeError:
                    score -= 2
            elif encoding == "big5":
                score += 2
            else:
                score += 1
        elif 0x3000 <= code <= 0x303F or 0xFF01 <= code <= 0xFF5E:
            score += 2
        elif 0xFF61 <= code <= 0xFF9F:  # Halfwidth Katakana
            score -= 2
        elif 0x0080 <= code <= 0x009F or 0xE000 <= code <= 0xF8FF:
            score -= 8
        elif encoding == "cp1252" and 0x00A0 <= code <= 0x00FF:
            score += 1
        else:
            score -= 1
    return score


def decode_bytes(raw_bytes, encoding=None, source_name="input"):
    """Decode *raw_bytes* using explicit *encoding* or smart CJK/UTF auto-detection."""
    if encoding and encoding.lower() != "auto":
        return raw_bytes.decode(encoding), encoding

    if raw_bytes.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return raw_bytes.decode("utf-16"), "utf-16"
    if raw_bytes.startswith(codecs.BOM_UTF8):
        return raw_bytes.decode("utf-8-sig"), "utf-8-sig"

    try:
        return raw_bytes.decode("utf-8-sig"), "utf-8-sig"
    except UnicodeDecodeError as utf_err:
        last_err = utf_err

    candidates = []
    for candidate in AUTO_ENCODINGS[1:]:
        try:
            text = raw_bytes.decode(candidate)
            candidates.append((_score_decoded_text(text, candidate), candidate, text))
        except UnicodeDecodeError as exc:
            last_err = exc

    if candidates:
        # Pick highest heuristic score (stable tie-break preserves AUTO_ENCODINGS order)
        best_score, best_enc, best_text = max(candidates, key=lambda item: item[0])
        log.info("Auto-detected encoding %s (score=%d) for %s", best_enc, best_score, source_name)
        return best_text, best_enc

    raise last_err


def _resolve_output_encoding(args):
    explicit_out = getattr(args, "output_encoding", None)
    if explicit_out:
        enc = explicit_out
    elif getattr(args, "encoding", None) and args.encoding.lower() != "auto":
        enc = args.encoding
    else:
        enc = "utf-8"

    if getattr(args, "bom", False) and enc.lower().replace("_", "-") in ("utf-8", "utf8"):
        return "utf-8-sig"
    return enc


class _SafeOutputWriter(object):
    """Deferred atomic file / stdout writer supporting --dry-run, --backup, and --bom."""

    def __init__(self, target, encoding, dry_run=False, backup=False):
        self.target = target
        self.encoding = encoding
        self.dry_run = dry_run
        self.backup = backup
        self.is_stdout = target is STDOUT_BYTESTREAM

    def write(self, data):
        if isinstance(data, bytes):
            payload = data
            text_preview = data.decode(self.encoding, errors="replace")
        else:
            text_preview = data
            payload = data.encode(self.encoding)

        if self.dry_run:
            target_label = "stdout" if self.is_stdout else str(self.target)
            preview_lines = text_preview.splitlines()[:24]
            preview = os.linesep.join(preview_lines)
            if len(text_preview.splitlines()) > 24:
                preview += os.linesep + "..."
            summary = (
                "[DRY-RUN] Would write %d bytes (%s) to %s%s%s%s"
                % (
                    len(payload),
                    self.encoding,
                    target_label,
                    os.linesep,
                    preview,
                    os.linesep if preview else "",
                )
            )
            STDOUT_BYTESTREAM.write(summary.encode("utf-8"))
            STDOUT_BYTESTREAM.flush()
            return

        if self.is_stdout:
            STDOUT_BYTESTREAM.write(payload)
            STDOUT_BYTESTREAM.flush()
            return

        abs_target = os.path.abspath(self.target)
        target_dir = os.path.dirname(abs_target) or "."
        if self.backup and os.path.exists(abs_target):
            shutil.copy2(abs_target, abs_target + ".bak")

        fd, tmp_path = tempfile.mkstemp(prefix=".srt_tmp_", dir=target_dir)
        try:
            with os.fdopen(fd, "wb") as tmp_file:
                tmp_file.write(payload)
            os.replace(tmp_path, abs_target)
        except BaseException:
            if os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass
            raise


def basic_parser(
    description=None,
    multi_input=False,
    no_output=False,
    examples=None,
    hide_no_strict=False,
):
    example_lines = []

    if examples is not None:
        example_lines.append("examples:")

        for desc, code in examples.items():
            example_lines.append("  {}".format(desc))
            example_lines.append("    $ {}\n".format(code))

    parser = argparse.ArgumentParser(
        prog=PROG_NAME,
        description=description,
        epilog="\n".join(example_lines),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )

    if multi_input:
        parser.add_argument(
            "--input",
            "-i",
            metavar="FILE",
            action="append",
            type=lambda arg: dash_to_stream(arg, "input"),
            help="the files to process",
            required=True,
        )
    else:
        parser.add_argument(
            "--input",
            "-i",
            metavar="FILE",
            default=STDIN_BYTESTREAM,
            type=lambda arg: dash_to_stream(arg, "input"),
            help="the file to process (default: stdin)",
        )

    if not no_output:
        parser.add_argument(
            "--output",
            "-o",
            metavar="FILE",
            default=STDOUT_BYTESTREAM,
            type=lambda arg: dash_to_stream(arg, "output"),
            help="the file to write to (default: stdout)",
        )
        if not multi_input:
            parser.add_argument(
                "--inplace",
                "-p",
                action="store_true",
                help="modify file in place",
            )
            parser.add_argument(
                "--backup",
                action="store_true",
                help="create a .bak backup before overwriting with --inplace",
            )
        parser.add_argument(
            "--dry-run",
            "-n",
            action="store_true",
            help="preview changes without modifying target files",
        )
        parser.add_argument(
            "--bom",
            action="store_true",
            help="include UTF-8 BOM in output (helpful for some Windows players)",
        )
        parser.add_argument(
            "--output-encoding",
            help="explicit encoding for output (defaults to --encoding or utf-8)",
        )

    shelp = "allow blank lines in output, your media player may explode"
    if hide_no_strict:
        shelp = argparse.SUPPRESS

    parser.add_argument("--no-strict", action="store_false", dest="strict", help=shelp)
    parser.add_argument(
        "--debug",
        action="store_const",
        dest="log_level",
        const=logging.DEBUG,
        default=logging.INFO,
        help="enable debug logging",
    )

    parser.add_argument(
        "--ignore-parsing-errors",
        "-c",
        action="store_true",
        help="try to keep going, even if there are parsing errors",
    )

    parser.add_argument(
        "--encoding",
        "-e",
        help="input encoding (default: auto-detect UTF-8/UTF-16/GB18030/Big5/Shift-JIS/EUC-KR)",
    )
    return parser


def _read_stream_text(stream, encoding):
    if stream is STDIN_BYTESTREAM:
        raw_bytes = stream.read()
        if isinstance(raw_bytes, str):
            return raw_bytes, encoding or "utf-8"
        return decode_bytes(raw_bytes, encoding=encoding, source_name="stdin")

    with open(stream, "rb") as f:
        raw_bytes = f.read()
    return decode_bytes(raw_bytes, encoding=encoding, source_name=stream)


def set_basic_args(args, parse_input=True):
    if getattr(args, "inplace", None):
        if args.input == DASH_STREAM_MAP["input"]:
            raise ValueError("Cannot use --inplace on stdin")

        if args.output != DASH_STREAM_MAP["output"]:
            raise ValueError("Cannot use -o and -p together")

        args.output = args.input

    args.input_path = None if args.input in DASH_STREAM_MAP.values() else args.input
    args.detected_encoding = None

    if isinstance(args.input, MutableSequence):
        args.input_paths = [
            None if item in DASH_STREAM_MAP.values() else item for item in args.input
        ]
        parsed_inputs = []
        detected_list = []
        for input_item in args.input:
            text, detected = _read_stream_text(input_item, args.encoding)
            detected_list.append(detected)
            if parse_input:
                parsed_inputs.append(
                    list(srt.parse(text, ignore_errors=args.ignore_parsing_errors))
                )
            else:
                parsed_inputs.append(text)
        args.input = parsed_inputs
        args.detected_encoding = detected_list[0] if detected_list else None
    else:
        text, detected = _read_stream_text(args.input, args.encoding)
        args.detected_encoding = detected
        if parse_input:
            args.input = list(
                srt.parse(text, ignore_errors=args.ignore_parsing_errors)
            )
        else:
            args.input = text

    if hasattr(args, "output"):
        out_encoding = _resolve_output_encoding(args)
        args.output = _SafeOutputWriter(
            args.output,
            encoding=out_encoding,
            dry_run=getattr(args, "dry_run", False),
            backup=getattr(args, "backup", False),
        )


def write_output(args, output):
    """Write *output* via ``args.output`` cleanly."""
    try:
        args.output.write(output)
    except (UnicodeEncodeError, TypeError):  # Python 2 / raw stream fallback
        args.output.write(output.encode(args.encoding or "utf-8"))


def compose_suggest_on_fail(subs, strict=True):
    try:
        return srt.compose(subs, strict=strict, eol=os.linesep, in_place=True)
    except srt.SRTParseError:
        log.critical(
            "Parsing failed, maybe you need to pass a different encoding "
            "with --encoding?"
        )
        raise


def sliding_window(seq, width=2, inclusive=True):
    """
    If inclusive is True, we also include final elements where len(sliced) <
    width.
    """
    seq_iter = iter(seq)

    sliced = tuple(itertools.islice(seq_iter, width))

    if not inclusive and len(sliced) != width:
        return

    yield sliced

    for elem in seq_iter:
        sliced = sliced[1:] + (elem,)
        yield sliced

    if inclusive:
        for idx in range(len(sliced)):
            if idx != 0:
                yield sliced[idx:]

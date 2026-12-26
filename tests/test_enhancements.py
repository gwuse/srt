#!/usr/bin/env python
# coding=utf8

import codecs
from datetime import timedelta
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

import srt
from srt_tools import diagnostics, formats, text_utils, utils


def _run_tool(script_name, args=None, stdin_bytes=None):
    cmd = [sys.executable, os.path.join(REPO_ROOT, "srt_tools", script_name)]
    if args:
        cmd.extend(args)
    env = os.environ.copy()
    env["PYTHONPATH"] = REPO_ROOT
    return subprocess.run(cmd, input=stdin_bytes, capture_output=True, env=env)


class TestCoreSrtAndBugFixes(unittest.TestCase):
    def test_mixed_none_and_int_index_sorting(self):
        subs = [
            srt.Subtitle(None, timedelta(seconds=1), timedelta(seconds=2), "unindexed"),
            srt.Subtitle(1, timedelta(seconds=1), timedelta(seconds=2), "indexed"),
            srt.Subtitle(-2, timedelta(seconds=1), timedelta(seconds=2), "negative"),
        ]
        reindexed = list(srt.sort_and_reindex(subs))
        self.assertEqual([s.content for s in reindexed], ["unindexed", "negative", "indexed"])
        self.assertEqual([s.index for s in reindexed], [1, 2, 3])

    def test_timestamp_fastpath_and_edge_cases(self):
        self.assertEqual(
            srt.srt_timestamp_to_timedelta("01:02:03,456"),
            timedelta(hours=1, minutes=2, seconds=3, milliseconds=456),
        )
        self.assertEqual(
            srt.srt_timestamp_to_timedelta("01:02:03.456"),
            timedelta(hours=1, minutes=2, seconds=3, milliseconds=456),
        )
        self.assertEqual(
            srt.srt_timestamp_to_timedelta("01：02：03，456"),
            timedelta(hours=1, minutes=2, seconds=3, milliseconds=456),
        )
        for bad in ("+1:02:03,456", "-1:02:03,456", " 1:02:03,456", "12:34:5x,000"):
            with self.assertRaises(srt.TimestampParseError):
                srt.srt_timestamp_to_timedelta(bad)

    def test_negative_timedelta_formatting(self):
        self.assertEqual(srt.timedelta_to_srt_timestamp(timedelta(seconds=-5)), "-00:00:05,000")
        self.assertEqual(srt.timedelta_to_srt_timestamp(timedelta(seconds=0)), "00:00:00,000")

    def test_parse_compose_bom_crlf_fullwidth_and_ignore_errors(self):
        raw = "\ufeff1\r\n00：00：01，000 --> 00：00：02，500\r\n你好世界\r\n\r\n2\r\n00:00:03.000 --> 00:00:04.000\r\nHello\r\n"
        subs = list(srt.parse(raw))
        self.assertEqual(len(subs), 2)
        self.assertEqual(subs[0].content, "你好世界")
        composed = srt.compose(subs)
        self.assertEqual(list(srt.parse(composed)), subs)

        bad_leading = "GARBAGE\n1\n00:00:01,000 --> 00:00:02,000\nok\n\n"
        with self.assertRaises(srt.SRTParseError):
            list(srt.parse(bad_leading))
        self.assertEqual(len(list(srt.parse(bad_leading, ignore_errors=True))), 1)


class TestCliLauncherAndSafety(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="srt_test_")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_windows_srt_launcher_and_module_entrypoint(self):
        p1 = _run_tool("srt", ["--help"])
        self.assertEqual(p1.returncode, 0)
        out = p1.stdout.decode("utf-8")
        for cmd in ("mux", "convert", "check", "batch", "normalise", "deduplicate"):
            self.assertIn(cmd, out)

        p2 = subprocess.run(
            [sys.executable, "-m", "srt_tools", "convert", "--help"],
            cwd=REPO_ROOT,
            capture_output=True,
        )
        self.assertEqual(p2.returncode, 0)
        self.assertIn("Convert subtitles and lyrics", p2.stdout.decode("utf-8"))

    def test_inplace_error_does_not_truncate_original_file(self):
        bad_path = os.path.join(self.tmp, "broken.srt")
        original = "GARBAGE_PREFIX\n1\n00:00:01,000 --> 00:00:02,000\nKeep me\n\n"
        with open(bad_path, "w", encoding="utf-8") as f:
            f.write(original)

        proc = _run_tool("srt-normalise", ["-p", "-i", bad_path])
        self.assertNotEqual(proc.returncode, 0)
        with open(bad_path, "r", encoding="utf-8") as f:
            self.assertEqual(f.read(), original)

    def test_inplace_backup_and_dry_run_with_cjk_path(self):
        cjk_dir = os.path.join(self.tmp, "中文字幕目录")
        os.makedirs(cjk_dir)
        sub_path = os.path.join(cjk_dir, "测试.srt")
        original = "5\n00:00:01,000 --> 00:00:02,000\n第一行\n\n"
        with open(sub_path, "w", encoding="utf-8") as f:
            f.write(original)

        # Dry-run must not modify file
        dry = _run_tool("srt-normalise", ["-p", "--dry-run", "-i", sub_path])
        self.assertEqual(dry.returncode, 0)
        self.assertIn("[DRY-RUN]", dry.stdout.decode("utf-8"))
        with open(sub_path, "r", encoding="utf-8") as f:
            self.assertEqual(f.read(), original)

        # Real inplace with --backup + --bom
        real = _run_tool("srt-normalise", ["-p", "--backup", "--bom", "-i", sub_path])
        self.assertEqual(real.returncode, 0)
        self.assertTrue(os.path.exists(sub_path + ".bak"))
        with open(sub_path, "rb") as f:
            raw = f.read()
        self.assertTrue(raw.startswith(codecs.BOM_UTF8))
        self.assertTrue(raw.decode("utf-8-sig").startswith("1\r\n" if os.name == "nt" else "1\n"))

    def test_auto_encoding_detection_gb18030_utf16_shiftjis(self):
        cases = [
            ("gb.srt", "gb18030", "中文字幕测试"),
            ("u16.srt", "utf-16", "UTF16双语测试"),
            ("jp.srt", "shift_jis", "日本語の字幕テスト"),
        ]
        for fname, enc, text in cases:
            fpath = os.path.join(self.tmp, fname)
            content = "1\n00:00:01,000 --> 00:00:02,000\n%s\n\n" % text
            with open(fpath, "wb") as f:
                f.write(content.encode(enc))
            proc = _run_tool("srt-normalise", ["-i", fpath])
            self.assertEqual(proc.returncode, 0, msg=proc.stderr.decode("utf-8", errors="replace"))
            self.assertIn(text, proc.stdout.decode("utf-8"))


class TestToolsBugFixesAndEnhancements(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="srt_tools_enh_")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_deduplicate_out_of_order_regression(self):
        sample = (
            "1\n00:00:01,000 --> 00:00:02,000\nB\n\n"
            "2\n00:00:02,000 --> 00:00:03,000\nA\n\n"
            "3\n00:00:03,000 --> 00:00:04,000\nB\n\n"
            "4\n00:00:04,000 --> 00:00:05,000\nA\n\n"
        )
        proc = _run_tool("srt-deduplicate", stdin_bytes=sample.encode("utf-8"))
        self.assertEqual(proc.returncode, 0)
        subs = list(srt.parse(proc.stdout.decode("utf-8")))
        self.assertEqual([s.content for s in subs], ["B", "A"])

    def test_mux_no_time_matching_and_bilingual_merge(self):
        p1 = os.path.join(self.tmp, "chs.srt")
        p2 = os.path.join(self.tmp, "eng.srt")
        with open(p1, "w", encoding="utf-8") as f:
            f.write(
                "1\n00:00:01,000 --> 00:00:03,000\n你好世界\n\n"
                "2\n00:00:08,000 --> 00:00:10,000\n仅中文\n\n"
            )
        with open(p2, "w", encoding="utf-8") as f:
            f.write(
                "1\n00:00:01,200 --> 00:00:03,200\nHello world\n\n"
                "2\n00:00:12,000 --> 00:00:14,000\nEnglish only\n\n"
            )

        # Verify --no-time-matching preserves exact original timestamps
        no_tm = _run_tool("srt-mux", ["--no-time-matching", "-i", p1, "-i", p2])
        self.assertEqual(no_tm.returncode, 0)
        subs_no_tm = list(srt.parse(no_tm.stdout.decode("utf-8")))
        self.assertEqual(subs_no_tm[0].start, timedelta(seconds=1))
        self.assertEqual(subs_no_tm[1].start, timedelta(seconds=1, milliseconds=200))

        # Verify --bilingual pairing, styling, and unpaired cue preservation
        bi = _run_tool(
            "srt-mux",
            ["--bilingual", "--secondary-style", "small", "-i", p1, "-i", p2],
        )
        self.assertEqual(bi.returncode, 0)
        subs_bi = list(srt.parse(bi.stdout.decode("utf-8")))
        self.assertEqual(len(subs_bi), 3)
        self.assertEqual(subs_bi[0].content, '你好世界\n<font size="14">Hello world</font>')
        self.assertEqual(subs_bi[0].start, timedelta(seconds=1))
        self.assertEqual(subs_bi[0].end, timedelta(seconds=3, milliseconds=200))
        self.assertEqual(subs_bi[1].content, "仅中文")
        self.assertEqual(subs_bi[2].content, '<font size="14">English only</font>')

    def test_linear_timeshift_identical_from_timestamps_error(self):
        sample = "1\n00:00:01,000 --> 00:00:02,000\nhi\n\n"
        proc = _run_tool(
            "srt-linear-timeshift",
            [
                "--f1", "00:00:01,000",
                "--t1", "00:00:02,000",
                "--f2", "00:00:01,000",
                "--t2", "00:00:03,000",
            ],
            stdin_bytes=sample.encode("utf-8"),
        )
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("distinct", proc.stderr.decode("utf-8"))

    def test_fixed_timeshift_clamp_zero(self):
        sample = "1\n00:00:01,000 --> 00:00:04,000\nintro\n\n"
        proc = _run_tool(
            "srt-fixed-timeshift",
            ["--seconds", "-2", "--clamp-zero"],
            stdin_bytes=sample.encode("utf-8"),
        )
        self.assertEqual(proc.returncode, 0)
        subs = list(srt.parse(proc.stdout.decode("utf-8")))
        self.assertEqual(len(subs), 1)
        self.assertEqual(subs[0].start, timedelta(0))
        self.assertEqual(subs[0].end, timedelta(seconds=2))

    def test_lines_matching_builtin_cjk_and_regex(self):
        sample = (
            "1\n00:00:01,000 --> 00:00:02,000\nHello world\n你好世界\n\n"
            "2\n00:00:03,000 --> 00:00:04,000\nこんにちは\n안녕하세요\n\n"
        )
        p_zh = _run_tool("srt-lines-matching", ["--has-chinese"], stdin_bytes=sample.encode("utf-8"))
        self.assertEqual([s.content for s in srt.parse(p_zh.stdout.decode("utf-8"))], ["你好世界"])

        p_jp = _run_tool("srt-lines-matching", ["--has-japanese"], stdin_bytes=sample.encode("utf-8"))
        self.assertEqual([s.content for s in srt.parse(p_jp.stdout.decode("utf-8"))], ["こんにちは"])

        p_ko = _run_tool("srt-lines-matching", ["--has-korean"], stdin_bytes=sample.encode("utf-8"))
        self.assertEqual([s.content for s in srt.parse(p_ko.stdout.decode("utf-8"))], ["안녕하세요"])

        p_rx = _run_tool(
            "srt-lines-matching",
            ["--regex", "hello", "--ignore-case"],
            stdin_bytes=sample.encode("utf-8"),
        )
        self.assertEqual([s.content for s in srt.parse(p_rx.stdout.decode("utf-8"))], ["Hello world"])

    def test_process_builtin_cleanups_and_cjk_wrap(self):
        sample = (
            "1\n00:00:01,000 --> 00:00:04,000\n"
            "{\\an8}<i>[music] 今天   天气真好啊我们来做字幕测试</i>\n\n"
        )
        proc = _run_tool(
            "srt-process",
            ["--strip-ass", "--strip-html", "--strip-sdh", "--normalize-ws", "--wrap-width", "12"],
            stdin_bytes=sample.encode("utf-8"),
        )
        self.assertEqual(proc.returncode, 0)
        subs = list(srt.parse(proc.stdout.decode("utf-8")))
        self.assertEqual(len(subs), 1)
        for line in subs[0].content.splitlines():
            self.assertLessEqual(text_utils.display_width(line), 12)
        self.assertNotIn("[music]", subs[0].content)
        self.assertNotIn("<i>", subs[0].content)
        self.assertNotIn(r"\an8", subs[0].content)


class TestConvertCheckAndBatch(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="srt_new_tools_")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_convert_vtt_lrc_ass_txt(self):
        vtt_data = (
            "WEBVTT\n\n"
            "NOTE comment block\n\n"
            "00:01.200 --> 00:03.500 align:start\n"
            "<c.color>你好</c> <00:02.000>VTT\n\n"
        )
        p_vtt = _run_tool(
            "srt-convert", ["--from", "vtt", "--to", "srt"], stdin_bytes=vtt_data.encode("utf-8")
        )
        self.assertEqual(p_vtt.returncode, 0)
        subs = list(srt.parse(p_vtt.stdout.decode("utf-8")))
        self.assertEqual(len(subs), 1)
        self.assertEqual(subs[0].content, "你好 VTT")
        self.assertEqual(subs[0].start, timedelta(seconds=1, milliseconds=200))

        lrc_data = (
            "[ti:Test Song]\n"
            "[offset:500]\n"
            "[00:01.00][00:10.00]副歌歌词\n"
            "[00:04.00]\n"
        )
        p_lrc = _run_tool(
            "srt-convert", ["--from", "lrc", "--to", "srt"], stdin_bytes=lrc_data.encode("utf-8")
        )
        self.assertEqual(p_lrc.returncode, 0)
        lrc_subs = list(srt.parse(p_lrc.stdout.decode("utf-8")))
        self.assertEqual(len(lrc_subs), 2)
        self.assertEqual(lrc_subs[0].start, timedelta(seconds=1, milliseconds=500))
        self.assertEqual(lrc_subs[0].end, timedelta(seconds=4, milliseconds=500))
        self.assertEqual(lrc_subs[1].start, timedelta(seconds=10, milliseconds=500))

        # Round-trip SRT -> ASS -> SRT & SRT -> LRC & SRT -> TXT & SRT -> VTT
        srt_text = srt.compose(lrc_subs)
        p_ass = _run_tool("srt-convert", ["--from", "srt", "--to", "ass"], stdin_bytes=srt_text.encode("utf-8"))
        self.assertEqual(p_ass.returncode, 0)
        ass_out = p_ass.stdout.decode("utf-8")
        self.assertIn("Microsoft YaHei", ass_out)
        self.assertIn("Dialogue: 0,", ass_out)

        p_ass_back = _run_tool("srt-convert", ["--from", "ass", "--to", "srt"], stdin_bytes=ass_out.encode("utf-8"))
        self.assertEqual(len(list(srt.parse(p_ass_back.stdout.decode("utf-8")))), 2)

        p_lrc_out = _run_tool("srt-convert", ["--from", "srt", "--to", "lrc", "--lrc-ms"], stdin_bytes=srt_text.encode("utf-8"))
        self.assertIn("[00:01.500]副歌歌词", p_lrc_out.stdout.decode("utf-8"))

        p_txt_out = _run_tool("srt-convert", ["--from", "srt", "--to", "txt", "--with-timestamps"], stdin_bytes=srt_text.encode("utf-8"))
        self.assertIn("[00:00:01] 副歌歌词", p_txt_out.stdout.decode("utf-8"))

        p_vtt_out = _run_tool("srt-convert", ["--from", "srt", "--to", "vtt"], stdin_bytes=srt_text.encode("utf-8"))
        self.assertTrue(p_vtt_out.stdout.decode("utf-8").startswith("WEBVTT"))

    def test_check_diagnostics_and_fix(self):
        messy = (
            "1\n00:00:01,000 --> 00:00:03,000\nFirst cue\n\n"
            "2\n00:00:02,500 --> 00:00:02,700\n这是一条非常非常长而且会超过四十二列显示宽度的测试字幕内容\n\n"
            "3\n00:00:02,500 --> 00:00:02,700\n这是一条非常非常长而且会超过四十二列显示宽度的测试字幕内容\n\n"
        )
        p_json = _run_tool(
            "srt-check", ["--json", "--strict-exit"], stdin_bytes=messy.encode("utf-8")
        )
        self.assertEqual(p_json.returncode, 1)
        report = json.loads(p_json.stdout.decode("utf-8"))
        self.assertGreater(report["issue_count"], 0)
        self.assertIn("overlap", report["counts_by_kind"])
        self.assertIn("too_short", report["counts_by_kind"])
        self.assertIn("wide_line", report["counts_by_kind"])
        self.assertIn("duplicate", report["counts_by_kind"])

        p_fix = _run_tool(
            "srt-check", ["--fix", "--wrap-width", "30"], stdin_bytes=messy.encode("utf-8")
        )
        self.assertEqual(p_fix.returncode, 0)
        fixed_subs = list(srt.parse(p_fix.stdout.decode("utf-8")))
        self.assertLessEqual(fixed_subs[0].end, fixed_subs[1].start)

    def test_batch_convert_and_dry_run(self):
        in_dir = os.path.join(self.tmp, "in_subs")
        sub_dir = os.path.join(in_dir, "第一季")
        out_dir = os.path.join(self.tmp, "out_subs")
        os.makedirs(sub_dir)

        for name, lyric in (("ep01.lrc", "[00:01.00]片头曲"), ("第一集.lrc", "[00:02.00]正片")):
            path = os.path.join(sub_dir, name)
            with open(path, "w", encoding="utf-8") as f:
                f.write(lyric + "\n")

        dry = _run_tool(
            "srt-batch",
            ["convert", "-d", in_dir, "--pattern", "*.lrc", "-r", "-o", out_dir, "--ext", ".srt", "--dry-run", "--", "--to", "srt"],
        )
        self.assertEqual(dry.returncode, 0)
        self.assertFalse(os.path.exists(out_dir))

        real = _run_tool(
            "srt-batch",
            ["convert", "-d", in_dir, "--pattern", "*.lrc", "-r", "-o", out_dir, "--ext", ".srt", "--", "--to", "srt"],
        )
        self.assertEqual(real.returncode, 0)
        self.assertTrue(os.path.exists(os.path.join(out_dir, "第一季", "ep01.srt")))
        self.assertTrue(os.path.exists(os.path.join(out_dir, "第一季", "第一集.srt")))


if __name__ == "__main__":
    unittest.main(verbosity=2)

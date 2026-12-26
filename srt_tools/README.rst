srt_tools contains utilities written to process SRT files. All utilities use
the Python srt_ library internally.

.. _srt: https://github.com/cdown/srt

Usage
-----

You can call ``srt`` directly (or ``python -m srt_tools`` on Windows / without
installing scripts into PATH) to see a list of all available utilities.

.. code::

    srt [utility-name] [args ...]
    python -m srt_tools [utility-name] [args ...]

All file-based utilities auto-detect UTF-8 (with or without BOM), UTF-16,
GB18030/GBK, Big5, Shift-JIS, EUC-KR, and CP1252 when ``--encoding`` is omitted,
support safe atomic ``--inplace`` writes with optional ``--backup``, ``--bom``
for UTF-8 BOM output, and ``--dry-run`` preview.

Examples without third-party dependencies:

.. code::

    # Strip HTML, ASS tags, and SDH annotations, then wrap CJK lines to 36 cols
    srt process --strip-html --strip-ass --strip-sdh --normalize-ws --wrap-width 36 -i messy.srt -o clean.srt

    # Only keep Chinese lines (built-in, no hanzidentifier needed)
    srt lines-matching --has-chinese -i bilingual.srt -o chs.srt

    # Pair Chinese and English tracks into single bilingual cues
    srt mux --bilingual --secondary-style small -i chs.srt -i eng.srt -o bilingual.srt

    # Convert LRC synced lyrics or WebVTT to SRT (or SRT to ASS / LRC / VTT / TXT)
    srt convert -i song.lrc -o song.srt --to srt
    srt convert -i movie.srt -o movie.ass --to ass

    # Check overlaps / reading speed / CJK line width and auto-fix safely
    srt check --fix -p --backup -i movie.srt

    # Batch convert a folder of VTT files recursively
    srt batch convert -d ./subs --pattern "*.vtt" -r -o ./out --ext .srt -- --to srt

Utilities
---------

- *batch* runs any supported ``srt`` subcommand across a directory or glob
  pattern (supporting ``--recursive``, ``--output-dir``, ``--inplace --backup``,
  and ``--dry-run``).
- *check* inspects timing overlaps, short/long cue durations, CJK-weighted
  reading speed (CPS), wide lines, and duplicates, and can auto-repair safe
  issues with ``--fix``.
- *convert* converts between ``srt``, WebVTT (``.vtt``), LRC synced lyrics
  (``.lrc``), ASS/SSA (``.ass``), and plain transcript text (``.txt``).
- *deduplicate* removes subtitles with duplicate content (with optional
  ``--normalize-ws`` and ``--ignore-case``).
- *fixed-timeshift* does fixed time correction (with optional ``--clamp-zero``).
- *linear-timeshift* does linear time correction between two anchor timestamps.
- *lines-matching* filters lines or subtitles using built-in script predicates
  (``--has-cjk``, ``--has-chinese``, ``--has-japanese``, ``--has-korean``,
  ``--has-latin``), ``--regex``, or custom Python callables (``-f``).
- *mux* merges multiple subtitles together into one, including ``--bilingual``
  cue pairing, ``--top-and-bottom`` ASS tags, and timestamp snapping.
- *normalise* standardises and cleans up SRT files.
- *play* plays subtitles in the terminal at scheduled timing (with ``--speed``).
- *process* transforms subtitle text using built-in cleanups (``--strip-html``,
  ``--strip-ass``, ``--strip-sdh``, ``--normalize-ws``, ``--wrap-width``) or
  custom Python callables (``-f``).

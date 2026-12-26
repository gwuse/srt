#!/usr/bin/env python
# coding=utf8

"""Module entry point enabling `python -m srt_tools <subcommand>` on all platforms."""

import importlib.util
import os
import sys

_TOOLS_DIR = os.path.dirname(os.path.abspath(__file__))
_SRT_SCRIPT = os.path.join(_TOOLS_DIR, "srt")


def main():
    loader = importlib.machinery.SourceFileLoader("srt_tools._srt_cli", _SRT_SCRIPT)
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    mod.main()


if __name__ == "__main__":
    sys.exit(main())

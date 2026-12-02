#!/usr/bin/env python3
"""Starts the Offox Wikipedia downloader (window without arguments, see --help)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from offox_wiki.cli import main  # noqa: E402

sys.exit(main())

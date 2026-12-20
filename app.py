"""Vercel entry point. The private deployment bundle contains the three supplied CSVs."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

bundle = Path(__file__).parent / "data" / "ipl.zip"
if bundle.is_file():
    extracted = TemporaryDirectory(prefix="third-mic-")
    with ZipFile(bundle) as archive:
        for name in ("matches.csv", "deliveries.csv", "match_players.csv"):
            archive.extract(name, extracted.name)
    os.environ["THIRD_MIC_DATA_DIR"] = extracted.name

from stats.api import app as app

"""CSV exports that a spreadsheet cannot turn into formulas (CSV injection).

Every CSV the product writes goes through ``writer`` (security review Q6,
#9; a test fails on a direct ``csv.writer``). Names, emails and group names
come from vendors: a cell that starts with ``=``, ``+``, ``-`` or ``@`` would
run as a formula (or a DDE call) when someone opens the file in a spreadsheet.

The rule (#43): a cell that starts, after spaces, with a formula character
(also the full-width forms, tab and line breaks, which some spreadsheets
accept) gets a leading apostrophe; the text stays readable. No maintained
library does this (defusedcsv has the same rule and no recent release).
"""

from __future__ import annotations

import csv
from collections.abc import Iterable
from typing import Any, TextIO

FORMULA_START = frozenset("=+-@\t\r\n|%＝＋－＠")


def safe_cell(value: object) -> str:
    """Neutralize spreadsheet formulas without losing the text."""
    text = "" if value is None else str(value)
    first = text.lstrip(" ")[:1]
    return "'" + text if first and first in FORMULA_START else text


class _SafeWriter:
    def __init__(self, out: TextIO) -> None:
        self._writer = csv.writer(out, lineterminator="\n")

    def writerow(self, row: Iterable[Any]) -> Any:
        return self._writer.writerow([safe_cell(value) for value in row])

    def writerows(self, rows: Iterable[Iterable[Any]]) -> None:
        for row in rows:
            self.writerow(row)


def writer(out: TextIO) -> _SafeWriter:
    """``csv.writer`` with every cell through ``safe_cell`` (the header too: it is fixed text)."""
    return _SafeWriter(out)

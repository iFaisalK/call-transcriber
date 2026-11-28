"""Every transcript in one place: 'All transcripts.txt' and 'All transcripts.pdf'.

They sit at the top of the transcripts folder. The text file grows as each transcript is written
(transcripts that already exist are added on the first scan, oldest first). The PDF is made from
the text file when the queue is idle, and at most every PDF_INTERVAL seconds while busy:
remaking a PDF of thousands of calls after every single call would slow the real work down.
The PDF is written to a temporary file and renamed, so a reader never sees half of one.
"""

from __future__ import annotations

import logging
import os
import time
from datetime import datetime
from pathlib import Path
from typing import Callable, Iterable

log = logging.getLogger(__name__)

COMBINED_TXT = "All transcripts.txt"
COMBINED_PDF = "All transcripts.pdf"
DIVIDER = "=" * 70
PDF_INTERVAL = 600.0
TITLE = "All transcripts, oldest first. New transcripts are added at the end as they are written."
_OWNER = "Recording: "


def is_combined_file(path: Path, transcripts_root: Path) -> bool:
    """True for the combined files' own paths (no recording's transcript may use them)."""
    path = Path(path)
    return (path.parent == Path(transcripts_root)
            and path.name.casefold() in (COMBINED_TXT.casefold(), COMBINED_PDF.casefold()))


class CombinedTranscripts:
    def __init__(self, transcripts_root: Path, *, clock: Callable[[], float] = time.monotonic,
                 pdf_interval: float = PDF_INTERVAL, compress_pdf: bool = True,
                 now: Callable[[], datetime] = datetime.now):
        self._root = Path(transcripts_root)
        self.txt = self._root / COMBINED_TXT
        self.pdf = self._root / COMBINED_PDF
        self._clock = clock
        self._interval = pdf_interval
        self._compress = compress_pdf
        self._now = now
        self._included: set[str] | None = None  # recordings already in the text file (casefolded)
        self._last_pdf_at: float | None = None
        self._retry_at: float | None = None
        self._pdf_stale = self._pdf_out_of_date()

    # --- the text file ---------------------------------------------------------------------------

    def add(self, rel: str, text: str) -> bool:
        """Append a transcript that was just written. False if it could not be (tried again later)."""
        return self._append([(rel, text)]) == 1

    def sync(self, done: Iterable[tuple[str, Path]], should_stop: Callable[[], bool] = lambda: False) -> int:
        """Append any finished transcripts not in the text file yet. Returns how many were added."""
        if not self._ensure_loaded():
            return 0
        entries = []
        for rel, path in done:
            if rel.casefold() in self._included:
                continue
            if should_stop():
                break
            try:
                with open(path, encoding="utf-8", errors="replace") as handle:
                    text = handle.read()
            except OSError:
                continue  # gone or unreadable just now: the next scan tries again
            if text.startswith(_OWNER):  # only transcripts this app wrote
                entries.append((rel, text))
        return self._append(entries)

    def _ensure_loaded(self) -> bool:
        if not self.txt.exists():
            self._included = set()  # never made, or deleted: (re)build it
            return True
        if self._included is not None:
            return True
        included = set()
        try:
            with open(self.txt, encoding="utf-8", errors="replace") as handle:
                for line in handle:
                    if line.startswith(_OWNER):
                        included.add(line[len(_OWNER):].rstrip("\r\n").casefold())
        except OSError as exc:
            log.warning("Cannot read %s: %s", self.txt, exc)
            return False
        self._included = included
        return True

    def _append(self, entries: list[tuple[str, str]]) -> int:
        if not entries or not self._ensure_loaded():
            return 0
        fresh, seen = [], set()
        for rel, text in entries:
            key = rel.casefold()
            if key not in self._included and key not in seen:
                seen.add(key)
                fresh.append(text)
        if not fresh:
            return 0
        chunk = "".join(f"{DIVIDER}\n{text.rstrip()}\n\n" for text in fresh)
        if not self.txt.exists():
            chunk = f"{TITLE}\n\n{chunk}"
        try:
            with open(self.txt, "a", encoding="utf-8") as handle:
                handle.write(chunk)
        except OSError as exc:
            log.warning("Cannot add to %s: %s; will try again", self.txt, exc)
            self._included = None  # re-read before the next try, in case part of it was written
            return 0
        self._included |= seen
        self._pdf_stale = True
        return len(fresh)

    # --- the PDF ---------------------------------------------------------------------------------

    def _pdf_out_of_date(self) -> bool:
        try:
            txt = os.stat(self.txt)
        except OSError:
            return False
        try:
            pdf = os.stat(self.pdf)
        except OSError:
            return True
        return pdf.st_mtime_ns < txt.st_mtime_ns

    def pdf_due(self, idle: bool) -> bool:
        if not self._pdf_stale:
            return False
        now = self._clock()
        if self._retry_at is not None and now < self._retry_at:
            return False
        if idle or self._last_pdf_at is None:
            return True
        return now - self._last_pdf_at >= self._interval

    def write_pdf(self, should_stop: Callable[[], bool] = lambda: False) -> bool:
        """Remake the PDF from the text file. False if there was nothing to do, or it was stopped
        (then the previous PDF stays), or it failed (then it is tried again after the interval)."""
        try:
            with open(self.txt, encoding="utf-8", errors="replace") as handle:
                text = handle.read()
        except FileNotFoundError:
            self._pdf_stale = False
            return False
        except OSError as exc:
            log.warning("Cannot read %s for the PDF: %s", self.txt, exc)
            self._retry_at = self._clock() + self._interval
            return False
        if _OWNER not in text:
            self._pdf_stale = False
            return False
        temp = self._root / (COMBINED_PDF + ".partial")
        started = time.monotonic()
        try:
            if not _render_pdf(text, temp, should_stop, self._compress, self._now()):
                _remove(temp)
                return False
            os.replace(temp, self.pdf)
        except Exception as exc:  # e.g. the PDF is open in a reader that locks it (Windows)
            log.warning("Cannot update %s: %s; will try again later", self.pdf, exc)
            _remove(temp)
            self._retry_at = self._clock() + self._interval
            return False
        self._pdf_stale = False
        self._retry_at = None
        self._last_pdf_at = self._clock()
        log.info("Updated %s in %.1f s", self.pdf.name, time.monotonic() - started)
        return True


def _remove(path: Path) -> None:
    try:
        os.remove(path)
    except OSError:
        pass


def _render_pdf(text: str, target: Path, should_stop: Callable[[], bool], compress: bool,
                made: datetime) -> bool:
    """Lay the text out on A4 pages. False if asked to stop part-way."""
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.utils import simpleSplit
    from reportlab.pdfgen.canvas import Canvas

    if should_stop():
        return False
    width, height = A4
    margin, size, leading = 50.0, 9.5, 12.5
    top, bottom = height - margin, margin + 20
    pdf = Canvas(str(target), pagesize=A4, pageCompression=1 if compress else 0)
    pdf.setTitle("All transcripts")
    pdf.setCreator("Call Transcriber")
    page, y = 1, top

    def footer():
        pdf.setFont("Helvetica", 8)
        pdf.drawString(margin, margin - 10, f"All transcripts, made {made:%Y-%m-%d %H:%M}")
        pdf.drawRightString(width - margin, margin - 10, f"Page {page}")

    for raw in text.splitlines():
        if raw == DIVIDER:
            if y - 3 * leading < bottom:  # do not start a call at the foot of a page
                footer()
                pdf.showPage()
                page, y = page + 1, top
                if should_stop():
                    return False
            elif y < top:
                y -= leading / 2
                pdf.setLineWidth(0.5)
                pdf.line(margin, y + leading / 2, width - margin, y + leading / 2)
                y -= leading / 2
            continue
        font = "Helvetica-Bold" if raw.startswith(_OWNER) else "Helvetica"
        safe = raw.encode("cp1252", "replace").decode("cp1252")  # the built-in PDF fonts' characters
        for line in simpleSplit(safe, font, size, width - 2 * margin) or [""]:
            if y < bottom:
                footer()
                pdf.showPage()
                page, y = page + 1, top
                if should_stop():
                    return False
            pdf.setFont(font, size)
            pdf.drawString(margin, y, line)
            y -= leading
    footer()
    pdf.save()
    return True

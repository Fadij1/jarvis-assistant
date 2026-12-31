"""Unified local document extractor & SQLite FTS5 knowledge base across PDF, DOCX, PPTX, XLSX, TXT, and code."""

from __future__ import annotations

import csv
import io
import os
import sqlite3
import time
from pathlib import Path
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parents[2]
_DEFAULT_DB_PATH = _REPO_ROOT / "backend" / "data" / "jarvis_knowledge.db"

_TEXT_EXTENSIONS = {
    ".txt",
    ".md",
    ".markdown",
    ".py",
    ".js",
    ".ts",
    ".tsx",
    ".jsx",
    ".json",
    ".yaml",
    ".yml",
    ".toml",
    ".csv",
    ".log",
    ".html",
    ".css",
    ".sql",
    ".ps1",
    ".bat",
    ".env",
}
_RICH_DOC_EXTENSIONS = {".pdf", ".docx", ".pptx", ".xlsx"}
_IGNORED_DIRS = {
    ".git",
    "node_modules",
    ".venv",
    "venv",
    "__pycache__",
    ".next",
    "dist",
    "build",
    "target",
    ".cache",
}
_MAX_TEXT_BYTES = 512 * 1024  # 512 KB for raw code/log/text
_MAX_DOC_BYTES = 20 * 1024 * 1024  # 20 MB for PDF/DOCX/PPTX/XLSX


def _extract_pdf(path: Path) -> dict[str, Any]:
    from pypdf import PdfReader

    reader = PdfReader(str(path))
    pages: list[str] = []
    for idx, page in enumerate(reader.pages, start=1):
        txt = (page.extract_text() or "").strip()
        if txt:
            pages.append(f"[Page {idx}]\n{txt}")
    return {
        "format": "pdf",
        "page_count": len(reader.pages),
        "tables": [],
        "text": "\n\n".join(pages),
    }


def _extract_docx(path: Path) -> dict[str, Any]:
    from docx import Document

    doc = Document(str(path))
    paragraphs = [p.text.strip() for p in doc.paragraphs if p.text and p.text.strip()]
    tables: list[list[list[str]]] = []
    table_lines: list[str] = []
    for t_idx, table in enumerate(doc.tables, start=1):
        rows: list[list[str]] = []
        table_lines.append(f"[Table {t_idx}]")
        for row in table.rows:
            cells = [cell.text.strip().replace("\n", " ") for cell in row.cells]
            rows.append(cells)
            table_lines.append(" | ".join(cells))
        tables.append(rows)
    combined = "\n".join(paragraphs)
    if table_lines:
        combined = f"{combined}\n\n" + "\n".join(table_lines) if combined else "\n".join(table_lines)
    return {
        "format": "docx",
        "paragraph_count": len(paragraphs),
        "tables": tables,
        "text": combined,
    }


def _extract_pptx(path: Path) -> dict[str, Any]:
    from pptx import Presentation

    prs = Presentation(str(path))
    slides_text: list[str] = []
    tables: list[list[list[str]]] = []
    for s_idx, slide in enumerate(prs.slides, start=1):
        parts: list[str] = []
        for shape in slide.shapes:
            text_frame = getattr(shape, "text_frame", None)
            if getattr(shape, "has_text_frame", False) and text_frame is not None:
                t = str(text_frame.text or "").strip()
                if t:
                    parts.append(t)
            tbl = getattr(shape, "table", None)
            if getattr(shape, "has_table", False) and tbl is not None:
                rows: list[list[str]] = []
                for row in tbl.rows:
                    cells = [str(c.text or "").strip().replace("\n", " ") for c in row.cells]
                    rows.append(cells)
                    parts.append(" | ".join(cells))
                tables.append(rows)
        notes_slide = getattr(slide, "notes_slide", None)
        if getattr(slide, "has_notes_slide", False) and notes_slide is not None:
            notes_tf = getattr(notes_slide, "notes_text_frame", None)
            if notes_tf is not None:
                notes = str(notes_tf.text or "").strip()
                if notes:
                    parts.append(f"[Notes] {notes}")
        if parts:
            slides_text.append(f"[Slide {s_idx}]\n" + "\n".join(parts))
    return {
        "format": "pptx",
        "slide_count": len(prs.slides),
        "tables": tables,
        "text": "\n\n".join(slides_text),
    }


def _extract_xlsx(path: Path) -> dict[str, Any]:
    from openpyxl import load_workbook

    wb = load_workbook(filename=str(path), read_only=True, data_only=True)
    sheet_blocks: list[str] = []
    tables: dict[str, list[list[str]]] = {}
    try:
        for sheet_name in wb.sheetnames:
            ws = wb[sheet_name]
            rows: list[list[str]] = []
            lines: list[str] = [f"[Sheet: {sheet_name}]"]
            for row in ws.iter_rows(values_only=True):
                vals = ["" if v is None else str(v).strip() for v in row]
                if any(vals):
                    rows.append(vals)
                    lines.append(" | ".join(vals))
            if rows:
                tables[sheet_name] = rows
                sheet_blocks.append("\n".join(lines))
    finally:
        wb.close()
    return {
        "format": "xlsx",
        "sheet_names": list(tables.keys()),
        "tables": tables,
        "text": "\n\n".join(sheet_blocks),
    }


def extract_document_data(path: Path | str) -> dict[str, Any]:
    """Extract readable text and structured tables from PDF, DOCX, PPTX, XLSX, CSV, TXT, and code."""
    target = Path(path).expanduser().resolve()
    if not target.is_file():
        return {"status": "ERROR", "error": f"File not found: {target}", "text": "", "tables": []}

    ext = target.suffix.lower()
    if ext == ".pdf":
        data = _extract_pdf(target)
    elif ext == ".docx":
        data = _extract_docx(target)
    elif ext == ".pptx":
        data = _extract_pptx(target)
    elif ext == ".xlsx":
        data = _extract_xlsx(target)
    elif ext == ".csv":
        raw = target.read_text(encoding="utf-8-sig", errors="ignore")
        rows = list(csv.reader(io.StringIO(raw, newline="")))
        data = {"format": "csv", "tables": [rows], "text": raw}
    elif ext in _TEXT_EXTENSIONS:
        data = {
            "format": ext.lstrip(".") or "text",
            "tables": [],
            "text": target.read_text(encoding="utf-8", errors="ignore"),
        }
    else:
        return {"status": "ERROR", "error": f"Unsupported document format: {ext}", "text": "", "tables": []}

    data["status"] = "SUCCESS"
    data["path"] = str(target)
    data["name"] = target.name
    data["size_bytes"] = target.stat().st_size
    return data


def _is_gone(path: str) -> bool:
    """True only when the file was really deleted or moved, not when it just can't be read right now."""
    try:
        os.stat(path)
    except (FileNotFoundError, NotADirectoryError):
        return True
    except OSError:
        return False
    return False


class LocalKnowledgeBase:
    """SQLite FTS5 full-text index across user folders, PDFs, Office docs, notes, and source files."""

    def __init__(self, db_path: Path | str | None = None) -> None:
        self.db_path = Path(db_path) if db_path else _DEFAULT_DB_PATH
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        with self._conn:
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS indexed_files (
                    path TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    mtime REAL NOT NULL,
                    size_bytes INTEGER NOT NULL,
                    indexed_at REAL NOT NULL
                )
                """
            )
            self._conn.execute(
                """
                CREATE VIRTUAL TABLE IF NOT EXISTS knowledge_fts USING fts5(
                    path UNINDEXED,
                    name,
                    content,
                    tokenize = 'unicode61'
                )
                """
            )

    def _forget_file(self, path_str: str) -> None:
        with self._conn:
            self._conn.execute("DELETE FROM knowledge_fts WHERE path = ?", (path_str,))
            self._conn.execute("DELETE FROM indexed_files WHERE path = ?", (path_str,))

    def _remove_deleted_files(self, root: Path) -> int:
        """Drop files under `root` that no longer exist."""
        removed = 0
        for row in self._conn.execute("SELECT path FROM indexed_files").fetchall():
            path_str = str(row["path"])
            if Path(path_str).is_relative_to(root) and _is_gone(path_str):
                self._forget_file(path_str)
                removed += 1
        return removed

    def index_folder(
        self,
        folder: Path | str,
        *,
        max_files: int | None = None,
        time_budget_sec: float | None = None,
    ) -> dict[str, Any]:
        """Scan `folder` recursively and update new or changed files (PDF/DOCX/PPTX/XLSX/TXT/code) in FTS5.

        `max_files` and `time_budget_sec` limit the files *read* in one run. Files already up to date don't count,
        so running it again carries on where the last run stopped. `complete` says whether everything is indexed.
        """
        root = Path(folder).expanduser().resolve()
        if not root.is_dir():
            return {"status": "ERROR", "error": f"Folder not found: {root}"}

        deadline = None if time_budget_sec is None else time.monotonic() + time_budget_sec
        indexed_new = 0
        updated = 0
        skipped = 0
        scanned = 0
        read_count = 0
        complete = True
        allowed_exts = _TEXT_EXTENSIONS | _RICH_DOC_EXTENSIONS
        removed = self._remove_deleted_files(root)

        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if d not in _IGNORED_DIRS and not d.startswith(".")]
            for fname in filenames:
                fpath = Path(dirpath) / fname
                ext = fpath.suffix.lower()
                if ext not in allowed_exts:
                    continue
                try:
                    stat = fpath.stat()
                except OSError:
                    continue
                path_str = str(fpath)
                row = self._conn.execute(
                    "SELECT mtime, size_bytes FROM indexed_files WHERE path = ?",
                    (path_str,),
                ).fetchone()
                cap = _MAX_DOC_BYTES if ext in _RICH_DOC_EXTENSIONS else _MAX_TEXT_BYTES
                if stat.st_size == 0 or stat.st_size > cap:
                    if row is not None:
                        self._forget_file(path_str)  # its old contents are out of date
                    skipped += 1
                    continue

                scanned += 1
                if (
                    row is not None
                    and abs(float(row["mtime"]) - stat.st_mtime) < 0.01
                    and int(row["size_bytes"]) == stat.st_size
                ):
                    skipped += 1
                    continue

                if (max_files is not None and read_count >= max_files) or (
                    deadline is not None and time.monotonic() >= deadline
                ):
                    complete = False
                    break
                read_count += 1

                try:
                    text = str(extract_document_data(fpath).get("text") or "").strip()
                except OSError:
                    skipped += 1  # locked or unavailable: try again next time
                    continue
                except Exception:  # noqa: BLE001
                    text = ""  # damaged or password protected: remember it, so it isn't read again until it changes

                with self._conn:
                    if row is not None:
                        self._conn.execute("DELETE FROM knowledge_fts WHERE path = ?", (path_str,))
                    if text:
                        self._conn.execute(
                            "INSERT INTO knowledge_fts (path, name, content) VALUES (?, ?, ?)",
                            (path_str, fpath.name, text[:80000]),
                        )
                    self._conn.execute(
                        """
                        INSERT INTO indexed_files (path, name, mtime, size_bytes, indexed_at)
                        VALUES (?, ?, ?, ?, ?)
                        ON CONFLICT(path) DO UPDATE SET
                            name = excluded.name,
                            mtime = excluded.mtime,
                            size_bytes = excluded.size_bytes,
                            indexed_at = excluded.indexed_at
                        """,
                        (path_str, fpath.name, stat.st_mtime, stat.st_size, time.time()),
                    )
                if not text:
                    skipped += 1
                elif row is None:
                    indexed_new += 1
                else:
                    updated += 1
            if not complete:
                break

        result: dict[str, Any] = {
            "status": "SUCCESS",
            "folder": str(root),
            "complete": complete,
            "scanned": scanned,
            "indexed_new": indexed_new,
            "updated": updated,
            "removed": removed,
            "skipped": skipped,
            "total_indexed_files": self.total_files(),
        }
        if not complete:
            result["note"] = "Not everything is indexed yet. Run this again to carry on from here."
        return result

    def search(self, query: str, *, max_results: int = 5) -> list[dict[str, Any]]:
        """Query the FTS5 index and return matching files with contextual snippets."""
        clean = (query or "").strip()
        if not clean:
            return []

        tokens = [
            f'"{tok}"'
            for tok in "".join(ch if ch.isalnum() or ch in ("_", "-") else " " for ch in clean).split()
            if len(tok) >= 2
        ]
        if not tokens:
            return []
        fts_query = " OR ".join(tokens)
        limit = max(1, min(15, int(max_results)))

        hits: list[dict[str, Any]] = []
        try:
            cursor = self._conn.execute(
                """
                SELECT path, name,
                       snippet(knowledge_fts, 2, '[', ']', ' ... ', 28) AS excerpt,
                       bm25(knowledge_fts) AS rank
                FROM knowledge_fts
                WHERE knowledge_fts MATCH ?
                ORDER BY rank
                """,
                (fts_query,),
            )
            for r in cursor:
                if _is_gone(str(r["path"])):
                    continue
                hits.append({"path": str(r["path"]), "name": str(r["name"]), "excerpt": str(r["excerpt"])})
                if len(hits) >= limit:
                    break
            cursor.close()
        except sqlite3.OperationalError:
            return []
        return hits

    def total_files(self) -> int:
        """Number of searchable files (files with no readable text aren't counted)."""
        row = self._conn.execute("SELECT COUNT(*) AS cnt FROM knowledge_fts").fetchone()
        return int(row["cnt"]) if row else 0

    def close(self) -> None:
        self._conn.close()

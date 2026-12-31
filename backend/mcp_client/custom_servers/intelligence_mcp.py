"""Custom FastMCP server for Document Intelligence (PDF/DOCX/PPTX/XLSX), Memory & Semantic Search, Auto-Organize, and Reusable Workflows."""

from __future__ import annotations

import csv
import json
import os
import re
import shutil
import sys
import time
from pathlib import Path
from typing import Any

from mcp.server.fastmcp import FastMCP

_REPO_ROOT = Path(__file__).resolve().parents[3]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from backend.brain.knowledge_base import extract_document_data  # noqa: E402
from backend.brain.memory import PersistentMemoryStore, _normalize_fact_key, _read_gemini_key  # noqa: E402
from backend.config import REPO_ROOT, get_settings, is_secret_configured  # noqa: E402
from backend.mcp_client.custom_servers._stdio import run_stdio_server  # noqa: E402

mcp = FastMCP("intelligence-docs-memory")

_WORKFLOWS_FILE = REPO_ROOT / "backend" / "data" / "workflows.json"

_FILE_CATEGORY_MAP: dict[str, str] = {
    ".pdf": "Documents",
    ".doc": "Documents",
    ".docx": "Documents",
    ".txt": "Documents",
    ".md": "Documents",
    ".rtf": "Documents",
    ".xlsx": "Spreadsheets",
    ".xls": "Spreadsheets",
    ".csv": "Spreadsheets",
    ".pptx": "Presentations",
    ".ppt": "Presentations",
    ".png": "Images",
    ".jpg": "Images",
    ".jpeg": "Images",
    ".webp": "Images",
    ".gif": "Images",
    ".svg": "Images",
    ".mp4": "Media",
    ".mkv": "Media",
    ".mp3": "Media",
    ".wav": "Media",
    ".zip": "Archives_and_Installers",
    ".rar": "Archives_and_Installers",
    ".7z": "Archives_and_Installers",
    ".exe": "Archives_and_Installers",
    ".msi": "Archives_and_Installers",
    ".py": "Code_and_Data",
    ".js": "Code_and_Data",
    ".ts": "Code_and_Data",
    ".json": "Code_and_Data",
}


def _resolve_allowlisted_path(raw_path: str) -> tuple[Path | None, str | None]:
    """Resolve `raw_path` and verify it sits inside one of Settings.ALLOWLISTED_FOLDERS."""
    clean = (raw_path or "").strip()
    if not clean:
        return None, "Path must not be empty."
    candidate = Path(clean).expanduser().resolve()
    roots = get_settings().ALLOWLISTED_FOLDERS
    for root in roots:
        try:
            r_res = Path(root).expanduser().resolve()
            if candidate == r_res or candidate.is_relative_to(r_res):
                return candidate, None
        except Exception:  # noqa: BLE001
            continue
    return None, f"Path '{candidate}' is outside configured ALLOWLISTED_FOLDERS."


def _open_memory_store() -> PersistentMemoryStore:
    return PersistentMemoryStore(db_path=get_settings().MEMORY_DB_PATH)


def _ask_ai_text(prompt_text: str) -> str:
    """Generate analysis synchronously via Groq -> OpenRouter -> optional Gemini."""
    cfg = get_settings()
    try:
        from openai import OpenAI

        for key, base_url, mod in (
            (cfg.GROQ_API_KEY, cfg.GROQ_BASE_URL, cfg.GROQ_MODEL),
            (cfg.OPENROUTER_API_KEY, cfg.OPENROUTER_BASE_URL, cfg.OPENROUTER_MODEL),
        ):
            if not is_secret_configured(key):
                continue
            try:
                cli = OpenAI(api_key=key, base_url=base_url, timeout=20.0)
                comp = cli.chat.completions.create(
                    model=mod,
                    messages=[{"role": "user", "content": prompt_text}],
                    temperature=0.2,
                    max_tokens=1000,
                )
                txt = (comp.choices[0].message.content or "").strip()
                if txt:
                    return txt
            except Exception:  # noqa: BLE001
                continue
    except Exception:  # noqa: BLE001
        pass

    api_key = _read_gemini_key()
    if not api_key:
        return ""
    try:
        from google import genai

        client = genai.Client(api_key=api_key)
        for model_id in list(
            dict.fromkeys([cfg.GEMINI_FLASH_MODEL, cfg.GEMINI_PRO_MODEL, "gemini-2.5-flash"])
        ):
            try:
                resp = client.models.generate_content(model=model_id, contents=prompt_text)
                txt = (getattr(resp, "text", None) or "").strip()
                if txt:
                    return txt
            except Exception:  # noqa: BLE001
                continue
    except Exception:  # noqa: BLE001
        return ""
    return ""


_MAX_TABLE_ROWS_FOR_AI = 500
_MAX_EXCEL_CELL_CHARS = 32000
_REPORT_FORMATS = ("docx", "pdf", "xlsx", "md", "txt")
_FORMAT_ALIASES = {"word": "docx", "doc": "docx", "excel": "xlsx", "xls": "xlsx", "markdown": "md", "text": "txt"}
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]")
_RIGHT_TO_LEFT_RE = re.compile(r"[\u0590-\u08ff\ufb1d-\ufdff\ufe70-\ufefc]")


def _clean_text(value: Any) -> str:
    """Text without the invisible control characters that Word and Excel files can't store."""
    return _CONTROL_CHARS_RE.sub("", "" if value is None else str(value))


def _free_path(path: Path) -> Path:
    """`path`, or "name (1).ext" and so on when it's taken, so no existing file is ever overwritten."""
    candidate = path
    number = 1
    while candidate.exists():
        candidate = path.with_name(f"{path.stem} ({number}){path.suffix}")
        number += 1
    return candidate


def _rename_note(wanted: Path, saved: Path) -> dict[str, str]:
    if wanted == saved:
        return {}
    return {"note": f"'{wanted.name}' already exists and was left alone, so this was saved as '{saved.name}'."}


def _with_format(path: Path, fmt: str) -> Path:
    """Give `path` the right extension without mistaking "Plan v1.2" for a file type."""
    ext = path.suffix.lower().lstrip(".")
    if ext == fmt:
        return path
    if ext in _REPORT_FORMATS or ext in _FORMAT_ALIASES or ext in ("csv", "pptx", "ppt"):
        return path.with_suffix(f".{fmt}")
    return path.with_name(f"{path.name}.{fmt}")


def _as_list(value: Any) -> list[Any]:
    if value is None or value == "":
        return []
    return list(value) if isinstance(value, (list, tuple)) else [value]


def _table_rows(raw: Any) -> list[list[Any]]:
    """Turn rows given as lists or as {column: value} into an even grid."""
    rows: list[list[Any]] = []
    header: list[str] = []
    for item in _as_list(raw):
        if isinstance(item, dict):
            if not header:
                header = list(dict.fromkeys(str(k) for r in _as_list(raw) if isinstance(r, dict) for k in r))
                rows.append(list(header))
            by_name = {str(k): v for k, v in item.items()}
            rows.append([by_name.get(name, "") for name in header])
        else:
            rows.append(_as_list(item) or [""])
    width = max((len(r) for r in rows), default=0)
    return [
        [c if isinstance(c, (bool, int, float)) else _clean_text(c) for c in r] + [""] * (width - len(r)) for r in rows
    ]


def _report_sections(raw: Any) -> list[dict[str, Any]]:
    """Accept sections as objects, JSON text or plain text, and drop the ones with nothing in them."""
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            pass
    sections: list[dict[str, Any]] = []
    for item in _as_list(raw):
        if isinstance(item, str):
            try:
                parsed = json.loads(item)
            except ValueError:
                parsed = None
            item = parsed if isinstance(parsed, dict) else {"body": item}
        if not isinstance(item, dict):
            continue
        body = next((item[k] for k in ("body", "content", "text") if item.get(k)), "")
        section = {
            "heading": _clean_text(item.get("heading") or item.get("title")).strip(),
            "body": "\n".join(_clean_text(part) for part in _as_list(body)).strip(),
            "bullets": [_clean_text(b) for b in _as_list(item.get("bullets"))],
            "rows": _table_rows(item.get("rows") or item.get("table")),
        }
        if any(section.values()):
            sections.append(section)
    return sections


@mcp.tool()
def doc_read_and_extract(file_path: str, extract_tables: bool = False, max_chars: int = 24000) -> dict[str, Any]:
    """Read and extract text (plus optional structured tables) from PDF, DOCX, PPTX, XLSX, CSV, TXT, or code files."""
    target, err = _resolve_allowlisted_path(file_path)
    if err or target is None:
        return {"status": "ERROR", "error": err or "Invalid path."}
    data = extract_document_data(target)
    if data.get("status") != "SUCCESS":
        return data

    text = str(data.get("text") or "")
    cap = max(500, min(60000, int(max_chars)))
    out: dict[str, Any] = {
        "status": "SUCCESS",
        "path": data["path"],
        "name": data["name"],
        "format": data.get("format"),
        "char_count": len(text),
        "truncated": len(text) > cap,
        "text": text[:cap],
    }
    for meta_key in ("page_count", "paragraph_count", "slide_count", "sheet_names"):
        if meta_key in data:
            out[meta_key] = data[meta_key]
    if extract_tables:
        tables = data.get("tables") or []
        named = tables.items() if isinstance(tables, dict) else enumerate(tables, start=1)
        shortened = {str(name): len(rows) for name, rows in named if len(rows) > _MAX_TABLE_ROWS_FOR_AI}
        if isinstance(tables, dict):
            out["tables"] = {name: rows[:_MAX_TABLE_ROWS_FOR_AI] for name, rows in tables.items()}
        else:
            out["tables"] = [rows[:_MAX_TABLE_ROWS_FOR_AI] for rows in tables]
        if shortened:
            out["tables_note"] = (
                f"Only the first {_MAX_TABLE_ROWS_FOR_AI} rows of each table are included. Total rows: {shortened}."
            )
    return out


@mcp.tool()
def doc_summarize_or_ask(file_path: str, question: str = "") -> dict[str, Any]:
    """Summarize a document (PDF/DOCX/PPTX/XLSX/TXT) or answer a specific question using its contents."""
    target, err = _resolve_allowlisted_path(file_path)
    if err or target is None:
        return {"status": "ERROR", "error": err or "Invalid path."}
    data = extract_document_data(target)
    if data.get("status") != "SUCCESS":
        return data

    text = str(data.get("text") or "").strip()
    if not text:
        return {"status": "ERROR", "error": f"No readable text found inside '{target.name}'."}

    task_prompt = (
        f"Answer this question concisely using ONLY the document below, citing page/slide/sheet numbers when available:\nQuestion: {question.strip()}"
        if question.strip()
        else "Provide a clear, structured executive summary (key topics, facts, dates/numbers, and action items) of the document below."
    )
    answer = _ask_ai_text(f"{task_prompt}\n\nDocument ({target.name}, {data.get('format')}):\n{text[:32000]}")
    return {
        "status": "SUCCESS",
        "path": str(target),
        "format": data.get("format"),
        "question": question.strip() or "summary",
        "answer": answer or text[:2500],
        "used_ai": bool(answer),
    }


@mcp.tool()
def doc_compare(file_paths: list[str], focus: str = "") -> dict[str, Any]:
    """Compare 2 to 5 documents across PDF, DOCX, PPTX, XLSX, and TXT formats for similarities, differences, and gaps."""
    if not isinstance(file_paths, list) or len(file_paths) < 2:
        return {"status": "ERROR", "error": "Provide at least 2 file paths to compare."}

    docs_payload: list[str] = []
    meta: list[dict[str, Any]] = []
    for raw_p in file_paths[:5]:
        target, err = _resolve_allowlisted_path(str(raw_p))
        if err or target is None:
            return {"status": "ERROR", "error": err or f"Invalid path: {raw_p}"}
        data = extract_document_data(target)
        if data.get("status") != "SUCCESS":
            return {"status": "ERROR", "error": f"Failed reading '{target.name}': {data.get('error')}"}
        snippet = str(data.get("text") or "")[:10000]
        meta.append({"name": target.name, "format": data.get("format"), "chars": len(str(data.get("text") or ""))})
        docs_payload.append(f"=== DOCUMENT: {target.name} ({data.get('format')}) ===\n{snippet}")

    focus_line = f"Focus specifically on: {focus.strip()}\n" if focus.strip() else ""
    comparison = _ask_ai_text(
        f"Compare the following documents clearly: key similarities, concrete differences, missing items, and conflicting data/numbers.\n{focus_line}\n"
        + "\n\n".join(docs_payload)
    )
    return {
        "status": "SUCCESS",
        "documents": meta,
        "comparison": comparison or "AI comparison unavailable; inspect extracted metadata.",
    }


@mcp.tool()
def doc_create_report(
    output_path: str,
    title: str,
    sections: list[dict[str, Any]],
    format: str = "",
) -> dict[str, Any]:
    """Create a formatted report file (.docx, .pdf, .xlsx, .md or .txt) inside an allowlisted folder. The type follows the file name unless `format` is given. Each section is {'heading': '...', 'body': '...', 'bullets': [...], 'rows': [[...]]}. An existing file is never replaced."""
    target, err = _resolve_allowlisted_path(output_path)
    if err or target is None:
        return {"status": "ERROR", "error": err or "Invalid output_path."}

    from_name = target.suffix.lower().lstrip(".")
    fmt = (format or "").strip().lower().lstrip(".")
    fmt = fmt or (from_name if from_name in _REPORT_FORMATS or from_name in _FORMAT_ALIASES else "docx")
    fmt = _FORMAT_ALIASES.get(fmt, fmt)
    if fmt not in _REPORT_FORMATS:
        return {"status": "ERROR", "error": f"Unsupported report format '{fmt}'. Use docx, pdf, xlsx, or md."}
    clean_title = _clean_text(title).strip() or "JARVIS Report"
    secs = _report_sections(sections)
    if not secs:
        return {
            "status": "ERROR",
            "error": "The report has no content. Give each section a 'heading' plus 'body', 'bullets' or 'rows'.",
        }
    if fmt == "pdf" and _RIGHT_TO_LEFT_RE.search(clean_title + json.dumps(secs, ensure_ascii=False)):
        return {"status": "ERROR", "error": "PDF reports can't show Arabic text yet. Use format 'docx' instead."}

    wanted = _with_format(target, fmt)
    wanted.parent.mkdir(parents=True, exist_ok=True)
    target = _free_path(wanted)
    write = {"docx": _write_docx, "pdf": _write_pdf, "xlsx": _write_xlsx, "md": _write_markdown, "txt": _write_markdown}
    try:
        write[fmt](target, clean_title, secs)
    except Exception as exc:  # noqa: BLE001
        target.unlink(missing_ok=True)  # ours: the name was free when we started
        return {"status": "ERROR", "error": f"Couldn't write '{target.name}': {exc}"}
    return {
        "status": "SUCCESS",
        "path": str(target),
        "format": fmt,
        "size_bytes": target.stat().st_size,
        **_rename_note(wanted, target),
    }


def _write_docx(target: Path, title: str, sections: list[dict[str, Any]]) -> None:
    from docx import Document

    doc = Document()
    doc.add_heading(title, level=0)
    for sec in sections:
        if sec["heading"]:
            doc.add_heading(sec["heading"], level=1)
        if sec["body"]:
            doc.add_paragraph(sec["body"])
        for b in sec["bullets"]:
            doc.add_paragraph(b, style="List Bullet")
        if sec["rows"]:
            table = doc.add_table(rows=0, cols=len(sec["rows"][0]), style="Table Grid")
            for row_vals in sec["rows"]:
                for cell, val in zip(table.add_row().cells, row_vals, strict=True):
                    cell.text = str(val)
    doc.save(str(target))


def _pdf_fonts() -> tuple[str, str]:
    """Arial covers symbols and languages that the built-in PDF fonts show as black boxes."""
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    fonts = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
    try:
        pdfmetrics.registerFont(TTFont("JarvisArial", str(fonts / "arial.ttf")))
        pdfmetrics.registerFont(TTFont("JarvisArial-Bold", str(fonts / "arialbd.ttf")))
        return "JarvisArial", "JarvisArial-Bold"
    except Exception:  # noqa: BLE001
        return "Helvetica", "Helvetica-Bold"


def _write_pdf(target: Path, title: str, sections: list[dict[str, Any]]) -> None:
    from xml.sax.saxutils import escape

    from reportlab.lib import colors
    from reportlab.lib.pagesizes import LETTER, landscape
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    def _markup(text: Any) -> str:
        return escape(str(text)).replace("\n", "<br/>")

    regular, bold = _pdf_fonts()
    base = getSampleStyleSheet()
    title_style = ParagraphStyle("JTitle", parent=base["Title"], fontName=bold)
    heading_style = ParagraphStyle("JHeading", parent=base["Heading2"], fontName=bold)
    body_style = ParagraphStyle("JBody", parent=base["BodyText"], fontName=regular)
    columns = max((len(sec["rows"][0]) for sec in sections if sec["rows"]), default=0)
    doc = SimpleDocTemplate(str(target), pagesize=landscape(LETTER) if columns > 6 else LETTER, title=title)

    story: list[Any] = [Paragraph(_markup(title), title_style), Spacer(1, 14)]
    for sec in sections:
        if sec["heading"]:
            story += [Paragraph(_markup(sec["heading"]), heading_style), Spacer(1, 6)]
        if sec["body"]:
            story += [Paragraph(_markup(sec["body"]), body_style), Spacer(1, 8)]
        story += [Paragraph(f"• {_markup(b)}", body_style) for b in sec["bullets"]]
        if sec["rows"]:
            width = len(sec["rows"][0])
            size = 9 if width <= 6 else max(4, 60 // width)
            cell = ParagraphStyle(
                "JCell", parent=body_style, fontSize=size, leading=size * 1.25, spaceBefore=0, splitLongWords=1
            )
            table = Table(
                [[Paragraph(_markup(v), cell) for v in row] for row in sec["rows"]],
                colWidths=[doc.width / width] * width,
                splitInRow=1,  # a cell taller than a page continues on the next one
            )
            table.setStyle(
                TableStyle(
                    [
                        ("GRID", (0, 0), (-1, -1), 0.5, colors.grey),
                        ("BACKGROUND", (0, 0), (-1, 0), colors.whitesmoke),
                        ("VALIGN", (0, 0), (-1, -1), "TOP"),
                        ("LEFTPADDING", (0, 0), (-1, -1), 2),
                        ("RIGHTPADDING", (0, 0), (-1, -1), 2),
                    ]
                )
            )
            story += [Spacer(1, 6), table]
        story.append(Spacer(1, 8))
    doc.build(story)


def _write_xlsx(target: Path, title: str, sections: list[dict[str, Any]]) -> None:
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active or wb.create_sheet()
    ws.title = re.sub(r"[\\/*?:\[\]]", "-", title)[:30].strip(" '") or "Report"

    def _add_text(*cells: str) -> None:
        ws.append(list(cells))
        for cell in ws[ws.max_row]:
            if cell.value is not None:
                cell.data_type = "s"  # text such as "=== Notes" is not a formula

    _add_text(title)
    for sec in sections:
        if sec["heading"]:
            ws.append([None])
            _add_text(sec["heading"])
        if sec["body"]:
            for start in range(0, len(sec["body"]), _MAX_EXCEL_CELL_CHARS):
                _add_text(sec["body"][start : start + _MAX_EXCEL_CELL_CHARS])
        for b in sec["bullets"]:
            _add_text("•", b)
        for row_vals in sec["rows"]:
            ws.append(row_vals)
    wb.save(str(target))


def _write_markdown(target: Path, title: str, sections: list[dict[str, Any]]) -> None:
    lines = [f"# {title}", ""]
    for sec in sections:
        if sec["heading"]:
            lines += [f"## {sec['heading']}", ""]
        if sec["body"]:
            lines += [sec["body"], ""]
        if sec["bullets"]:
            lines += [*(f"- {b}" for b in sec["bullets"]), ""]
        if sec["rows"]:
            grid = [[str(v).replace("|", "\\|").replace("\n", "<br>") for v in row] for row in sec["rows"]]
            grid.insert(1, ["---"] * len(grid[0]))
            lines += [*(f"| {' | '.join(row)} |" for row in grid), ""]
    target.write_text("\n".join(lines), encoding="utf-8")


@mcp.tool()
def doc_create_presentation(
    output_path: str,
    title: str,
    slides: list[dict[str, Any]],
    subtitle: str = "Prepared by J.A.R.V.I.S.",
) -> dict[str, Any]:
    """Create a PowerPoint (.pptx) presentation inside an allowlisted folder. Each slide is {'title': '...', 'bullets': [...], 'notes': '...'}. An existing file is never replaced."""
    from pptx import Presentation
    from pptx.dml.color import RGBColor
    from pptx.util import Pt

    target, err = _resolve_allowlisted_path(output_path)
    if err or target is None:
        return {"status": "ERROR", "error": err or "Invalid output_path."}
    items: list[dict[str, Any]] = []
    for raw in _as_list(slides):
        item = {"body": raw} if isinstance(raw, str) else raw
        if isinstance(item, dict) and any(item.get(k) for k in ("title", "bullets", "body", "notes")):
            items.append(item)
    if not items:
        return {"status": "ERROR", "error": "The presentation has no slides. Give each one a 'title' and 'bullets'."}
    wanted = _with_format(target, "pptx")
    wanted.parent.mkdir(parents=True, exist_ok=True)
    target = _free_path(wanted)

    prs = Presentation()
    bg_dark = RGBColor(15, 23, 42)
    fg_light = RGBColor(241, 245, 249)
    accent_cyan = RGBColor(34, 211, 238)

    def _style_bg(slide: Any) -> None:
        fill = slide.background.fill
        fill.solid()
        fill.fore_color.rgb = bg_dark

    title_slide = prs.slides.add_slide(prs.slide_layouts[0])
    _style_bg(title_slide)
    if title_slide.shapes.title is not None:
        title_slide.shapes.title.text = _clean_text(title).strip() or "Presentation"
        title_slide.shapes.title.text_frame.paragraphs[0].font.color.rgb = accent_cyan
    if len(title_slide.placeholders) > 1:
        sub_ph: Any = title_slide.placeholders[1]
        sub_ph.text = _clean_text(subtitle)
        sub_ph.text_frame.paragraphs[0].font.color.rgb = fg_light

    for item in items:
        slide = prs.slides.add_slide(prs.slide_layouts[1])
        _style_bg(slide)
        if slide.shapes.title is not None:
            slide.shapes.title.text = _clean_text(item.get("title")) or "Overview"
            slide.shapes.title.text_frame.paragraphs[0].font.color.rgb = accent_cyan

        body_ph: Any = slide.placeholders[1]
        body_tf = body_ph.text_frame
        body_tf.clear()
        bullets = _as_list(item.get("bullets")) or _as_list(item.get("body"))
        for idx, b in enumerate(bullets):
            p = body_tf.paragraphs[0] if idx == 0 else body_tf.add_paragraph()
            p.text = _clean_text(b)
            p.font.size = Pt(18)
            p.font.color.rgb = fg_light
        if item.get("notes") and slide.notes_slide and slide.notes_slide.notes_text_frame:
            slide.notes_slide.notes_text_frame.text = _clean_text(item["notes"])

    prs.save(str(target))
    return {
        "status": "SUCCESS",
        "path": str(target),
        "slide_count": len(prs.slides),
        "size_bytes": target.stat().st_size,
        **_rename_note(wanted, target),
    }


@mcp.tool()
def doc_convert_format(source_path: str, target_format: str, output_path: str = "") -> dict[str, Any]:
    """Convert documents between formats (e.g., pdf/docx/pptx/xlsx/txt/md -> md/txt/docx/pdf, or csv <-> xlsx). An existing file is never replaced; the result says where it was saved."""
    src, err = _resolve_allowlisted_path(source_path)
    if err or src is None or not src.is_file():
        return {"status": "ERROR", "error": err or f"Source file not found: {source_path}"}

    dst_fmt = (target_format or "").strip().lower().lstrip(".")
    dst_fmt = _FORMAT_ALIASES.get(dst_fmt, dst_fmt)
    if not dst_fmt:
        return {"status": "ERROR", "error": "target_format must not be empty."}
    src_fmt = src.suffix.lower().lstrip(".")
    if dst_fmt == src_fmt:
        return {"status": "ERROR", "error": f"'{src.name}' is already a .{dst_fmt} file."}
    if dst_fmt not in _REPORT_FORMATS and not (src_fmt == "xlsx" and dst_fmt == "csv"):
        return {"status": "ERROR", "error": f"Can't convert .{src_fmt} files to '{dst_fmt}'."}

    if output_path.strip():
        dst, dst_err = _resolve_allowlisted_path(output_path)
        if dst_err or dst is None:
            return {"status": "ERROR", "error": dst_err or "Invalid output_path."}
        wanted = dst / f"{src.stem}.{dst_fmt}" if dst.is_dir() else _with_format(dst, dst_fmt)
    else:
        wanted = src.with_suffix(f".{dst_fmt}")
    wanted.parent.mkdir(parents=True, exist_ok=True)

    if src_fmt == "csv" and dst_fmt == "xlsx":
        from openpyxl import Workbook

        wb = Workbook()
        ws = wb.active or wb.create_sheet()
        with src.open("r", encoding="utf-8-sig", errors="ignore", newline="") as fh:
            for row in csv.reader(fh):
                ws.append([_clean_text(v) for v in row])
        dst = _free_path(wanted)
        wb.save(str(dst))
        return _converted(src, wanted, dst, dst_fmt, rows=ws.max_row)

    extracted = extract_document_data(src)
    if extracted.get("status") != "SUCCESS":
        return extracted

    if dst_fmt == "csv":
        # A CSV holds one table, so each further sheet gets a file of its own
        sheets: dict[str, list[list[str]]] = extracted.get("tables") or {}
        if not sheets:
            return {"status": "ERROR", "error": f"'{src.name}' has no data to convert."}
        saved: list[Path] = []
        for index, (sheet_name, rows) in enumerate(sheets.items()):
            safe_name = re.sub(r'[<>:"/\\|?*]', "-", sheet_name).strip(" .") or f"Sheet {index + 1}"
            path = wanted if index == 0 else wanted.with_name(f"{wanted.stem} - {safe_name}.csv")
            path = _free_path(path)
            with path.open("w", encoding="utf-8", newline="") as fh:
                csv.writer(fh).writerows(rows)
            saved.append(path)
        result = _converted(src, wanted, saved[0], dst_fmt, rows=sum(len(rows) for rows in sheets.values()))
        if len(saved) > 1:
            result["other_sheets"] = [str(p) for p in saved[1:]]
        return result

    text = str(extracted.get("text") or "")
    if not text.strip():
        return {"status": "ERROR", "error": f"No readable text found inside '{src.name}'."}
    if dst_fmt in ("txt", "md"):
        dst = _free_path(wanted)
        dst.write_text(f"# {src.stem}\n\n{text}" if dst_fmt == "md" else text, encoding="utf-8")
        return _converted(src, wanted, dst, dst_fmt)

    paragraphs = [line for line in text.splitlines() if line.strip()]
    sections = [{"heading": src.stem, "body": "\n".join(paragraphs)}]
    res = doc_create_report(str(wanted), src.stem, sections, format=dst_fmt)
    if res.get("status") == "SUCCESS":
        res["source"] = str(src)
    return res


def _converted(src: Path, wanted: Path, dst: Path, fmt: str, **extra: Any) -> dict[str, Any]:
    return {
        "status": "SUCCESS",
        "source": str(src),
        "output": str(dst),
        "format": fmt,
        **extra,
        **_rename_note(wanted, dst),
    }


def _plan_folder_organization(folder: Path) -> list[dict[str, str]]:
    moves: list[dict[str, str]] = []
    for item in folder.iterdir():
        if not item.is_file() or item.name.startswith("."):
            continue
        category = _FILE_CATEGORY_MAP.get(item.suffix.lower())
        if not category:
            continue
        dest_dir = folder / category
        dest_path = dest_dir / item.name
        if dest_path != item:
            moves.append({"file": item.name, "from": str(item), "category": category, "to": str(dest_path)})
    return moves


@mcp.tool()
def files_preview_organization(folder_path: str) -> dict[str, Any]:
    """Preview how a messy allowlisted folder would be organized by file type without moving anything."""
    folder, err = _resolve_allowlisted_path(folder_path)
    if err or folder is None or not folder.is_dir():
        return {"status": "ERROR", "error": err or f"Folder not found: {folder_path}"}
    moves = _plan_folder_organization(folder)
    return {"status": "SUCCESS", "folder": str(folder), "planned_moves_count": len(moves), "planned_moves": moves[:80]}


@mcp.tool()
def files_apply_organization(folder_path: str) -> dict[str, Any]:
    """Move top-level files in an allowlisted folder into categorized subfolders (high-risk tool gated by PreExecutionSafetyGate)."""
    folder, err = _resolve_allowlisted_path(folder_path)
    if err or folder is None or not folder.is_dir():
        return {"status": "ERROR", "error": err or f"Folder not found: {folder_path}"}
    moves = _plan_folder_organization(folder)
    moved_count = 0
    for m in moves:
        src = Path(m["from"])
        dst = Path(m["to"])
        dst.parent.mkdir(parents=True, exist_ok=True)
        if dst.exists():
            dst = dst.with_name(f"{dst.stem}_{int(time.time())}{dst.suffix}")
        shutil.move(str(src), str(dst))
        moved_count += 1
    return {"status": "SUCCESS", "folder": str(folder), "moved_count": moved_count, "moves": moves[:50]}


@mcp.tool()
def memory_search(
    query: str,
    project: str = "",
    include_conversations: bool = True,
    limit: int = 8,
) -> dict[str, Any]:
    """Perform semantic & full-text search across long-term user facts, project memories, and past conversation history."""
    store = _open_memory_store()
    try:
        res = store.semantic_search(
            query,
            project=project.strip() or None,
            include_conversations=include_conversations,
            limit=limit,
        )
        return {"status": "SUCCESS", **res}
    finally:
        store.close()


@mcp.tool()
def memory_manage(
    action: str,
    key: str = "",
    value: str = "",
    category: str = "general",
    project: str = "",
) -> dict[str, Any]:
    """List, create/update ('set'), or delete ('delete') persistent memories, optionally scoped to a specific project ('global' for facts that belong to none)."""
    act = (action or "").strip().lower()
    store = _open_memory_store()
    try:
        if act == "list":
            facts = store.get_all_facts(project=project.strip() or None)
            return {"status": "SUCCESS", "projects": store.get_projects(), "count": len(facts), "facts": facts}
        if act == "set":
            ok = store.upsert_fact(key, value, category=category, project=project, compute_embedding=True)
            return {"status": "SUCCESS" if ok else "ERROR", "key": key, **({"project": project} if project else {})}
        if act == "delete":
            if store.delete_fact(key, project):
                return {"status": "SUCCESS", "deleted_key": key, "found": True}
            elsewhere = [f["project"] for f in store.get_all_facts() if f["key"] == _normalize_fact_key(key)]
            hint = f" It exists in: {', '.join(elsewhere)}. Say which project." if elsewhere else ""
            return {"status": "ERROR", "error": f"No fact named '{key}' was deleted.{hint}", "found": False}
        return {"status": "ERROR", "error": "Supported actions: list, set, delete."}
    finally:
        store.close()


@mcp.tool()
def memory_daily_summary(date_str: str = "", regenerate: bool = False) -> dict[str, Any]:
    """Get or generate a daily activity summary for today or a specified ISO date (YYYY-MM-DD)."""
    store = _open_memory_store()
    try:
        if not regenerate:
            existing = store.get_daily_summary(date_str or None)
            if existing is not None:
                return {"status": "SUCCESS", **existing}
        summary = store.generate_daily_summary(date_str or None, force_refresh=True)
        return {"status": "SUCCESS", **summary}
    finally:
        store.close()


def _load_workflows() -> dict[str, Any]:
    if not _WORKFLOWS_FILE.is_file():
        return {}
    try:
        data = json.loads(_WORKFLOWS_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def _save_workflows(data: dict[str, Any]) -> None:
    _WORKFLOWS_FILE.parent.mkdir(parents=True, exist_ok=True)
    _WORKFLOWS_FILE.write_text(json.dumps(data, indent=2), encoding="utf-8")


@mcp.tool()
def workflow_save(name: str, description: str, steps: list[str]) -> dict[str, Any]:
    """Save a repeatable multi-app or repetitive workflow recipe by name so JARVIS can replay it anytime."""
    clean_name = re.sub(r"[^a-zA-Z0-9_-]+", "_", (name or "").strip().lower()).strip("_")
    if not clean_name or not steps:
        return {"status": "ERROR", "error": "Provide a valid workflow name and non-empty list of steps."}
    data = _load_workflows()
    data[clean_name] = {
        "name": clean_name,
        "description": (description or clean_name).strip(),
        "steps": [str(s).strip() for s in steps if str(s).strip()],
        "updated_at": time.time(),
    }
    _save_workflows(data)
    return {"status": "SUCCESS", "workflow": data[clean_name]}


@mcp.tool()
def workflow_list() -> dict[str, Any]:
    """List all saved reusable JARVIS multi-app workflows."""
    data = _load_workflows()
    return {"status": "SUCCESS", "count": len(data), "workflows": list(data.values())}


@mcp.tool()
def workflow_get(name: str) -> dict[str, Any]:
    """Retrieve a saved workflow recipe by name to execute its ordered steps across applications."""
    clean_name = re.sub(r"[^a-zA-Z0-9_-]+", "_", (name or "").strip().lower()).strip("_")
    data = _load_workflows()
    wf = data.get(clean_name)
    if wf is None:
        return {"status": "ERROR", "error": f"Workflow '{name}' not found.", "available": list(data.keys())}
    return {"status": "SUCCESS", "workflow": wf}


@mcp.tool()
def workflow_delete(name: str) -> dict[str, Any]:
    """Delete a saved workflow by name."""
    clean_name = re.sub(r"[^a-zA-Z0-9_-]+", "_", (name or "").strip().lower()).strip("_")
    data = _load_workflows()
    if clean_name not in data:
        return {"status": "ERROR", "error": f"Workflow '{name}' not found."}
    del data[clean_name]
    _save_workflows(data)
    return {"status": "SUCCESS", "deleted": clean_name}


def main() -> None:
    """Run the Document Intelligence, Memory & Workflow MCP server over stdio."""
    run_stdio_server(mcp)


if __name__ == "__main__":
    main()

"""Custom FastMCP server for Document Intelligence (PDF/DOCX/PPTX/XLSX), Memory & Semantic Search, Auto-Organize, and Reusable Workflows."""

from __future__ import annotations

import csv
import json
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
from backend.brain.memory import PersistentMemoryStore, _read_gemini_key  # noqa: E402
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
        out["tables"] = data.get("tables", [])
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
    format: str = "docx",
) -> dict[str, Any]:
    """Create a formatted report file (.docx, .pdf, .xlsx, or .md) inside an allowlisted folder. Each section is {'heading': '...', 'body': '...', 'bullets': [...], 'rows': [[...]]}."""
    target, err = _resolve_allowlisted_path(output_path)
    if err or target is None:
        return {"status": "ERROR", "error": err or "Invalid output_path."}

    fmt = (format or target.suffix.lstrip(".") or "docx").strip().lower()
    if target.suffix.lower() != f".{fmt}":
        target = target.with_suffix(f".{fmt}")
    target.parent.mkdir(parents=True, exist_ok=True)
    clean_title = (title or "JARVIS Report").strip()
    secs = sections if isinstance(sections, list) else []

    if fmt == "docx":
        from docx import Document

        doc = Document()
        doc.add_heading(clean_title, level=0)
        for sec in secs:
            if not isinstance(sec, dict):
                continue
            if sec.get("heading"):
                doc.add_heading(str(sec["heading"]), level=1)
            if sec.get("body"):
                doc.add_paragraph(str(sec["body"]))
            for b in sec.get("bullets") or []:
                doc.add_paragraph(str(b), style="List Bullet")
            rows = sec.get("rows")
            if isinstance(rows, list) and rows and isinstance(rows[0], list):
                table = doc.add_table(rows=len(rows), cols=len(rows[0]))
                for r_idx, row_vals in enumerate(rows):
                    for c_idx, val in enumerate(row_vals):
                        table.cell(r_idx, c_idx).text = str(val)
        doc.save(str(target))
    elif fmt == "pdf":
        from reportlab.lib.pagesizes import LETTER
        from reportlab.lib.styles import getSampleStyleSheet
        from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer

        styles = getSampleStyleSheet()
        story: list[Any] = [Paragraph(clean_title, styles["Title"]), Spacer(1, 14)]
        for sec in secs:
            if not isinstance(sec, dict):
                continue
            if sec.get("heading"):
                story.append(Paragraph(str(sec["heading"]), styles["Heading2"]))
                story.append(Spacer(1, 6))
            if sec.get("body"):
                story.append(Paragraph(str(sec["body"]).replace("\n", "<br/>"), styles["BodyText"]))
                story.append(Spacer(1, 8))
            for b in sec.get("bullets") or []:
                story.append(Paragraph(f"• {b}", styles["BodyText"]))
            story.append(Spacer(1, 8))
        SimpleDocTemplate(str(target), pagesize=LETTER).build(story)
    elif fmt == "xlsx":
        from openpyxl import Workbook

        wb = Workbook()
        ws = wb.active or wb.create_sheet()
        ws.title = clean_title[:30] or "Report"
        ws.append([clean_title])
        for sec in secs:
            if not isinstance(sec, dict):
                continue
            if sec.get("heading"):
                ws.append([])
                ws.append([str(sec["heading"])])
            if sec.get("body"):
                ws.append([str(sec["body"])])
            for b in sec.get("bullets") or []:
                ws.append(["•", str(b)])
            for row_vals in sec.get("rows") or []:
                if isinstance(row_vals, list):
                    ws.append([str(v) for v in row_vals])
        wb.save(str(target))
    elif fmt in ("md", "txt"):
        lines = [f"# {clean_title}", ""]
        for sec in secs:
            if not isinstance(sec, dict):
                continue
            if sec.get("heading"):
                lines.append(f"## {sec['heading']}")
            if sec.get("body"):
                lines.append(str(sec["body"]))
            for b in sec.get("bullets") or []:
                lines.append(f"- {b}")
            lines.append("")
        target.write_text("\n".join(lines), encoding="utf-8")
    else:
        return {"status": "ERROR", "error": f"Unsupported report format '{fmt}'. Use docx, pdf, xlsx, or md."}

    return {"status": "SUCCESS", "path": str(target), "format": fmt, "size_bytes": target.stat().st_size}


@mcp.tool()
def doc_create_presentation(
    output_path: str,
    title: str,
    slides: list[dict[str, Any]],
    subtitle: str = "Prepared by J.A.R.V.I.S.",
) -> dict[str, Any]:
    """Create a PowerPoint (.pptx) presentation inside an allowlisted folder. Each slide is {'title': '...', 'bullets': [...], 'notes': '...'}."""
    from pptx import Presentation
    from pptx.dml.color import RGBColor
    from pptx.util import Pt

    target, err = _resolve_allowlisted_path(output_path)
    if err or target is None:
        return {"status": "ERROR", "error": err or "Invalid output_path."}
    if target.suffix.lower() != ".pptx":
        target = target.with_suffix(".pptx")
    target.parent.mkdir(parents=True, exist_ok=True)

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
        title_slide.shapes.title.text = (title or "Presentation").strip()
        title_slide.shapes.title.text_frame.paragraphs[0].font.color.rgb = accent_cyan
    if len(title_slide.placeholders) > 1:
        sub_ph: Any = title_slide.placeholders[1]
        sub_ph.text = subtitle or ""
        sub_ph.text_frame.paragraphs[0].font.color.rgb = fg_light

    for item in slides if isinstance(slides, list) else []:
        if not isinstance(item, dict):
            continue
        slide = prs.slides.add_slide(prs.slide_layouts[1])
        _style_bg(slide)
        if slide.shapes.title is not None:
            slide.shapes.title.text = str(item.get("title") or "Overview")
            slide.shapes.title.text_frame.paragraphs[0].font.color.rgb = accent_cyan

        body_ph: Any = slide.placeholders[1]
        body_tf = body_ph.text_frame
        body_tf.clear()
        bullets = item.get("bullets") or ([item["body"]] if item.get("body") else [])
        for idx, b in enumerate(bullets):
            p = body_tf.paragraphs[0] if idx == 0 else body_tf.add_paragraph()
            p.text = str(b)
            p.font.size = Pt(18)
            p.font.color.rgb = fg_light
        if item.get("notes") and slide.notes_slide and slide.notes_slide.notes_text_frame:
            slide.notes_slide.notes_text_frame.text = str(item["notes"])

    prs.save(str(target))
    return {
        "status": "SUCCESS",
        "path": str(target),
        "slide_count": len(prs.slides),
        "size_bytes": target.stat().st_size,
    }


@mcp.tool()
def doc_convert_format(source_path: str, target_format: str, output_path: str = "") -> dict[str, Any]:
    """Convert documents between formats (e.g., pdf/docx/pptx/xlsx/txt/md -> md/txt/docx/pdf, or csv <-> xlsx)."""
    src, err = _resolve_allowlisted_path(source_path)
    if err or src is None or not src.is_file():
        return {"status": "ERROR", "error": err or f"Source file not found: {source_path}"}

    dst_fmt = (target_format or "").strip().lower().lstrip(".")
    if not dst_fmt:
        return {"status": "ERROR", "error": "target_format must not be empty."}

    if output_path.strip():
        dst, dst_err = _resolve_allowlisted_path(output_path)
        if dst_err or dst is None:
            return {"status": "ERROR", "error": dst_err or "Invalid output_path."}
    else:
        dst = src.with_suffix(f".{dst_fmt}")

    src_fmt = src.suffix.lower().lstrip(".")
    if src_fmt == "csv" and dst_fmt == "xlsx":
        from openpyxl import Workbook

        wb = Workbook()
        ws = wb.active or wb.create_sheet()
        with src.open("r", encoding="utf-8", errors="ignore", newline="") as fh:
            for row in csv.reader(fh):
                ws.append(row)
        dst.parent.mkdir(parents=True, exist_ok=True)
        wb.save(str(dst))
        return {"status": "SUCCESS", "source": str(src), "output": str(dst), "format": dst_fmt}

    if src_fmt == "xlsx" and dst_fmt == "csv":
        data = extract_document_data(src)
        tables = data.get("tables") or {}
        first_sheet_rows = next(iter(tables.values()), []) if isinstance(tables, dict) else []
        dst.parent.mkdir(parents=True, exist_ok=True)
        with dst.open("w", encoding="utf-8", newline="") as fh:
            csv.writer(fh).writerows(first_sheet_rows)
        return {"status": "SUCCESS", "source": str(src), "output": str(dst), "format": dst_fmt}

    extracted = extract_document_data(src)
    if extracted.get("status") != "SUCCESS":
        return extracted
    text = str(extracted.get("text") or "")
    paragraphs = [line for line in text.splitlines() if line.strip()]
    if dst_fmt in ("txt", "md"):
        dst.parent.mkdir(parents=True, exist_ok=True)
        content = f"# {src.stem}\n\n{text}" if dst_fmt == "md" else text
        dst.write_text(content, encoding="utf-8")
        return {"status": "SUCCESS", "source": str(src), "output": str(dst), "format": dst_fmt}

    sections = [{"heading": src.stem, "body": "\n".join(paragraphs)}]
    res = doc_create_report(str(dst), src.stem, sections, format=dst_fmt)
    if res.get("status") == "SUCCESS":
        res["source"] = str(src)
    return res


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
    project: str = "global",
) -> dict[str, Any]:
    """List, create/update ('set'), or delete ('delete') persistent memories, optionally scoped to a specific project."""
    act = (action or "").strip().lower()
    store = _open_memory_store()
    try:
        if act == "list":
            facts = store.get_all_facts(project=project.strip() or None)
            return {"status": "SUCCESS", "projects": store.get_projects(), "count": len(facts), "facts": facts}
        if act == "set":
            ok = store.upsert_fact(key, value, category=category, project=project or "global", compute_embedding=True)
            return {"status": "SUCCESS" if ok else "ERROR", "key": key, "project": project or "global"}
        if act == "delete":
            ok = store.delete_fact(key)
            return {"status": "SUCCESS" if ok else "ERROR", "deleted_key": key, "found": ok}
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

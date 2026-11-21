"""Personal knowledge & university study engine: lecture import, course summaries, quizzes/exams, flashcards, weak topics, interactive HTML labs."""

from __future__ import annotations

import datetime as dt
import json
import re
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from backend.brain.knowledge_base import LocalKnowledgeBase, extract_document_data
from backend.brain.research_engine import llm_generate_with_fallback
from backend.config import REPO_ROOT

_STUDY_DB_PATH = REPO_ROOT / "backend" / "data" / "study_assistant.db"
_INTERACTIVE_DIR = REPO_ROOT / "backend" / "data" / "study_materials"


class StudyAssistantStore:
    """SQLite store for imported university lectures, flashcards, quizzes/practice exams, and learning progress."""

    def __init__(self, db_path: Path | None = None) -> None:
        self.db_path = db_path or _STUDY_DB_PATH
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock, self._conn:
            self._conn.execute("PRAGMA journal_mode=WAL;")
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS lectures (
                    id TEXT PRIMARY KEY,
                    course TEXT NOT NULL,
                    title TEXT NOT NULL,
                    file_path TEXT NOT NULL,
                    summary TEXT NOT NULL DEFAULT '',
                    content TEXT NOT NULL,
                    imported_at REAL NOT NULL
                );
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS flashcards (
                    id TEXT PRIMARY KEY,
                    course TEXT NOT NULL,
                    front TEXT NOT NULL,
                    back TEXT NOT NULL,
                    mastered INTEGER NOT NULL DEFAULT 0,
                    created_at REAL NOT NULL
                );
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS quiz_attempts (
                    id TEXT PRIMARY KEY,
                    course TEXT NOT NULL,
                    topic TEXT NOT NULL,
                    score_percent REAL NOT NULL,
                    weak_points_json TEXT NOT NULL DEFAULT '[]',
                    recorded_at REAL NOT NULL
                );
                """
            )

    async def import_lecture(self, file_path: str, course_name: str = "", lecture_title: str = "") -> dict[str, Any]:
        """Import a PDF/PPTX/DOCX/TXT university lecture, summarize it, and index into LocalKnowledgeBase."""
        path = Path(file_path).expanduser().resolve()
        extracted = extract_document_data(path)
        if extracted.get("status") != "SUCCESS":
            return extracted
        text = str(extracted.get("text") or "").strip()
        if not text:
            return {"status": "ERROR", "error": f"No text extracted from '{path.name}'."}

        course = (course_name or path.parent.name or "General").strip()
        title = (lecture_title or path.stem).strip()
        summary, _ = await llm_generate_with_fallback(
            f"Summarize this university lecture for '{course}' ('{title}') into structured key concepts, formulas/definitions, and exam-important points:\n\n{text[:18000]}"
        )
        lid = f"lec_{uuid.uuid4().hex[:8]}"
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO lectures (id, course, title, file_path, summary, content, imported_at) VALUES (?, ?, ?, ?, ?, ?, ?);",
                (lid, course, title, str(path), summary or text[:1500], text[:80000], round(time.time(), 3)),
            )

        kb = LocalKnowledgeBase()
        try:
            kb.index_folder(path.parent)
        finally:
            kb.close()

        return {
            "status": "SUCCESS",
            "lecture_id": lid,
            "course": course,
            "title": title,
            "format": extracted.get("format"),
            "chars_imported": len(text),
            "summary": summary or text[:1500],
        }

    def list_lectures(self, course_name: str = "") -> list[dict[str, Any]]:
        with self._lock:
            if course_name.strip():
                rows = self._conn.execute(
                    "SELECT id, course, title, file_path, summary, imported_at FROM lectures WHERE LOWER(course) LIKE ? ORDER BY imported_at DESC;",
                    (f"%{course_name.strip().lower()}%",),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT id, course, title, file_path, summary, imported_at FROM lectures ORDER BY course ASC, imported_at DESC;"
                ).fetchall()
        return [dict(r) for r in rows]

    def search_lectures(self, query: str, course_name: str = "") -> dict[str, Any]:
        """Search imported lecture slides/notes plus the local Knowledge Base FTS5 index."""
        q_low = (query or "").strip().lower()
        hits: list[dict[str, Any]] = []
        with self._lock:
            rows = self._conn.execute("SELECT id, course, title, file_path, content FROM lectures;").fetchall()
        for r in rows:
            if course_name.strip() and course_name.strip().lower() not in r["course"].lower():
                continue
            txt = r["content"] or ""
            pos = txt.lower().find(q_low) if q_low else 0
            if pos != -1:
                start = max(0, pos - 120)
                hits.append(
                    {
                        "source": "imported_lecture",
                        "course": r["course"],
                        "title": r["title"],
                        "path": r["file_path"],
                        "excerpt": txt[start : start + 420],
                    }
                )
        kb = LocalKnowledgeBase()
        try:
            kb_hits = kb.search(query, max_results=6)
        finally:
            kb.close()
        return {"status": "SUCCESS", "query": query, "lecture_hits": hits[:8], "knowledge_hits": kb_hits}

    def _gather_course_context(self, topic_or_course: str) -> str:
        lecs = self.list_lectures(topic_or_course)
        if not lecs:
            kb = LocalKnowledgeBase()
            try:
                hits = kb.search(topic_or_course, max_results=5)
            finally:
                kb.close()
            return "\n\n".join(f"{h['name']}: {h['excerpt']}" for h in hits)

        with self._lock:
            rows = self._conn.execute(
                "SELECT title, summary, content FROM lectures WHERE LOWER(course) LIKE ? ORDER BY imported_at DESC LIMIT 6;",
                (f"%{topic_or_course.strip().lower()}%",),
            ).fetchall()
        return "\n\n".join(f"Lecture: {r['title']}\n{r['summary'] or r['content'][:3000]}" for r in rows)

    async def summarize_course(self, course_name: str) -> dict[str, Any]:
        ctx = self._gather_course_context(course_name)
        if not ctx.strip():
            return {"status": "ERROR", "error": f"No lectures or indexed materials found for '{course_name}'."}
        summary, model = await llm_generate_with_fallback(
            f"Create a cohesive course mastery guide & summary for '{course_name}' covering core modules, key formulas/algorithms, and likely exam topics:\n\n{ctx[:22000]}"
        )
        return {"status": "SUCCESS", "course": course_name, "summary": summary or ctx[:2000], "model_used": model}

    async def generate_quiz_or_exam(self, topic_or_course: str, num_questions: int = 5, mode: str = "quiz") -> dict[str, Any]:
        ctx = self._gather_course_context(topic_or_course)
        count = max(2, min(20, int(num_questions)))
        label = "practice midterm/final exam (mix of MCQs and short conceptual questions)" if "exam" in mode.lower() else "study quiz"
        raw, model = await llm_generate_with_fallback(
            f"Generate a {count}-question {label} on '{topic_or_course}'. "
            f"Use this course material when relevant:\n{ctx[:12000]}\n\n"
            'Return ONLY valid JSON: {"title": "...", "questions": [{"id": 1, "question": "...", "options": ["A) ...", "B) ...", "C) ...", "D) ..."], "answer": "A", "explanation": "...", "topic": "..."}]}',
            json_mode=True,
        )
        parsed: dict[str, Any] = {}
        try:
            m = re.search(r"\{.*\}", raw, flags=re.DOTALL)
            if m:
                parsed = json.loads(m.group(0))
        except Exception:  # noqa: BLE001
            parsed = {}
        return {
            "status": "SUCCESS",
            "mode": mode,
            "course_or_topic": topic_or_course,
            "quiz": parsed or {"raw": raw},
            "model_used": model,
        }

    async def create_flashcards(self, topic_or_course: str, count: int = 8) -> dict[str, Any]:
        ctx = self._gather_course_context(topic_or_course)
        num = max(2, min(25, int(count)))
        raw, model = await llm_generate_with_fallback(
            f"Create {num} concise, high-yield study flashcards for '{topic_or_course}'. Material:\n{ctx[:12000]}\n\n"
            'Return ONLY valid JSON: {"cards": [{"front": "Question / term", "back": "Concise clear answer"}]}',
            json_mode=True,
        )
        cards: list[dict[str, str]] = []
        try:
            m = re.search(r"\{.*\}", raw, flags=re.DOTALL)
            if m:
                cards = json.loads(m.group(0)).get("cards") or []
        except Exception:  # noqa: BLE001
            cards = []

        now = round(time.time(), 3)
        saved_ids: list[str] = []
        with self._lock, self._conn:
            for c in cards:
                if not isinstance(c, dict) or not c.get("front") or not c.get("back"):
                    continue
                cid = f"fc_{uuid.uuid4().hex[:8]}"
                self._conn.execute(
                    "INSERT INTO flashcards (id, course, front, back, mastered, created_at) VALUES (?, ?, ?, ?, 0, ?);",
                    (cid, topic_or_course.strip(), str(c["front"]), str(c["back"]), now),
                )
                saved_ids.append(cid)
        return {"status": "SUCCESS", "course_or_topic": topic_or_course, "count": len(saved_ids), "cards": cards, "model_used": model}

    async def explain_concept(self, concept: str, course_name: str = "") -> dict[str, Any]:
        ctx = self._gather_course_context(course_name or concept)
        ans, model = await llm_generate_with_fallback(
            f"Explain '{concept}' clearly to an engineering/CS student: (1) intuitive analogy, (2) exact technical definition/math/code, (3) common exam pitfall.\n"
            f"Course notes context:\n{ctx[:8000]}"
        )
        return {"status": "SUCCESS", "concept": concept, "explanation": ans, "model_used": model}

    def track_progress_and_weak_topics(self, action: str = "summary", *, course_name: str = "", topic: str = "", score_percent: float = 0.0, weak_points: list[str] | None = None) -> dict[str, Any]:
        act = (action or "summary").strip().lower()
        if act == "log_score":
            aid = f"qa_{uuid.uuid4().hex[:8]}"
            pct = max(0.0, min(100.0, float(score_percent)))
            with self._lock, self._conn:
                self._conn.execute(
                    "INSERT INTO quiz_attempts (id, course, topic, score_percent, weak_points_json, recorded_at) VALUES (?, ?, ?, ?, ?, ?);",
                    (aid, course_name.strip() or "General", topic.strip() or "Mixed", pct, json.dumps(weak_points or []), round(time.time(), 3)),
                )
            return {"status": "SUCCESS", "attempt_id": aid, "score_percent": pct}

        with self._lock:
            attempts = [dict(r) for r in self._conn.execute("SELECT * FROM quiz_attempts ORDER BY recorded_at DESC;").fetchall()]
            lectures = [dict(r) for r in self._conn.execute("SELECT course, COUNT(*) AS cnt FROM lectures GROUP BY course;").fetchall()]
            fc_row = self._conn.execute("SELECT COUNT(*) AS total, SUM(mastered) AS mastered FROM flashcards;").fetchone()

        weak_topics: list[dict[str, Any]] = []
        for a in attempts:
            if float(a["score_percent"]) < 75.0:
                weak_topics.append({"course": a["course"], "topic": a["topic"], "score": a["score_percent"], "weak_points": json.loads(a["weak_points_json"] or "[]")})
        avg_score = round(sum(float(a["score_percent"]) for a in attempts) / len(attempts), 1) if attempts else None
        return {
            "status": "SUCCESS",
            "lectures_by_course": lectures,
            "flashcards_total": int(fc_row["total"] or 0) if fc_row else 0,
            "flashcards_mastered": int(fc_row["mastered"] or 0) if fc_row else 0,
            "quiz_attempts_count": len(attempts),
            "average_score_percent": avg_score,
            "weak_topics": weak_topics[:10],
        }

    async def create_interactive_study_html(self, topic_or_course: str, output_path: str = "") -> dict[str, Any]:
        """Generate a self-contained interactive HTML study module with flip flashcards + auto-graded quiz."""
        fc_res = await self.create_flashcards(topic_or_course, count=6)
        quiz_res = await self.generate_quiz_or_exam(topic_or_course, num_questions=4, mode="quiz")
        cards_json = json.dumps(fc_res.get("cards") or [])
        questions_json = json.dumps((quiz_res.get("quiz") or {}).get("questions") or [])

        if output_path.strip():
            out_file = Path(output_path.strip()).expanduser().resolve()
        else:
            _INTERACTIVE_DIR.mkdir(parents=True, exist_ok=True)
            slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", topic_or_course.lower()).strip("_")[:40] or "study"
            out_file = _INTERACTIVE_DIR / f"{slug}_lab.html"
        out_file.parent.mkdir(parents=True, exist_ok=True)

        html_doc = f"""<!doctype html>
<html lang="en">
<head><meta charset="utf-8"><title>{topic_or_course} — Interactive Study Lab</title>
<style>
body{{font-family:system-ui,sans-serif;background:#090d16;color:#e2e8f0;max-width:900px;margin:40px auto;padding:0 20px}}
h1,h2{{color:#22d3ee}} .grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(250px,1fr));gap:14px}}
.card{{background:#111827;border:1px solid #1e293b;border-radius:12px;padding:16px;cursor:pointer;transition:.2s}}
.card:hover{{border-color:#22d3ee}} .qbox{{background:#111827;border:1px solid #1e293b;border-radius:12px;padding:16px;margin-bottom:14px}}
button{{background:#0891b2;color:#fff;border:none;padding:8px 14px;border-radius:8px;cursor:pointer;margin-top:8px}}
</style></head>
<body>
<h1>{topic_or_course} — Interactive Study Lab</h1>
<h2>Flashcards (Click to Flip)</h2><div id="cards" class="grid"></div>
<h2>Interactive Self-Quiz</h2><div id="quiz"></div><div id="score"></div>
<script>
const cards={cards_json}; const questions={questions_json};
const cd=document.getElementById('cards');
cards.forEach(c=>{{let f=true; const d=document.createElement('div'); d.className='card'; d.innerHTML='<b>Q:</b> '+c.front;
d.onclick=()=>{{f=!f; d.innerHTML=f?'<b>Q:</b> '+c.front:'<b>A:</b> '+c.back;}}; cd.appendChild(d);}});
const qd=document.getElementById('quiz');
questions.forEach((q,i)=>{{const b=document.createElement('div'); b.className='qbox';
b.innerHTML='<div><b>'+(i+1)+'. '+q.question+'</b></div>'+(q.options||[]).map(o=>`<label style="display:block;margin:4px 0"><input type="radio" name="q${{i}}" value="${{o[0]}}"> ${{o}}</label>`).join('');
qd.appendChild(b);}});
const btn=document.createElement('button'); btn.textContent='Grade Quiz';
btn.onclick=()=>{{let s=0; questions.forEach((q,i)=>{{const sel=document.querySelector(`input[name="q${{i}}"]:checked`); if(sel && sel.value===String(q.answer||'')[0]) s++;}});
document.getElementById('score').innerHTML='<h3>Score: '+s+' / '+questions.length+'</h3>';}};
qd.appendChild(btn);
</script></body></html>"""
        out_file.write_text(html_doc, encoding="utf-8")
        return {"status": "SUCCESS", "path": str(out_file), "flashcards": len(fc_res.get("cards") or []), "questions": len((quiz_res.get("quiz") or {}).get("questions") or [])}

    def close(self) -> None:
        with self._lock:
            self._conn.close()

"""Regression tests for data bugs 19-25 in BUG_REPORT.md: nothing gets lost, overwritten or left out."""

from __future__ import annotations

import csv
import json
import os
import sqlite3
from pathlib import Path
from typing import Any

import pytest
from docx import Document
from openpyxl import Workbook, load_workbook
from pypdf import PdfReader

from backend.brain import agents
from backend.brain.knowledge_base import LocalKnowledgeBase, extract_document_data
from backend.brain.memory import ConversationMemory, PersistentMemoryStore
from backend.brain.prompts import parse_jarvis_output
from backend.brain.router import HybridBrainRouter
from backend.config import Settings
from backend.mcp_client.custom_servers import intelligence_mcp as docs
from backend.mcp_client.custom_servers import system_mcp


@pytest.fixture(autouse=True)
def _allow_tmp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(docs, "get_settings", lambda: Settings(_env_file=None, ALLOWLISTED_FOLDERS=[tmp_path]))


def _read_csv(path: str | Path) -> list[list[str]]:
    with Path(path).open(encoding="utf-8", newline="") as fh:
        return list(csv.reader(fh))


def _workbook(path: Path, sheets: dict[str, list[list[Any]]]) -> Path:
    wb = Workbook()
    wb.remove(wb.active)
    for name, rows in sheets.items():
        ws = wb.create_sheet(name)
        for row in rows:
            ws.append(row)
    wb.save(path)
    return path


# Bug 19: rows lost when converting


def test_excel_to_csv_keeps_every_row_and_sheet(tmp_path: Path) -> None:
    src = _workbook(tmp_path / "sales.xlsx", {"Sales": [[f"r{i}", i] for i in range(1200)], "Q1/Q2".replace("/", "+"): [["a", "b"]]})
    res = docs.doc_convert_format(str(src), "csv")
    assert res["status"] == "SUCCESS" and res["rows"] == 1201
    rows = _read_csv(res["output"])
    assert len(rows) == 1200 and rows[-1] == ["r1199", "1199"]
    assert _read_csv(res["other_sheets"][0]) == [["a", "b"]]


def test_csv_to_excel_keeps_every_row(tmp_path: Path) -> None:
    src = tmp_path / "in.csv"
    with src.open("w", encoding="utf-8-sig", newline="") as fh:
        csv.writer(fh).writerows([["name", "note"], *[[f"n{i}", "two\nlines"] for i in range(900)]])
    res = docs.doc_convert_format(str(src), "xlsx")
    ws = load_workbook(res["output"]).active
    assert ws.max_row == 901
    assert ws["A1"].value == "name" and ws["B901"].value == "two\nlines"
    assert len(extract_document_data(src)["tables"][0]) == 901


def test_long_tables_shown_to_the_ai_say_they_are_shortened(tmp_path: Path) -> None:
    src = _workbook(tmp_path / "big.xlsx", {"Data": [[i] for i in range(700)]})
    res = docs.doc_read_and_extract(str(src), extract_tables=True)
    assert len(res["tables"]["Data"]) == 500
    assert "700" in res["tables_note"]


# Bug 20: "new session" erased all history


def _router(store: PersistentMemoryStore) -> HybridBrainRouter:
    class _NoModel:
        def __getattr__(self, _name: str) -> Any:
            raise RuntimeError("the model was asked")

    return HybridBrainRouter(
        Settings(_env_file=None), fact_store=store, memory=ConversationMemory(store=store),
        groq_client=_NoModel(), openrouter_client=_NoModel(),
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "said", ["Clear memory.", "new session", "New session!", "Jarvis, reset the conversation please.", "Start a new chat"]
)
async def test_new_conversation_keeps_history(tmp_path: Path, said: str) -> None:
    store = PersistentMemoryStore(tmp_path / "m.db")
    router = _router(store)
    router.memory.add_exchange("the wifi code is on the fridge", "Noted, Sir.")
    res = await router.process_turn(said)
    assert "fresh conversation" in res["spoken_response"]
    assert router.memory.turns == []
    assert store.total_turns_count() == 1
    assert store.search_conversations("wifi")

    # A restart must not bring the old conversation back, but must keep the new one
    assert ConversationMemory(store=store).turns == []
    router.memory.add_exchange("hello again", "Hello, Sir.")
    assert [t["user"] for t in ConversationMemory(store=store).turns] == ["hello again"]
    assert len(store.get_recent_turns()) == 2
    store.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("said", ["Clear memory of my old address", "Start a new session in Antigravity", "What is a new session?"])
async def test_other_requests_do_not_reset(said: str) -> None:
    store = PersistentMemoryStore()
    router = _router(store)
    router.memory.add_exchange("hi", "Hello, Sir.")
    with pytest.raises(RuntimeError):
        await router.process_turn(said)
    assert len(router.memory.turns) == 1


# Bug 21: facts of one project overwriting another's


def test_projects_can_share_a_fact_name() -> None:
    store = PersistentMemoryStore()
    store.upsert_fact("deadline", "May", project="Alpha")
    store.upsert_fact("deadline", "June", project="Beta")
    store.upsert_fact("deadline", "July", project="alpha")  # same project, different capitals
    assert {f["project"]: f["value"] for f in store.get_all_facts()} == {"Alpha": "July", "Beta": "June"}

    assert store.delete_fact("deadline") is False  # which one?
    assert store.delete_fact("beta/deadline") is True
    assert store.delete_fact("deadline") is True  # only one left
    assert store.fact_count() == 0


def test_updating_a_project_fact_by_voice_keeps_its_project() -> None:
    store = PersistentMemoryStore()
    store.upsert_fact("deadline", "May", project="alpha")

    def _say(**update: str) -> None:
        reply = {"spoken_response": "Saved.", "memory_updates": [update]}
        store.upsert_facts(parse_jarvis_output(json.dumps(reply)).memory_updates)

    _say(key="deadline", value="June")
    assert [(f["project"], f["value"]) for f in store.get_all_facts()] == [("alpha", "June")]
    _say(key="deadline", value="July", project="beta")
    _say(key="city", value="Cairo")
    assert {(f["project"], f["key"]): f["value"] for f in store.get_all_facts()} == {
        ("alpha", "deadline"): "June",
        ("beta", "deadline"): "July",
        ("global", "city"): "Cairo",
    }


@pytest.mark.parametrize("has_project_column", [True, False])
def test_existing_memories_survive_the_upgrade(tmp_path: Path, has_project_column: bool) -> None:
    db = tmp_path / "old.db"
    conn = sqlite3.connect(db)
    extra = ", project TEXT NOT NULL DEFAULT 'global'" if has_project_column else ""
    conn.execute(
        "CREATE TABLE user_facts (key TEXT PRIMARY KEY, value TEXT NOT NULL, "
        f"category TEXT NOT NULL DEFAULT 'general', updated_at REAL NOT NULL{extra})"
    )
    conn.executemany("INSERT INTO user_facts (key, value, updated_at) VALUES (?, ?, 1.5)", [(f"k{i}", f"v{i}") for i in range(30)])
    if has_project_column:
        conn.execute("UPDATE user_facts SET project = 'alpha' WHERE key = 'k3'")
    conn.commit()
    conn.close()

    for _ in range(2):  # the second start finds nothing to do
        store = PersistentMemoryStore(db)
        facts = {f["key"]: f for f in store.get_all_facts()}
        assert len(facts) == 30 and facts["k7"]["value"] == "v7" and facts["k7"]["updated_at"] == 1.5
        assert facts["k3"]["project"] == ("alpha" if has_project_column else "global")
        store.close()
    store = PersistentMemoryStore(db)
    assert store.upsert_fact("k3", "second", project="beta")
    assert store.fact_count() == 31
    store.close()


def test_memory_tool_says_which_projects_have_the_fact(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db = tmp_path / "m.db"
    monkeypatch.setattr(docs, "_open_memory_store", lambda: PersistentMemoryStore(db))
    for project in ("alpha", "beta"):
        assert docs.memory_manage("set", "deadline", "May", project=project)["status"] == "SUCCESS"
    res = docs.memory_manage("delete", "deadline")
    assert res["status"] == "ERROR" and "alpha, beta" in res["error"]
    assert docs.memory_manage("delete", "deadline", project="beta")["status"] == "SUCCESS"
    assert [f["project"] for f in docs.memory_manage("list")["facts"]] == ["alpha"]


# Bug 22: the file index stopped at 600 files and kept deleted ones


def test_index_covers_every_file_and_forgets_deleted_ones(tmp_path: Path) -> None:
    folder = tmp_path / "notes"
    folder.mkdir()
    for i in range(750):
        (folder / f"n{i:03}.txt").write_text(f"note number{i}", encoding="utf-8")
    (folder / "scan.txt").write_text("   ", encoding="utf-8")  # nothing readable inside
    kb = LocalKnowledgeBase(tmp_path / "kb.db")
    first = kb.index_folder(folder, max_files=400)
    assert first["complete"] is False and first["indexed_new"] == 400
    second = kb.index_folder(folder, max_files=400)
    assert second["complete"] is True and kb.total_files() == 750
    assert kb.search("number749")
    third = kb.index_folder(folder)
    assert (third["indexed_new"], third["updated"], third["removed"]) == (0, 0, 0)

    (folder / "n749.txt").unlink()
    assert kb.search("number749") == []  # gone from results straight away
    (folder / "n748.txt").write_text("replaced contents", encoding="utf-8")
    fourth = kb.index_folder(folder)
    assert fourth["removed"] == 1 and fourth["updated"] == 1 and kb.total_files() == 749
    assert kb.search("number748") == [] and kb.search("replaced")
    kb.close()


def test_index_stops_when_time_is_up_and_says_so(tmp_path: Path) -> None:
    (tmp_path / "a.txt").write_text("hello", encoding="utf-8")
    kb = LocalKnowledgeBase(tmp_path / "kb.db")
    summary = kb.index_folder(tmp_path, time_budget_sec=0)
    assert summary["complete"] is False and "again" in summary["note"]
    kb.close()


def test_indexing_all_folders_reports_totals(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import backend.brain.knowledge_base as kb_module
    import backend.config as config_module

    for name in ("one", "two"):
        (tmp_path / name).mkdir()
        (tmp_path / name / "x.txt").write_text(f"in {name}", encoding="utf-8")
    settings = Settings(_env_file=None, ALLOWLISTED_FOLDERS=[tmp_path / "one", tmp_path / "two"])
    monkeypatch.setattr(config_module, "get_settings", lambda: settings)
    monkeypatch.setattr(kb_module, "_DEFAULT_DB_PATH", tmp_path / "kb.db")
    res = system_mcp.knowledge_search("two")  # the first search builds the index
    assert res["total_indexed_files"] == 2 and res["count"] == 1
    again = system_mcp.knowledge_index_folder()
    assert again["complete"] is True and again["indexed_new"] == 0


# Bug 23: agents were told report sections are plain text


def test_agents_are_told_what_a_report_section_looks_like() -> None:
    def _params(name: str) -> dict[str, Any]:
        return agents._build_openai_tool_schema(name, agents._TOOL_REGISTRY[name])["function"]

    report = _params("doc_create_report")
    assert report["parameters"]["properties"]["sections"]["items"]["type"] == "object"
    assert "'rows'" in report["description"]
    assert _params("doc_compare")["parameters"]["properties"]["file_paths"]["items"] == {"type": "string"}
    for name, fn in agents._TOOL_REGISTRY.items():
        json.dumps(agents._build_openai_tool_schema(name, fn))


@pytest.mark.parametrize(
    "sections",
    [["Sales rose 5%"], ['{"heading": "Sales", "body": "Sales rose 5%"}'], '[{"title": "Sales", "content": "Sales rose 5%"}]'],
)
def test_sections_sent_as_text_are_still_written(tmp_path: Path, sections: Any) -> None:
    res = docs.doc_create_report(str(tmp_path / "r.docx"), "Report", sections)
    assert "Sales rose 5%" in extract_document_data(res["path"])["text"]


@pytest.mark.parametrize("sections", [[], [{}], [{"heading": ""}], [3.5j], None])
def test_an_empty_report_is_an_error(tmp_path: Path, sections: Any) -> None:
    assert docs.doc_create_report(str(tmp_path / "r.docx"), "Report", sections)["status"] == "ERROR"
    assert docs.doc_create_presentation(str(tmp_path / "r.pptx"), "Deck", [])["status"] == "ERROR"
    assert list(tmp_path.iterdir()) == []


# Bug 24: report writer crashes and missing tables

_TRICKY = [
    {
        "heading": "R&D <2026>",
        "body": "if a < b & c > d then <b>stop\x0c\nsecond line → ≥",
        "bullets": ["x <y", "=not a formula"],
        "rows": [["Item", "Cost", "Note"], ["GPU", 300], ["Fan|Case", 20, "ok", "extra"]],
    },
    {"heading": "By name", "rows": [{"City": "Cairo", "Temp": 31}, {"City": "Giza", "Wind": 5}]},
]


@pytest.mark.parametrize("ext", ["docx", "pdf", "xlsx", "md", "txt"])
def test_tricky_reports_are_complete(tmp_path: Path, ext: str) -> None:
    res = docs.doc_create_report(str(tmp_path / f"report.{ext}"), "Q1/Q2: Costs [draft]?", _TRICKY)
    assert res["status"] == "SUCCESS", res
    assert res["path"].endswith(f"report.{ext}") and res["format"] == ext
    text = extract_document_data(res["path"])["text"]
    for part in ("Q1/Q2", "R&D <2026>", "a < b & c > d", "second line → ≥", "x <y", "=not a formula", "GPU", "300", "extra", "Cairo", "Wind"):
        assert part in text, part


def test_numbers_stay_numbers_in_excel(tmp_path: Path) -> None:
    res = docs.doc_create_report(str(tmp_path / "r.xlsx"), "Costs", [{"rows": [["GPU", 300], ["Fan", 20.5]]}])
    ws = load_workbook(res["path"]).active
    assert [c.value for c in ws["B"] if c.value is not None] == [300, 20.5]


def test_huge_pdf_tables_fit(tmp_path: Path) -> None:
    sections = [
        {"rows": [["word " * 3000, "short"], ["a", "b"]]},
        {"rows": [[f"column{c}" for c in range(40)], *[[r * c for c in range(40)] for r in range(80)]]},
    ]
    res = docs.doc_create_report(str(tmp_path / "wide.pdf"), "Wide", sections)
    assert res["status"] == "SUCCESS", res
    assert len(PdfReader(res["path"]).pages) > 2


def test_arabic_pdf_is_refused_instead_of_unreadable(tmp_path: Path) -> None:
    sections = [{"body": "تقرير المبيعات"}]
    res = docs.doc_create_report(str(tmp_path / "r.pdf"), "Report", sections)
    assert res["status"] == "ERROR" and "docx" in res["error"]
    ok = docs.doc_create_report(str(tmp_path / "r.docx"), "Report", sections)
    assert "تقرير المبيعات" in extract_document_data(ok["path"])["text"]


@pytest.mark.parametrize(
    ("name", "fmt", "expected"),
    [
        ("report.pdf", "", "report.pdf"),
        ("report", "", "report.docx"),
        ("report.docx", "pdf", "report.pdf"),
        ("report.pdf", "Word", "report.docx"),
        ("Plan v1.2", "", "Plan v1.2.docx"),
    ],
)
def test_report_gets_the_type_that_was_asked_for(tmp_path: Path, name: str, fmt: str, expected: str) -> None:
    res = docs.doc_create_report(str(tmp_path / name), "Plan", [{"body": "x"}], format=fmt)
    assert Path(res["path"]).name == expected


# Bug 25: existing files overwritten


@pytest.mark.parametrize("target", ["csv", "docx", "pdf", "md", "txt"])
def test_converting_never_replaces_a_file(tmp_path: Path, target: str) -> None:
    src = _workbook(tmp_path / "data.xlsx", {"S": [["a", "b"]]})
    mine = tmp_path / f"data.{target}"
    mine.write_text("my own work", encoding="utf-8")
    for expected in (f"data (1).{target}", f"data (2).{target}"):
        res = docs.doc_convert_format(str(src), target)
        assert res["status"] == "SUCCESS"
        assert Path(res.get("output") or res["path"]).name == expected
        assert "already exists" in res["note"]
    explicit = docs.doc_convert_format(str(src), target, output_path=str(mine))
    assert Path(explicit.get("output") or explicit["path"]).name == f"data (3).{target}"
    assert mine.read_text(encoding="utf-8") == "my own work"


def test_new_documents_never_replace_a_file(tmp_path: Path) -> None:
    for name in ("r.docx", "r.pptx"):
        (tmp_path / name).write_text("my own work", encoding="utf-8")
    report = docs.doc_create_report(str(tmp_path / "r.docx"), "R", [{"body": "x"}])
    deck = docs.doc_create_presentation(str(tmp_path / "r.pptx"), "R", [{"title": "One", "bullets": "single"}])
    assert Path(report["path"]).name == "r (1).docx" and Path(deck["path"]).name == "r (1).pptx"
    assert "single" in extract_document_data(deck["path"])["text"]
    assert (tmp_path / "r.docx").read_text(encoding="utf-8") == "my own work"


def test_converting_to_the_same_or_an_unknown_type_is_refused(tmp_path: Path) -> None:
    src = tmp_path / "a.docx"
    doc = Document()
    doc.add_paragraph("hello")
    doc.save(str(src))
    before = src.read_bytes()
    assert docs.doc_convert_format(str(src), "docx")["status"] == "ERROR"
    assert docs.doc_convert_format(str(src), "pptx")["status"] == "ERROR"
    assert src.read_bytes() == before
    assert os.listdir(tmp_path) == ["a.docx"]


def test_hud_deletes_the_fact_of_the_right_project() -> None:
    from types import SimpleNamespace

    from fastapi.testclient import TestClient

    from backend.main import JarvisOrchestrator, create_app

    store = PersistentMemoryStore()
    orch = JarvisOrchestrator(
        Settings(_env_file=None, TTS_FALLBACK_PROVIDER="none"),
        memory=ConversationMemory(store=store), fact_store=store, router=SimpleNamespace(), mcp_pool=SimpleNamespace(),
        enable_audio=False, enable_gpu_stt=False, enable_vram_monitor=False,
    )  # type: ignore[arg-type]
    with TestClient(create_app(orch)) as client:
        for project in ("alpha", "beta"):
            client.post("/api/memory/facts", json={"key": "deadline", "value": project, "project": project})
        assert client.delete("/api/memory/facts/deadline?project=beta").json()["deleted"] is True
        assert [f["project"] for f in client.get("/api/memory").json()["facts"]] == ["alpha"]


def test_tests_never_use_the_real_data_folder() -> None:
    from backend.config import REPO_ROOT

    settings = Settings()
    for path in (
        settings.MEMORY_DB_PATH,
        settings.MEMORY_PERSIST_PATH,
        settings.ANTIGRAVITY_TASKS_PATH,
        settings.ANTIGRAVITY_KNOWN_MODELS_PATH,
    ):
        assert not path.is_relative_to(REPO_ROOT)
    assert not settings.telegram_enabled

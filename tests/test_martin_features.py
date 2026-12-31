"""Integration and regression tests for features imported from Martin-jarvis into the Fady branch."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from backend.brain.agents import AgentOrchestratorStore
from backend.brain.knowledge_base import LocalKnowledgeBase, extract_document_data
from backend.brain.memory import ConversationMemory, PersistentMemoryStore
from backend.brain.router import HybridBrainRouter
from backend.brain.safety_gate import PreExecutionSafetyGate
from backend.brain.session_tracker import SessionProgressTracker
from backend.config import REPO_ROOT, Settings
from backend.main import JarvisOrchestrator, create_app
from backend.mcp_client.custom_servers import (
    intelligence_mcp,
    system_mcp,
    workspace_mcp,
)
from backend.mcp_client.manager import MCPClientPool


def test_high_risk_tool_rules_respect_fady_safety_policy() -> None:
    """App open/close must NOT be gated as high-risk; destructive FS/installer ops MUST be gated."""
    settings = Settings(_env_file=None)
    gate = PreExecutionSafetyGate(
        settings.HIGH_RISK_TOOLS,
        allowlisted_folders=settings.ALLOWLISTED_FOLDERS,
    )

    assert "system_close_app" not in settings.HIGH_RISK_TOOLS
    assert "system_open_app" not in settings.HIGH_RISK_TOOLS
    assert "system_open_path" not in settings.HIGH_RISK_TOOLS

    assert gate.requires_confirmation("system_close_app", {"app_query": "notepad"}) is False
    assert gate.requires_confirmation("system_open_app", {"app_name": "notepad"}) is False
    assert gate.requires_confirmation("files_apply_organization", {"folder_path": str(REPO_ROOT)}) is True
    assert gate.requires_confirmation("system_install_software", {"package_query": "7zip"}) is True
    assert gate.requires_confirmation("delete_file", {"path": "foo.txt"}) is True


def test_pack3_is_intentionally_excluded() -> None:
    """Pack 3 (planner/study) must remain absent per user decision."""
    assert not (REPO_ROOT / "backend" / "brain" / "planner_engine.py").exists()
    assert not (REPO_ROOT / "backend" / "brain" / "study_engine.py").exists()
    assert not (REPO_ROOT / "backend" / "mcp_client" / "custom_servers" / "planner_study_mcp.py").exists()
    assert not (REPO_ROOT / "hud-frontend" / "src" / "components" / "PlannerModal.tsx").exists()
    assert not (REPO_ROOT / "hud-frontend" / "src" / "components" / "NotificationsModal.tsx").exists()


def test_document_extraction_report_creation_and_knowledge_fts(tmp_path: Path) -> None:
    """Verify DOCX/XLSX/PDF extraction + creation + FTS5 LocalKnowledgeBase search."""
    from docx import Document
    from openpyxl import Workbook
    from reportlab.pdfgen import canvas as pdf_canvas

    docx_path = tmp_path / "architecture_notes.docx"
    doc = Document()
    doc.add_heading("JARVIS Quantum Bridge", level=1)
    doc.add_paragraph("Hybrid dual-mode orchestration uses FTS5 and RTX 4060 acceleration.")
    doc.save(str(docx_path))

    xlsx_path = tmp_path / "metrics.xlsx"
    wb = Workbook()
    ws = wb.active
    assert ws is not None
    ws.append(["Component", "LatencyMs"])
    ws.append(["WhisperSTT", 120])
    wb.save(str(xlsx_path))

    pdf_path = tmp_path / "brief.pdf"
    c = pdf_canvas.Canvas(str(pdf_path))
    c.drawString(72, 720, "Antigravity Neon telemetry protocol ready.")
    c.save()

    res_docx = extract_document_data(docx_path)
    res_xlsx = extract_document_data(xlsx_path)
    res_pdf = extract_document_data(pdf_path)

    assert res_docx["status"] == "SUCCESS"
    assert "Hybrid dual-mode orchestration" in res_docx["text"]
    assert res_xlsx["status"] == "SUCCESS"
    assert "WhisperSTT" in res_xlsx["text"]
    assert res_pdf["status"] == "SUCCESS"
    assert "Antigravity Neon" in res_pdf["text"]

    kb = LocalKnowledgeBase(db_path=tmp_path / "kb.db")
    try:
        idx_res = kb.index_folder(tmp_path)
        assert idx_res["status"] == "SUCCESS"
        assert idx_res["indexed_new"] >= 3
        hits = kb.search("WhisperSTT")
        assert isinstance(hits, list)
        assert any("metrics.xlsx" in h["name"] for h in hits)
    finally:
        kb.close()

    # Folder organization preview inside an allowlisted directory copy using intelligence_mcp
    desktop_tmp = tmp_path / "sample_dir"
    desktop_tmp.mkdir()
    (desktop_tmp / "notes.txt").write_text("hello", encoding="utf-8")
    (desktop_tmp / "budget.csv").write_text("a,b\n1,2\n", encoding="utf-8")

    old_allow = intelligence_mcp._resolve_allowlisted_path
    try:
        intelligence_mcp._resolve_allowlisted_path = lambda p: (Path(p).resolve(), None)  # type: ignore[assignment]
        preview = intelligence_mcp.files_preview_organization(str(desktop_tmp))
        assert preview["status"] == "SUCCESS"
        assert preview["planned_moves_count"] == 2
        created_xlsx = intelligence_mcp.doc_create_report(
            output_path=str(tmp_path / "weekly.xlsx"),
            title="Weekly Budget",
            sections=[{"heading": "Budget", "body": "Summary metrics", "rows": [["Item", "Cost"], ["GPU", 300]]}],
            format="xlsx",
        )
        assert created_xlsx["status"] == "SUCCESS"
        assert Path(created_xlsx["path"]).is_file()
    finally:
        intelligence_mcp._resolve_allowlisted_path = old_allow  # type: ignore[assignment]


def test_memory_legacy_migration_project_scope_and_fts5(tmp_path: Path) -> None:
    """Upgraded PersistentMemoryStore must migrate legacy tables non-destructively and support FTS5 search."""
    db_file = tmp_path / "legacy_mem.db"
    conn = sqlite3.connect(str(db_file))
    conn.execute(
        """
        CREATE TABLE user_facts (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL,
            category TEXT NOT NULL DEFAULT 'general',
            updated_at REAL NOT NULL
        );
        """
    )
    conn.execute(
        "INSERT INTO user_facts(key, value, category, updated_at) VALUES (?, ?, ?, ?)",
        ("favorite_gpu", "RTX 4060", "hardware", 1.0),
    )
    conn.commit()
    conn.close()

    store = PersistentMemoryStore(db_path=db_file)
    try:
        facts = store.get_all_facts()
        assert len(facts) == 1
        assert facts[0]["project"] == "global"

        assert store.upsert_fact("framework", "FastAPI + Next.js", category="stack", project="jarvis")
        assert "jarvis" in store.get_projects()
        assert len(store.get_all_facts(project="jarvis")) == 1

        store.append_turn(
            "Check PostgreSQL index migration status",
            "PostgreSQL index migration completed with zero downtime, Sir.",
            source="text",
        )
        hits = store.search_conversations("PostgreSQL")
        assert len(hits) >= 1
        assert "PostgreSQL" in hits[0]["assistant"]

        sem = store.semantic_search("RTX 4060", include_conversations=True)
        assert len(sem["facts"]) >= 1
    finally:
        store.close()


def test_agent_orchestrator_registry_and_message_bus(tmp_path: Path) -> None:
    """Multi-agent store supports 7 built-ins (wired cleanly to Fady antigravity_mcp), custom agents, and message bus."""
    store = AgentOrchestratorStore(db_path=tmp_path / "agents.db")
    try:
        agents = store.list_agents()
        names = {a["name"] for a in agents}
        assert {
            "research",
            "coding",
            "data_analysis",
            "email",
            "scheduling",
            "browser",
            "file_management",
        } <= names

        coding = store.get_agent_spec("coding")
        assert coding is not None
        assert "antigravity_open_workspace" in coding["tools"]
        assert "code_map_repository" in coding["tools"]

        custom = store.create_custom_agent(
            name="qa_verifier",
            role="Regression Test Verifier",
            system_prompt="Verify pytest outputs.",
            allowed_tools=["code_run_checks"],
        )
        assert custom["status"] == "SUCCESS"
        assert store.get_agent_spec("qa_verifier") is not None

        msg = store.post_message(
            from_agent="coordinator",
            to_agent="qa_verifier",
            message="Run regression suite now.",
            task_id="task_demo_1",
        )
        assert msg["status"] == "SUCCESS"
        inbox = store.list_messages(to_agent="qa_verifier")
        assert len(inbox) == 1
        assert "regression suite" in inbox[0]["message"]
    finally:
        store.close()


@pytest.mark.asyncio
async def test_session_tracker_and_dynamic_tool_routing() -> None:
    """Pack 6 SessionProgressTracker emits SESSION_UPDATE; router trims domain tools cleanly."""
    emitted: list[tuple[str, dict[str, Any]]] = []

    async def _ws_capture(event: str, payload: dict[str, Any]) -> None:
        emitted.append((event, payload))

    tracker = SessionProgressTracker("Create a PDF summary report", "GROQ", "qwen/qwen3.8-27b")
    tracker.complete_analysis(["doc_create_report"], "GROQ", "qwen/qwen3.8-27b")
    step_id = tracker.start_tool_step("doc_create_report", {"format": "pdf"})
    tracker.finish_tool_step(
        step_id,
        "doc_create_report",
        {"format": "pdf"},
        {"result": {"status": "SUCCESS", "path": "report.pdf"}},
    )
    tracker.finalize("Report created, Sir.", "GROQ", "qwen/qwen3.8-27b")
    await tracker.emit(_ws_capture)

    assert len(emitted) == 1
    assert emitted[0][0] == "SESSION_UPDATE"
    assert emitted[0][1]["status"] == "COMPLETED"
    assert emitted[0][1]["app_target"] == "Document Intelligence"
    assert len(emitted[0][1]["steps"]) >= 3

    class _FakeMCP:
        def __init__(self) -> None:
            self.tool_to_server = {
                "system_open_app": "laptop-system",
                "antigravity_dispatch_task": "antigravity-ide",
                "doc_create_report": "intelligence-docs-memory",
                "research_topic": "agents-and-research",
                "summarize_unread_emails": "google-workspace",
                "system_install_software": "laptop-system",
                **{f"extra_doc_{i}": "intelligence-docs-memory" for i in range(44)},
            }

    settings = Settings(_env_file=None, GROQ_API_KEY="gsk_test", OPENROUTER_API_KEY="or_test")
    mem_store = PersistentMemoryStore()
    try:
        mcp_stub = _FakeMCP()
        router = HybridBrainRouter(
            settings=settings,
            mcp_manager=mcp_stub,
            safety_gate=PreExecutionSafetyGate(settings.HIGH_RISK_TOOLS),
            fact_store=mem_store,
            memory=ConversationMemory(store=mem_store),
        )
        fake_tools = [
            {"type": "function", "function": {"name": name}}
            for name in mcp_stub.tool_to_server
        ]
        idle_selected = router._select_tools_for_turn(fake_tools, "what time is it")
        idle_names = {t["function"]["name"] for t in (idle_selected or [])}
        assert "system_open_app" in idle_names
        assert "doc_create_report" not in idle_names
        assert "research_topic" not in idle_names

        doc_selected = router._select_tools_for_turn(fake_tools, "create a pdf report from notes")
        doc_names = {t["function"]["name"] for t in (doc_selected or [])}
        assert "doc_create_report" in doc_names

        res_selected = router._select_tools_for_turn(fake_tools, "search the web for latest benchmarks")
        res_names = {t["function"]["name"] for t in (res_selected or [])}
        assert "research_topic" in res_names
    finally:
        mem_store.close()


def test_workspace_needs_setup_and_new_api_routes(tmp_path: Path) -> None:
    """Workspace tools degrade safely when unconfigured; FastAPI routes serve memory, agents, files, reminders, autostart."""
    old_env = workspace_mcp._read_env_setting
    try:
        workspace_mcp._read_env_setting = (  # type: ignore[assignment]
            lambda k, default="": str(tmp_path / "missing.json") if "GOOGLE_" in k else default
        )
        email_res = workspace_mcp.summarize_unread_emails()
        assert email_res["status"] == "NEEDS_SETUP"
    finally:
        workspace_mcp._read_env_setting = old_env  # type: ignore[assignment]

    settings = Settings(_env_file=None, ALLOWLISTED_FOLDERS=[str(tmp_path)])
    fact_store = PersistentMemoryStore()
    orch = JarvisOrchestrator(
        settings=settings,
        memory=ConversationMemory(store=fact_store),
        fact_store=fact_store,
        enable_audio=False,
        enable_gpu_stt=False,
        enable_vram_monitor=False,
    )
    try:
        app = create_app(orchestrator=orch)
        with TestClient(app) as client:
            r_mem = client.get("/api/memory")
            assert r_mem.status_code == 200
            assert "facts" in r_mem.json()

            r_ag = client.get("/api/agents")
            assert r_ag.status_code == 200
            assert any(a["name"] == "coding" for a in r_ag.json()["agents"])

            r_files = client.get("/api/files")
            assert r_files.status_code == 200
            assert Path(r_files.json()["current_path"]).resolve() == tmp_path.resolve()

            r_rem = client.get("/api/reminders")
            assert r_rem.status_code == 200
            assert "pending_count" in r_rem.json()

            r_auto = client.get("/api/autostart")
            assert r_auto.status_code == 200
            assert isinstance(r_auto.json()["enabled"], bool)
    finally:
        fact_store.close()


@pytest.mark.asyncio
async def test_mcp_client_pool_boots_all_6_configured_servers() -> None:
    """Verify mcp_servers.json boots cleanly for all 6 Fady+Martin Python servers (preserving whatsapp config)."""
    config_file = REPO_ROOT / "mcp_servers.json"
    raw = json.loads(config_file.read_text(encoding="utf-8"))
    expected_python_servers = {
        "desktop-filesystem",
        "laptop-system",
        "google-workspace",
        "antigravity-ide",
        "intelligence-docs-memory",
        "agents-and-research",
    }
    assert expected_python_servers <= set(raw["mcpServers"].keys())
    assert "whatsapp" in raw["mcpServers"]

    # Boot the 6 local servers in an isolated temp config (excluding external whatsapp process)
    subset_cfg = config_file.parent / ".tmp_test_mcp_servers.json"
    subset_cfg.write_text(
        json.dumps({"mcpServers": {k: raw["mcpServers"][k] for k in expected_python_servers}}, indent=2),
        encoding="utf-8",
    )
    pool = MCPClientPool(config_path=subset_cfg)
    try:
        await pool.initialize()
        assert set(pool.active_servers) == expected_python_servers

        tool_names = set(pool.tool_to_server.keys())
        # Fady tools preserved
        assert {"antigravity_open_workspace", "antigravity_dispatch_task", "system_get_stats"} <= tool_names
        # Martin Pack 1/2/4/5 tools present
        assert {
            "doc_read_and_extract",
            "memory_search",
            "agent_delegate",
            "web_search_realtime",
            "monitor_add_site",
            "system_close_app",
            "summarize_unread_emails",
        } <= tool_names
        assert system_mcp.mcp.name == "laptop-system"
    finally:
        await pool.close()
        subset_cfg.unlink(missing_ok=True)


@pytest.mark.asyncio
async def test_screen_analysis_fresh_fastpath_and_send_screenshot(tmp_path: Path) -> None:
    """Asking what is on screen ALWAYS captures fresh (never stale history); sending screenshot invokes Telegram tool."""
    from types import SimpleNamespace

    captured_calls: list[tuple[str, dict[str, Any]]] = []
    llm_prompts_seen: list[str] = []

    class _FakeScreenMCP:
        def __init__(self) -> None:
            self.tool_to_server = {
                "system_open_app": "laptop-system",
                "system_analyze_screen": "laptop-system",
                "system_send_telegram_image": "laptop-system",
                **{f"extra_doc_{i}": "intelligence-docs-memory" for i in range(46)},
            }
            self.openai_tools = [
                {"type": "function", "function": {"name": name, "parameters": {"type": "object"}}}
                for name in self.tool_to_server
            ]

        async def call_tool(self, name: str, args: dict[str, Any], _ws, _tg) -> dict[str, Any]:
            captured_calls.append((name, args))
            if name == "system_analyze_screen":
                return {"status": "SUCCESS", "analysis": f"Fresh Screen #{len(captured_calls)}: VS Code active"}
            if name == "system_send_telegram_image":
                return {"status": "SUCCESS", "sent_image": str(tmp_path / "snap.png"), "chat_id": "123"}
            return {"status": "SUCCESS"}

    class _FakeLLM:
        def __init__(self, replies: list[str]) -> None:
            self._replies = list(replies)
            self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

        async def _create(self, **kwargs):
            llm_prompts_seen.append(str(kwargs["messages"][-1]["content"]))
            text = self._replies.pop(0)
            return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=text, tool_calls=None))])

    settings = Settings(_env_file=None, GROQ_API_KEY="gsk_test", OPENROUTER_API_KEY="")
    mem_store = PersistentMemoryStore()
    mem = ConversationMemory(store=mem_store)
    mem.add_exchange("What is on my screen?", "Previously you had Chrome open, Sir.")

    try:
        mcp_stub = _FakeScreenMCP()
        selected_for_send = None
        llm = _FakeLLM(
            [
                json.dumps({"spoken_response": "You now have VS Code open, Sir.", "hud_canvas": {"mode": "NONE"}}),
                json.dumps({"spoken_response": "Screenshot captured and sent to your Telegram, Sir.", "hud_canvas": {"mode": "NONE"}}),
            ]
        )
        router = HybridBrainRouter(
            settings=settings,
            mcp_manager=mcp_stub,
            safety_gate=PreExecutionSafetyGate(settings.HIGH_RISK_TOOLS),
            fact_store=mem_store,
            memory=mem,
            groq_client=llm,
        )
        selected_for_send = router._select_tools_for_turn(mcp_stub.openai_tools, "send me the screenshot of my screen")
        assert "system_send_telegram_image" in {t["function"]["name"] for t in (selected_for_send or [])}

        res1 = await router.process_turn("What is on my screen right now?", {"contains_arabic": False})
        assert ("system_analyze_screen", {"question": "What is on my screen right now?"}) in captured_calls
        assert "Fresh Screen #" in llm_prompts_seen[0]
        assert "VS Code" in res1["spoken_response"]

        res2 = await router.process_turn("Send me the screenshot of my screen", {"contains_arabic": False})
        assert ("system_send_telegram_image", {"image_path": "", "caption": "Current laptop screen"}) in captured_calls
        assert "Telegram" in res2["spoken_response"]
    finally:
        mem_store.close()


@pytest.mark.asyncio
async def test_iq_empty_output_fallback_model_status_and_browser_search_url() -> None:
    """Empty primary output triggers fallback + MODEL_STATUS; Amazon screenshot requests do NOT hijack desktop screenshot."""
    from types import SimpleNamespace

    assert system_mcp._build_browser_target_url("playstation 5", "amazon egypt") == "https://www.amazon.eg/s?k=playstation+5"
    assert system_mcp._build_browser_target_url("rtx 4060", "google") == "https://www.google.com/search?q=rtx+4060"

    tool_calls_made: list[tuple[str, dict[str, Any], bool]] = []
    ws_events: list[tuple[str, dict[str, Any]]] = []

    class _FakeBrowserMCP:
        def __init__(self) -> None:
            self.tool_to_server = {
                "system_open_app": "laptop-system",
                "system_send_telegram_image": "laptop-system",
                "system_browser_search_and_capture": "laptop-system",
                "web_search_realtime": "agents-and-research",
                **{f"extra_{i}": "intelligence-docs-memory" for i in range(46)},
            }
            self.openai_tools = [
                {"type": "function", "function": {"name": name, "parameters": {"type": "object"}}}
                for name in self.tool_to_server
            ]

        async def call_tool(
            self,
            name: str,
            args: dict[str, Any],
            _ws,
            _tg,
            emit_hud_state: bool = True,
        ) -> dict[str, Any]:
            tool_calls_made.append((name, args, emit_hud_state))
            return {
                "status": "SUCCESS",
                "browser": "edge",
                "title": "Amazon.eg : playstation 5",
                "top_items": ["Sony PlayStation 5 Slim Console - EGP 34,999"],
            }

    class _EmptyThenToolGroq:
        def __init__(self) -> None:
            self.calls = 0
            self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

        async def _create(self, **kwargs):
            self.calls += 1
            # Primary model returns empty thinking-only output -> MUST fall back instead of "At your service, Sir."
            if self.calls == 1:
                return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="<think>hmm</think>", tool_calls=None))])
            if self.calls == 2:
                tc = SimpleNamespace(
                    id="call_browser",
                    function=SimpleNamespace(
                        name="system_browser_search_and_capture",
                        arguments='{"query": "playstation 5", "site": "amazon.eg", "browser": "edge", "send_to_telegram": true}',
                    ),
                )
                return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="", tool_calls=[tc]))])
            return SimpleNamespace(
                choices=[
                    SimpleNamespace(
                        message=SimpleNamespace(
                            content=json.dumps(
                                {
                                    "spoken_response": "PlayStation 5 Slim is listed at EGP 34,999 on Amazon Egypt, and I sent the Edge screenshot to Telegram, Sir.",
                                    "hud_canvas": {"mode": "NONE"},
                                }
                            ),
                            tool_calls=None,
                        )
                    )
                ]
            )

    settings = Settings(_env_file=None, GROQ_API_KEY="gsk_test", OPENROUTER_API_KEY="")
    mem_store = PersistentMemoryStore()
    try:
        mcp_stub = _FakeBrowserMCP()
        router = HybridBrainRouter(
            settings=settings,
            mcp_manager=mcp_stub,
            safety_gate=PreExecutionSafetyGate(settings.HIGH_RISK_TOOLS),
            fact_store=mem_store,
            memory=ConversationMemory(store=mem_store),
            groq_client=_EmptyThenToolGroq(),
            emit_session_updates=True,
        )
        sel = router._select_tools_for_turn(
            mcp_stub.openai_tools,
            "Search for me the playstation 5 on amazon egypt and send me a screenshot of it",
        )
        sel_names = {t["function"]["name"] for t in (sel or [])}
        assert "system_browser_search_and_capture" in sel_names
        assert "web_search_realtime" in sel_names

        res = await router.process_turn(
            "Search for me the playstation 5 on amazon egypt and tell me what is its price and send me a screenshot of it",
            source="telegram",
            ws_broadcast_fn=lambda e, p: ws_events.append((e, p)),
            emit_hud_state=False,
        )
        # Must NOT hijack desktop screenshot before running browser search
        assert tool_calls_made and tool_calls_made[0][0] == "system_browser_search_and_capture"
        assert tool_calls_made[0][2] is False  # Telegram turn preserved HUD state isolation
        assert "34,999" in res["spoken_response"]
        model_events = [p for e, p in ws_events if e == "MODEL_STATUS"]
        assert model_events and model_events[0]["is_fallback"] is True
        assert "empty output" in str(model_events[0]["fallback_reason"]).lower()
    finally:
        mem_store.close()


@pytest.mark.asyncio
async def test_telegram_and_wake_timeout_never_stick_hud_in_thinking() -> None:
    """Background Telegram MCP calls and timed-out wake listens must never trap HUD in THINKING or LISTENING."""
    from types import SimpleNamespace
    from backend.state_machine import AssistantState, JarvisStateMachine

    sm = JarvisStateMachine()
    pool = MCPClientPool(state_machine=sm)
    # Inject mock server + session cleanly to test state_machine guard on call_tool
    class _OkSession:
        async def call_tool(self, _name: str, _args: dict[str, Any]):
            return SimpleNamespace(isError=False, content=[SimpleNamespace(text='{"status":"SUCCESS"}')])

    pool._servers["mock"] = SimpleNamespace(session=_OkSession())  # type: ignore[assignment]
    pool.tool_to_server["mock_tool"] = "mock"

    await pool.call_tool("mock_tool", {}, emit_hud_state=False)
    assert sm.state == AssistantState.IDLE

    # Wake timeout returns LISTENING -> IDLE; _ensure_idle_on_turn_exit clears stranded THINKING
    settings = Settings(_env_file=None)
    fact_store = PersistentMemoryStore()
    orch = JarvisOrchestrator(
        settings=settings,
        state_machine=sm,
        memory=ConversationMemory(store=fact_store),
        fact_store=fact_store,
        enable_audio=False,
        enable_gpu_stt=False,
        enable_vram_monitor=False,
    )
    try:
        await sm.transition_to(AssistantState.LISTENING)
        await orch.handle_wake_timeout()
        assert sm.state == AssistantState.IDLE

        await sm.transition_to(AssistantState.THINKING)
        await orch._ensure_idle_on_turn_exit(orch._turn_generation)
        assert sm.state == AssistantState.IDLE
    finally:
        fact_store.close()


@pytest.mark.asyncio
async def test_telegram_bridge_syncs_hud_state_when_idle_and_respects_busy_turn(monkeypatch: pytest.MonkeyPatch) -> None:
    """Telegram commands transition HUD out of IDLE when idle, and skip state changes if a voice turn holds turn_lock."""
    import asyncio
    from types import SimpleNamespace
    from backend.bridges.telegram_bot import TelegramBridge
    from backend.state_machine import AssistantState, JarvisStateMachine

    sm = JarvisStateMachine()
    turn_lock = asyncio.Lock()
    observed_states_during_turn: list[AssistantState] = []
    observed_emit_flags: list[bool] = []

    class _RecordingRouter:
        async def process_turn(self, user_text: str, _stt_meta=None, **kwargs) -> dict[str, Any]:
            observed_states_during_turn.append(sm.state)
            observed_emit_flags.append(bool(kwargs.get("emit_hud_state", True)))
            return {"spoken_response": f"Executed: {user_text}"}

    # Inspect the internal _run_router_turn logic cleanly via TelegramBridge.start() handler capture
    captured_handlers: list[Any] = []

    class _FakeApp:
        updater = None

        def add_handler(self, handler: Any) -> None:
            captured_handlers.append(handler)

        async def initialize(self) -> None:
            pass

        async def start(self) -> None:
            pass

        async def stop(self) -> None:
            pass

        async def shutdown(self) -> None:
            pass

    class _FakeBuilder:
        def token(self, _tok: str) -> "_FakeBuilder":
            return self

        def build(self) -> _FakeApp:
            return _FakeApp()

    import telegram.ext as tg_ext

    monkeypatch.setattr(tg_ext, "ApplicationBuilder", lambda: _FakeBuilder())

    settings = Settings(_env_file=None, TELEGRAM_BOT_TOKEN="123456:TESTTOKEN", TELEGRAM_ALLOWED_CHAT_ID=999999)
    bridge = TelegramBridge(
        settings=settings,
        router=_RecordingRouter(),
        state_machine=sm,
        turn_lock=turn_lock,
    )
    await bridge.start()
    # Second handler registered is _handle_text
    text_handler = captured_handlers[1].callback

    replies: list[str] = []

    class _FakeMessage:
        text = "run status command"

        async def reply_text(self, txt: str) -> None:
            replies.append(txt)

    fake_update = SimpleNamespace(effective_chat=SimpleNamespace(id=999999), message=_FakeMessage())
    await text_handler(fake_update, None)

    assert observed_states_during_turn == [AssistantState.THINKING]
    assert observed_emit_flags == [True]
    assert sm.state == AssistantState.IDLE
    assert replies == ["Executed: run status command"]

    # When a voice turn already holds turn_lock, Telegram does not stomp on HUD state
    async with turn_lock:
        await text_handler(fake_update, None)

    assert observed_states_during_turn == [AssistantState.THINKING, AssistantState.IDLE]
    assert observed_emit_flags == [True, False]


def test_running_apps_includes_whatsapp_and_filters_os_noise(monkeypatch: pytest.MonkeyPatch) -> None:
    """system_list_running_apps detects UWP WhatsApp, deduplicates Edge, and filters OS background noise."""
    from types import SimpleNamespace

    assert system_mcp._parse_windowsapps_display_name(
        r"C:\Program Files\WindowsApps\5319275A.WhatsAppDesktop_2.2645.101.0_x64__cv1g1gvanyjgm\WhatsApp.Root.exe"
    ) == "WhatsApp"

    fake_procs = [
        SimpleNamespace(info={"pid": 1, "name": "MemCompression", "exe": "", "memory_info": SimpleNamespace(rss=1500 * 1024 * 1024)}),
        SimpleNamespace(info={"pid": 2, "name": "svchost.exe", "exe": r"C:\Windows\System32\svchost.exe", "memory_info": SimpleNamespace(rss=200 * 1024 * 1024)}),
        SimpleNamespace(info={"pid": 3, "name": "msedge.exe", "exe": r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe", "memory_info": SimpleNamespace(rss=300 * 1024 * 1024)}),
        SimpleNamespace(info={"pid": 4, "name": "msedge.exe", "exe": r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe", "memory_info": SimpleNamespace(rss=150 * 1024 * 1024)}),
        SimpleNamespace(info={"pid": 5, "name": "WhatsApp.Root.exe", "exe": r"C:\Program Files\WindowsApps\5319275A.WhatsAppDesktop_2.2645.101.0_x64__cv1g1gvanyjgm\WhatsApp.Root.exe", "memory_info": SimpleNamespace(rss=280 * 1024 * 1024)}),
    ]
    monkeypatch.setattr(system_mcp, "_enumerate_top_windows", lambda: [{"hwnd": 10, "title": "GitHub - Microsoft Edge", "pid": 3, "process_name": "msedge.exe"}])
    monkeypatch.setattr(system_mcp.psutil, "process_iter", lambda _attrs=None: fake_procs)

    res = system_mcp.system_list_running_apps(include_background=True)
    assert res["status"] == "SUCCESS"
    names = [a["name"] for a in res["apps"]]
    assert "WhatsApp" in names
    assert "Microsoft Edge" in names
    assert "MemCompression" not in str(names)
    assert "svchost.exe" not in str(names)
    edge_entry = next(a for a in res["apps"] if a["name"] == "Microsoft Edge")
    assert edge_entry["process_count"] == 2
    assert edge_entry["has_visible_window"] is True
    wa_entry = next(a for a in res["apps"] if a["name"] == "WhatsApp")
    assert wa_entry["has_visible_window"] is False


@pytest.mark.asyncio
async def test_router_fastpath_uses_running_apps_tool() -> None:
    """Asking for running applications fast-paths directly to system_list_running_apps."""
    from types import SimpleNamespace

    called: list[str] = []

    class _FakeAppsMCP:
        tool_to_server = {"system_list_running_apps": "laptop-system", "system_get_stats": "laptop-system"}
        openai_tools = [
            {"type": "function", "function": {"name": "system_list_running_apps", "parameters": {"type": "object"}}},
            {"type": "function", "function": {"name": "system_get_stats", "parameters": {"type": "object"}}},
        ]

        async def call_tool(self, name: str, _args: dict[str, Any], *_a, **_kw) -> dict[str, Any]:
            called.append(name)
            return {"status": "SUCCESS", "result": {"visible_app_names": ["Microsoft Edge"], "background_app_names": ["WhatsApp"]}}

    class _DirectReplyGroq:
        def __init__(self) -> None:
            self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

        async def _create(self, **_kwargs):
            return SimpleNamespace(
                choices=[
                    SimpleNamespace(
                        message=SimpleNamespace(
                            content=json.dumps({"spoken_response": "Edge and WhatsApp are running, Sir.", "hud_canvas": {"mode": "NONE"}}),
                            tool_calls=None,
                        )
                    )
                ]
            )

    settings = Settings(_env_file=None, GROQ_API_KEY="gsk_test", OPENROUTER_API_KEY="")
    mem_store = PersistentMemoryStore()
    try:
        router = HybridBrainRouter(
            settings=settings,
            mcp_manager=_FakeAppsMCP(),
            safety_gate=PreExecutionSafetyGate(settings.HIGH_RISK_TOOLS),
            fact_store=mem_store,
            memory=ConversationMemory(store=mem_store),
            groq_client=_DirectReplyGroq(),
        )
        res = await router.process_turn("What applications are running right now?")
        assert called == ["system_list_running_apps"]
        assert "WhatsApp" in res["spoken_response"]
    finally:
        mem_store.close()


@pytest.mark.asyncio
async def test_edge_bin_path_and_new_tab_without_cmd_or_isolated_profile(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """EDGE_BIN_PATH is honored and Edge opens URLs/tabs directly in the running window without cmd.exe or isolated profile."""
    fake_edge = tmp_path / "msedge.exe"
    fake_edge.write_bytes(b"MZ")
    monkeypatch.setenv("EDGE_BIN_PATH", str(fake_edge))

    settings = Settings(_env_file=None)
    assert settings.EDGE_BIN_PATH == fake_edge

    kind, resolved = system_mcp._find_browser_executable("edge")
    assert kind == "edge"
    assert resolved == fake_edge

    spawned_cmds: list[list[str]] = []
    monkeypatch.setattr(system_mcp, "_is_browser_running", lambda _name: True)
    monkeypatch.setattr(system_mcp, "_focus_browser_window", lambda *_a: "Edge")
    monkeypatch.setattr(system_mcp, "_spawn_detached", lambda cmd: spawned_cmds.append(cmd) or type("P", (), {"pid": 4321})())

    # 1. Opening Edge when already running opens edge://newtab directly (no cmd.exe)
    res_newtab = system_mcp.system_open_app("edge")
    assert res_newtab["status"] == "SUCCESS"
    assert res_newtab["opened_in_existing_window"] is True
    assert spawned_cmds[-1] == [str(fake_edge), "edge://newtab"]

    # 2. Opening a URL opens directly via msedge.exe <url> (new tab in running Edge)
    res_url = system_mcp.system_open_url("https://example.com", browser="edge")
    assert res_url["status"] == "SUCCESS"
    assert spawned_cmds[-1] == [str(fake_edge), "https://example.com"]

    # 3. system_browser_search_and_capture defaults to opening a tab in running Edge without --user-data-dir
    async def _fake_fetch(url: str, max_chars: int = 3500) -> dict[str, Any]:
        return {"status": "SUCCESS", "url": url, "title": "Example", "text": "Example price EGP 100"}

    monkeypatch.setattr(system_mcp, "system_web_fetch", _fake_fetch)
    res_search = await system_mcp.system_browser_search_and_capture(
        query="ps5", site="amazon.eg", browser="edge", send_to_telegram=False
    )
    assert res_search["status"] == "SUCCESS"
    assert res_search["opened_in_existing_window"] is True
    assert "cmd.exe" not in spawned_cmds[-1][0].lower()
    assert not any("--user-data-dir" in arg for arg in spawned_cmds[-1])




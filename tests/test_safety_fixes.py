"""Regression tests for safety bugs 1-7 in BUG_REPORT.md: each one tries the attack and expects it to fail."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from backend.brain import research_engine
from backend.brain.agents import AgentOrchestratorStore
from backend.brain.memory import ConversationMemory, PersistentMemoryStore
from backend.brain.router import HybridBrainRouter
from backend.brain.safety_gate import PreExecutionSafetyGate
from backend.config import Settings, get_settings, reset_settings_cache
from backend.main import JarvisOrchestrator, create_app
from backend.mcp_client.custom_servers import dev_tools_helper, system_mcp
from backend.mcp_client.manager import MCPClientPool


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """A project folder that JARVIS may use, with everything outside it off limits."""
    root = tmp_path / "Projects"
    shop = root / "shop"
    shop.mkdir(parents=True)
    monkeypatch.setenv("ANTIGRAVITY_PROJECT_ROOTS", json.dumps([str(root)]))
    monkeypatch.setenv("ALLOWLISTED_FOLDERS", json.dumps([str(root)]))
    monkeypatch.setenv("ANTIGRAVITY_STATE_DB_PATH", str(tmp_path / "none" / "x" / "state.vscdb"))
    reset_settings_cache()
    yield shop
    reset_settings_cache()


@pytest.fixture
def spawned(monkeypatch: pytest.MonkeyPatch) -> list[tuple[list[str], str | None]]:
    """Record what would have been launched instead of launching it."""
    calls: list[tuple[list[str], str | None]] = []

    def _record(cmd: list[str], cwd: str | None = None) -> SimpleNamespace:
        calls.append((cmd, cwd))
        return SimpleNamespace(pid=1)

    monkeypatch.setattr(system_mcp, "_spawn_detached", _record)
    return calls


# Bug 1: an outdated .env switched approvals off


def test_outdated_env_list_cannot_remove_approvals(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text('HIGH_RISK_TOOLS=["send_email","my_custom_tool"]\n', encoding="utf-8")
    settings = Settings(_env_file=env_file)

    for gate in (
        PreExecutionSafetyGate(settings.HIGH_RISK_TOOLS),
        MCPClientPool(config_path=tmp_path / "none.json", settings=settings).safety_gate,
    ):
        for tool in ("system_install_software", "files_apply_organization", "system_run_command", "my_custom_tool"):
            assert gate.requires_confirmation(tool, {}) is True, tool
        assert gate.requires_confirmation("system_get_stats", {}) is False


# Bug 2: opening an app could run a hidden command


@pytest.mark.parametrize("app", ["cmd", "powershell", "terminal", "notepad", "settings", "vscode"])
@pytest.mark.parametrize("target", ["/c echo hi", "-Command calc", "& calc", "--install-extension evil"])
def test_open_app_never_passes_commands(app: str, target: str, spawned: list) -> None:
    assert system_mcp.system_open_app(app, target)["status"] == "DENIED"
    assert spawned == []


def test_open_app_still_opens_real_files_and_folders(tmp_path: Path, spawned: list) -> None:
    note = tmp_path / "R&D notes.txt"
    note.write_text("hi", encoding="utf-8")

    assert system_mcp.system_open_app("notepad", str(note))["status"] == "SUCCESS"
    assert spawned[-1][0][-1] == str(note.resolve())

    # A shell starts in the folder; the path is never one of its arguments
    assert system_mcp.system_open_app("powershell", str(tmp_path))["status"] == "SUCCESS"
    assert len(spawned[-1][0]) == 1
    assert spawned[-1][1] == str(tmp_path.resolve())
    assert system_mcp.system_open_app("cmd", str(note))["status"] == "DENIED"


def test_names_that_cmd_would_interpret_are_refused() -> None:
    for launcher in (r"C:\Windows\System32\cmd.exe", r"C:\VS Code\bin\code.cmd"):
        cmd = [launcher]
        assert system_mcp._append_open_target(cmd, r"C:\x&calc") is not None
        assert cmd == [launcher]


def test_browser_only_opens_web_addresses(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, spawned: list) -> None:
    fake_edge = tmp_path / "msedge.exe"
    fake_edge.write_bytes(b"MZ")
    monkeypatch.setattr(system_mcp, "_find_browser_executable", lambda _b: ("edge", fake_edge))
    monkeypatch.setattr(system_mcp, "_is_browser_running", lambda _n: False)

    for bad in ("--gpu-launcher=cmd://calc", "file:///C:/Users/me/.env"):
        assert system_mcp.system_open_app("edge", bad)["status"] == "ERROR"
    assert spawned == []
    assert system_mcp.system_open_app("edge", "example.com/a b")["status"] == "SUCCESS"
    assert spawned[-1][0][-1] == "https://example.com/a%20b"


@pytest.mark.asyncio
async def test_browser_capture_refuses_local_files() -> None:
    res = await system_mcp.system_browser_search_and_capture(url="file:///C:/Users/me/.env")
    assert res["status"] == "ERROR"


def test_opening_a_program_or_script_needs_approval(tmp_path: Path) -> None:
    gate = PreExecutionSafetyGate([])
    (tmp_path / "folder.exe").mkdir()

    def asks(tool: str, **args: str) -> bool:
        return gate.requires_confirmation(tool, args)

    for name in ("setup.exe", "run.BAT", "run.bat. ", "x.ps1", "link.lnk", "page.hta"):
        assert asks("system_open_path", path=str(tmp_path / name)), name
        assert asks("system_open_app", app_name="explorer", target_path=str(tmp_path / name)), name
    # Python and similar apps run any file, so the extension doesn't matter
    assert asks("system_open_app", app_name="Python 3.11", target_path=str(tmp_path / "notes.txt"))
    assert asks("system_open_app", app_name="pwsh", target_path=str(tmp_path / "notes.txt"))

    assert not asks("system_open_path", path=str(tmp_path / "report.pdf"))
    assert not asks("system_open_path", path=str(tmp_path / "folder.exe"))
    assert not asks("system_open_path", path="downloads")
    assert not asks("system_open_app", app_name="notepad")
    assert not asks("system_open_app", app_name="notepad", target_path=str(tmp_path / "notes.txt"))
    assert not asks("system_open_app", app_name="powershell", target_path=str(tmp_path))


# Bug 3: the coding agent could run any command


@pytest.mark.parametrize(
    "command",
    ["Write-Output hi", "npm run dev & calc", "npm run dev; calc", "npm install evil", "npm run --help", "npx evil", "npm run a\ncalc"],
)
def test_agents_cannot_run_arbitrary_commands(command: str, project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def _fail(*_a: Any, **_k: Any) -> None:
        raise AssertionError("a command was executed")

    monkeypatch.setattr(dev_tools_helper.subprocess, "run", _fail)
    monkeypatch.setattr(dev_tools_helper.subprocess, "Popen", _fail)
    assert dev_tools_helper.code_run_checks(str(project), command=command)["status"] == "DENIED"
    assert dev_tools_helper.dev_server_manage("start", str(project), command=command)["status"] == "DENIED"


def test_agents_can_still_run_project_scripts(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ran: list[tuple[list[str], str]] = []

    def _run(argv: list[str], *, cwd: str, **_k: Any) -> SimpleNamespace:
        ran.append((argv, cwd))
        return SimpleNamespace(returncode=0, stdout="ok", stderr="")

    monkeypatch.setattr(dev_tools_helper.subprocess, "run", _run)
    assert dev_tools_helper.code_run_checks(str(project), command="npm run test:unit")["status"] == "SUCCESS"
    assert dev_tools_helper.code_run_checks(str(project), command="npm test")["status"] == "SUCCESS"
    assert ran == [
        (["cmd.exe", "/c", "npm", "run", "test:unit"], str(project)),
        (["cmd.exe", "/c", "npm", "test"], str(project)),
    ]


@pytest.mark.asyncio
async def test_agents_cannot_bypass_the_approval_gate(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Agents call tools directly, so the agent loop has to apply the gate itself."""
    script = tmp_path / "run.bat"
    script.write_text("echo hi", encoding="utf-8")
    call = SimpleNamespace(
        id="c1",
        function=SimpleNamespace(
            name="system_open_app", arguments=json.dumps({"app_name": "explorer", "target_path": str(script)})
        ),
    )
    replies = [SimpleNamespace(content="", tool_calls=[call]), SimpleNamespace(content="Needs approval.", tool_calls=None)]

    class _FakeOpenAI:
        def __init__(self, **_kw: Any) -> None:
            self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

        async def _create(self, **_kw: Any) -> SimpleNamespace:
            return SimpleNamespace(choices=[SimpleNamespace(message=replies.pop(0))])

    monkeypatch.setattr("openai.AsyncOpenAI", _FakeOpenAI)
    monkeypatch.setenv("GROQ_API_KEY", "gsk_test")
    reset_settings_cache()

    opened: list[Any] = []
    store = AgentOrchestratorStore(db_path=tmp_path / "agents.db")
    try:
        _answer, _model, trace = await store._execute_react_loop(
            spec={"name": "browser", "system_prompt": "x"},
            goal="open it",
            context_data="",
            retry_hint="",
            openai_tools=[],
            fn_map={"system_open_app": lambda **kw: opened.append(kw)},
            steps_log=[],
        )
    finally:
        store.close()
        reset_settings_cache()
    assert trace[0]["result"]["status"] == "DENIED"
    assert opened == []


# Bug 4: the coding agent could read private files


@pytest.mark.asyncio
async def test_code_explain_file_stays_inside_projects(
    project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    prompts: list[str] = []

    async def _fake_llm(prompt: str, **_kw: Any) -> tuple[str, str]:
        prompts.append(prompt)
        return "explained", "fake"

    monkeypatch.setattr(research_engine, "llm_generate_with_fallback", _fake_llm)
    outside = tmp_path / "private.py"
    outside.write_text("SECRET", encoding="utf-8")
    denied = [outside, project / ".." / ".." / "private.py"]
    for name in (".env", ".env.local", "prod.env", "server.pem", "id_rsa", "google_oauth_client.json"):
        (project / name).write_text("SECRET", encoding="utf-8")
        denied.append(project / name)

    for path in denied:
        assert (await dev_tools_helper.code_explain_file(str(path)))["status"] == "DENIED", path
    assert prompts == []

    (project / "app.py").write_text("print('hello')", encoding="utf-8")
    assert (await dev_tools_helper.code_explain_file(str(project / "app.py")))["status"] == "SUCCESS"
    assert "print('hello')" in prompts[0]


def test_file_index_stays_inside_allowed_folders(project: Path, tmp_path: Path) -> None:
    assert get_settings().ALLOWLISTED_FOLDERS == [project.parent.resolve()]
    assert system_mcp.knowledge_index_folder(str(tmp_path))["status"] == "DENIED"


# Bug 5: taking a screenshot sent it to Telegram


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("request_text", "should_send"),
    [
        ("Send me a screenshot of my screen", True),
        ("Take a screenshot and share it on Telegram", True),
        ("Capture a screenshot and save it to my desktop", False),
        ("Take a picture of my screen", False),
        ("Take a screenshot but don't send it", False),
        ("Take a screenshot without sharing it", False),
        ("How do I send a screenshot in Windows?", False),
    ],
)
async def test_screenshot_is_only_sent_when_asked(request_text: str, should_send: bool) -> None:
    called: list[str] = []

    class _MCP:
        openai_tools = [
            {"type": "function", "function": {"name": name, "parameters": {"type": "object"}}}
            for name in ("system_send_telegram_image", "system_take_screenshot")
        ]

        async def call_tool(self, name: str, *_a: Any) -> dict[str, Any]:
            called.append(name)
            return {"status": "SUCCESS", "result": {}}

    async def _create(**_kw: Any) -> SimpleNamespace:
        text = json.dumps({"spoken_response": "Done, Sir.", "hud_canvas": {"mode": "NONE"}})
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=text, tool_calls=None))])

    store = PersistentMemoryStore()
    try:
        router = HybridBrainRouter(
            Settings(_env_file=None),
            mcp_manager=_MCP(),
            fact_store=store,
            memory=ConversationMemory(store=store),
            groq_client=SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=_create))),
        )
        await router.process_turn(request_text)
    finally:
        store.close()
    assert ("system_send_telegram_image" in called) is should_send


# Bug 6: any website could operate the local API


def test_other_websites_cannot_operate_jarvis() -> None:
    store = PersistentMemoryStore()
    orch = JarvisOrchestrator(
        settings=Settings(_env_file=None, TTS_FALLBACK_PROVIDER="none"),
        memory=ConversationMemory(store=store),
        fact_store=store,
        router=SimpleNamespace(last_model_status=None),  # type: ignore[arg-type]
        mcp_pool=SimpleNamespace(),
        enable_audio=False,
        enable_gpu_stt=False,
        enable_vram_monitor=False,
    )
    with TestClient(create_app(orch)) as client:
        for headers in (
            {"Origin": "https://evil.example"},
            {"Origin": "null"},
            {"Origin": "http://localhost.evil.example"},
            {"Sec-Fetch-Site": "cross-site"},
        ):
            assert client.post("/api/mute", headers=headers).status_code == 403, headers
            assert client.post("/api/autostart/toggle", headers=headers).status_code == 403, headers
            assert client.delete("/api/memory/facts/x", headers=headers).status_code == 403, headers

        # A hostile domain pointed at this computer
        assert client.get("/api/memory", headers={"Host": "evil.example"}).status_code == 400

        # The HUD, the desktop app, and local tools such as Antigravity's callback still work
        for headers in ({"Origin": "http://localhost:3000"}, {"Origin": "http://tauri.localhost"}, {}):
            assert client.post("/api/mute", headers=headers).status_code == 200, headers
        assert client.get("/health", headers={"Host": "127.0.0.1:8765"}).status_code == 200

"""Regression tests for bugs 36-48 in BUG_REPORT.md: speed, the desktop app and smaller issues."""

from __future__ import annotations

import asyncio
import base64
import contextlib
import datetime as dt
import json
import re
import subprocess
import sys
import threading
import time
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest
from fastapi.testclient import TestClient

from backend import paths
from backend.audio import tts_engine
from backend.audio.tts_engine import JarvisTTSEngine
from backend.brain import research_engine
from backend.brain.memory import ConversationMemory, PersistentMemoryStore
from backend.config import REPO_ROOT, Settings
from backend.main import JarvisOrchestrator, create_app
from backend.mcp_client.custom_servers import system_mcp, workspace_mcp
from backend.mcp_client.manager import MCPClientPool
from backend.state_machine import AssistantState


def _orchestrator(tts: Any = None, settings: Settings | None = None) -> JarvisOrchestrator:
    store = PersistentMemoryStore()
    return JarvisOrchestrator(
        settings or Settings(_env_file=None, TTS_FALLBACK_PROVIDER="none"),
        memory=ConversationMemory(store=store),
        fact_store=store,
        tts=tts,
        router=SimpleNamespace(last_model_status=None),  # type: ignore[arg-type]
        mcp_pool=SimpleNamespace(),
        enable_audio=False,
        enable_gpu_stt=False,
        enable_vram_monitor=False,
    )


# Bug 36: slow requests froze everything


@pytest.mark.asyncio
async def test_slow_requests_do_not_freeze_the_backend(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import httpx

    import backend.brain.knowledge_base as kb

    orch = _orchestrator(settings=Settings(_env_file=None, TTS_FALLBACK_PROVIDER="none", ALLOWLISTED_FOLDERS=[tmp_path]))
    (tmp_path / "big.txt").write_text("hello", encoding="utf-8")

    def _slow(*_a: Any, **_k: Any) -> dict[str, Any]:
        time.sleep(0.5)
        return {"status": "SUCCESS", "text": "done", "facts": [], "conversations": []}

    monkeypatch.setattr(orch.fact_store, "generate_daily_summary", _slow)
    monkeypatch.setattr(orch.fact_store, "semantic_search", _slow)
    monkeypatch.setattr(kb, "extract_document_data", _slow)
    longest_gap = 0.0

    async def _heartbeat() -> None:
        nonlocal longest_gap
        while True:
            before = time.monotonic()
            await asyncio.sleep(0.01)
            longest_gap = max(longest_gap, time.monotonic() - before)

    beat = asyncio.create_task(_heartbeat())
    transport = httpx.ASGITransport(app=create_app(orch))
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as client:
        answers = await asyncio.gather(
            client.post("/api/memory/daily-summary", json={}),
            client.get("/api/memory/search?q=x"),
            client.get("/api/files/preview", params={"path": str(tmp_path / "big.txt")}),
        )
    beat.cancel()
    assert [a.status_code for a in answers] == [200, 200, 200]
    assert longest_gap < 0.3


def test_a_damaged_file_gives_a_clear_preview_error(tmp_path: Path) -> None:
    (tmp_path / "bad.pdf").write_bytes(b"not a pdf")
    app = create_app(_orchestrator(settings=Settings(_env_file=None, TTS_FALLBACK_PROVIDER="none", ALLOWLISTED_FOLDERS=[tmp_path])))
    with TestClient(app) as client:
        res = client.get("/api/files/preview", params={"path": str(tmp_path / "bad.pdf")})
    assert res.status_code == 200
    assert "damaged" in res.json()["error"]


# Bug 37: hearing himself during long replies


@pytest.mark.asyncio
async def test_long_replies_are_recognised_as_his_own_voice(monkeypatch: pytest.MonkeyPatch) -> None:
    class _TTS:
        def cancel(self) -> None:
            pass

        async def stream_to_hud(self, *_a: Any, **_k: Any) -> dict[str, Any]:
            return {"playback_left_sec": 55.0}

    orch = _orchestrator(tts=_TTS())

    class _Hud:
        async def send_text(self, _text: str) -> None:
            pass

    orch.ws_clients.add(_Hud())  # type: ignore[arg-type]
    await orch.state_machine.transition_to(AssistantState.THINKING, {}, force=True)
    await orch._speak_response("The quarterly report shows that revenue grew by nine percent this year Sir")
    now = time.monotonic()
    assert orch._is_self_echo("revenue grew by nine percent", now + 50)
    assert not orch._is_self_echo("revenue grew by nine percent", now + 60)
    assert orch._is_followup_window_active(now + 58)


@pytest.mark.asyncio
async def test_speech_length_is_measured() -> None:
    engine = _engine([("audio", 60_000), ("audio", 60_000)])
    res = await engine.stream_to_hud("Hello", lambda *_a: None)
    assert res["duration_sec"] == pytest.approx(20.0)
    assert 18.0 < res["playback_left_sec"] <= 20.0


# Bug 43: the backup voice started over


def _engine(script: list[Any], heard: list[str] | None = None) -> JarvisTTSEngine:
    """An engine whose online voice follows `script` and whose backup voice notes what it was asked to say."""

    class _Edge:
        async def stream(self) -> AsyncIterator[dict[str, Any]]:
            for step in script:
                if isinstance(step, Exception):
                    raise step
                kind, value = step
                if kind == "audio":
                    yield {"type": "audio", "data": b"\0" * value}
                else:
                    word, start, length = value
                    yield {"type": "WordBoundary", "text": word, "offset": start * 1e7, "duration": length * 1e7}

    class _Kokoro:
        async def create_stream(self, text: str, **_k: Any) -> AsyncIterator[tuple[np.ndarray, int]]:
            assert heard is not None
            heard.append(text)
            yield np.zeros(24000, dtype=np.float32), 24000

    return JarvisTTSEngine(
        Settings(_env_file=None), communicate_factory=lambda **_k: _Edge(), kokoro_factory=lambda: _Kokoro()
    )


@pytest.mark.asyncio
async def test_backup_voice_carries_on_where_the_first_stopped() -> None:
    heard: list[str] = []
    words: list[dict[str, Any]] = []
    script = [
        ("word", ("Good", 0.0, 0.4)),
        ("word", ("morning", 0.5, 0.4)),
        ("word", ("Sir", 1.0, 0.5)),  # announced, but its sound never arrived
        ("audio", 6000),
        ConnectionError("network lost"),
    ]
    res = await _engine(script, heard).stream_to_hud(
        "Good morning, Sir. It is raining.", lambda ev, p: words.append(p) if ev == "TTS_WORD_BOUNDARY" else None
    )
    assert heard == ["Sir. It is raining."]
    assert res["provider"] == "kokoro" and res["duration_sec"] == pytest.approx(2.0)
    assert words[3]["word"] == "Sir." and words[3]["offset_ms"] == pytest.approx(1000.0)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("script", "expected"),
    [
        ([ConnectionError("offline")], ["Hello Sir."]),
        ([("word", ("Hello", 0.0, 0.2)), ("word", ("Sir", 0.3, 0.2)), ("audio", 6000), ConnectionError("late")], []),
    ],
    ids=["nothing-said-yet", "everything-said"],
)
async def test_backup_voice_says_only_what_is_missing(script: list[Any], expected: list[str]) -> None:
    heard: list[str] = []
    await _engine(script, heard).stream_to_hud("Hello Sir.", lambda *_a: None)
    assert heard == expected


# Bug 44: no chime after an interruption


def test_chime_plays_after_an_interruption(monkeypatch: pytest.MonkeyPatch) -> None:
    played: list[int] = []
    fake = SimpleNamespace(stop=lambda: None, wait=lambda: None, play=lambda pcm, **_k: played.append(len(pcm)))
    monkeypatch.setitem(sys.modules, "sounddevice", fake)
    monkeypatch.setattr(tts_engine, "run_ffmpeg", lambda *_a: b"\1\0" * 10)
    engine = JarvisTTSEngine(Settings(_env_file=None))
    engine.cancel()
    asyncio.run(engine.play_audio_locally_async(b"chime"))
    assert played == [10]

    def _interrupted(*_a: Any) -> bytes:
        engine.cancel()
        return b"\1\0" * 10

    monkeypatch.setattr(tts_engine, "run_ffmpeg", _interrupted)
    asyncio.run(engine.play_audio_locally_async(b"chime"))
    assert played == [10]  # a new interruption still stops it


# Bug 38: the built desktop app was refused


@pytest.mark.parametrize(
    ("origin", "allowed"), [("http://tauri.localhost", True), ("http://localhost:3000", True), ("https://evil.example", False)]
)
def test_desktop_app_may_read_from_the_backend(origin: str, allowed: bool) -> None:
    with TestClient(create_app(_orchestrator())) as client:
        res = client.get("/api/memory", headers={"Origin": origin})
        assert (res.headers.get("access-control-allow-origin") == origin) is allowed
        check = {"Origin": origin, "Access-Control-Request-Method": "DELETE"}
        assert (client.options("/api/memory/facts/x", headers=check).status_code == 200) is allowed


# Bug 39: the window couldn't be moved


def test_desktop_window_can_be_moved() -> None:
    hud = REPO_ROOT / "hud-frontend"
    allowed = json.loads((hud / "src-tauri" / "capabilities" / "default.json").read_text(encoding="utf-8"))["permissions"]
    assert {"core:window:allow-start-dragging", "core:window:allow-minimize", "core:window:allow-hide"} <= set(allowed)
    assert "data-tauri-drag-region" in (hud / "src" / "components" / "WindowFrame.tsx").read_text(encoding="utf-8")


# Bug 40: terminals opened without a window


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
@pytest.mark.parametrize(("app", "own_window"), [("cmd", True), ("powershell", True), ("notepad", False), ("settings", False)])
def test_terminals_get_a_window(monkeypatch: pytest.MonkeyPatch, app: str, own_window: bool) -> None:
    started: list[dict[str, Any]] = []
    monkeypatch.setattr(subprocess, "Popen", lambda cmd, **kw: started.append(kw) or SimpleNamespace(pid=1))
    assert system_mcp.system_open_app(app)["status"] == "SUCCESS"
    flags = started[0]["creationflags"]
    assert bool(flags & subprocess.CREATE_NEW_CONSOLE) is own_window
    assert bool(flags & subprocess.CREATE_NO_WINDOW) is not own_window
    if own_window:
        assert started[0].get("stdout") is None and started[0]["cwd"] == str(Path.home())


# Bug 41: muting twice turned the sound back on


@pytest.fixture
def speakers(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    device = SimpleNamespace(level=30, muted=False)

    @contextlib.contextmanager
    def _open() -> Iterator[SimpleNamespace]:
        yield device

    monkeypatch.setattr(system_mcp, "open_speakers", _open)
    monkeypatch.setattr(system_mcp, "_tap_vk", lambda *_a, **_k: pytest.fail("pressed a key"))
    return device


def test_mute_is_not_a_toggle(speakers: SimpleNamespace) -> None:
    for tool in (system_mcp.system_volume_control, system_mcp.system_media_control, system_mcp.system_volume_control):
        assert tool("mute")["muted"] is True
        assert speakers.muted is True
    assert system_mcp.system_volume_control("unmute")["muted"] is False
    assert speakers.level == 30  # unmuting used to raise the volume


def test_volume_is_set_exactly(speakers: SimpleNamespace) -> None:
    speakers.muted = True
    assert system_mcp.system_volume_control("set", level=45) == {
        "status": "SUCCESS", "action": "set", "level": 45, "muted": False,
    }  # fmt: skip
    assert system_mcp.system_volume_control("up", step_count=3)["level"] == 51
    assert system_mcp.system_volume_control("down", step_count=50)["level"] == 0


def test_no_speakers_is_an_error(monkeypatch: pytest.MonkeyPatch) -> None:
    def _none() -> Any:
        raise OSError("no device")

    monkeypatch.setattr(system_mcp, "open_speakers", _none)
    assert system_mcp.system_volume_control("mute")["status"] == "ERROR"


# Bug 42: closing the wrong window

_WINDOWS = [
    ("chrome extension notes - Visual Studio Code", "Code.exe"),
    ("How to close Chrome - Microsoft Edge", "msedge.exe"),
    ("Calculator", "ApplicationFrameHost.exe"),
    ("Budget - Excel", "EXCEL.EXE"),
    ("Inbox - Google Chrome", "chrome.exe"),
    ("Report.pdf - Foxit Reader", "FoxitPDFReader.exe"),
]


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("Chrome", "chrome.exe"),
        ("the Google Chrome window", "chrome.exe"),
        ("chrome.exe", "chrome.exe"),
        ("Edge", "msedge.exe"),
        ("VS Code", "Code.exe"),
        ("calculator", "ApplicationFrameHost.exe"),
        ("excel", "EXCEL.EXE"),
        ("foxit reader", "FoxitPDFReader.exe"),
        ("Report.pdf", "FoxitPDFReader.exe"),
        ("inbox", "chrome.exe"),
        ("Spotify", None),
        ("", None),
    ],
)
def test_the_right_window_is_found(monkeypatch: pytest.MonkeyPatch, query: str, expected: str | None) -> None:
    windows = [{"hwnd": i, "title": t, "pid": i, "process_name": p} for i, (t, p) in enumerate(_WINDOWS)]
    monkeypatch.setattr(system_mcp, "_enumerate_top_windows", lambda: windows)
    found = system_mcp._find_matching_window(query)
    assert (found["process_name"] if found else None) == expected


def test_an_app_that_is_not_open_closes_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    windows = [{"hwnd": 1, "title": _WINDOWS[0][0], "pid": 1, "process_name": "Code.exe"}]
    monkeypatch.setattr(system_mcp, "_enumerate_top_windows", lambda: windows)
    assert system_mcp.system_close_app("Chrome")["status"] == "ERROR"


# Bug 45: false alerts from watched websites


class _Site:
    """Serves the pages in order and repeats the last one."""

    def __init__(self, *pages: str) -> None:
        self.pages = list(pages)

    async def fetch(self, url: str, **_k: Any) -> dict[str, Any]:
        text = self.pages.pop(0) if len(self.pages) > 1 else self.pages[0]
        return {"status": "SUCCESS", "url": url, "text": text, "text_hash": str(hash(text))}


async def _watch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *pages: str) -> tuple[list[bool], list[str]]:
    prompts: list[str] = []

    async def _llm(prompt: str, **_k: Any) -> tuple[str, str]:
        prompts.append(prompt)
        return "", ""

    monkeypatch.setattr(research_engine, "fetch_webpage_clean", _Site(*pages).fetch)
    monkeypatch.setattr(research_engine, "llm_generate_with_fallback", _llm)
    monkeypatch.setattr(research_engine, "_RELOAD_DELAY_SEC", 0.0)
    store = research_engine.WebMonitorStore(tmp_path / "m.db")
    mon = store.add_monitor("Shop", "https://shop.example")["monitor_id"]
    results = [await store.check_monitor(mon) for _ in range(2)]
    store.close()
    return [bool(r["changed"]) for r in results], prompts


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("before", "after"),
    [
        ("Open now 14:05:09 GPU price 500", "Open now 15:10:44 GPU price 500"),
        ("News 1,204 views Visitors: 88", "News 1,391 views Visitors: 102"),
        ("Posted 5 minutes ago by Omar", "Posted 2 hours ago by Omar"),
    ],
)
async def test_clocks_and_counters_raise_no_alert(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, before: str, after: str) -> None:
    changed, prompts = await _watch(tmp_path, monkeypatch, before, after)
    assert changed == [False, False] and prompts == []


@pytest.mark.asyncio
async def test_content_that_differs_on_every_load_raises_no_alert(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    changed, _ = await _watch(tmp_path, monkeypatch, "Tip: eat well. GPU 500", "Tip: sleep more. GPU 500", "Tip: go outside now. GPU 500")
    assert changed == [False, False]


@pytest.mark.asyncio
async def test_a_real_change_is_reported_even_next_to_noise(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    pages = ("Tip: eat well. GPU price EGP 500 today", "Tip: sleep more. GPU price EGP 450 today", "Tip: go outside. GPU price EGP 450 today")
    changed, prompts = await _watch(tmp_path, monkeypatch, *pages)
    assert changed == [False, True]
    assert "EGP 500" in prompts[0] and "EGP 450" in prompts[0]
    assert prompts[0].count("BEFORE") == 1 and "eat well" not in prompts[0]  # the rotating tip isn't listed


def test_todays_date_is_ignored_but_other_dates_are_not() -> None:
    hide = research_engine._hide_changing_bits
    today, tomorrow = dt.date(2026, 12, 31), dt.date(2027, 1, 1)
    assert hide("Thursday, 31 December 2026 Sale", today) == hide("Friday, 1 January 2027 Sale", tomorrow)
    assert hide("Launch on 5 March 2027", today) != hide("Launch on 9 March 2027", today)


# Bug 46: Google sign-in blocked the tools


def test_google_sign_in_does_not_hold_up_the_tools(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from google_auth_oauthlib.flow import InstalledAppFlow

    (tmp_path / "client.json").write_text("{}", encoding="utf-8")
    monkeypatch.setenv("GOOGLE_CREDENTIALS_PATH", str(tmp_path / "client.json"))
    monkeypatch.setenv("GOOGLE_TOKEN_PATH", str(tmp_path / "token.json"))
    monkeypatch.setattr(workspace_mcp, "_sign_in", {"thread": None, "error": ""})
    finish, opened = threading.Event(), []

    def _run_local_server(**kwargs: Any) -> Any:
        opened.append(kwargs)
        finish.wait(5)
        if len(opened) == 1:
            raise TimeoutError("nobody signed in")
        return SimpleNamespace(to_json=lambda: '{"signed": "in"}')

    monkeypatch.setattr(
        InstalledAppFlow, "from_client_secrets_file", lambda *_a: SimpleNamespace(run_local_server=_run_local_server)
    )
    started = time.monotonic()
    first = workspace_mcp.summarize_unread_emails()
    second = workspace_mcp.list_upcoming_calendar_events()
    assert time.monotonic() - started < 2.0
    assert first["status"] == second["status"] == "NEEDS_SETUP"
    assert "just opened" in first["error"] and "still open" in second["error"]
    assert len(opened) == 1 and opened[0]["timeout_seconds"] > 0

    finish.set()
    workspace_mcp._sign_in["thread"].join(5)
    assert "nobody signed in" in workspace_mcp.summarize_unread_emails()["error"]
    workspace_mcp._sign_in["thread"].join(5)
    assert (tmp_path / "token.json").read_text(encoding="utf-8") == '{"signed": "in"}'


# Bug 47: one bad message dropped the HUD's connection


def test_bad_hud_messages_keep_the_connection(monkeypatch: pytest.MonkeyPatch) -> None:
    orch = _orchestrator()
    with TestClient(create_app(orch)) as client, client.websocket_connect("/ws/hud") as ws:
        assert ws.receive_json()["payload"]["connected"] is True
        for bad in ("[]", "5", "null", "{", '"text"', '{"action": 7, "payload": []}'):
            ws.send_text(bad)
        ws.send_bytes(base64.b64decode("AAEC"))
        with monkeypatch.context() as patch:
            patch.setattr(orch, "set_mic_muted", lambda _m: 1 / 0)
            ws.send_json({"action": "TOGGLE_MUTE"})
            ws.send_json({"action": "RESET_MEMORY"})
            assert ws.receive_json()["payload"]["tool"] == "memory"


# Bug 48: paths of one laptop in the code


def test_no_home_folder_is_written_into_the_code() -> None:
    found = []
    skip = {"node_modules", "target", "out", ".next", "__pycache__", "data", "models", "credentials", "gen"}
    for folder in ("backend", "scripts", "tests", "hud-frontend/src", "hud-frontend/src-tauri"):
        for path in (REPO_ROOT / folder).rglob("*"):
            if skip & set(path.relative_to(REPO_ROOT).parts) or path.suffix not in (".py", ".ps1", ".bat", ".ts", ".tsx", ".json", ".rs"):
                continue
            if re.search(r"[Uu]sers[/\\]+(?!you\b|me\b|Public\b)\w+[/\\]", path.read_text(encoding="utf-8", errors="ignore")):
                found.append(path.name)
    for name in ("mcp_servers.json", ".env.example"):
        if re.search(r"Users/(?!you/)", (REPO_ROOT / name).read_text(encoding="utf-8")):
            found.append(name)
    assert [f for f in found if f != Path(__file__).name] == []


def test_paths_follow_the_user(tmp_path: Path) -> None:
    code = "from backend.config import Settings; s = Settings(_env_file=None); print(s.ANTIGRAVITY_CLI_PATH, s.ANTIGRAVITY_LOG_DIR)"
    import os

    env = {**os.environ, "LOCALAPPDATA": str(tmp_path / "L"), "APPDATA": str(tmp_path / "R")}
    env.pop("ANTIGRAVITY_CLI_PATH", None)
    out = subprocess.run([sys.executable, "-c", code], cwd=REPO_ROOT, env=env, capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL)
    assert str(tmp_path / "L") in out.stdout and str(tmp_path / "R") in out.stdout, out.stderr


def test_server_list_points_at_this_copy(tmp_path: Path) -> None:
    servers = json.loads((REPO_ROOT / "mcp_servers.json").read_text(encoding="utf-8"))["mcpServers"]
    (tmp_path / "notes").mkdir()
    folders = [tmp_path / "notes", tmp_path / "missing"]
    assert paths.expand_server_args(servers["desktop-filesystem"]["args"], folders)[-1] == (tmp_path / "notes").as_posix()
    for name, server in servers.items():
        if server.get("disabled") or name == "desktop-filesystem":
            continue
        assert paths.expand_server_args([server["command"]], [])[0] == sys.executable
        assert Path(paths.expand_server_args(server["args"], [])[0]).is_file(), name


@pytest.mark.asyncio
async def test_a_server_with_placeholders_starts(tmp_path: Path) -> None:
    config = tmp_path / "servers.json"
    args = ["${REPO_ROOT}/backend/mcp_client/custom_servers/workspace_mcp.py"]
    config.write_text(json.dumps({"mcpServers": {"g": {"command": "${PYTHON}", "args": args}}}), encoding="utf-8")
    pool = MCPClientPool(config_path=config)
    await pool.initialize()
    try:
        assert pool.active_servers == ["g"]
        assert "summarize_unread_emails" in {t["function"]["name"] for t in pool.openai_tools}
    finally:
        await pool.close()

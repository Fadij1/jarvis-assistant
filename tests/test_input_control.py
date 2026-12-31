"""Tests for mouse and keyboard control. Nothing here moves the real mouse or presses a real key."""

from __future__ import annotations

import sys
from types import SimpleNamespace
from typing import Any

import pytest

from backend.brain.memory import ConversationMemory, PersistentMemoryStore
from backend.brain.prompts import JARVIS_SYSTEM_PROMPT
from backend.brain.router import HybridBrainRouter
from backend.brain.safety_gate import PreExecutionSafetyGate
from backend.config import Settings
from backend.mcp_client.custom_servers import _input, system_mcp

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows only")

_HUD = {"hwnd": 1, "title": "J.A.R.V.I.S. HUD", "pid": 1, "process_name": "jarvis_hud.exe"}
_WORD = {"hwnd": 2, "title": "Letter - Word", "pid": 2, "process_name": "WINWORD.EXE"}
_CMD = {"hwnd": 3, "title": "Command Prompt", "pid": 3, "process_name": "cmd.exe"}
_OVERLAY = {"hwnd": 4, "title": "NVIDIA GeForce Overlay", "pid": 4, "process_name": "NVIDIA Overlay.exe"}
_RUN = {"hwnd": 5, "title": "Run", "pid": 5, "process_name": "explorer.exe"}


class _Desktop:
    """A pretend desktop: windows listed front to back, and a log of everything done to them."""

    def __init__(self) -> None:
        self.windows = [_WORD]
        self.focus_works = True
        self.log: list[Any] = []
        self.at_point: int | None = None
        self.cursor = (500, 500)

    def show(self, *windows: dict[str, Any]) -> None:
        self.windows = list(windows)

    def focus(self, hwnd: int) -> bool:
        if self.focus_works:
            self.windows.sort(key=lambda w: w["hwnd"] != hwnd)
        self.log.append(("focus", hwnd))
        return self.focus_works

    def move(self, x: int, y: int) -> None:
        self.cursor = (x, y)
        self.log.append(("move", x, y))


@pytest.fixture
def desktop(monkeypatch: pytest.MonkeyPatch) -> _Desktop:
    d = _Desktop()

    def _front() -> dict[str, Any]:
        top = d.windows[0] if d.windows else {}
        return {"window_title": top.get("title", ""), "process_name": top.get("process_name")}

    fakes = {
        "_send": lambda *_e: pytest.fail("real input"),
        "foreground_window": lambda: d.windows[0]["hwnd"] if d.windows else 0,
        "bring_to_front": d.focus,
        "accepts_input": lambda hwnd: hwnd != _OVERLAY["hwnd"],
        "is_in_view": lambda _h: True,
        "is_always_on_top": lambda hwnd: hwnd == _HUD["hwnd"],
        "minimize_quietly": lambda hwnd: d.log.append(("aside", hwnd)),
        "unminimize_quietly": lambda hwnd: d.log.append(("back", hwnd)),
        "window_at": lambda _x, _y: d.at_point if d.at_point is not None else (d.windows[0]["hwnd"] if d.windows else 0),
        "window_center": lambda _h: (300, 300),
        "cursor_position": lambda: d.cursor,
        "is_on_screen": lambda x, y: 0 <= x < 1920 and 0 <= y < 1080,
        "move_cursor": d.move,
        "click": lambda button="left", times=1: d.log.append(("click", button, times)),
        "drag": lambda a, b: d.log.append(("drag", a, b)),
        "scroll": lambda n, horizontal=False: d.log.append(("scroll", n, horizontal)),
        "type_text": lambda text: d.log.append(("type", d.windows[0]["hwnd"], text)),
        "press_keys": lambda codes, times=1: d.log.append(("keys", d.windows[0]["hwnd"], codes, times)),
    }
    for name, fake in fakes.items():
        monkeypatch.setattr(_input, name, fake)
    monkeypatch.setattr(system_mcp, "_enumerate_top_windows", lambda: list(d.windows))
    monkeypatch.setattr(system_mcp, "system_get_active_window", _front)
    monkeypatch.setattr(system_mcp.time, "sleep", lambda _s: None)
    return d


# Typing goes to the right window, or nowhere


def test_typing_goes_to_the_named_app(desktop: _Desktop) -> None:
    desktop.show(_HUD, _CMD, _WORD)
    res = system_mcp.system_keyboard_action("type", text="Dear Omar", window_query="Word")
    assert res["status"] == "SUCCESS" and res["window"] == "Letter - Word"
    assert desktop.log[-1] == ("type", 2, "Dear Omar")


def test_typing_never_lands_in_the_hud(desktop: _Desktop) -> None:
    desktop.show(_HUD, _OVERLAY, _WORD)
    assert system_mcp.system_keyboard_action("type", text="hi")["window"] == "Letter - Word"
    assert desktop.log[-1][:2] == ("type", 2)


def test_nothing_is_typed_when_the_window_does_not_come_forward(desktop: _Desktop) -> None:
    desktop.show(_CMD, _WORD)
    desktop.focus_works = False
    res = system_mcp.system_keyboard_action("type", text="hi", window_query="Word")
    assert res["status"] == "ERROR" and "nothing was typed" in res["error"]
    assert all(entry[0] == "focus" for entry in desktop.log)


@pytest.mark.parametrize(
    "args", [{"action": "type"}, {"action": "hotkey", "keys": "ctrl+banana"}, {"action": "hotkey"}, {"action": "dance"},
             {"action": "type", "text": "x" * 5001}, {"action": "type", "text": "x", "window_query": "No Such App"}]
)  # fmt: skip
def test_keyboard_mistakes_do_nothing(desktop: _Desktop, monkeypatch: pytest.MonkeyPatch, args: dict[str, Any]) -> None:
    clock = iter(range(0, 1000, 5))
    monkeypatch.setattr(system_mcp.time, "monotonic", lambda: next(clock))
    assert system_mcp.system_keyboard_action(**args)["status"] == "ERROR"
    assert desktop.log == []


@pytest.mark.parametrize(
    ("combo", "codes"),
    [
        ("enter", [0x0D]),
        ("Ctrl + Shift + T", [0x11, 0x10, ord("T")]),
        ("ctrl++", [0x11, 0xBB]),
        ("+", [0xBB]),
        ("ctrl+-", [0x11, 0xBD]),
        ("alt+f4", [0x12, 0x73]),
        ("Page Down", [0x22]),
        ("arrow_left", [0x25]),
        ("windows+d", [0x5B, ord("D")]),
        ("f8", [0x77]),
    ],
)
def test_key_names(combo: str, codes: list[int]) -> None:
    assert _input.parse_keys(combo) == codes


def test_text_becomes_the_right_key_events(monkeypatch: pytest.MonkeyPatch) -> None:
    sent: list[Any] = []
    monkeypatch.setattr(_input, "_send", lambda *events: sent.extend(events))
    _input.type_text("aم😀\r\n")
    down = [e.data.ki for e in sent if not e.data.ki.dwFlags & 2]
    assert [k.wScan for k in down[:-1]] == [0x61, 0x0645, 0xD83D, 0xDE00]
    assert down[-1].wVk == 0x0D and len(sent) == 10


def test_keys_are_released_after_a_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    released: list[int] = []

    def _fail_on_s(event: Any) -> None:
        if event.data.ki.dwFlags & 2:
            released.append(event.data.ki.wVk)
        elif event.data.ki.wVk == ord("S"):
            raise _input.InputBlocked("no")

    monkeypatch.setattr(_input, "_send", _fail_on_s)
    with pytest.raises(_input.InputBlocked):
        _input.press_keys([0x11, ord("S")])
    assert released == [ord("S"), 0x11]


# Mouse


def test_mouse_actions(desktop: _Desktop) -> None:
    mouse = system_mcp.system_mouse_action
    assert mouse("get_position")["x"] == 500
    mouse("move_by", x=-20, y=10)
    assert desktop.cursor == (480, 510)
    mouse("double_click", x=10, y=20)
    mouse("right_click")
    mouse("drag", x=1, y=2, to_x=3, to_y=4)
    mouse("scroll_down", scroll_amount=2)
    mouse("scroll_right", scroll_amount=1)
    acts = [entry for entry in desktop.log if entry[0] in ("click", "drag", "scroll")]
    assert acts == [("click", "left", 2), ("click", "right", 1), ("drag", (1, 2), (3, 4)), ("scroll", -2, False), ("scroll", 1, True)]


@pytest.mark.parametrize(
    "args", [{"action": "click", "x": 5000, "y": 10}, {"action": "move"}, {"action": "click", "x": 5}, {"action": "drag", "x": 1, "y": 1}, {"action": "fly"}]
)
def test_mouse_mistakes_do_nothing(desktop: _Desktop, args: dict[str, Any]) -> None:
    assert system_mcp.system_mouse_action(**args)["status"] == "ERROR"
    assert desktop.log == []


def test_scrolling_by_pixels_is_understood(desktop: _Desktop) -> None:
    system_mcp.system_mouse_action("scroll_down", scroll_amount=500, window_query="Word")
    assert desktop.log[-1] == ("scroll", -5, False)


@pytest.mark.asyncio
async def test_the_model_is_given_the_list_of_actions() -> None:
    from backend.mcp_client.manager import _normalize_parameters_schema

    tools = {t.name: _normalize_parameters_schema(t.inputSchema)["properties"] for t in await system_mcp.mcp.list_tools()}
    assert "scroll_down" in tools["system_mouse_action"]["action"]["enum"]
    assert tools["system_keyboard_action"]["action"]["enum"] == ["type", "hotkey"]
    assert tools["system_click_ui_element"]["button"]["enum"] == ["left", "right", "double"]


def test_the_hud_steps_aside_and_is_never_clicked(desktop: _Desktop) -> None:
    desktop.show(_HUD, _WORD)
    desktop.at_point = _WORD["hwnd"]  # what's there once the HUD is out of the way
    assert system_mcp.system_mouse_action("click", x=50, y=50)["status"] == "SUCCESS"
    assert [e[0] for e in desktop.log] == ["aside", "move", "click", "back"]

    desktop.log.clear()
    desktop.at_point = _HUD["hwnd"]  # it is still in the way, so its Approve button could be under the mouse
    res = system_mcp.system_mouse_action("click", x=50, y=50)
    assert res["status"] == "ERROR" and "own buttons" in res["error"]
    assert not any(e[0] == "click" for e in desktop.log)


# Commands still need approval


@pytest.mark.parametrize(
    ("windows", "tool", "args", "asks"),
    [
        ([_WORD, _CMD], "system_keyboard_action", {"action": "type", "text": "hi"}, False),
        ([_CMD, _WORD], "system_keyboard_action", {"action": "type", "text": "dir"}, True),
        ([_HUD, _CMD], "system_keyboard_action", {"action": "hotkey", "keys": "enter"}, True),
        ([_WORD, _CMD], "system_keyboard_action", {"action": "type", "text": "dir", "window_query": "command prompt"}, True),
        ([_RUN, _WORD], "system_keyboard_action", {"action": "type", "text": "cmd"}, True),
        ([_WORD], "system_keyboard_action", {"action": "hotkey", "keys": "win+r"}, True),
        ([_WORD], "system_keyboard_action", {"action": "hotkey", "keys": "ctrl+s"}, False),
        ([_CMD, _WORD], "system_mouse_action", {"action": "right_click"}, True),
        ([_CMD, _WORD], "system_mouse_action", {"action": "click"}, False),
        ([_WORD, _CMD], "system_mouse_action", {"action": "right_click"}, False),
    ],
)
def test_only_terminals_need_approval(
    desktop: _Desktop, windows: list[dict[str, Any]], tool: str, args: dict[str, Any], asks: bool
) -> None:
    desktop.show(*windows)
    assert PreExecutionSafetyGate([]).requires_confirmation(tool, args) is asks


def test_approval_is_asked_when_the_window_is_unknown(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(system_mcp, "find_input_target", lambda _q: 1 / 0)
    assert PreExecutionSafetyGate([]).requires_confirmation("system_keyboard_action", {"action": "type", "text": "x"})


# JARVIS knows he can do it


@pytest.mark.parametrize("said", ["Write hello in Notepad", "Scroll down a bit", "Press enter", "Go back", "Put my name in the box"])
def test_he_always_has_the_mouse_and_keyboard(tmp_path: Any, said: str) -> None:
    control = {"system_click_ui_element", "system_mouse_action", "system_keyboard_action"}
    servers = {name: "laptop-system" for name in (*control, *(f"extra_{i}" for i in range(50)))}
    store = PersistentMemoryStore()
    router = HybridBrainRouter(
        Settings(_env_file=None, ANTIGRAVITY_TASKS_PATH=tmp_path / "t.json"),
        mcp_manager=SimpleNamespace(tool_to_server=servers), fact_store=store, memory=ConversationMemory(store=store),
    )  # fmt: skip
    tools = [{"type": "function", "function": {"name": name}} for name in servers]
    assert control <= {t["function"]["name"] for t in router._select_tools_for_turn(tools, said) or []}
    assert all(name in JARVIS_SYSTEM_PROMPT for name in control)

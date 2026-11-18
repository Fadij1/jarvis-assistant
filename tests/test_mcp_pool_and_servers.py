"""Integration and unit tests for Phase 2.1 (MCPClientPool), 2.2 (Filesystem MCP), and 2.3 (System MCP)."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest

from backend.brain.safety_gate import PreExecutionSafetyGate
from backend.config import Settings
from backend.mcp_client.manager import MCPClientPool
from backend.state_machine import AssistantState, JarvisStateMachine


@pytest.mark.asyncio
async def test_mcp_client_pool_discovery_filesystem_and_system_tools() -> None:
    """Verify MCPClientPool connects desktop-filesystem & laptop-system, isolates unimplemented servers, and enforces safety rules."""
    settings = Settings()
    gate = PreExecutionSafetyGate(
        high_risk_tools=settings.HIGH_RISK_TOOLS,
        timeout_sec=2,
        allowlisted_folders=settings.ALLOWLISTED_FOLDERS,
    )
    sm = JarvisStateMachine(initial_state=AssistantState.THINKING)
    pool = MCPClientPool(settings=settings, safety_gate=gate, state_machine=sm)

    await pool.initialize()
    try:
        # 1. Server isolation: desktop-filesystem and laptop-system active; disabled/unimplemented skipped cleanly
        assert "desktop-filesystem" in pool.active_servers
        assert "laptop-system" in pool.active_servers
        assert "whatsapp" not in pool.active_servers

        # 2. Verify all 10 required filesystem tools + 12 laptop-system tools are in openai_tools
        tool_names = {t["function"]["name"] for t in pool.openai_tools}
        required_fs_tools = {
            "read_file",
            "read_multiple_files",
            "write_file",
            "edit_file",
            "create_directory",
            "list_directory",
            "move_file",
            "search_files",
            "get_file_info",
            "list_allowed_directories",
        }
        required_sys_tools = {
            "system_open_app",
            "system_open_url",
            "system_media_control",
            "system_volume_control",
            "system_clipboard_get",
            "system_clipboard_set",
            "system_get_stats",
            "system_get_active_window",
            "system_take_screenshot",
            "system_notify",
            "system_web_search",
            "system_lock_screen",
            "system_run_command",
        }
        assert required_fs_tools.issubset(tool_names)
        assert required_sys_tools.issubset(tool_names)

        # 3. Verify allowlisted roots via list_allowed_directories
        allowed_res = await pool.call_tool("list_allowed_directories", {})
        assert allowed_res["status"] == "SUCCESS"
        allowed_text = str(allowed_res["result"])
        assert "JarvisWorkspace" in allowed_text
        assert "Projects" in allowed_text
        assert "JarvisNotes" in allowed_text

        # 4. Verify write_file inside allowlisted root executes WITHOUT confirmation prompt
        workspace_root = Path("C:/Users/fadij/Desktop/JarvisWorkspace")
        test_note = workspace_root / "_jarvis_mcp_test_note.txt"
        moved_note = workspace_root / "_jarvis_mcp_test_note_moved.txt"
        try:
            write_res = await pool.call_tool(
                "write_file",
                {"path": str(test_note), "content": "Hello from JARVIS MCP test."},
            )
            assert write_res["status"] == "SUCCESS"
            assert test_note.is_file()

            read_res = await pool.call_tool("read_file", {"path": str(test_note)})
            assert read_res["status"] == "SUCCESS"
            assert "Hello from JARVIS MCP test." in str(read_res["result"])

            # 5. Path traversal / outside-root access rejection
            outside_read = await pool.call_tool(
                "read_file",
                {"path": "C:/Users/fadij/Desktop/JarvisWorkspace/../outside_secret.txt"},
            )
            assert outside_read["status"] == "ERROR"

            # Outside-root write_file requires confirmation AND is rejected when denied
            async def deny_ws(event: str, payload: dict[str, Any]) -> None:
                if event == "CONFIRMATION_REQUIRED":
                    asyncio.get_running_loop().call_later(
                        0.01, gate.resolve, payload["request_id"], False
                    )

            outside_write = await pool.call_tool(
                "write_file",
                {"path": "C:/Windows/Temp/not_allowed.txt", "content": "blocked"},
                ws_broadcast_fn=deny_ws,
            )
            assert outside_write["status"] == "DENIED"

            # 6. move_file is gated by PreExecutionSafetyGate (deny first, then approve)
            move_denied = await pool.call_tool(
                "move_file",
                {"source": str(test_note), "destination": str(moved_note)},
                ws_broadcast_fn=deny_ws,
            )
            assert move_denied["status"] == "DENIED"
            assert test_note.is_file()

            async def approve_ws(event: str, payload: dict[str, Any]) -> None:
                if event == "CONFIRMATION_REQUIRED":
                    asyncio.get_running_loop().call_later(
                        0.01, gate.resolve, payload["request_id"], True
                    )

            move_ok = await pool.call_tool(
                "move_file",
                {"source": str(test_note), "destination": str(moved_note)},
                ws_broadcast_fn=approve_ws,
            )
            assert move_ok["status"] == "SUCCESS"
            assert moved_note.is_file()
        finally:
            test_note.unlink(missing_ok=True)
            moved_note.unlink(missing_ok=True)

        # 7. Test laptop-system tools (stats, active window, clipboard, allowlist, gated command)
        stats_res = await pool.call_tool("system_get_stats", {"top_processes": 3})
        assert stats_res["status"] == "SUCCESS"
        assert "gpu" in stats_res["result"]
        assert "cpu" in stats_res["result"]
        assert "ram" in stats_res["result"]
        assert len(stats_res["result"]["top_processes"]) <= 3

        win_res = await pool.call_tool("system_get_active_window", {})
        assert win_res["status"] == "SUCCESS"
        assert "window_title" in win_res["result"]

        # Preserve & restore user's clipboard around test
        orig_clip = await pool.call_tool("system_clipboard_get", {})
        orig_text = (
            orig_clip["result"].get("text", "")
            if isinstance(orig_clip.get("result"), dict)
            else ""
        )
        try:
            set_res = await pool.call_tool(
                "system_clipboard_set",
                {"text": "JARVIS Clipboard Test 123"},
            )
            assert set_res["status"] == "SUCCESS"
            get_res = await pool.call_tool("system_clipboard_get", {})
            assert get_res["status"] == "SUCCESS"
            assert get_res["result"]["text"] == "JARVIS Clipboard Test 123"
        finally:
            await pool.call_tool("system_clipboard_set", {"text": orig_text})

        # Un-allowlisted app is denied by system_open_app
        unallowed_app = await pool.call_tool("system_open_app", {"app_name": "arbitrary_binary.exe"})
        assert unallowed_app["status"] == "SUCCESS"
        assert unallowed_app["result"]["status"] == "DENIED"

        # High-risk system_lock_screen is blocked when denied
        lock_denied = await pool.call_tool("system_lock_screen", {}, ws_broadcast_fn=deny_ws)
        assert lock_denied["status"] == "DENIED"

        # High-risk system_run_command executes when approved
        cmd_ok = await pool.call_tool(
            "system_run_command",
            {"command": "Write-Output 'JARVIS_OK'"},
            ws_broadcast_fn=approve_ws,
        )
        assert cmd_ok["status"] == "SUCCESS"
        assert cmd_ok["result"]["stdout"] == "JARVIS_OK"

        # 8. Simulate stdio child crash and verify automatic reconnect recovery
        sys_handle = pool._servers["laptop-system"]
        await sys_handle.stack.aclose()
        recovered_stats = await pool.call_tool("system_get_stats", {"top_processes": 2})
        assert recovered_stats["status"] == "SUCCESS"
        assert "ram" in recovered_stats["result"]
        assert sm.state == AssistantState.THINKING
    finally:
        await pool.close()

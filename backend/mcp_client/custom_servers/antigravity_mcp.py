"""Custom FastMCP server for Google Antigravity IDE CLI, agent prompt dispatch, and summary retrieval.

TODO: Implement FastMCP("antigravity-ide") tools:
- antigravity_open_workspace: Open a project folder in Antigravity IDE (D:/Antigravity/bin/antigravity.cmd)
- antigravity_dispatch_task: Send a coding/research prompt directly via `antigravity.cmd chat -m agent`
  inside the target workspace and instruct Antigravity to write `.jarvis_summary.json` (or notify
  the FastAPI callback endpoint) upon completion
- antigravity_get_task_summary: Poll/read `.jarvis_summary.json` (and recent logs) so JARVIS can
  summarize Antigravity's completed work back to the user
- antigravity_read_recent_logs: Read latest build/extension/window logs from ANTIGRAVITY_LOG_DIR
- antigravity_run_command: High-risk command runner gated by PreExecutionSafetyGate
"""


def main() -> None:
    """Run the Antigravity IDE MCP server over stdio."""
    raise NotImplementedError("TODO: Implement antigravity_mcp.py")


if __name__ == "__main__":
    main()

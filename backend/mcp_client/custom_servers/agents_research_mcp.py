"""Custom FastMCP server exposing Multi-Agent Orchestration, Real-Time Web Research, Fact-Checking, Cited Reports, and Site/Competitor Monitoring."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

from mcp.server.fastmcp import FastMCP

_REPO_ROOT = Path(__file__).resolve().parents[3]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from backend.brain import research_engine  # noqa: E402
from backend.brain.agents import AgentOrchestratorStore  # noqa: E402
from backend.mcp_client.custom_servers import intelligence_mcp  # noqa: E402
from backend.mcp_client.custom_servers._stdio import run_stdio_server  # noqa: E402

mcp = FastMCP("agents-and-research")


@mcp.tool()
def agent_list() -> dict[str, Any]:
    """List all built-in specialist agents (research, coding, data_analysis, email, scheduling, browser, file_management) and custom agents."""
    store = AgentOrchestratorStore()
    try:
        agents = store.list_agents()
        return {
            "status": "SUCCESS",
            "count": len(agents),
            "agents": [
                {"name": a["name"], "role": a["role"], "builtin": a["builtin"], "tools": a["tools"]}
                for a in agents
            ],
        }
    finally:
        store.close()


@mcp.tool()
def agent_create(
    name: str,
    role: str,
    system_prompt: str,
    allowed_tools: list[str] | None = None,
) -> dict[str, Any]:
    """Create and persist a new specialized custom agent with dedicated instructions and tools."""
    store = AgentOrchestratorStore()
    try:
        return store.create_custom_agent(name, role, system_prompt, allowed_tools=allowed_tools)
    finally:
        store.close()


@mcp.tool()
async def agent_delegate(
    agent_name: str,
    task_goal: str,
    context_data: str = "",
    max_retries: int = 2,
) -> dict[str, Any]:
    """Delegate a complex task to a specialized sub-agent with live progress tracking, result verification, and automatic retry."""
    store = AgentOrchestratorStore()
    try:
        return await store.delegate_task(
            agent_name,
            task_goal,
            context_data=context_data,
            max_retries=max_retries,
        )
    finally:
        store.close()


@mcp.tool()
async def agent_run_pipeline(goal: str, stages: list[dict[str, str]]) -> dict[str, Any]:
    """Run a multi-agent workflow pipeline (list of {'agent': '<name>', 'task': '<subtask>'}) with peer handoff messages and verification."""
    store = AgentOrchestratorStore()
    try:
        return await store.run_pipeline(goal, stages)
    finally:
        store.close()


@mcp.tool()
def agent_send_message(from_agent: str, to_agent: str, message: str, task_id: str = "") -> dict[str, Any]:
    """Send a communication/handoff message between two agents on the shared SQLite Agent Message Bus."""
    store = AgentOrchestratorStore()
    try:
        return store.post_message(from_agent, to_agent, message, task_id=task_id)
    finally:
        store.close()


@mcp.tool()
def agent_get_status(task_id: str = "") -> dict[str, Any]:
    """Monitor delegated sub-agent task progress, verification status, retry attempts, and inter-agent messages."""
    store = AgentOrchestratorStore()
    try:
        if task_id.strip():
            task = store.get_task(task_id)
            if task is None:
                return {"status": "ERROR", "error": f"Task '{task_id}' not found."}
            msgs = store.list_messages(task_id=task_id, limit=25)
            return {"status": "SUCCESS", "task": task, "messages": msgs}
        return {
            "status": "SUCCESS",
            "recent_tasks": store.list_tasks(limit=15),
            "recent_messages": store.list_messages(limit=20),
        }
    finally:
        store.close()


@mcp.tool()
async def web_search_realtime(query: str, max_results: int = 8) -> dict[str, Any]:
    """Search the internet in real time via web and live news sources."""
    return await research_engine.web_search_realtime(query, max_results=max_results)


@mcp.tool()
async def research_topic(topic: str, depth: str = "standard", save_to_kb: bool = False) -> dict[str, Any]:
    """Autonomously research a complicated topic across multiple real-time web sources and synthesize a cited report."""
    return await research_engine.research_topic(topic, depth=depth, save_to_kb=save_to_kb)


@mcp.tool()
async def research_compare_products(items_or_query: str, criteria: str = "") -> dict[str, Any]:
    """Compare products, services, plans, or prices in real time across multiple web sources."""
    return await research_engine.compare_products_services(items_or_query, criteria=criteria)


@mcp.tool()
async def research_read_website(url: str, focus: str = "") -> dict[str, Any]:
    """Read and summarize any website URL in real time with extracted key facts and links."""
    return await research_engine.read_and_summarize_website(url, focus=focus)


@mcp.tool()
async def research_extract_sources(
    urls_or_query: str,
    focus: str = "",
    max_sources: int = 4,
) -> dict[str, Any]:
    """Extract structured facts and citations from multiple URLs (comma-separated) or a search query."""
    clean = (urls_or_query or "").strip()
    target: list[str] | str = (
        [u.strip() for u in clean.split(",") if u.strip().startswith("http")]
        if "http" in clean and "," in clean
        else ([clean] if clean.startswith("http") else clean)
    )
    return await research_engine.extract_multiple_sources(target, focus=focus, max_sources=max_sources)


@mcp.tool()
async def research_fact_check(claim: str) -> dict[str, Any]:
    """Fact-check a claim or statement against live web sources and return verdict + confidence + citations."""
    return await research_engine.fact_check_claim(claim)


@mcp.tool()
async def research_create_report(
    output_path: str,
    title: str,
    topic: str,
    format: str = "docx",
    save_to_kb: bool = True,
) -> dict[str, Any]:
    """Research a topic autonomously and generate a formatted report (.docx, .pdf, or .md) with inline citations and References."""
    res = await research_engine.research_topic(topic, depth="deep", save_to_kb=save_to_kb)
    if res.get("status") != "SUCCESS":
        return res
    sections = [
        {"heading": f"Executive Research Brief: {title}", "body": res["report"]},
        {
            "heading": "References & Citations",
            "bullets": [f"[{s['index']}] {s['title']} — {s['url']}" for s in res.get("sources") or []],
        },
    ]
    doc_res = intelligence_mcp.doc_create_report(output_path, title, sections, format=format)
    if doc_res.get("status") != "SUCCESS":
        return doc_res
    return {**doc_res, "sources": res.get("sources"), "saved_to_knowledge": res.get("saved_to_knowledge")}


@mcp.tool()
def research_save_to_knowledge(
    title: str,
    content: str,
    sources: list[str] | None = None,
    tags: str = "research",
    project: str = "global",
) -> dict[str, Any]:
    """Save useful research findings and citations into Personal Knowledge Base and Long-Term Memory."""
    return research_engine.save_finding_to_knowledge(title, content, sources=sources, tags=tags, project=project)


@mcp.tool()
async def monitor_add_site(
    name: str,
    url: str,
    category: str = "website",
    focus: str = "",
    interval_minutes: int = 60,
) -> dict[str, Any]:
    """Register a website or competitor page to monitor periodically for updates/changes and capture its baseline."""
    store = research_engine.WebMonitorStore()
    try:
        add_res = store.add_monitor(name, url, category=category, focus=focus, interval_minutes=interval_minutes)
        if add_res.get("status") != "SUCCESS":
            return add_res
        check_res = await store.check_monitor(add_res["monitor_id"])
        return {"status": "SUCCESS", "monitor": add_res, "baseline": check_res}
    finally:
        store.close()


@mcp.tool()
def monitor_list_sites() -> dict[str, Any]:
    """List all monitored websites and competitors along with their latest change summaries."""
    store = research_engine.WebMonitorStore()
    try:
        return {
            "status": "SUCCESS",
            "monitors": store.list_monitors(),
            "recent_events": store.recent_events(15),
        }
    finally:
        store.close()


@mcp.tool()
async def monitor_check_now(monitor_id: str = "") -> dict[str, Any]:
    """Check one monitored website/competitor (or all configured monitors) immediately for content changes."""
    store = research_engine.WebMonitorStore()
    try:
        if monitor_id.strip():
            return await store.check_monitor(monitor_id)
        monitors = store.list_monitors()
        results = [await store.check_monitor(m["id"]) for m in monitors]
        return {"status": "SUCCESS", "checked_count": len(results), "results": results}
    finally:
        store.close()


@mcp.tool()
def monitor_remove_site(monitor_id: str) -> dict[str, Any]:
    """Stop monitoring a website or competitor page by monitor_id."""
    store = research_engine.WebMonitorStore()
    try:
        removed = store.remove_monitor(monitor_id)
        return {"status": "SUCCESS" if removed else "ERROR", "removed": removed, "monitor_id": monitor_id}
    finally:
        store.close()


def main() -> None:
    """Run the Multi-Agent & Research MCP server over stdio."""
    run_stdio_server(mcp)


if __name__ == "__main__":
    main()

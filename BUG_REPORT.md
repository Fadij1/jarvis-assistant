# JARVIS bug report

31 December 2026, branch `Fady` (including the uncommitted work). Bugs 1 to 18 and 35 are fixed; the other 30 are still open.

**Tested** means I reproduced it with a small script, using fake data. **Read** means I found it in the code but haven't triggered it.

## Fix first: wrong or lost data

| # | What happens | Where | Proof |
|---|---|---|---|
| 19 | Excel → CSV keeps only the first 500 rows and still reports success. | [knowledge_base.py](backend/brain/knowledge_base.py:153), [intelligence_mcp.py](backend/mcp_client/custom_servers/intelligence_mcp.py:426) | Tested |
| 20 | Saying "new session" permanently deletes **all** conversation history. "Clear memory." with a full stop, which is how speech arrives, does nothing. | [router.py](backend/brain/router.py:453), [memory.py](backend/brain/memory.py:680) | Tested |
| 21 | The same fact name in two projects overwrites the first one. Updating a project fact by voice moves it to General. | [memory.py](backend/brain/memory.py:103), [prompts.py](backend/brain/prompts.py:129) | Tested |
| 22 | File search indexes only the first 600 files in a folder, however often you re-run it. Deleted files stay in the results. | [knowledge_base.py](backend/brain/knowledge_base.py:249) | Tested |
| 23 | Reports written by an agent come out **empty** but are reported as successful. | [agents.py](backend/brain/agents.py:244) | Tested |
| 24 | Report writer: crashes on `<` in PDF text, `/` in an Excel title, or uneven Word tables. Leaves tables out of PDF and Markdown. Asking for `report.pdf` gives `report.docx`. | [intelligence_mcp.py](backend/mcp_client/custom_servers/intelligence_mcp.py:236) | Tested (PDF tables read) |
| 25 | Converting a file silently overwrites an existing file with the same name. | [intelligence_mcp.py](backend/mcp_client/custom_servers/intelligence_mcp.py:394) | Tested |

## Antigravity, agents and AI models

| # | What happens | Where | Proof |
|---|---|---|---|
| 26 | If you give the task before choosing the project, the task is forgotten. | [antigravity_mcp.py](backend/mcp_client/custom_servers/antigravity_mcp.py:886) | Tested |
| 27 | Asking for "xhigh" effort when the model lacks it silently uses the **lowest** one. | [antigravity_mcp.py](backend/mcp_client/custom_servers/antigravity_mcp.py:275) | Tested |
| 28 | JARVIS asks you to choose Argon, Hydrogen, Neon or 3.8 Flash, but `agy` listed Neon, Carbon, Helium and Hydrogen today. | [prompts.py](backend/brain/prompts.py:23), [config.py](backend/config.py:178) | Seen once |
| 29 | If the backend restarts during an Antigravity task, that task shows "Working" forever. | [antigravity_mcp.py](backend/mcp_client/custom_servers/antigravity_mcp.py:1103) | Read |
| 30 | If the coding agent can't find a project, it works on the JARVIS project itself. | [dev_tools_helper.py](backend/mcp_client/custom_servers/dev_tools_helper.py:63) | Tested |
| 31 | Optional list settings are described to the AI as plain text, so it can send the wrong thing. | [manager.py](backend/mcp_client/manager.py:105) | Tested |
| 32 | JARVIS is told to use a tool called `fact_check_claim`; the real name is `research_fact_check`. | [prompts.py](backend/brain/prompts.py:18) | Read |
| 33 | "Search my notes…" doesn't give him the file search tool. | [router.py](backend/brain/router.py:925) | Tested |
| 34 | With only a Gemini key set up, every request fails. | [router.py](backend/brain/router.py:328) | Tested |

## Speed, desktop app and smaller issues

| # | What happens | Where | Proof |
|---|---|---|---|
| 36 | "Summarize today" and previewing big files freeze the whole backend, voice included, until they finish. | [main.py](backend/main.py:1331) | Read |
| 37 | On replies longer than about 20 seconds, he may hear his own voice and answer himself. | [main.py](backend/main.py:913) | Read |
| 38 | In the built desktop app, Memory, Agents, Files and System can't load: the backend doesn't allow `http://tauri.localhost`. | [main.py](backend/main.py:1228) | Backend side tested |
| 39 | The desktop window has no title bar or drag area, so it can't be moved. | [tauri.conf.json](hud-frontend/src-tauri/tauri.conf.json:19) | Read |
| 40 | "Open PowerShell" and "open cmd" report success, but no window appears. | [system_mcp.py](backend/mcp_client/custom_servers/system_mcp.py:325) | Tested |
| 41 | "Mute" is a toggle, so muting twice turns the sound back on. | [system_mcp.py](backend/mcp_client/custom_servers/system_mcp.py:584) | Read |
| 42 | "Close Chrome" closes the first window with "chrome" in its title, which may be another app. | [system_mcp.py](backend/mcp_client/custom_servers/system_mcp.py:1154) | Read |
| 43 | If his online voice drops mid-sentence, the backup voice starts again from the beginning. | [tts_engine.py](backend/audio/tts_engine.py:242) | Read |
| 44 | The wake chime stays silent after you interrupt him, until his next reply. | [tts_engine.py](backend/audio/tts_engine.py:319) | Read |
| 45 | Watched sites with changing content (clocks, counters) raise a false alert on every check. | [research_engine.py](backend/brain/research_engine.py:730) | Read |
| 46 | Google sign-in can block the Gmail and Calendar tools until you finish it. | [workspace_mcp.py](backend/mcp_client/custom_servers/workspace_mcp.py:97) | Read |
| 47 | One malformed message from the HUD drops its connection. | [main.py](backend/main.py:931) | Tested |
| 48 | Paths like `C:/Users/fadij/...` are written into the code, so JARVIS won't run on a teammate's laptop as is. | [mcp_servers.json](mcp_servers.json), [config.py](backend/config.py:129) | Read |
| 49 | Running the tests overwrites your real Antigravity model list, which hides the "new model" announcement. | `backend/data/antigravity_known_models.json` | Seen, file restored |

## Already fixed by the HUD update

- Stop and Esc disappeared while he was still talking.
- Audio could carry on after Stop.
- Reminder and website-change text was never shown.
- The mic button could say "muted" while the mic was live, or the reverse, after a reconnect.
- A failed request looked like it was still running forever.
- Messages typed while offline were lost.
- The approval window could vanish early or stay open too long.
- Captions lost their place on follow-up replies.
- Talking to a muted mic left him stuck on Listening.
- Errors in the Memory, Agents and Files windows were hidden.

## Fixed safety bugs (1 to 7)

Each has a test in [test_safety_fixes.py](tests/test_safety_fixes.py), except 7, which was checked in the HUD.

| # | What was wrong | What happens now |
|---|---|---|
| 1 | An outdated list in `.env` switched off approvals for installing software and mass-moving files. | The built-in list always applies. `.env` can only add to it. |
| 2 | "Open cmd" could run a hidden command. | Apps only accept a real file or folder. Shells only accept a folder to start in. Browsers only accept web addresses. |
| 3 | The coding agent could run any PowerShell command. | Agents can only run a project's own scripts and tests. Anything that needs approval is refused and reported back. |
| 4 | The coding agent could read files outside your projects, and `.env`. | It reads project files only, and never files that hold passwords or keys. File indexing is limited to your allowed folders. |
| 5 | Taking a screenshot sent it to Telegram. | The automatic screenshot shortcut only sends when you ask to send or share it. |
| 6 | Any website could switch the mic or autostart. | Requests from other websites are refused. |
| 7 | A diagram could carry a script link. | Diagrams can't carry scripts, and the HUD can't load remote images. |

Also closed along the way: opening a program or script with "open this file" now needs approval.

**Still possible by design:** JARVIS and the browser agent can control the mouse and keyboard without approval, so they could type into an open terminal. Running a project's tests or scripts also runs whatever code that project contains.

## Fixed everyday bugs (8 to 18, and 35)

Each has a test in [test_everyday_fixes.py](tests/test_everyday_fixes.py).

| # | What was wrong | What happens now |
|---|---|---|
| 8 | "Hey Jarvis", a pause, then a question: the question was ignored. | He keeps listening and answers the question. |
| 9 | Talk got stuck on Listening in a noisy room or with the mic off. | Earlier noise is dropped, and Listening ends by itself if nothing is heard. |
| 10 | Approve and Reject in Telegram never worked for commands sent from Telegram. | Taps are handled right away. Messages are still answered in order. |
| 11 | Reminders due while he was busy were never spoken. | They wait until he's free. |
| 12 | Unusual or cut-off answers were read aloud as code. | Only the words are spoken. Unsupported charts are drawn as bars. |
| 13 | After 8 steps he dropped the results. | He answers from what he found, or says he hit the limit. |
| 14 | Every tool was cut off after 45 seconds. | Agents, research, installs and similar tools get enough time (up to 15 minutes). |
| 15 | `git` and Python hung inside JARVIS tools. So did some libraries, such as `numpy`, when first loaded. | All five tool servers start through a [shared launcher](backend/mcp_client/custom_servers/_stdio.py) that prevents it. |
| 16 | No microphone or speech model stopped the whole backend. | It starts without voice, and the HUD says why. |
| 17 | An unplugged microphone was never picked up again. | It is checked every few seconds and reconnected. |
| 18 | When every AI model failed, he said nothing. | He says so, and the step list is closed. |
| 35 | One slow tool blocked all the others. | Tools run side by side. |

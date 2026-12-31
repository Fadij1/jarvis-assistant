# JARVIS bug report

31 December 2026, branch `Fady` (including the uncommitted work). All 49 bugs are fixed. The tables below say what each one was and what happens now.

**Tested** means I reproduced it with a small script, using fake data. **Read** means I found it in the code but haven't triggered it.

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

**Update:** typing or pasting into a terminal with the mouse and keyboard now needs approval as well. Two things are still possible: a terminal inside an editor such as VS Code isn't recognised as one, and running a project's tests or scripts runs whatever code that project contains.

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

## Fixed data bugs (19 to 25)

Each has a test in [test_data_fixes.py](tests/test_data_fixes.py).

| # | What was wrong | What happens now |
|---|---|---|
| 19 | Excel to CSV kept only 500 rows. | Every row is kept, and each further sheet gets its own CSV. |
| 20 | "New session" deleted all history; "Clear memory." did nothing. | Both start a fresh conversation. History and facts are kept. |
| 21 | Projects overwrote each other's facts. | Each project has its own. Updating one by voice leaves it in its project. |
| 22 | File search stopped at 600 files and kept deleted ones. | All files are indexed, over several runs if there are many. Deleted files disappear from results. |
| 23 | Reports written by agents came out empty. | Agents are told how to fill in a report. An empty report is an error. |
| 24 | The report writer crashed or left tables out. | Tables, symbols and any title work in every format, and `report.pdf` gives a PDF. |
| 25 | Converting overwrote existing files. | The new file is saved as "name (1)". This covers new reports and presentations too. |

**Known limit:** PDF reports can't show Arabic, so JARVIS refuses and suggests Word instead.

## Fixed Antigravity, agent and AI model bugs (26 to 34)

Each has a test in [test_antigravity_and_model_fixes.py](tests/test_antigravity_and_model_fixes.py).

| # | What was wrong | What happens now |
|---|---|---|
| 26 | A task given before the project was forgotten. | It is kept while you choose the project. |
| 27 | An effort the model lacks became the lowest one. | He tells you which efforts that model has. |
| 28 | He offered outdated model names. | Names come from Antigravity itself, or its last known list when it can't be reached. |
| 29 | A restart left tasks on "Working" forever. | They are closed with a note to check the project. |
| 30 | The coding agent fell back to JARVIS's own code. | It uses the named project or the one open in Antigravity, or reports that it found none. |
| 31 | Optional settings were described to the AI as text. | They keep their real type. |
| 32 | The instructions named a tool that doesn't exist. | Fixed, and a test checks every tool name. |
| 33 | "Search my notes" had no file search. | Questions about your own files and past chats get it. |
| 34 | A Gemini key alone didn't work. | Any one of the three keys is enough. |

Bug 49 is fixed too: [conftest.py](tests/conftest.py) keeps the tests away from your real memories and Antigravity files.

## Fixed speed, desktop app and smaller bugs (36 to 48)

Each has a test in [test_small_fixes.py](tests/test_small_fixes.py).

| # | What was wrong | What happens now |
|---|---|---|
| 36 | "Summarize today" and big file previews froze everything. | They run on the side. A damaged file gives a clear message. |
| 37 | He could answer his own voice during long replies. | The real length of his speech is measured, so he ignores himself until he's done. |
| 38 | Panels couldn't load in the built desktop app. | The backend accepts the desktop app. |
| 39 | The desktop window couldn't be moved. | Drag it by the top edge. It also has Minimize and Hide buttons. |
| 40 | PowerShell and cmd opened without a window. | They open in their own window, in your home folder. |
| 41 | Muting twice turned the sound back on. | Mute and unmute set the real state, and volume is exact. |
| 42 | "Close Chrome" could close another app. | An app's name only matches that app. If it isn't open, nothing closes. |
| 43 | The backup voice started the reply again. | It carries on from the word where the first voice stopped. |
| 44 | No chime after an interruption. | The chime plays. |
| 45 | Clocks and counters on watched sites raised alerts. | Those are ignored, and so is anything that differs on every load. |
| 46 | Google sign-in blocked the Gmail and Calendar tools. | Sign-in runs on the side. JARVIS asks you to finish it, then ask again. |
| 47 | A malformed HUD message dropped the connection. | It is ignored. |
| 48 | One laptop's folders were written into the code. | Folders are [found automatically](backend/paths.py) for whoever runs it. |

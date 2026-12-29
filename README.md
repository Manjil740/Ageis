# Forge — Local AI Desktop Assistant

Speak a request, open applications, research questions, and build projects with a local AI that works offline after initial setup. Forge combines a natural English voice, visible desktop control, tool execution, persistent memory and checkpointed project planning.

**Version 0.1.0 · Development preview · English**

[Install and use Forge](#4-how-to-install-and-use-forge) · [Features](#2-features) · [Current progress](#current-progress) · [Troubleshooting](#13-troubleshooting)

| Platform | Current status |
|---|---|
| Windows 10/11 | Installation and desktop backends implemented. Full live Windows validation is pending. |
| Linux | Tested on Linux Mint with Cinnamon/X11. Core, voice, installer, uninstaller and visible desktop actions have been exercised on a real device. |
| macOS | Coming soon |

### Current progress

Forge is currently in the English stability and optimization stage.

| Validation | Latest recorded result |
|---|---|
| Automated regression tests | 438 passed |
| Real English voice command | File Manager launched successfully and its new window closed normally |
| Offline speech benchmark | 4/4 synthetic commands recognized exactly |
| Local installation and removal | Clean core installation, reinstallation, backup and both data-retention choices passed on Linux |
| Online research and memory | Two-source verification, explicit retrieval consent, memory notification and offline recall passed |
| Complex project planning | Scripted Flask project acceptance passes. Full live-model complex project generation still needs optimization. |

On the tested Linux laptop, warm English transcription took a median of approximately 0.97 seconds, warm speech synthesis 2.00 seconds, and the optimized Calculator launch 7.19 seconds. These are individual device measurements. Recognition accuracy and response times depend on the microphone, selected model and hardware.

Additional languages (Nepali, Mandarin Chinese, Hindi, Spanish, French and Italian), native Wayland desktop control, full Windows live validation and macOS support are upcoming work.

## 1. What Forge does

Forge turns a goal into a validated dependency graph, requests approval for risky actions, executes tools, checks their results and saves progress so an interrupted session can resume. It can create and edit projects, run approved commands and tests, remember useful facts across runs, and accept spoken goals with an optional animated desktop indicator.

The core runs on Python 3.11+ with a local Ollama model. Internet access is needed to install dependencies and prepare model assets. Inference, memory and speech can operate offline afterward. The optional web tool and remote provider adapters use network connections when enabled.

Forge's planning quality depends on the selected model, the goal and available resources. Smaller models can produce invalid or incomplete plans. A completed plan means its steps and configured verification passed, which may cover only part of a broad goal. Approved subprocesses run with the operating system permissions of the Forge process. The workspace checks and consent system are application-level controls.

## 2. Features

| Feature | Availability |
|---|---|
| Strict JSON plans and dependency scheduling | Core |
| Tools, verification, retries and corrective replanning | Core |
| Atomic checkpoints and interrupted execution recovery | Core |
| Cross-process pause, resume and abort | Core |
| Relevant durable facts and local vector search | Core |
| Live terminal progress and plain-text output | Core |
| Parallel independent file and inspection steps | Opt-in |
| HTTP(S) text retrieval | Opt-in, with consent |
| Token-authenticated localhost IPC | Opt-in |
| Push-to-talk, Kokoro neural speech and subtitles | Optional voice and desktop extras |
| Wake-phrase detection and Piper fallback | Optional wake and Piper extras |
| Local graphical installer, uninstaller and settings | Implemented |
| Visible app launching and browser discovery | Optional automation extra, X11 and Windows backend |
| Consent-based sourced research and memory notices | Optional research workflow |
| English voice commands and interface | Current supported language |
| Additional languages | Upcoming feature (Nepali, Mandarin, Hindi, Spanish, French and Italian) |
| Automatic closure of Forge-opened work windows | Enabled by default and configurable in settings |

## 3. Architecture and request flow

```text
Terminal / voice / localhost IPC
             |
          PlanService
             |
  Decomposer <--> local memory / Ollama
             |
        PlanStore (JSON)
             |
       Executor / scheduler <--- controls/*.json
             |
       Shield + consent
             |
         ToolRegistry
             |
    Workspace / approved subprocess
             |
      Verifier -> retry / replan
             |
     Checkpoint + logs + events
             |
      Completed-plan summary
```

1. A typed or confirmed spoken goal selects a workspace. Forge reads a bounded file-tree snapshot and retrieves relevant stored facts.
2. The planner receives the goal, available tool schemas, constraints and facts. Its JSON response is validated for step count, unique IDs, tool arguments and dependency cycles.
3. A ready plan is saved in `data/plans/`. The executor chooses the first eligible step, resolves any deferred arguments and expands supported templates.
4. The shield validates paths, command restrictions and risk. Once consent is obtained, Forge journals the effective arguments and performs the action.
5. The verifier checks its result. A successful step is checkpointed, while failures are retried and may trigger a bounded recovery plan.
6. The console and optional overlay reflect execution events. On completion, Forge stores a summary as a durable memory fact. Full logs are kept separately from the bounded plan results.

Memory uses human-readable `facts.json` and `vectors.json` in the runtime memory directory. NumPy computes cosine similarity using a linear scan suitable for modest stores of roughly 10,000 entries. Missing embeddings are rebuilt as needed. Keyword retrieval remains available while Ollama embeddings are unavailable. An exact, previously corroborated historical question can be answered directly from its stored evidence and source links without a new search or model request.

## 4. How to install and use Forge

### Requirements

- Windows 10/11 or a Linux distribution with Python 3.11 or newer. Visible desktop automation on Linux currently requires an X11 session.
- [Ollama](https://ollama.com/download) running locally, with the selected AI and embedding models downloaded during setup.
- A microphone and speakers for voice mode. A GPU is optional, and CPU-only recognition and speech synthesis are available.
- Internet connectivity for the initial installation and model downloads. Subsequent local operation can work offline.

Download this repository using GitHub's **Code → Download ZIP**, extract it, and open a terminal in the extracted folder containing `install.py`. You can also clone the repository if you use Git. The graphical installation is the recommended setup for everyday use. It creates a separate per-user installation and virtual environment.

### Windows 10/11 installation (PowerShell)

1. Install [Python for Windows](https://www.python.org/downloads/windows/) with the Python launcher and version 3.11 or newer.
2. Install [Ollama for Windows](https://ollama.com/download/windows) and start its desktop application.
3. Open PowerShell in the extracted Forge source folder and run

   ```powershell
   py -3 --version
   py -3 install.py
   ```

4. Follow the graphical installer in your browser. Keep the **Starter** profile for the lowest model resource use. Enable **Offline voice**, **Desktop overlay**, **Visible desktop control**, **Download selected AI models**, **Prepare voice assets** and **Application shortcut** for the full assistant. Choose a custom installation location and data directory if needed.
5. Wait for installation and the runtime checks to finish. The optional application shortcut opens the interactive assistant. You can also start Forge from PowerShell using the default installation location

   ```powershell
   $ForgeRoot = Join-Path $env:LOCALAPPDATA 'Forge'
   $ForgeExe = Join-Path $ForgeRoot '.venv\Scripts\forge.exe'
   & $ForgeExe doctor --voice --desktop --automation
   & $ForgeExe assistant
   ```

To start voice mode or open settings, run either command after exiting the interactive assistant.

```powershell
& $ForgeExe voice
& $ForgeExe settings
```

If you selected a different installation folder, change `$ForgeRoot` to that folder. The Windows implementation is available for testing, with complete live Windows acceptance still pending.

### Linux installation (Ubuntu, Debian, Mint and other distributions)

Install [Ollama for Linux](https://ollama.com/download/linux). Install Python and the virtual environment prerequisites using your distribution's package manager. On Ubuntu, Debian and Linux Mint, the following also prepares common audio, Qt and X11 dependencies for voice and desktop mode. Run this system package command yourself when the packages are missing.

```bash
sudo apt install python3 python3-venv python3-pip libportaudio2 libxcb-cursor0 x11-utils x11-xserver-utils xdg-utils
```

Fedora and Arch users can use their corresponding Python, virtual-environment, PortAudio and Qt/X11 packages. Check that your installed Python version is at least 3.11.

From the extracted Forge source folder run

```bash
python3 --version
python3 install.py
```

The graphical installer lets you select the same model, voice, desktop, download and privacy preferences as on Windows. If Ollama is unavailable, follow the installer's prerequisite link and start `ollama serve` in a separate terminal before retrying.

After the installer finishes, open Forge from the application menu if you enabled the shortcut, or run the following from your terminal. Change the location if you installed to a custom folder.

```bash
forge_root="${XDG_DATA_HOME:-$HOME/.local/share}/forge"
forge_cli="$forge_root/.venv/bin/forge"
"$forge_cli" doctor --voice --desktop --automation
"$forge_cli" assistant
```

For voice and settings, run these commands separately.

```bash
"$forge_cli" voice
"$forge_cli" settings
```

X11 is the verified desktop-control path. Wayland users can use the terminal assistant, planning tools and local voice without native visible application control while portal support is being developed.

### macOS installation — Coming soon

Forge does not currently provide a tested native macOS installation or desktop-control workflow. macOS support is planned for a future release.

### Choose your AI model and voice

The installer recommends the **Starter** profile, which shares one Qwen2.5 Coder 0.5B model for planning and fast responses. The approximately 398 MB model weights are supplemented by the embedding and optional speech models. The default speech recognizer is Whisper Base and the default speaking voice is the Kokoro neural voice `af_heart`.

| Profile | Planning and fast model | Context | Intended use |
|---|---|---|---|
| Starter | `qwen2.5-coder:0.5b` | 4K | Recommended low-resource default, simple requests |
| Tiny | `qwen2.5:1.5b-instruct` | 4K | Modest memory and more general English questions |
| Lightweight | `qwen2.5:3b-instruct` | 8K | Typical 8 GB machines where available memory permits |
| Balanced | `qwen2.5:7b-instruct` and `qwen2.5:3b-instruct` | 16K | More RAM or GPU memory |

Smaller models may struggle with complex multi-step projects. Model files, loaded inference context and other running applications require additional memory. Open `forge settings` to change models, the voice, recognition model, microphone and speaker, desktop permissions, animation and memory settings. Restart existing Forge sessions after saving changes.

### Manual installation for development

Use the manual setup if you want to work directly in the source directory. Activate its virtual environment before running the shared `forge` commands in the following sections. Keep Ollama running while setting up models.

**Windows PowerShell**

```powershell
py -3 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[voice,desktop,automation]"
forge setup --pull --voice-models
forge doctor --voice --desktop --automation
```

If PowerShell blocks virtual-environment activation, use `.\.venv\Scripts\python.exe` and `.\.venv\Scripts\forge.exe` directly in the corresponding commands.

**Linux**

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e ".[voice,desktop,automation]"
forge setup --pull --voice-models
forge doctor --voice --desktop --automation
```

For a minimal text-only installation, install `python -m pip install -e .` and run `forge setup --pull` followed by `forge doctor`. A manual installation keeps its runtime data in the source project's `data/` directory by default. The graphical installer uses a separate managed data directory.

To change a manual installation to another local model profile, for example Tiny, run `forge setup --profile tiny --apply-profile --pull`. This intentionally changes the saved profile and downloads its required model if missing.

### How to use the AI assistant

The following examples use `forge` from an activated virtual environment. With a graphical installation, substitute the platform-specific executable defined above or open the Forge application shortcut.

#### Interactive requests

```bash
forge assistant
forge ask "How does local inference work?"
forge ask --deep --transparent "Research a topic"
```

In `forge assistant`, type a request at the prompt, enter `voice` for a single spoken request, or enter `q` to exit. Try these examples.

| Request | What Forge does |
|---|---|
| `Open File Manager` | Opens the installed file manager through the verified desktop launcher |
| `Open Firefox` | Looks for Firefox, then offers an installed browser alternative if it is unavailable |
| `Close Calculator` | Requests normal closure of a Forge-opened or verified foreground Calculator window |
| `What is 17 plus 25?` | Answers `42` through local arithmetic without model inference |
| `Create hello.txt containing exactly Hello from Forge and verify its content.` | Creates a verified write-and-read plan in a workspace |
| `Research when Python 3.0 was released` | Requests permission to search and then retrieve exact source pages |
| `Done` | Requests normal closure of Forge-opened work windows in the current interactive session |

The assistant routes recognized app names to visible launcher search, ordinary questions to the fast model and project goals to the planner. On X11 and Windows, the `[automation]` extra enables visible pointer and keyboard actions. Unverified launcher results stop the action. Wayland portal support and live Windows verification are pending.

Online research requires approval for the search and proposed source URLs. If the first search provider is unavailable, Forge asks before using another. You can also supply exact sources with `forge ask --source URL --source URL "Research a question"`. Forge records retrieved evidence and only saves corroborated claims when fact retention is enabled. Transparent mode opens approved visited URLs and a local evidence report with highlighted excerpts. Highlights on external pages depend on browser support. Administrative requests use a bottom-left approval card and hand off the exact action to a user-controlled terminal. Forge never receives the administrator password.

#### Voice and animated overlay

If you already selected offline voice and desktop overlay in the graphical installer, start with `forge voice`. Otherwise, install the optional libraries into the source or managed virtual environment and prepare the speech assets while online.

```bash
python -m pip install -e ".[voice,desktop]"
forge setup --voice-models
forge doctor --voice --desktop
```

Preview the bubble, close the preview, test the voice and then start a listening session.

```bash
forge overlay
forge voice --say "Forge is ready."
forge voice
```

1. Press Enter to activate the microphone.
2. Speak an English request, such as “Open File Manager.” Forge stops recording after speech and silence.
3. Review the recognized request. Type `y` to confirm, `e` to edit it or `n` to decline. When a suggested correction is displayed, confirm only if it matches your intent.
4. Forge carries out the request and speaks the result. Press Enter for another request or `q` to finish the session.

The rounded top-center bubble shows listening, transcription, thinking and speaking states. Its subtitles display the active request or spoken response. The bubble accepts no clicks and hides while idle. `forge voice --no-overlay` works without the desktop window, and `--reduce-motion` limits animations. Linux audio and Qt prerequisites are listed in the [Linux installation instructions](#linux-installation-ubuntu-debian-mint-and-other-distributions).

For wake-phrase activation or the alternative Piper voice, install the corresponding extra and prepare its assets.

```bash
python -m pip install -e ".[wake,piper]"
forge setup --wake-models --piper-models
forge doctor --wake --piper
forge voice --wake-word
forge voice --tts-engine piper --say "Test the offline fallback voice."
```

Wake mode actively listens locally for “Hey Jarvis.” Wait for the detected-phrase prompt before speaking the goal. Standby audio stays transiently in memory for detection. The microphone closes during transcription, planning and playback. Transcript confirmation and ordinary action approvals still apply. On Linux with Python 3.12+, the wake extra uses the compatible runtime with bundled openWakeWord models. Other supported installations use ONNX assets. The bundled Linux wheel requires glibc 2.35 or newer. Check the pre-trained wake and voice model licenses if redistributing assets. [pyopen-wakeword](https://github.com/rhasspy/pyopen-wakeword) · [openWakeWord](https://github.com/dscripka/openWakeWord) · [Piper voice model](https://huggingface.co/rhasspy/piper-voices/tree/main/en/en_US/lessac/medium)

Kokoro `af_heart` remains the preferred default voice. Auto mode uses an installed Piper voice if Kokoro fails. The English Piper fallback uses `en_US-lessac-medium`. Both voices run locally after model preparation.

#### English voice settings

English is the supported language for the current release. Use `forge settings` to choose your microphone, speaker, voice and speech recognition model. Whisper and Kokoro work locally after one-time model preparation. If the microphone meter stays near maximum and Forge reports overloaded audio, reduce the operating system's microphone gain before recording again.

Run `forge doctor --voice-benchmark` to measure offline speech synthesis and transcription using a fixed synthetic English command. The diagnostic does not activate the microphone or save audio.

Nepali, Mandarin Chinese, Hindi, Spanish, French and Italian are upcoming features. Experimental language code remains available for development, and further speech accuracy and conversation validation is planned before these languages are released.

#### Application cleanup

Ask Forge to open an application by name, such as `Open Calculator` or `Open Brave`. When a project completes, when you say `Done`, or when you exit an interactive Forge session, Forge requests normal closure of the new work windows it opened. Save dialogs and applications you had already opened remain under your control. A standalone request to open an app leaves its window ready for use. `Close Calculator` closes an owned Calculator window or requests closure of a verified foreground Calculator window. Automatic cleanup can be disabled in `forge settings` under **Desktop and research**.

### Updating, repairing and uninstalling

To repair or update a managed installation, close running Forge sessions, obtain the updated source and run `install.py` again. Choose the same managed installation and data locations, and review your existing preferences. The installer copies the application files, checks the managed virtual environment and runs its readiness checks.

The uninstaller opens a local browser wizard. Keep recorded and learned data by default, or select data removal and type `DELETE` when prompted. You can choose a backup archive before deleting data. Your project workspaces and shared Ollama models are preserved.

Run the uninstaller from the downloaded source folder using system Python.

**Windows PowerShell**

```powershell
py -3 uninstall.py --install-dir "$env:LOCALAPPDATA\Forge"
```

**Linux**

```bash
python3 uninstall.py --install-dir "${XDG_DATA_HOME:-$HOME/.local/share}/forge"
```

Replace the path with your own installation location if you customized it. If the installation or removal wizard does not automatically open the browser, add `--no-browser` and open its printed local URL manually.

## 5. First run — a worked plan

Start with a contained goal that creates a single file. Plan review is a convenient first check on a slow or unfamiliar local model.

```bash
forge new "Create hello.txt containing exactly Hello from Forge and verify its content." --plan-only
forge ls
forge show PLAN_ID --json
forge run PLAN_ID
```

Replace `PLAN_ID` with the ID printed by `forge new` or shown by `forge ls`. Forge can construct this fully specified literal-file plan without running the language model. The actual plan ID, workspace and timestamps will vary. Execution uses ordinary tool consent, exact file-content verification and checkpoint storage.

```json
{
  "id": "plan_example",
  "version": 1,
  "goal": "Create hello.txt containing exactly Hello from Forge and verify its content.",
  "status": "ready",
  "workspace": "/absolute/path/to/example",
  "context": {"os": "Linux", "constraints": [], "facts": {}},
  "steps": [
    {
      "id": "s1",
      "title": "Write hello.txt",
      "detail": "Create the requested text file",
      "kind": "tool",
      "tool": "write_file",
      "args": {"path": "hello.txt", "content": "Hello from Forge"},
      "deferred": false,
      "depends_on": [],
      "verify": {"kind": "tool", "tool": "read_file", "args": {"path": "hello.txt"}, "assert": {"path": "data.content", "equals": "Hello from Forge"}},
      "risk": "medium",
      "max_attempts": 2,
      "attempts": 0,
      "status": "pending",
      "result": null,
      "error": null,
      "started_at": null,
      "finished_at": null
    }
  ],
  "facts": {},
  "created_at": 0.0,
  "started_at": null,
  "finished_at": null,
  "replans": 0,
  "tool_calls": 0,
  "log": []
}
```

After approving the file write, the tool result identifies the absolute file path and `characters_written: 16`. The exact-content verifier then reads the file and confirms its content. Expected plain terminal progress includes `[running] s1`, `[done] s1` and `done | 1/1 complete`. The resulting file contains `Hello from Forge`.

```text
example/
└── hello.txt
```

Forge also saves the completed plan and step logs under its data directory. Try a related goal such as “Create a test for the hello file from my earlier project” to see retrieved facts in the next plan's context.

For a more complex project, use an empty workspace and install Flask in the Python environment running project tests, or allow a reviewed dependency installation. Run `forge new "build a flask todo api with tests" --workspace PATH --plan-only` and inspect the resulting plan before execution. On the tested device the 1.5B and 3B local models encountered live planning timeouts for this goal. Complex autonomous generation is still in development.

The reproducible offline acceptance fixture uses a scripted planning response for that same goal, generates a Flask API and a test exercising the create, list, update and delete endpoints, interrupts after the first completed file, and resumes. The Flask test reports one passing test and the first generated file retains its original modification time. See [the acceptance test](tests/test_release_acceptance.py) for the exact generated files and assertions.

## 6. JSON field reference

### Plan

| Field | Type | Default and meaning |
|---|---|---|
| `id` | string | Required unique safe identifier |
| `version` | integer | 1, plan schema version |
| `goal` | string | Required original objective |
| `status` | enum | Default `draft`, also ready, running, paused, done, failed, aborted |
| `workspace` | absolute path string | Required project root |
| `context` | object | OS name, constraints array, facts object |
| `steps` | array | Required nonempty validated DAG |
| `facts` | object | Initially empty, combines supplied and grounded reasoning facts |
| `created_at` | number | Unix timestamp when created (0 when loading a legacy plan without it) |
| `started_at`, `finished_at` | number/null | Initially null, execution timestamps |
| `replans`, `tool_calls` | integer | Initially zero, persisted budget counters |
| `log` | array | Initially empty, chronological events with timestamps and runtime evidence |

### Step

| Field | Type | Default and meaning |
|---|---|---|
| `id` | string | Required unique step ID within the plan |
| `title` | string | Required human-readable action |
| `detail` | string | Empty string, supporting instructions |
| `kind` | enum | `tool` or `think`, default tool |
| `tool` | string/null | Registered tool name for tool steps |
| `args` | object | Empty by default, validated arguments |
| `deferred` | boolean | False, resolve or refine args during execution when true |
| `depends_on` | array of strings | Empty, prerequisites |
| `verify` | object/null | Null, optional postcondition |
| `risk` | enum | Low, elevated by the declared tool minimum and action |
| `max_attempts` | integer | 2, allowed attempts before replanning |
| `attempts` | integer | 0, attempts used |
| `status` | enum | Default pending, also running, done, failed, skipped |
| `result` | JSON/null | Initially null, bounded result data |
| `error` | string/null | Initially null, failure reason |
| `started_at`, `finished_at` | number/null | Initially null, step timestamps |

Verification uses `{"kind":"file_exists","path":"app.py"}`, `contains` or `not_contains` with a path and text, `{"kind":"exit_zero"}` for command results, or a tool assertion such as `{"kind":"tool","tool":"read_file","args":{"path":"hello.txt"},"assert":{"path":"data.content","equals":"Hello"}}`. The default tool assertion checks `ok == true`.

Every tool returns an object with `ok`, `data`, `error` and `meta` fields. Facts and vectors are JSON. Facts record a value, timestamp and source plan ID, while vectors include the ID, text, numeric embedding and model metadata.

## 7. Planner and failure recovery algorithm

- **Decompose.** Validate a strict JSON plan with a maximum of three completion/repair attempts.
- **Schedule.** Choose the first pending step whose prerequisites have completed or been skipped. Serial scheduling is the default.
- **Prepare.** Resolve templates such as `{{workspace}}`, `{{goal}}`, `{{facts.language}}` and `{{steps.s1.result.path}}`. Whole-value templates preserve their original JSON types. A missing reference fails explicitly.
- **Consent and execute.** Check tool schemas and risks, journal the authorized arguments, execute the handler and persist its output.
- **Verify.** Check the configured postcondition against actual results.
- **Recover.** Retry after bounded waits of 1 s, 3 s and increasing backoff while attempts remain. Request a validated retry, recovery-step insertion or abort patch from the planning model when necessary. Budgets cap replans, tool calls, steps and active wall time.
- **Checkpoint.** Save every transition atomically. Reconcile interrupted filesystem effects using before/after content evidence and replay saved results when available. Ambiguous effects require fresh high-risk consent.

```text
pending -> running -> done
              |
              v
            failed -> retry -> pending
              |
              +----> replan -> recovery steps -> retry
              |
              +----> pause / fail / abort
```

Enable `--parallel N` on execution commands (1–8) or set `FORGE_PARALLEL_WORKERS=N`. Forge groups dependency-ready inspection and static filesystem steps with non-overlapping mutation scopes. Commands, model/deferred steps, shared memory operations, network calls, tool verifiers and conflicting paths stay serial. It stages consent and reserves invocation budgets in the main runner, executes the batch concurrently, and verifies durable results through the ordinary checkpoint path. An interrupted batch can resume one running step at a time, including after switching back to serial mode.

## 8. Tool reference

The Python registry is the canonical source of tool names, full argument schemas and risk metadata. Call `build_registry().catalog()` for machine-readable schemas. Pass `web_enabled=True` to include the optional web tool in the planning catalog.

| Tool | Arguments (required unless noted) | Risk | Example |
|---|---|---|---|
| status | none | low | `{}` |
| system_info | none | low | `{}` |
| list_directory | path (default .) | low | `{"path":"src"}` |
| read_file | path, encoding optional | low | `{"path":"app.py"}` |
| write_file | path, content, encoding/parents optional | medium | `{"path":"hello.txt","content":"Hi"}` |
| append_file | path, content, encoding/parents optional | medium | `{"path":"notes.txt","content":"New line"}` |
| patch_file | path, find, replace, count (1), encoding | medium | `{"path":"a.py","find":"OLD","replace":"NEW"}` |
| make_dir | path, parents/exist_ok optional | medium | `{"path":"src"}` |
| delete_path | path, recursive/missing_ok optional | high | `{"path":"scratch.txt"}` |
| execute_command | command string or argv array, cwd (.), timeout optional | high | `{"command":["python","app.py"]}` |
| python_syntax_check | path (.) | low | `{"path":"app.py"}` |
| run_tests | runner (pytest/unittest), cwd, args, timeout optional | high | `{"runner":"pytest","args":["-q"]}` |
| memory_store | key, JSON value | high | `{"key":"language","value":"Python"}` |
| memory_search | query, top_k (5) | low | `{"query":"Flask API","top_k":3}` |
| plan_create | goal, workspace, constraints optional | high | `{"goal":"Create tests"}` |
| plan_run | plan_id (latest ready), yes optional | high | `{"plan_id":"plan_example"}` |
| plan_status | plan_id (current plan if available) | low | `{"plan_id":"plan_example"}` |
| plan_list | none | low | `{}` |
| plan_pause | plan_id | high | `{"plan_id":"plan_example"}` |
| plan_resume | plan_id, yes optional | high | `{"plan_id":"plan_example"}` |
| plan_abort | plan_id | high | `{"plan_id":"plan_example"}` |
| web_fetch | url, max_chars (8000, max 40000) | high | `{"url":"https://example.org"}` |

Enable web retrieval by setting `FORGE_WEB_ENABLED=true`. It retrieves bounded text content from an individually approved HTTP(S) URL, extracts readable HTML and reports redirects for a separate authorized request. Treat retrieved web text as external data.

## 9. Safety and approvals

The workspace jail resolves paths within the plan root, rejects traversal and symlink escapes and protects Forge's plans, memory, controls, logs, settings and voice assets. The command shield rejects known dangerous commands and inspected operands outside the workspace. Commands are still powerful and should be reviewed before approval.

| Tier | Approval |
|---|---|
| Low | Automatic by default, configurable |
| Medium | Approval remembered per tool and plan |
| High | Explicit approval of each effective action |

`--yes` automatically approves low and medium risks. High-risk commands, deletion, shared memory writes, network fetches and plan lifecycle actions invoked as tools always require consent. The denylist blocks prohibited actions before any approval. Declining a step pauses the plan so it can be reviewed and resumed.

An approved arbitrary Python or shell process may access resources available to that process's OS user. Run untrusted projects in a separate operating-system sandbox when necessary.

Administrator privileges belong to the user. The command shield blocks recognized sudo, privilege-switching and Windows RunAs invocations in ordinary tool execution, including when `--yes` is enabled. The planner identifies the exact administrative action and the bottom-left authorization card asks the user to approve it. The user performs authentication in a trusted terminal. Forge pauses voice and desktop actions during this handoff and keeps administrator passwords outside its prompts, tools, logs and stored memory. Linux AI-controlled subprocesses also set `PR_SET_NO_NEW_PRIVS`; broader privileged-service isolation and Windows runtime verification remain open.

## 10. Configuration reference

Configuration loads from Python defaults, the runtime `settings.json`, the installation or project `.env` and environment variables. Environment variables take precedence. `forge setup` preserves an existing `.env`, and `--apply-profile` explicitly changes the model profile keys.

| Installation type | Default data directory |
|---|---|
| Managed Windows installation | `%LOCALAPPDATA%\Forge-data` |
| Managed Linux installation | `${XDG_DATA_HOME:-$HOME/.local/share}/forge-data` |
| Manual source installation | `./data` |

The graphical settings and installer let you choose a different data directory. Treat the configuration, logs, plans, learned facts and vector index as private local files. The repository excludes runtime data, downloaded voice models, virtual environments and private configuration.

| Environment variable | Core default | Effect |
|---|---|---|
| FORGE_LLM_PROVIDER | ollama | ollama or openai_compat |
| FORGE_LLM_URL | http://localhost:11434 | Planning/completion endpoint |
| FORGE_LLM_CONTEXT_TOKENS | 8192 | Ollama context window |
| FORGE_LLM_TIMEOUT | 0 | Completion timeout (0 uses step timeout) |
| FORGE_LLM_THREADS | 0 | Ollama CPU threads (0 lets Ollama choose) |
| FORGE_LLM_KEEP_ALIVE_SECONDS | 60 | Idle model residency (0 requests unload) |
| FORGE_MODEL_PLAN | qwen2.5-coder:0.5b | Decomposition/replanning model |
| FORGE_MODEL_FAST | qwen2.5-coder:0.5b | Reasoning and argument/verification tasks |
| FORGE_MODEL_EMBED | nomic-embed-text | Local memory embeddings |
| FORGE_DATA_DIR | ./data | Runtime data location |
| FORGE_MAX_STEPS | 40 | Maximum plan steps |
| FORGE_MAX_REPLANS | 3 | Recovery patch limit |
| FORGE_MAX_TOOL_CALLS | 200 | Tool invocation budget including verifier calls |
| FORGE_MAX_WALL_SECONDS | 1800 | Active plan time budget |
| FORGE_STEP_TIMEOUT | 120 | Command and default completion timeout in seconds |
| FORGE_RESULT_CHARS | 4000 | Persisted result trimming cap |
| FORGE_AUTO_APPROVE_LOW | true | Automatically approve low risk |
| FORGE_PARALLEL_WORKERS | 1 | Max simultaneous independent safe steps (1–8) |
| FORGE_WEB_ENABLED | false | Expose optional network retrieval |
| FORGE_IPC_PORT | 8765 | Local TCP IPC port |
| FORGE_IPC_TOKEN | empty | Required shared secret for IPC |
| FORGE_LLM_API_KEY | empty | Optional remote provider key |
| FORGE_OLLAMA_URL | http://localhost:11434 | Embedding endpoint with other planning providers |
| FORGE_VOICE_STT_MODEL | base | tiny/base/small, including .en variants |
| FORGE_VOICE_NAME | af_heart | Kokoro voice preset |
| FORGE_VOICE_LANGUAGE | en-us | Kokoro synthesis language |
| FORGE_VOICE_THREADS | 2 | Speech processing CPU threads |
| FORGE_VOICE_MAX_SECONDS | 30 | Maximum goal recording duration |
| FORGE_VOICE_STT_LANGUAGE | preferred | Follow the English conversation language in the current release |
| FORGE_VOICE_END_SILENCE_MS | 550 | Silence duration that ends an utterance |
| FORGE_VOICE_INPUT_DEVICE | default | Microphone selection |
| FORGE_VOICE_OUTPUT_DEVICE | default | Speaker selection |
| FORGE_VOICE_TTS_ENGINE | auto | kokoro preferred with Piper fallback, or explicit kokoro/piper |
| FORGE_VOICE_WAKE_WORD | false | Opt into local wake-phrase mode |
| FORGE_VOICE_WAKE_THRESHOLD | 60 | Wake threshold percent (1–100) |
| FORGE_REDUCE_MOTION | false | Limit continuous overlay animation |
| FORGE_DESKTOP_CLOSE_OWNED_APPS | true | Request normal closure of Forge-opened work windows when finished |

Keep IPC tokens and optional API keys private. Setting a remote provider explicitly may transmit the goal, tool context, and selected facts to the configured server. The settings wizard exposes the model, audio, desktop, resource and privacy preferences, including cached update notifications and research retention.

## 11. CLI and local IPC reference

| Command | Options and purpose |
|---|---|
| `forge doctor` | Installation/model checks, with `--voice --desktop --wake --piper --automation` for additional checks and `--voice-benchmark` for synthetic voice timings |
| `forge setup` | `--profile starter/lightweight/tiny/balanced`, `--apply-profile`, `--pull`, `--voice-models`, `--wake-models`, `--piper-models` |
| `forge settings` | Local configuration wizard |
| `forge assistant` | Interactive conversation, project planning and desktop requests |
| `forge ask REQUEST` | Direct question, with `--deep`, `--transparent`, and repeatable `--source URL` research options |
| `forge new GOAL` | `--workspace PATH`, repeated `--constraint TEXT`, `--plan-only`, execution flags |
| `forge run [PLAN_ID]` | Run ready plan, or latest ready plan |
| `forge resume PLAN_ID` | Resume checkpoint or signal an active paused runner |
| `forge ls` | List plans, with `--json` for summaries |
| `forge show PLAN_ID` | Show progress, with `--json` for full saved plan |
| `forge pause PLAN_ID` | Pause active/inactive plan |
| `forge abort PLAN_ID` | Abort a plan |
| `forge voice` | `--workspace`, `--plan-only`, `--once`, `--say TEXT`, `--no-overlay`, `--reduce-motion`, `--wake-word/--no-wake-word`, `--tts-engine auto/kokoro/piper` |
| `forge overlay` | Animated preview with optional `--reduce-motion` |
| `forge ipc` | Start authenticated IPv4 localhost JSON-lines service |

Execution flags include `--yes` (low and medium only), `--no-color` and `--parallel 1..8` for new/run/resume/voice. Global options include `--version`, `--help`, `--yes` and `--no-color`. Each subcommand supports `--help`.

| Exit code | Meaning |
|---|---|
| 0 | Successful operation or accepted control request |
| 1 | Failed plan or expected runtime/configuration error |
| 2 | Invalid command arguments |
| 3 | Plan paused |
| 4 | Plan aborted |
| 130 | Interrupted CLI operation |

### Local IPC

Generate a random token using `python -c "import secrets; print(secrets.token_hex(32))"`, set `FORGE_IPC_TOKEN` in the local `.env`, then run `forge ipc`. The server listens only on `127.0.0.1:8765` by default. Each UTF-8 JSON request is newline-terminated and contains `token`, optional string/integer `id`, `command`, and an `args` object. Supported commands are new, run, resume, ls, show, pause and abort, with the equivalent CLI arguments expressed as JSON fields.

```python
import json
import socket
from forge.config import load_config

cfg = load_config()
with socket.create_connection(("127.0.0.1", cfg.ipc_port)) as conn:
    stream = conn.makefile("rb")
    request = {"token": cfg.ipc_token, "id": "example", "command": "ls", "args": {}}
    conn.sendall((json.dumps(request) + "\n").encode("utf-8"))
    print(json.loads(stream.readline()))
```

Execution can send an intermediate `event: "consent"` response with the exact arguments, risk, preview and a unique nonce. Display this request to the human and reply on that connection using `{"token":"YOUR_TOKEN","nonce":"THE_RETURNED_NONCE","approve":true}` only after explicit approval. A different connection can issue pause or abort while execution runs. A final response contains `ok` and `data` or `error`. Inspect the returned plan status for execution outcomes.

## 12. Failure and recovery

Use `forge show PLAN_ID` to inspect the current state. `forge resume PLAN_ID` reads the checkpoint and never schedules a step already marked done. The same command signals a paused active owner, while a stopped owner is restarted from disk. In-progress parallel batches recover their interrupted steps individually.

If a command is interrupted, its effects may already exist. Forge uses durable logs and known filesystem receipts where available and requests approval for an ambiguous replay. Review the actual workspace before approving.

When a budget is exhausted, correct the underlying failure or increase the relevant configured budget and resume. Completed steps are retained. An aborted plan is terminal. Invalid model output is retried within a bounded repair limit and returns a readable error if it cannot produce a valid plan.

Back up the `plans/`, `memory/`, `logs/` and `settings.json` inside your chosen data directory, the installation's `.env`, and your project workspaces. Keep these private when backing them up. Model caches can be downloaded again. Full tool results live in the per-plan logs while summaries remain in plan JSON. The managed uninstaller also supports creating an archive of selected data before removal. Restore a backup to the intended data location before restarting Forge, after confirming that existing data will be preserved or replaced as intended.

## 13. Troubleshooting

| Symptom | Check and fix |
|---|---|
| `forge` is not found | Activate the venv or run its Forge executable directly. Install with `python -m pip install -e .`. |
| Windows blocks venv activation | Run the virtual environment's `forge.exe` and `python.exe` directly as described in the [manual setup](#manual-installation-for-development). |
| The installer browser does not open | Run `install.py --no-browser` with Python and open the displayed local URL. |
| Linux virtual environment creation fails | Install your distribution's `python3-venv` and `python3-pip` prerequisites. Forge can also use an available existing pip to prepare a managed environment. |
| Doctor cannot reach Ollama | Start Ollama, verify `FORGE_LLM_URL`/port and retry doctor. |
| An Ollama model is missing | Run `forge setup --pull` or the indicated `ollama pull MODEL`. |
| Planning takes too long | Inspect free RAM and CPU, choose the appropriate profile, review context and timeout. |
| Model repeatedly produces invalid JSON | Use a simpler goal, review constraints or choose a more capable model. |
| A step refuses an outside path | Set the intended workspace and use relative paths inside it. |
| A command needs approval with `--yes` | Inspect the high-risk action and explicitly approve or deny it. |
| Plan is paused after denial | Review the action and run `forge resume PLAN_ID`. |
| Another runner already owns a plan | Use pause/resume/abort from a second terminal and inspect persisted status. |
| Tests cannot import Flask or another project package | Install that reviewed project dependency in the interpreter used by `run_tests`. |
| Memory search falls back to keywords | Check Ollama and `FORGE_MODEL_EMBED`. Durable facts are kept and indexing retries later. |
| Voice assets are missing | Prepare `--voice-models` while connected, or `--piper-models` for Piper. |
| Microphone captures the wrong text | Select the correct microphone, check input level and background noise, and try the Whisper Base model. Review or edit the transcript before confirming. |
| Forge reports microphone overload | Lower the system microphone capture gain or internal microphone boost, then run the microphone test in settings again. |
| Qt overlay cannot open | Install the desktop extra and applicable Qt/PortAudio libraries in the [Linux installation instructions](#linux-installation-ubuntu-debian-mint-and-other-distributions). |
| Linux visible app launching is unavailable | Check whether you use X11 or Wayland and run `forge doctor --automation`. Native Wayland support is upcoming. |
| Forge leaves a work window open | Enable **Close Forge-opened work applications when finished** in settings and check for an application save dialog. Preexisting windows are preserved. |
| Wake mode cannot load | Install the wake extra supported by your Python/platform and run `forge setup --wake-models`. |
| Wake phrase triggers falsely | Raise `FORGE_VOICE_WAKE_THRESHOLD`, reduce background noise or disable wake mode. |
| IPC fails authentication | Set the token in Forge's configuration and provide the identical token in each request. |
| IPC cannot bind the port | Close the conflicting local service or choose a different `FORGE_IPC_PORT`. |
| Web fetch is blocked | Enable it explicitly in configuration, approve the exact URL and authorize each redirect separately. |

## 14. Extending Forge

### Add a tool

Create `forge/tools/file_size.py` with a handler and schema.

```python
from forge.shield.classifier import Risk
from forge.tools.schema import object_schema
from forge.tools.types import PathRule, ToolResult, ToolSpec

def file_size(context, args):
    path = context.jail.resolve(args["path"])
    return ToolResult.success({"bytes": path.stat().st_size})

TOOLS = (
    ToolSpec("file_size", "Read a file size in bytes.",
             object_schema({"path": {"type": "string"}}, required=("path",)),
             Risk.LOW, file_size, paths=(PathRule("path"),)),
)
```

Add `"file_size"` to `_BUILTIN_MODULES` in `forge/tools/registry.py`. Its declared schema becomes part of the planner catalog. Register only known handlers, use declared path rules, and exercise authorization and malformed arguments in tests.

### Add a verifier

A new tool can serve as a verifier without modifying the verifier engine. To check that a generated file is 17 bytes, use this verification block with the tool above.

```json
{"kind":"tool","tool":"file_size","args":{"path":"hello.txt"},"assert":{"path":"data.bytes","equals":17}}
```

The extra tool invocation passes through the shield, budget and output journal like other invocations. For new native verification kinds, extend `VerifyKind` and `Verification.from_dict/to_dict` in `forge/planner/schema.py`, then implement the check in `forge/planner/verifier.py` and test both passing and failing cases.

### Add a provider

Implement the `Provider.complete` protocol in `forge/llm/base.py`. For example, a deterministic local provider is useful for a small integration test.

```python
from forge.config import Config
from forge.llm.router import LLMRouter
from forge.service import PlanService

class InspectProvider:
    def complete(self, system, user, json_mode=False, max_tokens=4096):
        return '{"steps":[{"id":"s1","title":"Inspect workspace","tool":"status"}]}'

provider = InspectProvider()
service = PlanService(Config(), router=LLMRouter(provider, provider))
```

Replace the completion implementation with a provider's transport, validate HTTP errors and responses as in the existing Ollama/OpenAI-compatible adapters, and add a selectable provider name to the configuration parser and `build_router`. Tests can inject the provider instance directly.

## 15. Testing

```bash
python -m pip install -e ".[dev]"
python -m pytest -q
```

The offline suite uses `tests/fake_host.py` to script completions and HTTP replies independently of local model availability.

```python
from tests.fake_host import FakeHost, HTTPReply
host = FakeHost(completions=['{"steps":[{"id":"s1","title":"Inspect","tool":"status"}]}'])
embedding_host = FakeHost(post_responses=[HTTPReply({"embeddings": [[1.0, 0.0]]})])
```

Coverage includes schema validation, storage and concurrent updates, planning repair, consent, command execution, retries/replans, budgets, abrupt process interruption, memory, CLI, controls, parallel scheduling, optional network retrieval, authenticated IPC and voice state processing. Optional Qt tests skip when the corresponding dependency is unavailable.

For real-device verification, run `forge doctor --voice --desktop --automation`, then `forge doctor --voice-benchmark` to measure synthetic recognition and speech without activating the microphone. Test your actual microphone and speaker in `forge settings` and review a small plan before allowing its execution. The latest recorded Linux regression run passed **438 tests**. Live Windows acceptance and complex local-model project generation remain active development work.

## 16. FAQ and roadmap

**Does Forge need internet or an API account?** Once dependencies and local models are prepared, Ollama, memory, Whisper and the selected offline speech voice run locally. Optional web retrieval and remote adapters require connectivity.

**Can a small model handle every project?** Complex plans require stronger reasoning. Tiny models use less memory and may need more explicit constraints or a larger profile.

**Does Forge remember previous projects?** It persists completed summaries and approved explicit facts in JSON. Vector retrieval helps identify relevant history, while current goals and constraints remain authoritative.

**Can I stop work and continue later?** Yes. Use pause/resume or interrupt the running process. The execution journal supports recovery without rerunning finished steps.

**Can I use voice without a GUI?** Yes, `forge voice --no-overlay` uses the terminal and audio devices. Use `--wake-word` to explicitly enable standby microphone listening.

**Where do I find the installation GUI and language settings?** Run `python install.py`, `python uninstall.py` or `forge settings` for the local graphical interfaces. English is the supported release language. Additional languages are on the roadmap.

**Does Forge work on macOS?** macOS support is coming soon. The current installation workflow targets Windows and Linux.

**What is planned next?** More reliable complex-project generation with compact local models, complete Windows native desktop validation, native Wayland support, additional languages and macOS support. Consult [Current progress](#current-progress) for the latest observed results and [How to install and use Forge](#4-how-to-install-and-use-forge) for setup instructions.

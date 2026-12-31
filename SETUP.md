# Forge setup

Forge uses Ollama locally and keeps the voice and desktop libraries optional. Install Python 3.11 or newer and [Ollama](https://ollama.com/download) before starting.

## 1. Install Forge

For a guided installation, use `python3 install.py` on Linux or `py -3 install.py` on Windows. Keep the default starter profile or customize the location, models, voice, audio devices, features and privacy preferences. The default wake phrase is **Forge** and the installer enables desktop background startup. During setup, select background wake listening, name, optional gender, speaking style and greeting. Click **Preview selected voice** to hear the chosen voice before installation, then adjust its speed and sentence pauses if needed. Ask Forge about itself, its current model, voice, wake phrase and enabled capabilities. The sign-in assistant runs hidden without a terminal or tray icon. Say “Forge” or “Hey Forge”, speak naturally, and say “bye” to return it to standby. Open Forge from the application menu for controls, or say “Forge, open settings” to personalize it. The wizard reuses installed Ollama assets and directs you to the official Ollama installer when required. The following steps describe a manual installation for development.

### Windows (PowerShell)

The managed Windows installer uses native application and sign-in shortcuts, created with Windows PowerShell. The **Build Forge.exe listener (Windows only)** setup checkbox is optional and unchecked by default. On Windows it builds a local windowless executable under `forge-runtime\Forge.exe`, and the application and startup shortcuts launch it directly. Setup detects Linux and disables this Windows-only option. Linux users must use the native Linux listener. Native Windows testing remains pending; shortcut and package-download contracts have been exercised with simulated Windows services on Linux.

Run these commands from the Forge project directory.

~~~powershell
py -3 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e .
~~~

If activating the environment is restricted, you can run `.\.venv\Scripts\python.exe` and `.\.venv\Scripts\forge.exe` directly.

### Linux

On Debian, Ubuntu and Linux Mint, install `python3`, `python3-venv` and `python3-pip` using the system package manager if they are missing.

~~~bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e .
~~~

## 2. Choose a local model

The default setup uses **Qwen2.5 Coder 0.5B for both planning and fast tasks**. Sharing one approximately 398 MB model keeps memory use lower. Larger models are available for complex planning. The setup limits CPU threads and lets Ollama unload the model after a short idle period.

| Profile | Planning and fast models | Context | Suggested use |
|---|---|---:|---|
| `starter` | `qwen2.5-coder:0.5b` for both | 4K | Default for low-resource devices and simple requests |
| `lightweight` | `qwen2.5:3b-instruct` for both | 8K | Start here on a typical 8 GB machine |
| `tiny` | `qwen2.5:1.5b-instruct` for both | 4K | Low available RAM and simpler goals, with reduced planning accuracy |
| `balanced` | `qwen2.5:7b-instruct` and `qwen2.5:3b-instruct` | 16K | More available RAM or GPU memory |

Model sizes are weights on disk. Loaded models and context caches also need memory. The [Ollama model catalog](https://ollama.com/library/qwen2.5) lists the available sizes, and the [Ollama context guide](https://docs.ollama.com/context-length) explains context memory requirements.

Generate a configuration and see the recommended download commands.

~~~bash
forge setup
forge setup --pull
forge doctor
~~~

`--pull` downloads the effective model selections, including the embedding model. It requires internet access for this initial preparation. Ollama must be running. On Linux, start it with `ollama serve` if it is unavailable.

To switch to a stronger compact profile later, run the following command.

~~~bash
forge setup --profile tiny --apply-profile --pull
~~~

`forge setup` preserves an existing `.env`. `--apply-profile` updates its model, context, CPU-thread and idle-unload settings. Environment variables still take precedence. You can also change these values through `forge settings`.

| Setting | Starter profile | Purpose |
|---|---:|---|
| `FORGE_LLM_CONTEXT_TOKENS` | 4096 | Ollama context window |
| `FORGE_LLM_TIMEOUT` | 120 | LLM request timeout in seconds. A setting of 0 uses the step timeout |
| `FORGE_LLM_THREADS` | 3 | Ollama CPU threads. A setting of 0 uses Ollama's automatic selection |
| `FORGE_LLM_KEEP_ALIVE_SECONDS` | 45 | Idle seconds before model unload. A setting of 0 unloads immediately |

## 3. Optional natural offline voice and desktop overlay

The default voice `af_heart` is a Kokoro neural voice. Forge uses the quantized [Kokoro ONNX model](https://github.com/thewh1teagle/kokoro-onnx) for speech and [faster-whisper](https://github.com/SYSTRAN/faster-whisper) with CPU int8 for recognition. Both run locally after their model files have been downloaded. No account or paid voice API is needed.

Install the optional extras in the existing virtual environment.

~~~bash
python -m pip install -e ".[voice,desktop]"
forge setup --voice-models
forge doctor --voice --desktop
~~~

On Debian/Ubuntu/Mint, the desktop overlay may require `libxcb-cursor0` for X11 and `libportaudio2` for audio. Install them with the operating system's package manager.

~~~bash
sudo apt install libxcb-cursor0 libportaudio2
~~~

If system installation is unavailable and the only missing dependency is `libxcb-cursor0`, Forge also supports loading a matching Ubuntu package extracted into its virtual environment. This rootless option is specific to Debian-based distributions with a compatible package.

~~~bash
mkdir -p .venv/forge-native
cd .venv/forge-native
apt-get download libxcb-cursor0
dpkg-deb -x libxcb-cursor0_*.deb .
cd ../..
~~~

Preview the animated bubble at the top center of the desktop.

~~~bash
forge overlay
~~~

Start push-to-talk voice mode.

~~~bash
forge voice --no-wake-word
~~~

Press Enter to open the microphone. Forge stops recording after speech and silence, shows the recognized goal, and asks you to confirm the transcript before planning. It displays the current voice state and speaks a short outcome. The subtitles follow the spoken sentence chunks. The microphone stays closed between utterances.

Open `forge settings` and use **Test microphone** or **Test speaker** in Voice and audio to check the currently selected devices. The microphone test shows the input level and recognized text without saving audio.

Test speech without recording using this command.

~~~bash
forge voice --say "Forge is ready. Tell me what you would like to build."
~~~

Use `forge voice --no-overlay` on headless machines or `forge voice --reduce-motion` for a static indicator. The overlay uses a transparent, click-through native window and keeps its animation timer stopped when idle. Some Wayland compositors decide window placement themselves. X11 and Windows support the ordinary Qt top-center window placement.

Voice defaults can be changed in `.env`.

| Setting | Default | Effect |
|---|---|---|
| `FORGE_VOICE_STT_MODEL` | `base` | Local Whisper model. `tiny` saves memory, and `.en` variants may help English accuracy |
| `FORGE_INTERFACE_LANGUAGE` | `en` | English release interface |
| `FORGE_CONVERSATION_LANGUAGE` | `en` | English release conversation language |
| `FORGE_VOICE_STT_LANGUAGE` | `preferred` | Follow the English conversation language |
| `FORGE_VOICE_END_SILENCE_MS` | `550` | Streaming speech endpoint delay |
| `FORGE_VOICE_BEAM_SIZE` | `3` | Recognition decoding beam width |
| `FORGE_VOICE_INPUT_DEVICE` | `default` | Microphone selection |
| `FORGE_VOICE_OUTPUT_DEVICE` | `default` | Speaker selection |
| `FORGE_VOICE_HOTWORDS` | Empty | Additional app names or custom recognition vocabulary |
| `FORGE_VOICE_NAME` | `af_heart` | Kokoro voice preset |
| `FORGE_VOICE_LANGUAGE` | `en-us` | English Kokoro accent |
| `FORGE_VOICE_THREADS` | `2` | CPU threads for recognition and synthesis |
| `FORGE_VOICE_MAX_SECONDS` | `30` | Maximum recording duration |
| `FORGE_REDUCE_MOTION` | `false` | Disables continuous overlay animation |
| `FORGE_VOICE_TTS_ENGINE` | `auto` | Prefer Kokoro or use an installed Piper English voice |
| `FORGE_VOICE_WAKE_WORD` | `true` | Local wake listening |
| `FORGE_VOICE_WAKE_PHRASE` | `Forge` | Custom English wake phrase |
| `FORGE_VOICE_MICROPHONE_MUTED` | `false` | Start with microphone muted |
| `FORGE_INTERFACE_THEME` | `system` | System, light or dark appearance |
| `FORGE_VOICE_WAKE_THRESHOLD` | `60` | Threshold for the optional legacy dedicated detector |

Forge's default customizable wake phrase uses the already prepared local Whisper model.

~~~bash
forge doctor --voice --wake
forge background
~~~

Say “Forge” followed by your request or wait for the listening bubble. Forge answers routine requests immediately. Say “Open Brave and search for Python tutorials” to submit a visible browser search without another approval. Exact named-file replacement or append requests are scoped to that existing file. For consequential actions or uncertain app names, it asks a spoken yes/no question. Say “bye” to return to standby. The control-panel microphone button pauses wake listening, and `forge voice --no-wake-word` enables push-to-talk for optional terminal sessions. Standby audio is processed locally without saving it. Runtime and timing diagnostics are available in the local data directory under `logs/log.txt`. The two-to-four-stage recognition evaluation and optional simple spoken setup calibration remain upcoming updates.

To prepare the optional Piper fallback voice:

~~~bash
python -m pip install -e ".[piper]"
forge setup --piper-models
forge doctor --piper
forge voice --tts-engine piper --say "Forge is ready."
~~~

### Microphone quality and application cleanup

English is the supported release language. Nepali, Mandarin, Hindi, Spanish, French and Italian are upcoming. For English commands, select the existing Base model in settings when accuracy is more important than Tiny's lower memory usage. Use the microphone test and lower the operating system's microphone capture gain if Forge detects overloaded audio.

Use `forge doctor --voice-benchmark` to measure cold and warm local speech performance with synthetic speech, without recording your microphone.

Forge leaves apps open on completion or exit. Say `Close work apps` or specify an application, such as `Close Calculator`, to request normal closure. Open Settings to customize the local model, voice, learned facts, appearance, and startup behavior.

## 4. Plan and execution commands

~~~bash
forge new "build a flask todo api with tests"
forge new "create a Python project" --plan-only
forge run
forge ls
forge show PLAN_ID
forge pause PLAN_ID
forge resume PLAN_ID
forge abort PLAN_ID
~~~

By default `new` creates a fresh workspace under `workspaces/`. Use `--workspace PATH` to choose a specific folder. `--constraint` can be repeated. `--yes` auto-approves low and medium risks. High-risk operations still require explicit consent.

Pause, resume and abort can be issued from a second terminal. An externally paused runner waits for a resume signal without spending its active wall-time budget. Resuming an inactive plan starts a new runner from its checkpoints. A command interrupted by pause may have partial side effects, so uncertain replay needs explicit high-risk consent. An active runner keeps its original consent settings.

`forge show PLAN_ID --json` prints the full stored plan. `forge ls --json` prints plan summaries. Use `--no-color` for the plain console interface.

| Exit code | Meaning |
|---:|---|
| 0 | Successful execution, plan creation or accepted control request |
| 1 | Failed plan, configuration or operation |
| 2 | Invalid command-line arguments |
| 3 | Execution paused |
| 4 | Execution aborted |
| 130 | Interrupted command outside the checkpointed executor |

Once the Ollama and speech assets are present, the core and optional voice interface can be used without downloading models or calling a cloud service.

## 5. Persistent memory

Forge automatically saves a factual summary when a plan completes successfully. A later goal searches relevant remembered facts before building its plan. This can help Forge reuse relevant project information and preferences, while the current workspace and constraints still guide its actions.

- `data/memory/facts.json` contains durable key/value facts, timestamps and source plan IDs.
- `data/memory/vectors.json` contains embeddings generated by the configured local Ollama model (`FORGE_MODEL_EMBED=nomic-embed-text` by default). Forge uses NumPy cosine similarity and a linear scan intended for modest stores of up to roughly 10,000 entries.
- Automatic summaries are saved without waiting for an embedding request. Missing or outdated vectors are indexed in bounded batches during later searches. If Ollama is unavailable, Forge preserves the facts and falls back to keyword matching.

The planner can invoke `memory_search` with a query and optional `top_k` (default 5, maximum 20). It can invoke `memory_store` with a key and a JSON value to remember explicit facts across plans. Writing shared memory requires high-risk consent, including when `--yes` is enabled.

To try it, complete a small project, then create a new goal that refers to the first project. `forge show PLAN_ID --json` includes the retrieved facts in the new plan's context. Keep the memory directory alongside your plans when backing up Forge. If you explicitly configure a remote planning or embedding provider, the corresponding requests can include retrieved or stored fact text.

## 6. Optional web, parallel execution and IPC

- Set `FORGE_WEB_ENABLED=true` in `.env` to allow the planner to request the `web_fetch` tool. Each external HTTP(S) request needs explicit high-risk approval.
- Add `--parallel 2` to `forge new`, `forge run` or `forge resume` to opt into concurrency for independent safe steps. Serial is the default and conflicting paths or commands remain serial.
- Set a private, randomly generated `FORGE_IPC_TOKEN` in `.env` and run `forge ipc` to expose the authenticated localhost service. Client requests and consent response examples are in [README.md](README.md#11-cli-and-local-ipc-reference).

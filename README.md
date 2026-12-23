<div align="center">

<img src="docs/images/logo.png" alt="NightShift logo" width="150">

# NightShift

**An autonomous developer that works on your own Windows PC.**

You describe what you want. A local AI model builds it, and NightShift independently checks every round.

[![Licence: MIT](https://img.shields.io/badge/licence-MIT-f2994a.svg)](LICENSE)
![Version 1.1.0-rc1](https://img.shields.io/badge/version-1.1.0--rc1-7c5cff.svg)
![Windows 10 and 11](https://img.shields.io/badge/Windows-10%20%7C%2011-2b7de9.svg)
![Python 3.12+](https://img.shields.io/badge/Python-3.12%2B-3776ab.svg)

[Install](#install) · [First run](#your-first-run) · [How it works](#how-it-works) · [Documentation](#documentation) · [Nederlands](README.nl.md)

</div>

![Mission Control, the start screen](docs/images/start.webp)

> [!NOTE]
> This is a **release candidate**. Read the [limitations](#limitations) and keep a backup of any project you let it work on.

## What it does

- **Builds or improves projects.** Start from an empty folder or an existing one. Profiles cover websites, Node.js, Python, Go, Rust and .NET.
- **Works in sessions with clear requirements.** A session closes when its criteria pass, or when you close it yourself.
- **Checks the work itself.** Builds, tests, HTTP requests and measurements in a real browser count as proof. A claim by the model does not.
- **Runs on local models.** Ollama is the default. llama.cpp with LoRA adapters is optional.
- **Can call in help, if you allow it.** Codex, Claude Code or an OpenAI-compatible API can advise when a session is stuck. You decide whether they may also make changes.
- **Keeps your project safe.** By default a run works in a copy. Taking over the result starts with a backup and a trial, and can be undone.
- **Shows what is happening.** Live log, model output, health warnings, microtasks, and the reason behind each file change.
- **Speaks Dutch and English.** You can switch the language of the Mission Control interface. The installer, the classic app and some messages are in Dutch.

## Screenshots

| New project | Ready-made plans |
|---|---|
| ![Form for a new project](docs/images/new-project.webp) | ![List of example plans](docs/images/bootstraps.webp) |
| **Run overview** | **Live log** |
| ![Overview of a stopped run](docs/images/run-overview.webp) | ![Live log with filters](docs/images/live-log.webp) |
| **Performance** | **Settings** |
| ![Time and tokens per cycle](docs/images/performance.webp) | ![Settings](docs/images/settings.webp) |

<sub>The run in these screenshots has example names and texts.</sub>

## Requirements

| | |
|---|---|
| **PC** | Windows 10 or 11, 64-bit |
| **Recommended** | NVIDIA GPU with 12–16 GB VRAM, 32 GB RAM, 100 GB free disk space. It also runs without a GPU, but much slower. |
| **Required software** | [Python 3.12+](https://www.python.org/downloads/) with tkinter, [Docker Desktop](https://www.docker.com/products/docker-desktop/), [Ollama](https://ollama.com/download), [Git](https://git-scm.com/download/win) |
| **Optional** | [Node.js 20+](https://nodejs.org/) for Codex and MCP servers, Microsoft Edge for the app window |

No extra Python packages are needed.

## Install

1. Choose **Code → Download ZIP** on this page and extract the whole ZIP.
2. Double-click **`Install.cmd`**.
3. Choose a folder with enough space. The installer checks what is missing and asks before it installs anything.
4. Start Docker Desktop and wait for **Engine running**.
5. Download a model that fits your GPU, for example:

   ```powershell
   ollama pull qwen3.5:9b
   ```

6. Open **NightShift** from your desktop.

The installer starts nothing by itself. See [docs/INSTALL.md](docs/INSTALL.md) for an unattended install, updating, removal and troubleshooting.

## Your first run

1. Choose **Start project → Build new project**.
2. Load the example plan **"Voorbeeld — portfolio-website vanaf nul"**.
3. Pick your model and allow downloads. The first run downloads a Docker image of about 2 GB.
4. Check the plan and start the run.

You can close the window; the run keeps going. Afterwards, open **Results** to see the checks and screenshots, and take over the result when you are happy with it.

## How it works

```mermaid
flowchart LR
    A[Your goal and criteria] --> B[Local model<br>reads, writes, runs]
    B --> C[Independent check<br>build, tests, browser]
    C -->|something fails| B
    C -->|all criteria pass| D[Next session]
    D --> B
    D -->|last session done| E[Result ready<br>for your review]
    F[Optional helper] -.advice or repair.-> B
```

Commands from the local model and the full checks run in Docker. The full check has no internet access. Read [the architecture](docs/ARCHITECTURE.md) for the parts and folders.

## Privacy and safety

- The interface and API listen on `127.0.0.1` only and need a sign-in token.
- Without external helpers, the model work stays on your PC.
- With Codex, Claude Code or an API, your task and parts of your code go to that provider. This is your choice.
- **Work directly in this project folder** skips the copy. Make your own backup first.
- **Full access** for a helper removes its sandbox and gives it access to your whole PC.

Read [SECURITY.md](SECURITY.md) before you use direct mode, full access or plugins.

## Limitations

- Windows only. Native desktop apps, mobile apps and game engines are not officially supported in the sandbox.
- A model of about 9B parameters handles small websites and tools better than complex applications with a database.
- Passing checks do not prove good design. Always look at the result yourself.
- Runs can take hours, and a session can get stuck.

## Documentation

| Document | Language |
|---|---|
| [Installation, updating and troubleshooting](docs/INSTALL.md) | English · [Nederlands](docs/INSTALLATIE.md) |
| [Writing plans and criteria](docs/PLANS.md) | English |
| [Architecture, API, CLI and plugins](docs/ARCHITECTURE.md) | English |
| [Illustrated beginner's manual](docs/handleiding/Handleiding.html) (download the repository and open it in a browser) | Nederlands |
| [Changelog](CHANGELOG.md) · [Security](SECURITY.md) · [Contributing](CONTRIBUTING.md) | English |

## Repository layout

```text
Install.cmd, Install.ps1   Windows installer
Uninstall.ps1              Uninstaller, copied into the program folder
app/                       Engine, service, classic app and built interface
mission-control/           Source of the interface (React, TypeScript)
docs/                      Documentation and manual
```

## Licence

NightShift is available under the [MIT licence](LICENSE). See [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md) for included third-party software.

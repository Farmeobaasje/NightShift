# Architecture

NightShift has three parts. The interface can close while a run continues.

```mermaid
flowchart TB
    UI[Mission Control<br>React] -->|HTTP and live events<br>127.0.0.1:8766| S[Service<br>nightshift_service.py]
    CLI[nsctl] --> C
    S --> C[Control and queue<br>nightshift_control.py]
    C --> W[Worker<br>nightshift.py]
    W --> M[Ollama or llama.cpp]
    W --> D[Docker<br>commands and checks]
    W -.optional.-> H[Codex, Claude Code or API]
    W --> R[(Run folder)]
    S --> R
```

## Main modules

| Part | Files in `app/` |
|---|---|
| Worker, one process per run | `nightshift.py` |
| Service and Mission Control API | `nightshift_service.py`, `nightshift_v2ops.py`, `v2/dist/` |
| Starting, stopping and queueing runs | `nightshift_control.py` |
| Profiles, plans and criteria | `nightshift_profiles.py`, `nightshift_sessions.py` |
| Browser checks | `nightshift_qa.cjs` |
| Models and LoRA | `nightshift_inference.py`, `nightshift_intelligence*.py`, `nightshift_hub.py` |
| Helpers and work orders | `nightshift_helpers.py`, `nightshift_workorder.py`, `nightshift_openai.py` |
| Diagnosis | `nightshift_health.py`, `nightshift_trace.py`, `nightshift_report.py` |
| Taking over and restoring results | `nightshift_adopt.py` |
| Optional learning layer | `nightshift_nie/` |
| Classic app (Tkinter) | `control_center.pyw`, `nightshift_ui.py` |

## One cycle

1. An optional helper prepares a work order with files, lines and steps.
2. The local model reads, edits and runs commands. Commands run in Docker.
3. NightShift checks the result in a clean container without internet: build, tests, server and browser.
4. NightShift compares the outcome with the session's criteria.
5. It commits the work to the run's own Git history and writes a report.

The next session starts when all criteria pass. A stuck session can be parked while others continue.

## Folders

```text
<main folder>\
  Launcher\NightShift-<version>\   program
    paths.json                     location of your data, written by the installer
  NightShift\                      your data
    Runs\<run id>\                 one folder per run
      candidate\                   copy of the project with its own Git history
      qa-runs\                     build logs, measurements and screenshots
      nightshift.log
      MORNING-REPORT.md
    bootstraps\                    your own plans
    plugins\                       your own plugins
    api-token.txt                  secret: never share this file
```

`NIGHTSHIFT_HOME`, `NIGHTSHIFT_ROOT`, `NIGHTSHIFT_V2_DIST` and `NIGHTSHIFT_INTELLIGENCE_DATA` override these locations.

## Command line

Run `nsctl.cmd` in the program folder.

| Command | Action |
|---|---|
| `nsctl runs` | List runs |
| `nsctl start plan.nsboot.json` | Start a run |
| `nsctl status`, `events`, `report`, `stop`, `resume` | Follow or control a run |
| `nsctl approve RUN SESSION` | Approve a session |
| `nsctl adopt RUN`, `nsctl restore RUN` | Take over a result, or undo that |
| `nsctl validate FILE` | Check a plan |

## API

The Mission Control API listens on `127.0.0.1:8766`. Scripts send `Authorization: Bearer <token>` with the token from `api-token.txt`.

A smaller API (V1) for scripts is off by default and can be enabled in **Settings**.

## Plugins

A plugin is a Python file in your `plugins` folder with a `register(sdk)` function. It can add profiles, criteria, checks and model actions. See the [example](../app/examples/plugins/voorbeeld_kwaliteit.py).

Plugins run on your PC with your own permissions, outside the sandbox. They are off by default for each run.

## Building the interface

You need Node.js 20 or newer.

```powershell
cd mission-control
npm ci
npm run build
```

Copy the contents of `mission-control/dist` to `app/v2/dist` before you install.

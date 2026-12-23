# Installing NightShift

[Nederlands](INSTALLATIE.md)

## 1. Install the required software

Run these commands one at a time, or let the installer offer to do it:

```powershell
winget install Python.Python.3.12
```
```powershell
winget install Docker.DockerDesktop
```
```powershell
winget install Ollama.Ollama
```
```powershell
winget install Git.Git
```

Restart Windows after installing Docker Desktop and open it once, so WSL 2 can finish its setup.

## 2. Run the installer

Extract the whole ZIP, then double-click `Install.cmd`. The questions are in Dutch: **J** means yes, **N** means no.

The installer:

1. checks Python, Docker, Ollama, Git, Node.js, Codex and Edge;
2. asks for a main folder (default: `%USERPROFILE%\AI-Development`);
3. copies the program to `<main folder>\Launcher\NightShift-<version>`;
4. keeps your data in `<main folder>\NightShift`;
5. checks that all modules load;
6. creates a desktop shortcut and Start menu shortcuts.

For an unattended install:

```powershell
powershell -ExecutionPolicy Bypass -File .\Install.ps1 -Root "D:\AI-Development" -Yes
```

| Option | Meaning |
|---|---|
| `-Root <folder>` | Main folder |
| `-Yes` | Ask nothing. Missing software is **not** installed. |
| `-NoShortcuts` | Do not create shortcuts |
| `-SkipPrereqs` | Skip the software check. Python is still required. |

If Windows blocks the scripts because they were downloaded, right-click the ZIP before extracting, choose **Properties** and tick **Unblock**. Only do this if you trust the source.

## 3. Get a model

```powershell
ollama pull qwen3.5:9b
```

A 9B model with a 64k context fits in 16 GB of VRAM. On the **Models** page you can test what a model can really do.

## 4. Optional: connect Codex

This needs Node.js and a ChatGPT plan.

```powershell
npm i -g @openai/codex
```
```powershell
codex login
```

## Updating

1. Wait for active runs to finish, then stop the service in **Settings**.
2. Download the new version and run `Install.cmd` with the same main folder.

Your data folder stays in place.

## Removing

Stop the service in **Settings**, then run:

```powershell
powershell -ExecutionPolicy Bypass -File "<program folder>\Uninstall.ps1"
```

This removes the program and its shortcuts. Your data stays, unless you add `-RemoveData` and confirm. That option permanently deletes all runs.

## Troubleshooting

| Problem | What to do |
|---|---|
| Docker does not respond | Start Docker Desktop and wait for **Engine running**. |
| Downloads were not approved | Allow downloads when you start the run. |
| A model is missing | Check that Ollama is running and pull the model. |
| Very slow | Choose a smaller model or a smaller context. Close games and other heavy programs. |
| Mission Control does not open | Run `Start-MissionControl.cmd` in the program folder. Check whether port 8766 is in use. |
| "A run is already active" | Open that run and stop or continue it. |
| Codex is not found or not signed in | Repeat step 4 and check the version in **Settings**. |

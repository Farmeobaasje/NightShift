# Security

## Reporting a problem

Please do not post security problems in a public issue. Use **Security → Report a vulnerability** on GitHub. If that button is missing, open an issue that only asks for a private contact, without details.

Only the newest version receives fixes. This is a personal project, so there is no guaranteed response time.

## What NightShift protects

- The service and API listen on `127.0.0.1` only. Requests need a token or session, and the Host and Origin headers are checked.
- Commands from the local model run in Docker with a memory limit. Internet access is off unless you allow it.
- The full check runs in a clean container without internet.
- By default a run works in a copy. Taking over the result first makes a backup and does a trial.
- Helpers only give advice by default. A shared plan cannot give them more access.

## What you decide

| Choice | Risk |
|---|---|
| **Work directly in the project folder** | There is no copy. Mistakes affect your files at once. |
| **A helper may repair in the project folder** | The helper runs on your PC. Codex uses its own sandbox. Claude Code has no operating system sandbox on Windows; only its tools are limited. |
| **Full access for a helper** | No sandbox and no questions. The helper can reach your whole PC and the internet. |
| **Allow internet and packages** | Code from the internet runs in the container. |
| **Plugins and MCP servers** | They run as programs on your PC with your permissions. Only use code you trust. |
| **Open a preview** | JavaScript made by the model runs in your browser. |

## Your data

- Codex, Claude Code and API helpers receive your task and parts of your code. Do not use them for code you may not share.
- Never put passwords or keys in a goal, plan or chat.
- `api-token.txt` gives access to your local service. Never share it.
- Logs and run folders can contain project names, file paths and code. Read them before you attach them to an issue.

Docker lowers the risk but is not a guarantee. Do not use NightShift with code that you know is malicious.

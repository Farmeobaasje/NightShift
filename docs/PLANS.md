# Plans and criteria

A plan (bootstrap) is one `.nsboot.json` file with the project, the goal, the sessions and the criteria. Load it from the new project form in Mission Control. Loading a plan does not start it.

Ready-made plans are in [`app/bootstraps`](../app/bootstraps). Their contents are in Dutch.

## A small example

```json
{
  "nsboot": 1,
  "name": "Small portfolio site",
  "project": { "preset": "static-html" },
  "profile": {
    "scaffold": { "command": "mkdir -p css && touch index.html" },
    "qa": { "routes": ["/"] }
  },
  "goal": "Build a fast, accessible one-page portfolio.",
  "agent": { "hours": 1 },
  "sessions": [
    {
      "name": "Home page",
      "goal": "Create index.html with navigation, and put the styles in css/style.css.",
      "criteria": ["route /", "file css/style.css", "contains index.html :: <nav", "qa"]
    }
  ]
}
```

For an existing project, leave out `scaffold` and set `"project": { "source": "D:\\Projects\\my-site", "preset": "static-site" }`.

Check a plan without starting it, from the program folder:

```powershell
.\nsctl.cmd validate "C:\path\my-plan.nsboot.json"
```

You can also let a language model write a plan. In the plan window, open the example tab, copy the explanation, and paste the answer back. NightShift checks it.

## Main fields

| Field | Meaning |
|---|---|
| `nsboot` | Format version. Always `1`. |
| `name` | Name in lists |
| `project.source` | Existing project folder. Required unless there is a scaffold. |
| `project.preset` | Project profile |
| `profile` | Changes to the profile, such as scaffold, build, tests, server and browser routes |
| `goal` or `goal_file` | Overall goal |
| `agent` | Model, context, time, cycles, permissions |
| `sessions` | Steps with a `name`, `goal` and `criteria` |
| `ideas` | Variants. Each one can become its own run. |
| `mcp` | Allowed MCP tools |

A plan cannot switch on an external helper or change its access. You do that on your own PC.

## Profiles

| Profile | For |
|---|---|
| `static-site` | Websites with a build step, such as Astro or Vite |
| `static-html` | Plain HTML, CSS and JavaScript |
| `node-app` | Web apps with a Node.js server |
| `node-lib` | Node.js libraries and command line tools |
| `python` | Python packages, scripts and command line tools |
| `python-web` | FastAPI, Flask or Django |
| `go`, `rust`, `dotnet` | Go, Rust and .NET |
| `custom` | Everything comes from the plan |

## Criteria

| Criterion | Passes when |
|---|---|
| `qa` | All checks in the profile pass |
| `build`, `test`, `check <id>` | The build, the tests or one named check passes |
| `acceptance` | The locked acceptance tests pass |
| `coverage >= 80` | Test coverage is high enough |
| `http GET /api/items 200 :: "items"` | The running app gives this status and text |
| `route /path/` | The page loads without errors |
| `dom / :: main h1` | The element exists |
| `visible / :: #chart >= 5%` | The element is really visible in the screenshot |
| `canvas /`, `webgl /` | The canvas or WebGL scene works |
| `bytes / <= 3 MiB` | The page is small enough |
| `design /path` | No measured design faults, such as low contrast or cut-off text |
| `look /path :: question?` | A vision model answers yes to your question |
| `file path` | The file exists |
| `contains glob :: regex`, `notcontains glob :: regex` | The code does, or does not, contain the pattern |
| `model: requirement` | A review model agrees, with a second confirmation |

Prefer measured criteria such as `test`, `http` and `dom`. `look` and `model` are judgements by a model.

A session can also have `"approval": true` to wait for your approval, or `"acceptance": true` to write tests that are locked after you approve them.

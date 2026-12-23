# Third-party notices

NightShift itself is released under the MIT licence (see `LICENSE`).

The built interface in `app/v2/dist` contains React, React DOM and Scheduler, used under the MIT licence:

```text
MIT License

Copyright (c) Meta Platforms, Inc. and affiliates.

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

The Python part uses the standard library only. Build tools for the interface (TypeScript, Vite and others) are
listed in `mission-control/package.json`; they are downloaded by `npm ci` and are not included in this repository.

Python, Docker Desktop, Ollama, Git, Node.js, Codex CLI, Claude Code, language models, LoRA adapters, MCP servers and
Docker images are separate products with their own licences and terms. NightShift does not ship them.

# 007 — Skills Library

A portable collection of agent skills for inclusion in other projects.

Each skill lives in its own directory and follows a standard structure:

```
<skill-name>/
├── SKILL.md          # Skill metadata (name, description, license, author, version)
├── scripts/          # Executable scripts
├── assets/           # Static assets (images, data files)
└── references/       # Reference material
```

## Skills

| Skill | Description |
|-------|-------------|
| [math-fibonacci](math-fibonacci/) | Fibonacci sequence generation and ASCII tile art (kept as a reference template for skill authoring) |
| [img-sixel](img-sixel/) | Display images as SIXEL graphics or convert SIXEL to PNG |
| [review-adversarial](review-adversarial/) | Adversarial code review with state-tracked review loops |
| [althingi](althingi/) | Roundtable discussions with multiple agent voices (subagent or solo mode) |
| [docs-issues](docs-issues/) | Manage markdown-based issues in docs/reviews/ and export to GitHub/GitLab/todo.md |
| [spark-bench](spark-bench/) | Run LLM eval harnesses (AIME 25, GPQA, LiveCodeBench v6, tau2-bench, SWE-Bench Verified) against the spark-cluster from the x86 bench host |
| [primate-refresh](primate-refresh/) | Rebuild and publish the whole primate family multi-arch (CPU chain per arch, `cuda-*` on a GPU host per arch, then the `:latest` manifests) over ssh; hosts come from private config. Replaces `spark-build` |
| [sdlc](sdlc/) | The default software development lifecycle every agent follows — intake through release |
| [agent-team](agent-team/) | Multi-agent team orchestration (PM, Architect, Developer, Designer, Tester, Reviewer) with HITL checkpoints at every phase |
| [apple-xcodebuild](apple-xcodebuild/) | Scaffold, build, test, run and screenshot iOS, iPadOS and macOS apps (incl. cross-platform) from a container via SSH to a macOS host, or on the Mac itself |
| [craft-build](craft-build/) | Refresh a suite of macOS app workspaces — pull, cargo-build and package a `.dmg` per app on a build Mac over SSH; host, root and repo manifest come from private config |

## Usage

Include this library as a submodule or copy skills into your project:

```bash
git submodule add <repo-url> skills
```

Then invoke skill scripts directly:

```bash
python skills/math-fibonacci/scripts/fibonacci-generator.py --count 10
python skills/math-fibonacci/scripts/fibonacci-tiles.py --count 6
```

## Development

The Makefile lives in the parent `007/` directory:

```bash
cd .. && make test    # Run all skill tests
```

## License

Apache-2.0

---

## Attribution

The `skills-ref/` tool is derived from [agentskills/skills-ref](https://github.com/agentskills/agentskills/tree/main/skills-ref) by Keith Lazuka (Anthropic), licensed under Apache-2.0.

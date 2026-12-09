# Bailu Electricity Trading Agent Framework

**A project workspace for power-market data, policy evidence, and office deliverables.**

[简体中文](README.md) · [User guide](docs/user-guide.md) · [Agent hosts](docs/agent-hosts.md) · [Trading workflows](docs/trading-workflows.md) · [Changelog](CHANGELOG.md)

Bailu gives your agent project rules, reusable skills, Chinese electricity-market policies and reproducible Python tools. It works with local data and public read-only sources, keeps an evidence trail, and prepares declaration drafts for human review.

## Deploy in one prompt

Open the destination project in your agent and paste the prompt below.

```
Set up the current folder as a Bailu electricity-trading workspace. Download https://raw.githubusercontent.com/Muguett-DBY/bailu-power-trading/main/scripts/bootstrap.py to a temporary file within the project. If it fails, takes over 15 seconds, or returns a web page, use https://gitee.com/Muguett/bailu-power-trading/raw/main/scripts/bootstrap.py . Verify that the file is Python source. Run it with the existing Git and Python 3.10+ using --project and the absolute path, --mirror github or gitee to match the successful download, and --host if appropriate, such as workbuddy, codex, claude-code, zcode or opencode. Read the project rules and report the installed skill paths and knowledge checks. Keep writes inside this project.
```

The shared skill location is `.agents/skills/`. Use `--host` to add a host-specific location when needed. Hosts that can read local files can also load a skill explicitly through its `SKILL.md`. See [host setup and discovery](docs/agent-hosts.md).

Ask the agent “How do I use Bailu to check a bill?” for the inputs, steps, and deliverables. All four skill groups are installed by default. Use repeatable `--skill-group` flags to select `power-trading`, `office`, `data`, or `design`. On an existing project, run its local `scripts/deploy.py` with the complete selection. Use `--skill-group all` to restore all groups. Updates reuse the saved selection.

## Workflows

```mermaid
flowchart LR
    A["Local files and public sources"] --> B["Validate data and applicable rules"]
    B --> C["Forecast baselines and scenarios"]
    C --> D["Draft declaration and evidence log"]
    D --> E["Human review, settlement, and review"]
    E --> F["Project memory"]
```

| Task | Entry point |
| --- | --- |
| Register sources and validate market data | `market-data-intake` |
| Forecast prices, spreads, demand, wind, solar, and available supply | `market-forecasting` and [analysis scripts](analysis/README.md) |
| Compare exposures and cost scenarios | `position-monitoring` and settlement skills |
| Prepare a declaration draft and record decisions | `trading-workflow` and `declaration-checklist` |
| Reconcile spreadsheets and PDFs, deliver files | `office-workflow` and [office scripts](office/README.md) |
| Recall preferences and clarify a decision | `project-memory` and `clarify-request` |
| Import and search project policies, internal rules, and reference material | `project-knowledge` and `policy-lookup` |

[Trading workflow guide](docs/trading-workflows.md) describes the inputs, artifacts, and human review step. Forecasts use historical baselines with measured errors and coverage.

## Update and verify

Ask your agent to **update the framework** in the deployed project. This single request covers older installations in the same directory. The agent validates and applies the candidate, then reports a transition such as **v0.8.3 → v0.8.4** with the corresponding commits, mirror, and changes. The updater saves `.bailu/update-last.md` in the project and preserves project knowledge, rules, skill edits, and memory. [Changelog](CHANGELOG.md)

If the installed updater is missing or predates v0.8.2, the agent starts with the current bootstrap from GitHub or Gitee. It also uses the current bootstrap to finish the request if an old updater exits without a current report or a matching deployment commit. The host needs workspace and official update access, Git, and Python. [Agent update steps](skills/power-trading/framework-maintenance/SKILL.md)

The bootstrap accepts `--check-update` to check for a release and `--update --host <name>` to set up an additional host. On Windows, it can find Git for Windows or accept `--git "<absolute git.exe path>"`.

Ask the agent to import a local path or public URL into project knowledge. Imported sources and their provenance live in the project's `.bailu-knowledge/` directory and are available to policy lookup. [Project knowledge guide](docs/project-knowledge.md)

The local knowledge includes 892 handbook topics, 151 official documents, 18 verified policy-version records and 2,180 ECNote entries. The issuing authority determines which rule applies on a given date.

```text
python scripts/knowledge_coverage.py --check --format json
```

[Development tests](README.md#开发与复验) · [Agent reference](docs/agent-reference.md) · [MIT license](LICENSE) · [Third-party notices](NOTICE.md)

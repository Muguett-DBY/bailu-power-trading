# Bailu Electricity Trading Agent Framework

**A project workspace for power-market data, policy evidence, and office deliverables.**

[简体中文](README.md) · [User guide](docs/user-guide.md) · [Agent hosts](docs/agent-hosts.md) · [Trading workflows](docs/trading-workflows.md) · [Changelog](CHANGELOG.md)

Bailu gives your agent project rules, reusable skills, Chinese electricity-market policies and reproducible Python tools. It works with local data and public read-only sources, keeps an evidence trail, and prepares declaration drafts for human review.

## Deploy in one prompt

Open the destination project in your agent and paste the prompt below.

```
Set up the current folder as a Bailu electricity-trading workspace using Git and Python 3.10+. Download https://raw.githubusercontent.com/Muguett-DBY/bailu-power-trading/main/scripts/bootstrap.py into the project. If it fails, takes over 15 seconds, or returns a web page, try https://gitee.com/Muguett/bailu-power-trading/raw/main/scripts/bootstrap.py . If both file endpoints fail, shallow-clone main from https://github.com/Muguett-DBY/bailu-power-trading.git or https://gitee.com/Muguett/bailu-power-trading.git into the project's bailu-power-trading directory and use its scripts/bootstrap.py. For an existing installation or directory, use a new temporary directory inside the project for this fetch. Run the script with --project and the absolute workspace path, --mirror github or gitee to match the working mirror, and --host if appropriate. Add --update if there is a .bailu-install.json at the workspace root. Report the installed skill paths and knowledge checks.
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

Ask your agent to **update the framework** in the deployed project. This single request covers older installations in the same directory. The agent validates and applies the candidate, then reports a transition such as **v0.8.4 → v0.8.8** with the corresponding commits, mirror, and changes. The updater saves `.bailu/update-last.md` in the project and preserves project knowledge, rules, skill edits, and memory. [Changelog](CHANGELOG.md) · [Gitee mirror runs](https://github.com/Muguett-DBY/bailu-power-trading/actions/workflows/gitee-mirror.yml)

If the installed updater is missing or predates v0.8.2, the agent starts with the current bootstrap from GitHub or Gitee. It also uses the current bootstrap to finish the request if an old updater exits without a current report or a matching deployment commit. The host needs workspace and official update access, Git, and Python. [Agent update steps](skills/power-trading/framework-maintenance/SKILL.md)

Use `--check-update` to check for a release. It can fetch Git objects to verify ancestry and leaves the deployed framework in place. Use `--update --host <name>` to set up an additional host. On Windows, the bootstrap can find Git for Windows or accept `--git "<absolute git.exe path>"`.

Ask your agent to fix a framework bug and submit pull requests to GitHub and Gitee after verification. The agent first tries to recover the active task. Reproducible framework defects are patched in a separate checkout, and publishing follows the project's authorization. [Framework repair guide](docs/framework-repair.md)

Ask the agent to import a local path or public URL into project knowledge. Imported sources and their provenance live in the project's `.bailu-knowledge/` directory and are available to policy lookup. [Project knowledge guide](docs/project-knowledge.md)

The release includes 892 handbook topics, 151 official documents, 18 verified policy-version records and the bundled ECNote snapshot. GitHub refreshes the snapshot twice daily and publishes changes after validation. On-demand syncs write to the project's `.bailu/ecnote/` directory. The issuing authority determines which rule applies on a given date. [ECNote sync guide](skills/power-trading/ecnote-sync/SKILL.md) · [Sync runs](https://github.com/Muguett-DBY/bailu-power-trading/actions/workflows/ecnote-freshness.yml)

```text
python scripts/knowledge_coverage.py --check --format json
```

[Development tests](README.md#开发与复验) · [Agent reference](docs/agent-reference.md) · [MIT license](LICENSE) · [Third-party notices](NOTICE.md)

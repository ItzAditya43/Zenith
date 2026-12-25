# Zenith evals

Benchmarks for *your* installed models, run against your local Ollama. They
use a throwaway data directory, never your real Zenith data.

```bash
cd backend
python -m evals                                   # all suites
python -m evals agent --model qwen2.5-coder:7b --repeat 3
python -m evals --json report.json -v
```

| Suite | Measures | Needs |
|---|---|---|
| `routing` | Does the router pick the intended role (code / reasoning / quick / general)? Falling back to `general` counts as correct when no model for that role is installed. | Only `ollama list`; no generation |
| `rag` | recall@k: does retrieval return the right document for 8 questions over a 5-document corpus? The header shows whether it ran `hybrid` (vectors) or `lexical`. | An embedding model for hybrid mode (`ollama pull nomic-embed-text`) |
| `memory` | Does memory save durable facts (6 messages) and ignore questions, commands and fiction (6 messages)? | A chat model |
| `agent` | Task success on 12 real tasks in a scratch folder: create and edit files, fix a failing test, count lines, rename across files, implement a function from its tests, a bug spread over several files, find a function by searching, commit and branch with git, edit JSON without breaking it, and write tests, checked by inspecting the result, not the model's claims. | A tool-capable model. Small (<4B) models usually score low. `--sandbox` runs commands in the docker sandbox. |

Small models are noisy, so use `--repeat 3` or more before comparing models. Add cases to
`evals/data/*.json*` or `AGENT_TASKS` in `__main__.py`. `tests/test_evals_harness.py`
checks that every agent task accepts its reference solution and rejects the unsolved state.

To check that a change to the agent didn't alter how past runs go, no model is needed: open a run's review, choose
Replay → Download recording, and run `python -m app.replay run.json` (exit code 1 if anything differs). Recordings in
`tests/data/recordings/` are replayed by the test suite. They contain what the agent read and wrote, so check them
before committing one.

The quick benchmark in Settings → Model routing → Test your models is separate: short, rule-checked tasks for choosing
models, run from the app.

Agent scores are also saved per model to `<data dir>/eval_scores.json` and
shown next to each model in Settings → Models (e.g. "agent 4/5").

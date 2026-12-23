# Local AI bench

Gives AI models running on your own Mac the same real jobs, and compares what they build. Models run in [LM Studio](https://lmstudio.ai).

It has two parts:

- **The harness** (this folder), built with LangGraph. Use this to test new models.
- **[`video-1/`](video-1)**, the simpler scripts behind the video [The State of Local AI: I Gave 3 Models the Same Prompt](https://www.youtube.com/watch?v=cpc9zhrfzJI). Use this to check those results.

> **Safety:** the models write and run commands on your computer. Those commands run in a macOS sandbox with no network, no writing outside the run's folder, and no reading the contents of your home folder. That lowers the risk but does not remove it. Don't run this on a Mac where a mistake would be costly.

## How each test runs

Each model gets one prompt, then works in an agent loop with no help from a person:

```
prompt -> model picks a tool -> tool runs -> model sees the result -> repeat until it says it is done
```

The tools are: read, write and edit files, run commands, open the page in a browser, take screenshots, and text to speech (explainer only).

**Pasting the prompts into a normal chat will give different results.** The model needs the tools to see and fix its own mistakes.

## Setup

You need an Apple silicon Mac, LM Studio, and [uv](https://docs.astral.sh/uv/).

```bash
uv python install 3.11
uv sync
uv run playwright install --only-shell chromium
```

Only the explainer test needs speech, which uses [Chatterbox](https://huggingface.co/ResembleAI/chatterbox) and takes about 4 GB:

```bash
uv venv --python 3.11 speech/.venv
uv pip install -p speech/.venv/bin/python chatterbox-tts==0.1.7 soundfile "setuptools<81"
uvx --from huggingface_hub hf download ResembleAI/chatterbox t3_cfg.safetensors s3gen.safetensors ve.safetensors tokenizer.json conds.pt --local-dir speech/chatterbox
```

This has only been run on one Mac so far (M5 Pro, 48 GB). If a step fails on yours, please open an issue.

## Use it

```bash
uv run harness models                      # what you have in LM Studio, and what can be tested
uv run harness run --plan                  # what would run, without running it
uv run harness run --models qwen --live    # one model, showing its words as they stream in
uv run harness run                         # everything that is missing, for every model
uv run harness status
uv run harness report                      # writes runs/leaderboard.html
```

**To test a new model:** download it in LM Studio and run `harness run` again. Finished work is never repeated. If a run is interrupted, the same command carries on from the last saved step.

## How the harness works

```
harness run
  queue (SQLite)      model x task x repeat
    LM Studio         loads one model at a time, skips those that do not fit
      agent graph     agent -> tool -> tidy -> agent ...   saved after every step
      scorer          uses the finished page like a person would, and films it
  leaderboard.html
```

| File | What it does |
|---|---|
| `harness/graph.py` | the agent loop, limits, and shortening of old output |
| `harness/llm.py` | streaming, timings, images and audio, settings per model |
| `harness/tools.py` | the tools, and checks on their arguments |
| `harness/sandbox.py` | runs model-written code without network or access to your files |
| `harness/suite.py` | the queue, loading models, memory, retries |
| `harness/browser.py` | headless browser, and the scorers for pages |
| `harness/play.py` | plays a model's game: flight reports, simulated players, films |
| `harness/critic.py` | a fresh copy of the model reviewing pictures of a game |
| `harness/search.py` | Wikipedia and Wikimedia Commons lookups, only for tasks that ask for it |
| `harness/pilot.py` | the model flying its own game, as a second small graph |
| `harness/play_contract.md` | what a game must offer to be played, added to the prompt of game tasks |
| `harness/report.py` | the leaderboard |
| `config.toml` | context, repeats, sampling per model |

Each run leaves a folder in `runs/` with `transcript.jsonl` (every step), `result.json`, `workspace/` and, for pages, `recording/`.

## Add a task

Make `tasks/<name>/` with `prompt.md`, `task.json` and `score.py`. `score(run_dir, ctx)` returns `{"check name": True or False}`.
Optional: a `workspace/` folder with starting files.

```json
{"title": "Describe a recording", "minutes": 10, "max_turns": 50, "attach": ["clip.wav"], "media": true}
```

- `attach`: images (jpg, png, webp) or audio (wav, mp3) sent along with the prompt. Models that cannot take them in are skipped.
- `media`: gives the model a tool to open images and audio from its workspace.
- `browser`, `tts`: give it the browser tools or text to speech.
- `search`: lets it look things up on Wikipedia and Wikimedia Commons. The search words leave your Mac. None of the included tasks use it.

LM Studio reports whether a model has vision. Audio is built and tested on the harness side, but LM Studio's chat endpoint refuses audio input
(checked December 2026: it accepts only text and images). Once it takes audio, turn it on for a model under `[abilities]` in `config.toml`.

## Games that the model plays itself

Add `play` to a task's `task.json` and the model gets two more tools (none of the included tasks use this yet):

- `test_flight`: one mission, flown by a fresh copy of the model that has not seen the code, by the game's own autopilot, or by nobody. It returns a report and pictures.
- `playtest`: checks the rules, then sends hundreds of simulated players through every mission and compares how often they land with the targets.

The model cannot finish until its latest files pass `playtest` and it has flown every mission itself. If it stops twice without doing anything about it, the run ends as `gave_up`.

```json
{"title": "Rocket landing game", "minutes": 90, "max_turns": 500, "browser": true,
 "play": {"missions": ["land", "sea", "catch", "tower"], "human": [0.4, 0.8], "human_for": {"land": [0.6, 0.95]}}}
```

All settings and their defaults are at the top of `harness/play.py`. In the task's `score.py`, `play.final_checks(run_dir, spec)` runs the playtest again with seeds the model never saw.

```bash
uv run harness plays <run>          # every flight and playtest, in order
uv run harness film <run> 3 7       # smooth video of flights 3 and 7, from the version of the game they were flown in
```

"Fair" here means a simulated person with slow reactions and some mistakes lands often enough, but not always. It does not measure fun.

## Keeping it fair

- Same prompt, tools, limits and context for all. Only sampling differs, as each maker recommends.
- A model without vision does not get the screenshot tool. `result.json` lists the tools each run had.
- Changing a task, or a setting that affects models, starts fresh results. Old ones stay on disk but are not mixed in.
  After changing the harness code in a way that affects models, raise `HARNESS_VERSION` in `harness/config.py`.
- Runs that broke for technical reasons are shown separately and do not count as the model's failure. Try them again with `--retry-failed`.

## The video's setup and results

| | |
|---|---|
| Computer | Apple M5 Pro, 48 GB memory |
| Runtime | LM Studio Bionic 1.2.7, Splash engine 1.9.2 |
| Models | MLX format, 4-bit |
| Context | 64K tokens, one request at a time |
| Reasoning | high, with no reasoning budget or output cap |
| Limit | 25 minutes per test |
| Qwen sampling | temperature 1.0, top_p 0.95, top_k 20 |
| Muse Glimmer sampling | temperature 1.0, top_p 0.95, top_k 64 |
| Inkling sampling | temperature 1.0, the rest left at LM Studio's defaults |

| Test | Model | Time (min:s) | Steps | Tokens written | Tokens/s |
|---|---|---|---|---|---|
| Narrated explainer | Muse Glimmer 1.5 | 7:09 | 12 | 19,039 | 63 |
| Narrated explainer | Inkling 2 Mini | 14:29 | 49 | 59,752 | 88 |
| Narrated explainer | Qwen4 35B A3B | 4:00 | 10 | 26,657 | 176 |
| Arcade game | Muse Glimmer 1.5 | 5:43 | 7 | 17,935 | 66 |
| Arcade game | Inkling 2 Mini | 7:07 | 15 | 32,288 | 95 |
| Arcade game | Qwen4 35B A3B | 1:12 | 7 | 10,616 | 227 |
| Expense tracker | Muse Glimmer 1.5 | 2:33 | 10 | 10,361 | 78 |
| Expense tracker | Inkling 2 Mini | 5:04 | 16 | 28,050 | 98 |
| Expense tracker | Qwen4 35B A3B | 2:33 | 29 | 23,641 | 181 |
| Data dashboard | Muse Glimmer 1.5 | 2:45 | 10 | 10,608 | 73 |
| Data dashboard | Inkling 2 Mini | 6:36 | 19 | 33,517 | 94 |
| Data dashboard | Qwen4 35B A3B | 1:09 | 20 | 13,122 | 221 |
| Solar system | Muse Glimmer 1.5 | 7:24 | 7 | 27,317 | 65 |
| Solar system | Inkling 2 Mini | 6:17 | 11 | 35,609 | 97 |
| Solar system | Qwen4 35B A3B | 1:05 | 10 | 11,921 | 206 |

- This is **one counted run per test**. Results vary from run to run, so treat it as a first look.
- Earlier trial runs, made while the tests and settings were still changing, are not counted.
- Inkling's explainer was complete, but it ran out of context while still polishing.
- Time includes the tools. In the explainer, a good part of it is generating speech.

### About the speeds

Tokens per second is the number of tokens divided by the time from the first token to the last, over replies of 200 tokens or more. Waiting for the first token is not included.

LM Studio lists a small draft model for each of these three models. It guesses ahead and the main model confirms, which works best on predictable text such as code. In a later check, Qwen4 35B A3B wrote code at about 250 tokens/s but a short story at only about 105. These tests are mostly code, so expect lower speeds for normal writing.

## Tests

```bash
uv run pytest
```

Some tests play a game in real time, so they can fail when the Mac is busy. Run them again on their own before looking for a bug.

## Licence

[MIT](LICENSE). The models, LM Studio and Chatterbox have their own licences.

# The code behind the video

These are the scripts that produced the results in the video. The harness in the folder above is a later rebuild of the same idea, so use that one for new models and this one to check the video.

| File | What it does |
|---|---|
| `runner.py` | the agent loop, the tools and the measurements |
| `browser.py` | headless browser for the model, and the checks on finished pages |
| `services/` | the sandbox for commands, and text to speech |
| `tasks/` | the five prompts and their checks |
| `start.sh` | starts everything and runs the tests |

`runner.py` also mentions Blender. That was an earlier version of the explainer test. It is not in the video and not included here.

## Run it

You need an Apple silicon Mac, [LM Studio](https://lmstudio.ai) and [uv](https://docs.astral.sh/uv/). First do the setup in the main README, including speech. Then, in this folder:

```bash
uv venv --python 3.11 .venv-rec
uv pip install -p .venv-rec/bin/python playwright==1.66.1 imageio-ffmpeg==0.8.2 pillow numpy
ln -s ../speech/.venv .venv-tts
mkdir -p models && ln -s ../../speech/chatterbox models/chatterbox
```

Then run one model on all five tests, or only some of them:

```bash
./start.sh qwen/qwen4-35b-a3b
TASKS="game solar" ./start.sh qwen/qwen4-35b-a3b
```

It unloads any model you have open in LM Studio. Each run leaves a folder in `runs/` with every step (`transcript.jsonl`), the numbers (`result.json`) and what the model made (`workspace/`).

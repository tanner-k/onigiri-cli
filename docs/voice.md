# Voice capture

    oni capture memo.wav        # file a recording
    oni capture                 # record from the mic, then file it
    oni doctor                  # what is installed, what is missing

A capture becomes unfiled rows plus one note holding the full transcript.
`oni triage` surfaces all of it. Nothing spoken is ever discarded: the note is
written even when every segment was too short to become an item.

## Setup

Onigiri has no runtime dependencies and does not install a speech model. The
backend is a program you install; `oni doctor` tells you whether it is there.

    uv tool install parakeet-mlx          # default, Apple Silicon
    brew install ffmpeg                   # only for `oni capture` with no file

`ffmpeg` needs Microphone permission the first time, granted once in System
Settings → Privacy & Security → Microphone. Until that is granted, `oni
capture` with no file fails with ffmpeg's `Input/output error`.

## Stopping a recording

`oni capture` with no file records until you stop it, with `record_seconds`
(default 300) as a runaway guard so a forgotten session cannot fill the disk.

| Key | What happens |
|---|---|
| `q` | Stops the recorder. The recording so far is transcribed and filed. |
| Ctrl-C | Same — SIGINT is handed to the recorder and the capture continues. |

Either way the audio is kept. A recording you just made is never discarded
because of how you chose to end it.

**One caveat: Ctrl-C does not survive `uv run`.** `uv` takes the signal first
and kills the command before Onigiri sees it, so `uv run oni capture` plus
Ctrl-C ends with a traceback — the audio is still in the drop folder, and
`oni capture <that file>` files it. Press `q` instead, or run an installed
`oni` rather than going through `uv run`.

## Configuration

`~/.local/share/onigiri/config.toml` (or `$ONIGIRI_HOME/config.toml`):

```toml
[voice]
backend    = "parakeet"
transcribe = "parakeet-mlx --model {model} --output-format json --output-dir {outdir} {audio}"
model      = "mlx-community/parakeet-tdt-0.6b-v3"
timeout    = 300
min_words  = 3
project    = "INBOX"

[voice.prefixes]
task = ["todo", "remind me to"]
note = ["note to self", "idea"]
goal = ["goal"]
```

The template is split into a command line first, and `{audio}`, `{model}`,
`{outdir}`, and `{out}` are then swapped in as whole argv elements — never
interpolated into the string. Nothing is quoted because nothing reaches a
shell: the result runs as an argv list, `shell=False`. **The backend must
write JSON**, into `{outdir}` or to `{out}.json`.

### Backends

| `backend` | Reads | Command |
|---|---|---|
| `parakeet` | `{"text", "sentences": [...]}` | `parakeet-mlx --model {model} --output-format json --output-dir {outdir} {audio}` |
| `whisper-cpp` | `{"transcription": [...]}` | `whisper-cli -m {model} -f {audio} -oj -of {out}` |
| `openai-json` | `{"text", "segments": [...]}` | `mlx_whisper --model {model} --output-format json --output-dir {outdir} {audio}` |
| `apple` | `{"text", "words": [...]}` | `speech-analyzer --json {audio}` |

`parakeet` is the default on measurement, not preference: 5.66 WER against
whisper-large-v3's 6.55 at roughly 13× real time, and — being a transducer — it
structurally cannot hallucinate text into leading silence, where an
encoder-decoder routinely invents it. `whisper-cpp` is the portable fallback for
non-Apple hardware. See `docs/spec.md` §9.1 for the full comparison.

## Routing

A capture becomes a task, a note, a goal, or an event. Two signals:

- **Drop folder** — `inbox/tasks/`, `inbox/notes/`, `inbox/goals/`, `inbox/events/`
- **Spoken prefix** — "todo …", "note to self …", "remind me to …"

The folder wins when both are present, because you chose it explicitly. A bare
`inbox/` routes by prefix; anything unrouted becomes a task.

Say the prefix naturally — a transcriber writes the punctuation your pause
implies, and "Note to self, buy milk", "Note to self: buy milk", and "note to
self buy milk" all route the same way. The prefix still has to be a whole
word, so a memo opening "Notebook shopping" is a task, not a note.

An `event` is a task carrying `type = "event"`. Spoken dates are **not** parsed
— add the due date during triage. The `event` table is immutable telemetry and
is never an inbox.

## What can go wrong

| Condition | Behavior |
|---|---|
| Backend not installed | `oni doctor` names it and exits 1. `oni capture` exits 2 with the resolved path. |
| Backend exits non-zero | Audio moves to `failed/`, database untouched. |
| Backend writes no JSON | Audio moves to `failed/`, with the `{outdir}` it was given. |
| Empty transcript | Audio moves to `failed/`. Nothing is written. |
| Every segment under `min_words` | Audio moves to `done/`, transcript note kept, zero items. Not an error. |
| Same file dropped twice | Processed twice. `done/` keeps both, the second suffixed `-2`. |
| Recording interrupted with Ctrl-C | The partial file is kept and filed. |

Audio is never deleted, and a move never overwrites.

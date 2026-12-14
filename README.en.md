[한국어](README.md) | English

# worklog-recall

**A local RAG that helps Claude Code remember your past work.**

Keep your decisions and findings as Markdown files. When you ask something similar later, the related records are found and shown to Claude.

```
You     The shipping fee bug is back
Hook    finds the "Fix shipping fee calculation" record and adds it to the prompt
Claude  Last time the cause was the rounding order. I'll check there first.
```

- **Records are Markdown files.** You can open, read, and edit them yourself.
- **Search runs on your computer.** No API key or vector database needed.
- **It matches both words and meaning.** A record about "shipping fees" also turns up when you search for "delivery cost".

## Install

You need [uv](https://docs.astral.sh/uv/), `curl`, and the `claude` CLI.

```bash
git clone https://github.com/yuchem2/worklog-recall.git
cd worklog-recall
./install.sh
```

The script downloads an embedding model (about 130 MB) and registers an MCP server and a skill, both named `work-memory`. If a Claude desktop app config file exists, the script backs it up and registers the server there too.

## Usage

Just ask Claude.

| To do this | Say something like |
|---|---|
| Find past work | "How did we fix the shipping fee before?" |
| Save a record | "Record this plan", "Log today's work" |
| See the record map | "Show me the record map" |

Records are saved in `~/Dev/work-memory/projects/<project>/`. The record map is a browser page that shows how your documents connect.

![Record map: categories on the left, linked records in the middle, most referenced and recent documents on the right](docs/record-map.png)

<sub>Screenshot taken with sample records.</sub>

## Automatic mode (optional)

Turn on the hooks to find and save records without asking. Copy the settings printed at the end of the install into `~/.claude/settings.json`.

| Hook | What it does |
|---|---|
| `prompt-recall.sh` | Adds up to 3 related records to each prompt. |
| `session-start.sh` | Loads the project goals (`PROJECT.md`) when a session starts, and saves past session conversations as Markdown. |

`session-start.sh` also moves large logs in the records folder to the Trash. This only affects `.log` files over 10 MB that have not been written to for more than a day.

## Good to know

- Records that are found go into the prompt, so **they are sent to Claude.**
- Values that look like tokens or passwords are masked when session conversations are saved, but some may be missed. Check the records folder before you share it.
- The tool descriptions, the skill, and the record map are in Korean.

## Settings

Set these as environment variables. If you use the hooks, the same values must be set in the environment the hooks run in.

| Variable | Default |
|---|---|
| `WORK_MEMORY_DIR` | `~/Dev/work-memory` |
| `WORK_MEMORY_MODEL_DIR` | `~/.cache/work-memory/multilingual-e5-small` |
| `WORK_MEMORY_MAP_PORT` | `18222` |

## Development

```bash
.venv/bin/python server/test_server.py      # run the tests
.venv/bin/python server/server.py index     # index changed records
.venv/bin/python server/server.py sessions  # save past session conversations as Markdown
.venv/bin/python server/server.py serve     # start the record map
```

Search combines results from SQLite FTS5 and the local `multilingual-e5-small` model. The index can be deleted at any time and is rebuilt from the Markdown files.

## License

[MIT](LICENSE)

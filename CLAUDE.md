# Theme engine: instructions for Claude

Standalone system that finds durable, investable themes early, biased toward high reward/risk names
that do NOT move with the AI/semis basket. Design brief and live **Status** section: claude.ai project
"X_Big Picture", doc `claude/theme-engine-design.md`. Read its Status section first.

## Rules that always apply
- Separate system. Never change anything in the X consensus system (`E:\Claude_Projects\X`): its
  code, skill, reports or schedule. Its files are read-only inputs.
- Ask the user first before anything that posts or types anywhere (X, Discord), downloads
  attachments, spends credits or adds paid data, or adds API keys.
- Discord / X are read-only. Private subscriber or member content stays in `data/` (private);
  never in artifacts, never committed. `data/` is git-ignored.
- Never move or print API key files.
- Run `python -m pytest -q` before saying a code change works.

## Use
- On-demand run procedure: `RUNBOOK.md` (Discord reader: `reader/discord_reader.js`).
- `python run.py pull`: free public records (SEC EDGAR, OpenInsider, war.gov, Federal Register); laptop only.
- `python run.py discord-import <batch.json>` / `python run.py discord-cursors`.
- `python run.py doctor`: what inputs are visible.
- `python run.py board`: today's theme board -> `data/boards/<date>.html|md|json`.
- `python run.py report --date <date>`: PDF of the board plus Claude's analysis (`data/analysis/<date>.json`)
  -> `reports/<date>_theme_report.pdf` (private, git-ignored).
- Transcript engine (`E:\Claude_Projects\Transcripts`, read-only; config inputs.transcripts_root): management
  statements count as data evidence (never people breadth); dossiers appear on the board. Missing folder = skipped.
- `python run.py deepdive-request <theme_key> --title ... --thesis ... --terms ...`: hands a theme deep dive to the
  transcript engine (writes only `Transcripts\config\deepdive\<slug>.json`, the agreed drop-in). Only when the user asks for a deep dive.
- `python run.py board --fetch-prices`: also download free Yahoo closes (no key, no credits) for the
  crowding and AI-correlation scores. Without prices those scores fall back to proxies (flagged).

# Theme board: on-demand run ("run theme board")

The building chat has no shell on the laptop, so a run works on staged copies and commits results back.
Everything is read-only towards X, Discord and the X consensus system.

0. **Official records, in the user's Chrome (user decision 30 Nov: Chrome for all four sources; read-only)**:
   `python run.py pull --list-urls --today <date>` prints the URLs. For each site open a NEW tab on a normal HTML page of
   that site and `fetch()` the URLs from there (same origin), keep the bodies in `window.__R`, export in 46k parts with the
   dump overlay + get_page_text, and save them to `data/sources/inbox/<date>_browser/` with `manifest.json` ({url: file}):
   - OpenInsider: open http://openinsider.com/ (the user allowed a one-time Chrome exception: the site has no https;
     Chrome extensions cannot touch the warning page, so if it reappears ask the user to click "Continue to site"),
     fetch both screener pages; keep only each page's `table.tinytable` outerHTML (the parser needs only the table).
   - SEC: open https://www.sec.gov/edgar/search/ (an XML feed page cannot show the overlay), fetch the four 13D
     `getcurrent` Atom feeds and the efts.sec.gov Item 4.02 search.
   - Federal Register: open https://www.federalregister.gov/, fetch the API URL.
   - war.gov: step 3b below (contract rows -> `import-contracts`).
   Then `python run.py pull --from-dir data/sources/inbox/<date>_browser --today <date>` (same parsers, deduplicated
   store). Every source must print a count; a failure goes into the report caveats. The laptop `python run.py pull`
   remains a fallback (works for all but war.gov).
1. **Stage inputs** (laptop → chat workspace):
   - `E:\Claude_Projects\X\reports\*.insights.json`, `*.calls.json`, `theses.json`, `X\config\handles.json`
   - price files for the theme tickers from `E:\Claude_Projects\X\data\prices\` (optional)
   - this engine's own state: `E:\Claude_Projects\Themes\data\discord\<guild>\{messages.jsonl,state.json}`,
     `data\sources\events.jsonl`
     and the latest `data\boards\*.json` (comparison base)
   - the transcript engine's drop-in files, read-only (skip if the folder is missing; the board still builds):
     `E:\Claude_Projects\Transcripts\data\transcripts\**\*.json` (not the .txt texts), `reports\deepdive\*.json`,
     `config\deepdive\*.json` (requests carry the theme key a dossier was raised for)
2. **Discord cursors**: `python run.py discord-cursors` (channel id → last message id read).
3. **Read Discord** (Claude in Chrome, new tab, read-only):
   - open `https://discord.com/channels/<guild>` (never click in the chat box; never type)
   - paste `reader/discord_reader.js`, then `__TE.start(guild, [[name, id, cursor], ...], server)` for every
     human channel AND every automated channel (`automated_channels`) in `config/discord.json` (skip none: empty
     channels cost seconds). Automated channels are reported as feeds (board section "Automated feeds"), never
     counted as people or scored.
   - poll `__TE.status()`; every channel must show reachedEnd and (start or cursor) reached, wrong = 0
   - forum channels (ticker-threads): open the forum, list posts with new activity, read each thread the same way
   - export: `__TE.exportParts()`, then `__TE.show(k)` + get_page_text per part (saved to a file),
     reassemble into `data/discord/inbox/<stamp>_<server>.json`
3b. **war.gov contracts** (the site blocks scripts, so read in the user's Chrome, read-only): open
   https://www.war.gov/News/Contracts/, fetch the last week's "Contracts for <date>" pages from that tab, extract award
   rows in-page (same pattern as `AWARD_RE` in `themeengine/sources.py`) as `[day, company, amount_usd, small, what]`,
   save to `data/sources/inbox/<date>_wargov.json`, then `python run.py import-contracts <file>`.
4. **Import**: `python run.py discord-import data/discord/inbox/<file>.json` → must print `no gaps`.
   If it lists gaps, re-read those channels from their cursor and import again.
5. **Board**: `python run.py board --x-root <staged X folder> --transcripts-root <staged Transcripts folder>` (laptop users: add `--fetch-prices`).
6. **Claude's analysis**: read `data/boards/<date>.json` and write `data/analysis/<date>.json`:
   summary_title, summary_text, summary_points (bold lead-ins: Best off-basket idea / Most contested / Outlier /
   Smart money / Avoid), regime (paragraphs), debates (Consensus / Divergence / Outlier bullets),
   themes{key:{verdict, tone good|bad|warn|info, view, bull, bear, watch, invalidation?}}, radar_notes{TICKER},
   feed_summary (bullets) and feed_notes{channel: one line} for the automated feeds,
   coming_up [[when, event, theme]], caveats; optional labels{key: display name} (defaults in config/tags.json).
   Inline <b> allowed. Check every number against the board / `data/sources/events.jsonl`.
7. **PDF**: `python run.py report --date <date>` -> `reports/<date>_theme_report.pdf` (board data + analysis;
   needs reportlab; matplotlib for the score chart). Same house style as the X consensus reports
   (`themeengine/pdf_style.py` is a copy of X's renderer). Render a page or two and look at them before sending.
8. **Commit back** to `E:\Claude_Projects\Themes\` (`data\` discord store, inbox batch, board and analysis files;
   `reports\` PDF) and send the PDF to the user as a private file (never an artifact: it holds
   subscriber/member content).
9. **Attachments** are only logged (count + message link); opening one needs the user's approval.

## Theme deep dive from this chat ("deep dive <theme>")
The theme engine raises the request; the transcript engine runs it (it owns the SEC full-text search and the dossier).
1. Build the request from the latest board: `python run.py deepdive-request <theme_key> --title "..." --thesis "..."
   --terms "a,b,c"` (in the chat: run it on staged copies with `--transcripts-root` pointing at a scratch folder, then
   commit the file). It is written in the transcript engine's request format to
   `E:\Claude_Projects\Transcripts\config\deepdive\<slug>.json` (the agreed drop-in; never overwrites an existing
   request) with `theme_key`, candidates (theme tickers + radar names in the theme), cohort context (strongest
   people evidence) and kill criteria, plus a copy in `data\deepdive_requests\`. Add the user's article/post: theme
   card fields `source`, `confirmed`, `interpretation`.
2. Start it from the transcript desk in Chrome (http://127.0.0.1:8766): `deepdive <slug>`; follow the log there.
3. The transcript engine's own review step (check quotes, `analysis.json`, `--stage rank`) follows its RUNBOOK.
4. Next theme board: the dossier `reports\deepdive\<date>_<slug>.json` is linked to the theme by `theme_key` and shown
   in the PDF ("Deep dive" section: hidden beneficiaries with quotes, smart-money cross-check, kill criteria).

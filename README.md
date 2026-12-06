# GoRan AI Daily — automated Instagram carousels

Every day a GitHub Actions job collects AI news, tools and repos, has Claude write an 8-slide carousel from the
**fetched source text only**, checks it against quality gates, renders it, and posts it to `@goranai.daily`.
Nothing broken is ever posted: if a gate fails twice, the day is skipped and an issue is opened.

```
collect (HN, GitHub, HF papers, RSS) -> dedupe + rank (Haiku 5.5) -> write (Sonnet 5.5) -> validate
   -> render 1080x1350 -> push JPEGs to the `media` branch -> Instagram Graph API -> state.json
```

**Schedule** (`src/pipeline/config.py`): Mon news · Tue repo · Wed tool · Thu prompt tips · Fri news · Sat repo · Sun tool.
**Quality gates** (`src/pipeline/validate.py`): 5 hooks scored by rubric, exact slide plan per format, character limits that
match the layout, reading level ≤ grade 8.5, no banned phrases / emojis / `!`, every number must appear in the source,
text must fit its slide (checked in the browser).
**A/B**: four designs rotate until each has data, then the one with the best (saves+shares)/reach wins most days.
`state/insights.md` is rewritten every Monday.

## One-time setup

1. Create a **public** GitHub repo and push this folder (images are served from `raw.githubusercontent.com`, so it must be public;
   it contains no secrets).
2. Repo → Settings → Secrets and variables → Actions → **Secrets**:
   | Secret | Value |
   |---|---|
   | `ANTHROPIC_API_KEY` | your Claude API key (set a spend limit in the Console, ~$1–2/month expected) |
   | `IG_ACCESS_TOKEN` | Meta app → Instagram API → API setup with Unified login → step 2 → **Generate token** |
   | `IG_USER_ID` | `17841452031148410` |
   | `GH_PAT` *(optional)* | fine-grained token with *Secrets: write* — only needed to auto-refresh a 60-day token |
3. Actions → **Daily post** → *Run workflow*. With no `POSTING_ENABLED` variable this is a **dry run**: it writes and renders
   a post, uploads `post-preview` (open the run → Artifacts) and prints what it would post.
4. When the previews look right: Settings → Variables → `POSTING_ENABLED` = `true`. That is the only switch.
   Set it back to anything else to pause posting instantly.

**Warm-up:** Instagram is stricter with brand-new accounts. Post the first 3–5 carousels by hand (use the artifact preview + caption),
add a profile photo, bio and a few follows, then flip `POSTING_ENABLED`.

## Everyday use

```powershell
python src/run.py generate --format repo     # write + render today's post locally (never posts)
python src/run.py publish --dry-run          # show what would be posted
python tests/test_pipeline.py                # offline tests (mock Claude + mock Instagram)
python src/sample_carousels.py               # re-render the hand-made design samples
```

Environment knobs: `DEFAULT_DESIGN=D_photo` (repo variable) turns A/B off; `MODEL_WRITER`, `MODEL_RANKER`, `WRITER_EFFORT`.

## Dashboard

`docs/index.html` is a static control room: overview, every post with its insights, the schedule,
the agents and their latest runs. It has no build step and reads `state/state.json` from this repo plus the
public GitHub API (workflow runs, open `automation` issues).

```powershell
python -m http.server 8765 -d docs           # then open http://localhost:8765/
# http://localhost:8765/?demo                  fills the page with sample data (docs/demo_state.json)
python src/make_demo.py                      # regenerate that sample data
```

Optional: `?repo=owner/name` and `?state=<url>` point it at another repo or state file.
The page is only a viewer. It never holds a token, so it cannot post or change anything.
Thumbnails and previews (`docs/thumbs`, `docs/previews`) are committed by the daily workflow.

## Files

`src/run.py` CLI · `src/pipeline/` sources, rank, writer, validate, build, publish, insights, state ·
`src/renderer.py` slide HTML/CSS → PNG · `src/hooks.py` hook rubric · `.github/workflows/` post, insights, token ·
`state/state.json` history (committed by the bot) · `tests/` offline tests and fixtures.

## Known limits

- Reddit blocks many datacenter IPs; that source is best-effort. OpenAI's RSS feed is currently unreachable.
- "Trending" on GitHub is approximated (new AI repos by stars-per-day); there is no official trending API.
- System-user tokens never expire; 60-day Instagram tokens are refreshed weekly only if `GH_PAT` is set.
- Source cards show the title and one verified stat; `USE_SOURCE_IMAGE` (og:image heroes) is off by default for copyright reasons.

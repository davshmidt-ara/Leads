# Handoff: lead-gen project

Read this first in a new session, then README.md and .claude/skills/leadgen/SKILL.md.

## State (v0.4)
- Branch `claude/sleepy-babbage-p875vh`. Toolkit in `leadgen/`, skill in `.claude/skills/leadgen/`.
- Worked example: `businesses/fruits/` (fictional fruit supplier, Austin TX).
- 63 offline tests pass: `python -m unittest discover -s tests` (needs `pip install pyarrow`).

## Projects with channel test runs (2026-12-11)
`businesses/splitlocal` (Split Local guest app), `businesses/legacylift` (Baltic digitization),
`businesses/noah` (Noah Football Group). Each has business.json, channels.json and TEST_RUN.md with the
verdict and a two-week outreach test. The user's Puru project is deliberately excluded.

## What has run against real data
- **Overture source: yes.** Read live from the public S3 bucket (release 2026-10-21.0). For the fruit
  config it produces 1,253 real Austin leads (818 with email, 1,209 with phone; 28 chains, 76 multi-site
  owners; 2 mistyped emails dropped). Also checked on Manchester dentists (directory URLs such as nhs.uk no
  longer create false chains). The interactive app was driven end to end in a browser on that data:
  suggested types, find, CSV import (re-import gives 0 duplicates), notes, outcome -> next lead, and the
  offline `snapshot` file.
- **Not yet:** osm (Overpass), reddit, apollo, Nominatim place lookup and website email enrichment are
  blocked by the cloud sandbox's network policy (proxy 403), so they are tested against mocks or a local
  test site only. Google Places' host is reachable but needs the user's API key.
  On an unrestricted machine run `python -m leadgen doctor fruits` first.

## Open items
1. Ask the user for their real business (offer, buyer, region); follow the skill to write its MARKET.md
   and business.json, then `categories` + `collect`.
2. Try `enrich`, `locate` and `collect --source osm` on an unrestricted network and fix what real
   responses reveal.
3. Keys as environment variables only: `GOOGLE_PLACES_API_KEY`, `APOLLO_API_KEY`. The user pasted an
   Apollo key in an earlier chat; it must be rotated.
4. The app and inbound server are for local use; real traffic needs a public host behind HTTPS and a
   `LEADGEN_ADMIN_TOKEN`.

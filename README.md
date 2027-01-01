<div align="center">

# 🤲 OpenHand

**A needs-based benefits & mutual aid navigator.**

*Describe what's going on in your own words — OpenHand checks whether
public benefit programs can help, alongside (never instead of) your
local mutual aid community.*

**Try it: [openhandnavigator.tech](https://openhandnavigator.tech)**

[![CI](https://github.com/fsecada01/openhand/actions/workflows/ci.yml/badge.svg)](https://github.com/fsecada01/openhand/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)
[![Python 3.14](https://img.shields.io/badge/Python-3.14-blue.svg)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.139+-009688.svg)](https://fastapi.tiangolo.com/)
[![Ruff](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/ruff/main/assets/badge/v2.json)](https://github.com/astral-sh/ruff)
[![PRs Welcome](https://img.shields.io/badge/PRs-welcome-brightgreen.svg)](CONTRIBUTING.md)

[Why](#-why) · [How it works](#-how-it-works) ·
[What it screens](#-what-it-screens) · [Quickstart](#-quickstart) ·
[API](#-api) · [Contributing](#-contributing) · [Roadmap](#-roadmap)

</div>

---

## 💡 Why

Mutual aid networks already do real-time, peer-to-peer triage of
needs — food, rent, utilities, medical bills, disability income —
that overlap heavily with existing government programs (SNAP,
Medicaid/CHIP, Medicare, EITC). But the people asking rarely know
which formal programs they already qualify for.

This project grew out of categorizing a real mutual aid thread:
**217 requests**, clustering into recurring needs that a benefit
program should often already be covering. Every request routed to a
formal program frees community funds for the gaps formal systems
don't reach.

**OpenHand is additive to mutual aid, never a replacement.**

## ⚙️ How it works

The architecture has one non-negotiable rule:

> ### The LLM extracts and explains; it **never** decides.

```mermaid
flowchart LR
    A["🗣️ Plain-language<br/>narrative"] --> B["🤖 LLM intake<br/>(structured outputs)"]
    B -->|missing facts| Q["❓ One clarifying<br/>question"] --> A
    B --> C["📋 HouseholdProfile"]
    C --> R["👀 Read-back<br/>you check and correct it"]
    R --> D["⚖️ Deterministic engine<br/>pure Python, cited thresholds,<br/><b>no LLM imports</b>"]
    D --> E["📑 Determinations"]
    E --> F["🤖 LLM explanation<br/>(forbidden from altering results)"]
    F --> G["💬 Plain-language answer<br/>+ apply links + sources"]
```

Before any result, the web app shows what it understood, with units and
how each program counts a household. Corrections are typed into a form
and go straight to the engine, with no intake model in between.

Three guardrails keep the part that has to be right, right:

1. **Eval harness as a hard gate** — every engine change must pass
   [`tests/eval_households.json`](tests/eval_households.json), a
   hand-verified household suite.
2. **Architecture test** — a unit test fails the build if anything in
   `app/engine/` imports the LLM layer.
3. **Cited, versioned thresholds** — every number in
   [`app/engine/thresholds.py`](app/engine/thresholds.py) carries its
   official source and effective dates, and every result shows its
   data vintage to the user.

## 📊 What it screens

| Program | Coverage | Data vintage |
|---|---|---|
| 🥕 **SNAP** | 48 states + DC | USDA FY2027 COLA tables (eff. 2026-10-01) |
| 🏥 **Medicaid** (adults) | 138% FPL expansion + non-expansion map | 2026 FPL · KFF May 2026 |
| 🧒 **Medicaid/CHIP** (children) | National bands (200% floor / 255% median) | 2026 FPL |
| 🤰 **Medicaid** (pregnancy) | National bands (138% floor / 200% common) | 2026 FPL |
| ♿ **Medicare** (disability pathway) | 24-month SSDI rule, ALS/ESRD waivers, 65+ | Statutory |
| 💵 **EITC** | All filing statuses, 0–3+ children, with an estimated credit | Tax year 2026 (tax year 2025 before Dec 9, 2026) |

When the data can't support an honest answer (AK/HI SNAP tables,
exact per-state CHIP limits), OpenHand says **undetermined** and
points to who can help — it never guesses.

A SNAP result also carries a **work-rule caveat** when it applies: adults
18 to 64 with no child under 14 at home can usually get SNAP for only
3 months in 3 years unless they work or train about 20 hours a week or
fit an exception (P.L. 119-21; [USDA memo](https://www.fns.usda.gov/snap/obbb-abawd-exemptions-implementation)).
The caveat never changes the status. It says "may apply" when ages are
missing, or when the household says someone is elderly or disabled
without saying it is a disability. A disability, SSDI, pregnancy or a
child under 14 removes it for the whole household, even if another adult
there is not excepted. Not modeled: caring for an incapacitated person,
student status, ALS or ESRD, hours worked, and state exemptions or area
waivers.

**Citizenship** is one optional question, with no answer preselected. If
someone in the household is not a U.S. citizen, or the person would
rather not say, SNAP and Medicaid show **undetermined** with a pointer to
free legal help, because the category rules are not modeled
([USDA memo](https://www.fns.usda.gov/sites/default/files/resource-files/OBBB-Implementation-Memo-Alien-SNAP-Eligibility-Oct31.pdf),
[CMS letter](https://www.medicaid.gov/federal-policy-guidance/downloads/sho26001.pdf)).
The answer is never saved, logged, or sent to the search service.

## 🚀 Quickstart

```bash
git clone https://github.com/fsecada01/openhand.git
cd openhand
uv sync --group dev
cp .env.example .env    # add your ANTHROPIC_API_KEY
just dev                # → http://127.0.0.1:8000
```

```bash
just test               # eval harness + unit + web tests
just lint               # ruff check + format check
```

**Stack:** FastAPI · SQLModel · JinjaX components + HTMX + daisyUI ·
Anthropic SDK (`claude-opus-4-8`) · slowapi · uv.

## 🐳 Docker

```bash
cp .env.example .env    # add your ANTHROPIC_API_KEY
docker compose up --build   # → http://127.0.0.1:8000
```

The sqlite database lives in the `openhand_data` named volume, not
inside the container. It holds reference data and one number per day
(how many checks were run); a screening writes nothing else to it.
Those daily rows are never deleted: one per day, for as long as the
database exists. To see the count, run
`docker compose exec openhand python -m app.check_count` (or
`just check-count` locally; `--days 7` changes the window). It counts
checks, not people, from the web form and the API alike, and only from
the first check after it was deployed. The database runs in SQLite's
write-ahead log mode, so `openhand.db-wal` and `openhand.db-shm` sit
beside `openhand.db` on the volume: back up the whole volume, not just
`openhand.db`, or recent writes can be missing from the copy. The mode
is stored in the database file, so it stays on even if this code is
removed.

Databases from before PR 74 also hold an old `screening` table with full
household profiles, health facts included. Delete it once with `docker
compose exec openhand python -m app.legacy_screenings --apply` (run it
without `--apply` first to see what it holds; the delete can't be
undone). It also empties the write-ahead log, so the old rows are gone
from `openhand.db` while the app keeps running; if it warns that it
couldn't, run it again once the app is idle, or restart the app. A
container is considered up once `/healthz` returns `200`.

CI builds and pushes `fsecada01/openhand:latest` (+ `:<git-sha>`) to
Docker Hub on every push to `main` (see
[`.github/workflows/ci.yml`](.github/workflows/ci.yml)). That job
needs two repo secrets under **Settings → Secrets and variables →
Actions**: `DOCKERHUB_USERNAME` and `DOCKERHUB_TOKEN` (a Docker Hub
access token, not your account password).

### Behind a reverse proxy

In production the app runs behind a reverse proxy, so every request
reaches uvicorn from the proxy's address. Set `FORWARDED_ALLOW_IPS` to
the reverse proxy's address only — the peer address as the app's
container sees it, which behind Docker is the bridge gateway or host
address the proxy connects from, not the proxy's public address: the
app then trusts that proxy's `X-Forwarded-For` header and rate-limits
each real visitor separately, instead of every visitor sharing one
bucket under the proxy's address. The default (`127.0.0.1`) is uvicorn's
own default. Never set `FORWARDED_ALLOW_IPS` to `*` — that would let
any visitor spoof `X-Forwarded-For` and reset their own rate-limit
bucket, so the app refuses to start with it, with an all-address
network such as `0.0.0.0/0`, with any network wider than a proxy
could be (wider than a `/8` for IPv4, a `/32` for IPv6), and with
anything that is not an IP address or network (a hostname, an empty
value, `10.0.0.5/24` with host bits set), which uvicorn would
silently treat as trusting nobody. Trusting a single proxy
address is only as strong as that proxy's own hygiene:
the app trusts whatever `X-Forwarded-For` the proxy forwards verbatim,
so the proxy must set the header to the real client's address and not
pass through client-supplied entries. Traefik's default
(`forwardedHeaders.trustedIPs` is loopback-only) does exactly that —
keep it that way, or a visitor could move their own bucket just as
easily as with `*`. For the same
privacy reason the app never logs client addresses: uvicorn's access
log is held back, so no visitor's address is ever written.

## 🔌 API

**Deterministic only** — structured profile in, determinations out.
No LLM, no persistence:

```bash
curl -X POST http://127.0.0.1:8000/api/v1/evaluate \
  -H "Content-Type: application/json" \
  -d '{
    "state": "OH", "household_size": 3,
    "monthly_gross_income": 2000, "monthly_earned_income": 2000,
    "num_children": 2, "filing_status": "head_of_household"
  }'
```

**Full flow** — narrative in, clarifying question or determinations
(+ optional explanation) out:

```bash
curl -X POST http://127.0.0.1:8000/api/v1/screen \
  -H "Content-Type: application/json" \
  -d '{"narrative": "Single mom of two in Ohio, about $2k/month",
       "explain": true}'
```

## 🗂️ Project layout

```
app/
├── engine/       ⚖️ deterministic eligibility rules (no LLM allowed)
│   └── thresholds.py   every number cited to its official source
├── llm/          🤖 intake extraction + explanation passes
├── components/   🧩 JinjaX UI components (daisyUI + HTMX)
├── routers/      🌐 web flow + /api/v1
└── models.py     🗄️ reference data only; no user data is stored
tests/
├── eval_households.json   🔒 hand-verified eval gate
└── test_*.py
```

## 🤝 Contributing

Contributions are very welcome — this is exactly the kind of project
that gets better with many hands. High-impact places to start:

- 🗺️ **State data** — AK/HI SNAP tables, per-state CHIP and
  pregnancy limits (replace national bands with real state rules)
- ➕ **New programs** — LIHEAP, WIC, unemployment, HUD assistance,
  SSI/SSDI screening. SSI does not use the poverty guidelines: it has
  its own [federal benefit rate](https://www.ssa.gov/oact/cola/SSI.html),
  [income exclusions](https://www.ssa.gov/ssi/text-income-ussi.htm) and
  [resource limit](https://www.ssa.gov/ssi/text-resources-ussi.htm)
- 🧪 **Eval households** — more hand-verified cases, especially edge
  cases you've seen in real life
- ♿ **Accessibility & language** — plain-language review, screen
  readers, Spanish translation
- 🔍 **Data corrections** — spot a stale threshold? File a
  [data correction issue](.github/ISSUE_TEMPLATE/data_correction.yml)
  with the official source.

Read [CONTRIBUTING.md](CONTRIBUTING.md) for setup and the engine
change rules, and our [Code of Conduct](CODE_OF_CONDUCT.md). Security
or privacy concern? See [SECURITY.md](SECURITY.md).

## 🗺️ Roadmap

- [x] **Phase 1 (now)** — conversational intake, deterministic
  screening (six screens across four federal programs), plain-language
  results, eval gate
- [x] Cloud deployment (public POC), live at
  [openhandnavigator.tech](https://openhandnavigator.tech)
- [ ] **Phase 2** — in-app feedback → LLM ticket extraction →
  auto-filed GitHub issues; state-level rule variation; more programs
- [ ] Rules-engine backends: evaluate PolicyEngine US / OpenFisca-US
  for full microsimulation
- [ ] **Phase 3 (explicitly gated)** — financial-institution
  verification, only after trust, certifications (SOC 2), and
  sustainable backing exist

## 🔒 Privacy & disclaimer

This population is a known target for scams, so the bar is high:

- **No accounts and no names.** OpenHand never asks who you are.
- **Nothing about you is kept.** A screening saves no story, household
  facts, health facts or results. The one thing OpenHand records is a
  daily count of how many checks were run: a date and a number, with
  no time, address or content. A test checks every table before and
  after a screening through both the web form and the API.
- **What leaves the server.** The story goes to Anthropic's Claude to
  read it; Anthropic says it deletes API inputs and outputs within 30
  days, unless a message is flagged for breaking its usage rules. The
  web-search provider (Tavily) gets only program names, the state, and
  a fixed category of help, never your words.
- **A best-effort scrubber** takes out things that look like Social
  Security numbers, email addresses, phone numbers, card numbers and
  unbroken runs of nine or more digits before text goes to Claude. It
  misses account numbers typed in groups, phone numbers without an area
  code, dates of birth, some numbers typed with spaces that end in 00 or
  50, names, street addresses and anything spelled out, so please don't
  type them.
- **Logs** record which step failed, never the error text or anything
  you typed.
- **Screening estimates, not decisions.** Only the agency that runs
  each program can determine eligibility. OpenHand is not legal,
  financial, or benefits advice.

## 🙏 Prior art & thanks

Standing on the shoulders of
[ACCESS NYC Rules](https://github.com/NYCOpportunity/ACCESS-NYC-Rules)
· [PolicyEngine US](https://policyengine.org/us) ·
[OpenFisca](https://openfisca.org) ·
[rubyforgood/mutual-aid](https://github.com/rubyforgood/mutual-aid) —
and every mutual aid organizer doing this triage by hand, every day.

## 📄 License

[MIT](LICENSE) — free to use, fork, and build on, from day one.

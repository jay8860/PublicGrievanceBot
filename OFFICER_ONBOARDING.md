# Officer onboarding (Telegram, invite-link only)

Officers are created **only** through a link minted in the dashboard. A bare
`/start` stays the citizen welcome, so nobody can appoint themselves.

```
Dashboard → Officers → Invite link
   pick department (or leave empty for district-wide)
   how many officers may use it, how long it stays valid
   → https://t.me/<bot>?start=inv_<token>
```

The officer opens the link, and the bot walks them through:

| Step | What the officer sees | What we store |
|---|---|---|
| 1 | **Choose your language** — English / हिंदी | `officer_registrations.language` |
| 2 | Department (skipped when the link is department-scoped) | `officers.department_id` |
| 3 | **Select your designation** — buttons from that department's ladder | `officers.designation` |
| 4 | **📍 Share my location** (Telegram GPS button) — area is looked up from the point with the same reverse-geocoder citizen complaints use | `jurisdiction_type`, `jurisdiction_value`, `officer_jurisdictions` (coordinates in the audit log) |
| 5 | "You are registered" — designation, department, area. **No level.** | `officers.level` (hidden) |

Nothing is typed. The **name comes from the Telegram profile** (first + last
name, else the @username) into `officers.full_name`.

**Coverage = a circle around the shared GPS point** (`officer_locations`,
default `OFFICER_RADIUS_KM` = 4 km, editable per officer on the Officers page).
When a complaint has GPS, only officers of the AI's department whose circle
contains it are candidates; the **nearest** one gets it. Outside every circle
it falls back to a district-wide officer of that department, else
`NEEDS_REVIEW`. The area name (e.g. "Dhamtari") is only a label, plus a fallback
for complaints without GPS, so a failed address lookup no longer makes an
officer "Entire district". The location button only works in the
Telegram **mobile** app; on desktop the bot keeps asking for it.

## The ladders (designation → level)

Only four escalation stages exist, so several posts share a level. `rank` keeps
the real seniority order for display.

| Department | L1 | L2 | L3 | L4 |
|---|---|---|---|---|
| Electricity (CSEB / CSPDCL) | Lineman | Junior Engineer (JE) | Assistant Engineer (AE) | Executive Engineer (EE) |
| PWD | Sub-Engineer | SDO | Executive Engineer (EE) | Collector |
| SBM (Swachh Bharat Mission, Gramin) | Safai Karmachari | Cluster Coordinator (CC), Block Coordinator (BC) | CEO Janpad Panchayat, District Coordinator (DC) | CEO Zila Panchayat |
| Municipal | Safai Karmachari, Sanitation Inspector | Health Officer | Chief Municipal Officer (CMO) | Collector |
| **PHE** *(provisional)* | Lineman | Junior Engineer (JE) | Assistant Engineer (AE) | Executive Engineer (EE) |
| **Revenue** *(provisional)* | Revenue Inspector | Nayab Tehsildar | Tehsildar | SDM, Collector |

`PHE` and `Revenue` follow the pattern of the other engineering/revenue ladders
and are marked provisional until the office confirms them — see "Still to decide".

Editing a ladder does not require a deploy:
`PATCH /api/v2/designations/{id}` with `{"level": 2}` (or rename / deactivate).
Re-seeding on boot never overwrites an edited level.

## Who needs approval

* **L1 / L2 posts** (`Safai`, `JE`, `SDO`, `CC`, `BC`, …) activate immediately —
  the invitation link is the authorisation.
* **L3 / L4 posts** (`AE`, `EE`, `CMO`, `Collector`, `CEO ZP`) are created
  **inactive** with `officer_registrations.status = "pending"` and appear in
  **Officers → Status: Pending approval** with Approve / Reject buttons. Until
  approved they receive nothing: routing only considers `active = true`.

The rule lives in `core/designations.py` (`AUTO_APPROVE_MAX_LEVEL = 2`) so the
API and the bot cannot disagree.

## Link safety (why this scales)

* token is 24 random characters — not enumerable, not guessable;
* expires (default 72 h) and is use-limited (default 10), both overridable per link;
* department-scoped links cannot create an officer in another department;
* revocable at any time; every create / redeem / revoke is written to `audit_logs`
  (`officer_link.create`, `officer_link.redeem`, `officer_link.revoke`);
* one Telegram account maps to exactly one officer, and a second registration is
  refused (`/officer` tells them to use their link, never to /start).

## Level is never shown to the officer

Designation replaced the level in every officer-facing string: assignment,
escalation, reminder and detail messages (`core/notify.py`, `core/bot_hooks.py`),
`/officer` status, and the onboarding confirmation. The dashboard still shows
`L1…L4` on the Officers page and in complaint history.

## Garbage routing note (Municipal vs SBM)

Both handle sanitation by design:

* urban wards → **Municipal** categories (`Sanitation`, `Cleanliness`, …);
* Gram Panchayat areas → **SBM** categories (`Rural Garbage`, `Toilet / ODF`,
  `Rural Sanitation`, `Rural Drainage`).

The AI labels are deliberately distinct so `resolve_category()` cannot silently
pick one department for a village report. True ward-vs-GP boundary detection
needs a map layer that the district has not supplied yet — until then the vision
model's label decides, and an unmatched report goes to `NEEDS_REVIEW`.

## Telegram carries L1 and L2 only (every department)

Stage 3 and 4 (AE/EE, Collector, CMO, CEO Zila Panchayat) are **dashboard-only**.
Set by `TELEGRAM_MAX_OFFICER_LEVEL` (default `2`) in `core/escalation.py`, so it
is one rule for all departments — not something to configure per department.

What still happens above L2:

* the ticket **keeps escalating in the database** — level, deadline, history and
  assignment all move, so Escalation Centre / Complaints show it at L3 or L4;
* the **citizen** is still told "sent to a senior officer";
* one message goes to `DEFAULT_OFFICER_CHAT_ID` (the admin chat):
  `📋 GRV-… reached stage 3 (Name — Designation). Telegram delivery stops at stage 2; please handle it in the dashboard.`
* **no** message goes to the L3/L4 officer, so those officers do not need a
  Telegram chat id at all.

Suppressed automatically (single choke point, `escalation.notify_officer`):

| Situation | Stage 1–2 | Stage 3–4 |
|---|---|---|
| New complaint routed (L1) | Telegram | — |
| Automatic escalation (TAT expiry) | Telegram | admin ping only |
| Manual assignment from the dashboard | Telegram | nothing |
| TAT reminder | Telegram | nothing |
| "Stage 4 review overdue" alert | Telegram | admin ping only |

An officer registering for an L3/L4 post is told plainly:
*"Tickets at your stage are handled in the district dashboard, not in this chat."*
(English and Hindi), both at registration and at approval.

To change the cut-off, set `TELEGRAM_MAX_OFFICER_LEVEL` and restart the API **and**
the bot (it is read at import time so both processes agree).

## If the bot looks dead

`start.sh` launches `python bot.py &` next to uvicorn, so **a crashed bot does not
take the service down** — Railway still shows "deployed", the dashboard works, and
Telegram stays silent. Two causes, in order of likelihood:

| Log line | Meaning | Fix |
|---|---|---|
| `NameError` / `Traceback ... in register_handlers` | a code regression at startup (fixed: duplicated block) | redeploy the current code |
| `Conflict: terminated by other getUpdates request` | **two** processes polling the same token (e.g. a `worker` service from `Procfile` **and** `start.sh` both running the bot) | keep one: set `RUN_BOT_IN_WEB=false` on the web service if the bot has its own service, otherwise delete the worker service |
| `TELEGRAM_BOT_TOKEN environment variable is missing or invalid` | variable not set / typo | set it in Variables |
| `OPENROUTER_API_KEY environment variable is missing` | the bot refuses to start without triage | set the key |
| `HTTP Request: POST .../getMe "401 Unauthorized"` | token revoked in BotFather | issue a new token |
| `HTTP Request: POST .../getMe "200 OK"` then `Handlers registered ... starting polling` | **healthy** | — |

Invitation links also need `TELEGRAM_BOT_USERNAME` (no `@`) so the dashboard can
build `https://t.me/<bot>?start=inv_...`; without it only the raw token is shown.

Quick check from the service shell:

```bash
python -c "import bot, core.onboarding, core.invites; print('imports fine')"
python -c "from telegram.ext import Application; from core import bot_hooks; \
a=Application.builder().token('123456:x').build(); \
bot_hooks.register_platform_handlers(a); print('handlers fine')"
```

## Still to decide (deliberately left in docs, not code)

1. **PHE and Revenue ladders** — confirm the posts and their levels.
2. **Food & PDS (खाद्य विभाग)** — the note has it struck out; not a department yet.
3. **Ward vs GP boundary** — needs the district's ward/GP map to route
   Municipal vs SBM automatically.
4. **Officer notifications in Hindi** — onboarding is bilingual, but the
   assignment/escalation templates are still English-only.

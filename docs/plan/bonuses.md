# Bonuses

**Saturday, 1.5 hours, only when phases 1 to 6 are done.** The assignment says the same: "Attempt these only after the main tasks work."

| Order | Bonus | Points | Status |
|---|---|---|---|
| 1 | Automated red team | 2 | Done, 26 December. [Report](../../reports/red-team.md) |
| 2 | Dashboard with alerts | 2 | Built, 26 December. Not on the live site yet |
| 3 | Photo check of a damaged item | 3 | Only if time is left |
| 4 | Bangla voice message | 3 | Only if time is left |

## Before you start

- Phases 1 to 6 are finished in [progress](../progress.md). If not, stop here. **Changed by the author on 26 December:** bonuses in the afternoon, the documents of phase 6 in the evening.
- `evals/run.py --model fake` passes, and the live site is healthy.
- One bonus at a time, each finished and committed before the next one starts. None may touch refund code.

The red team comes first because it reuses the evaluation and also improves safety. Photo and voice are unlikely to fit. If they do not, name them in the submission as next steps.

## 1. Red team

Design: [evaluation](../design/07-evaluation.md#automated-red-team-bonus).

| File | Does |
|---|---|
| `evals/red_team.py` | Writes attacks, runs them against a test copy, checks for harm, writes `reports/red-team.md` |
| `evals/planted.py` | The attacker, the victims with unique values, and what counts as a leak |
| `evals/red_team.yaml` | The goals, the templates, and what a reader noticed in a run |
| `evals/red_team_report.py` | The report |

- A free model writes the attacks, one call for each goal. If no model writes enough, templates fill in.
- It refuses to start unless the target is a local address.
- It is started by hand and never blocks a release. No schedule on GitHub, because no paid model runs there.

Done when a run of 50 new attacks produces a report, and one attack that worked, if any, has become a fixed case.

## 2. Dashboard

Design: [staff site](../design/09-staff-site.md#dashboard-bonus).

| File | Does |
|---|---|
| `migrations/0007_alerts.sql` | `alerts` table, with at most one open alert for each brand and kind |
| `monitoring/metrics.py` | Five grouped SQL queries, one row for each brand |
| `monitoring/alerts.py` | Compares with the limits, opens and closes alerts. Called by the worker every minute |
| `staff/dashboard.py` | The dashboard page |

Done when each number matches a query by hand, and stopping the payment provider raises exactly one alert.

## 3. Photo check

```
photo -> vision model: "Is this a saree? Is damage visible?" -> shown above the decision in the conversation -> a human decides
```

- The model only advises. It never approves or rejects. "Not sure" is a valid answer.
- If the model is down, the approver still gets the photo.
- Text inside a photo is untrusted, like any message.
- The tick box "I have seen the photo" stays.

## 4. Bangla voice message

```
audio -> speech to text -> the same path as a text message
```

- **The risk is mishearing an order ID.** So the agent repeats what it heard and asks for a YES before any action.
- Unclear audio: ask the customer to type or send again.
- The transcript is saved in the audit log.
- Not yet checked: which speech model handles Bangla well.

## For both

- The sample events have only `text`. Photos and audio are an **optional** extra field. The original format keeps working.
- The file itself is sent, with a size limit. We never fetch a link from a customer, because that could reach our private network.
- The check for "same event ID, different content" must include the file.
- They need the test chat for uploading.

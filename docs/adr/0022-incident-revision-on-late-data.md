# ADR-0022: Revise and re-diagnose an incident when its late data arrives

**Status:** Accepted · **Date:** 2026-12-10

## Context

At L1+ a batch's watermark (ADR-0017) opens an incident as soon as expected output
has not arrived. At that moment an upstream outage and an upstream delay look the
same; the first eval scored `late_arrival` 0/3 at L1 and L2 because the diagnosis,
made when the incident opened, said "outage". When the data then arrived, the runtime
re-classified the batch and deduplication folded the result into the incident
silently: nobody looked again.

## Decision

**R1. A late re-classification of the incident's own batch revises the incident** when
it adds findings at the origin: the findings become the union of before and after (the
missing-output finding stays, the measured lag is added), `revision` is incremented,
and the incident is handed to `on_incident` again. Late data that only changes
downstream findings updates the stored incident without a new diagnosis. Persistence
in later batches is unchanged (`ongoing_batches`, ADR-0018).

**R2. One graph thread per revision** (`incident_id`, then `incident_id@r1`). Re-running a
finished thread on new input would mix two conversations and add up its counters. The
store keeps one incident row; the latest report replaces the earlier one. A revision
of an incident that is waiting for a human supersedes that wait.

**R3. The eval scores the last revision** of the primary incident, counts incidents
once, and counts the cost of every revision.

The brief tells the model that the incident is a revision and that findings from
before and after the data arrived are both listed.

## Alternatives considered

- **Score the first diagnosis and document the limitation.** Honest, but leaves the
  product wrong: the report would keep saying "outage" after the data has arrived.
- **Accept either cause for late data.** Moves the goalposts after seeing results.
- **Hold the incident until the data arrives.** Delays the alert for real outages,
  which never arrive; the watermark exists to bound that wait.
- **Re-diagnose on every late re-classification.** One diagnosis per late downstream
  job, all saying the same thing; only origin changes add information.

## Consequences

- A delay is alerted at the watermark as possibly an outage, and corrected when the
  data arrives, which matches how an on-call engineer would update the ticket.
- Late data costs one more investigation per affected incident.

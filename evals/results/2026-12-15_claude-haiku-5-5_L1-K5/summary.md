Model `claude-haiku-5-5`, 2026-12-15, commit `c2c0c84`, seeds 1-3, 21 scenario runs.

### Diagnosis

| Config | Inc/fault | Origin acc | RCA top-1 | RCA top-3 | Attribution | Grounded w/o retry | Well-formed 1st try | Conf. gap | HITL rate |
|---|---|---|---|---|---|---|---|---|---|
| L1/K5 | 1.0 | 18/18 | 17/18 | 18/18 | n/a | 17/21 | 8/21 | +0.18 | 5/21 |

### Remediation and cost

| Config | Plan valid 1st try | Plan complete | Targets origin | False alarms | LLM calls/inc | Tokens/inc | Seconds/inc | Cost |
|---|---|---|---|---|---|---|---|---|
| L1/K5 | 16/20 | 20/20 | 20/20 | 0 | 6.0 | 31,884 | 23 | $0.110 |

### RCA top-1 by scenario

| Scenario | L1/K5 |
|---|---|
| column_rename | 3/3 |
| duplicate_load | 3/3 |
| late_arrival | 3/3 |
| partial_null_bug | 3/3 |
| partner_feed_outage | 3/3 |
| unit_change | 2/3 |

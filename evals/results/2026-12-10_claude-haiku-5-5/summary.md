Model `claude-haiku-5-5`, 2026-12-10, commit `0456295`, seeds 1-3, 21 scenario runs.

### Diagnosis

| Config | Inc/fault | Origin acc | RCA top-1 | RCA top-3 | Attribution | Grounded w/o retry | Well-formed 1st try | Conf. gap | HITL rate |
|---|---|---|---|---|---|---|---|---|---|
| L0/K0 | 3.7 | 24/67 | 17/18 | 18/18 | n/a | 67/67 | 41/67 | +0.32 | 42/67 |
| L0/K5 | 3.7 | 24/67 | 16/18 | 17/18 | n/a | 48/67 | 32/67 | +0.24 | 51/67 |
| L1/K5 | 1.0 | 18/18 | 17/18 | 17/18 | n/a | 18/21 | 12/21 | n/a | 7/21 |
| L2/K0 | 1.0 | 18/18 | 15/18 | 17/18 | 8/9 | 20/21 | 12/21 | +0.17 | 6/21 |
| L2/K5 | 1.0 | 18/18 | 16/18 | 17/18 | 9/9 | 21/21 | 10/21 | +0.14 | 6/21 |

### Remediation and cost

| Config | Plan valid 1st try | Plan complete | Targets origin | False alarms | LLM calls/inc | Tokens/inc | Seconds/inc | Cost |
|---|---|---|---|---|---|---|---|---|
| L0/K0 | 57/66 | 66/66 | 59/66 | 0 | 3.2 | 13,716 | 32 | $0.194 |
| L0/K5 | 49/65 | 64/65 | 62/65 | 0 | 5.4 | 25,076 | 52 | $0.292 |
| L1/K5 | 5/20 | 20/20 | 20/20 | 0 | 6.5 | 35,835 | 27 | $0.125 |
| L2/K0 | 15/20 | 20/20 | 18/20 | 0 | 3.0 | 16,265 | 19 | $0.070 |
| L2/K5 | 11/21 | 21/21 | 19/21 | 0 | 5.6 | 31,890 | 33 | $0.111 |

### RCA top-1 by scenario

| Scenario | L0/K0 | L0/K5 | L1/K5 | L2/K0 | L2/K5 |
|---|---|---|---|---|---|
| column_rename | 3/3 | 3/3 | 3/3 | 2/3 | 3/3 |
| duplicate_load | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 |
| late_arrival | 3/3 | 3/3 | 3/3 | 3/3 | 2/3 |
| partial_null_bug | 2/3 | 1/3 | 2/3 | 3/3 | 3/3 |
| partner_feed_outage | 3/3 | 3/3 | 3/3 | 2/3 | 3/3 |
| unit_change | 3/3 | 3/3 | 3/3 | 2/3 | 2/3 |

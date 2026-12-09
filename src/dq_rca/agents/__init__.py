"""LLM agents: Root-Cause-Diagnoser and Remediation-Proposer (build step 4).

Diagnoser: deterministic prefetch plus a bounded budget of read-only tools, a
structured ``submit_diagnosis`` call and a deterministic grounding check (ADR-0003).
Proposer: containment / correction / prevention plan (step 4b). Outputs are validated
against domain contracts; prompts live next to each agent.
"""

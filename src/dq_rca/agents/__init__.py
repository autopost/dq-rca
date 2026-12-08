"""LLM agents: Root-Cause-Diagnoser and Remediation-Proposer (build step 4).

Diagnoser: deterministic prefetch plus a bounded budget of read-only tools (ADR-0003).
Proposer: containment / correction / prevention plan. Both return structured output
validated against domain contracts; prompts live next to each agent.
"""

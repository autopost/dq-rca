# ADR-0006: Claude behind the LangChain chat-model interface

**Status:** Accepted · **Date:** 2026-12-08

## Context

Two agents need an LLM with reliable tool use and structured output. The project should
not be locked to one vendor, and tests must substitute the model (ADR-0004).

## Decision

Default to Anthropic Claude via `langchain-anthropic`. Agents depend only on LangChain's
`BaseChatModel` interface, and a factory in `adapters` builds the model from
configuration (`live` / `replay` / `scripted`). The concrete model for each agent is
chosen when the agents are built and recorded with every eval result.

## Alternatives considered

- **Provider-agnostic from day one (multiple providers wired and tested).** More
  configuration and test surface for a portfolio project; the interface already keeps
  the door open.
- **Direct Anthropic SDK.** Fewer layers, but LangGraph's tool and structured-output
  integration expects LangChain chat models, and test doubles would need a custom seam.

## Consequences

- Swapping providers is a factory change, not an agent change.
- Structured output is validated against domain contracts regardless of provider.

"""Monitor: deterministic checks over profiles (build step 3).

Declared checks come from data contracts; learned checks compare a profile with a
rolling median/MAD baseline of previous profiles. Pure functions over domain types:
no database, no LLM. Numeric detection is never delegated to an LLM (ADR-0012).
"""

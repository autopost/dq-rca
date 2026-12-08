"""Eval harness (build step 5).

Runs scenarios x seeds x configurations (integration level L, tool budget K), compares
outcomes with ground truth from ``sim.injected_faults`` and writes results to
``evals/results``. See docs/evaluation.md.
"""

"""Synthetic pipeline and fault injection (build step 2).

Generates a realistic stream of batches for the simulated e-commerce pipeline
(``raw`` -> ``staging`` -> ``mart``), runs the native pipeline runner that records run
events in ``meta``, and injects scenario faults together with correlated change events
and distractors. Ground truth goes to ``sim.injected_faults``, which DQ-RCA never reads.
"""

import pytest
from pydantic import ValidationError

from dq_rca.domain import Diagnosis, Hypothesis, RootCause, RuledOut


def hypothesis(cause: RootCause, confidence: float, *evidence: str) -> Hypothesis:
    return Hypothesis(
        cause=cause,
        statement=f"{cause} hypothesis",
        confidence=confidence,
        supporting_evidence=list(evidence),
    )


def test_known_cause_requires_evidence() -> None:
    with pytest.raises(ValidationError, match="cites no evidence"):
        hypothesis(RootCause.TRANSFORMATION_BUG, 0.5)


def test_unknown_cause_may_have_no_evidence() -> None:
    assert hypothesis(RootCause.UNKNOWN, 0.1).supporting_evidence == []


def test_confidence_is_bounded() -> None:
    with pytest.raises(ValidationError):
        hypothesis(RootCause.DUPLICATE_LOAD, 1.5, "run:b31")


def test_hypotheses_are_ranked_by_confidence() -> None:
    diagnosis = Diagnosis(
        incident_id="inc-1",
        hypotheses=[
            hypothesis(RootCause.TRANSFORMATION_BUG, 0.2, "run:b31"),
            hypothesis(RootCause.UPSTREAM_SCHEMA_CHANGE, 0.9, "chg:42"),
        ],
    )
    assert diagnosis.primary.cause is RootCause.UPSTREAM_SCHEMA_CHANGE


def test_cited_evidence_includes_ruled_out_alternatives() -> None:
    primary = Hypothesis(
        cause=RootCause.UPSTREAM_SCHEMA_CHANGE,
        statement="orders_service v2.3 renamed customer_id",
        confidence=0.9,
        supporting_evidence=["chg:42", "run:b31:schema"],
        ruled_out=[
            RuledOut(
                alternative="payments_api deploy",
                reason="off lineage path",
                evidence=["chg:43", "lin:raw.orders"],
            )
        ],
    )
    diagnosis = Diagnosis(incident_id="inc-1", hypotheses=[primary])

    assert diagnosis.cited_evidence() == {"chg:42", "run:b31:schema", "chg:43", "lin:raw.orders"}

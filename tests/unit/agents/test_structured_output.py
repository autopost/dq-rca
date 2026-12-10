import json

import pytest
from pydantic import ValidationError

from dq_rca.agents.diagnoser import decode_json_fields, parse_submission


def test_json_encoded_arrays_are_decoded() -> None:
    # Observed from claude-haiku-5-5: a nested array sent as a JSON string.
    arguments = {
        "hypotheses": '[{"cause": "unknown", "statement": "s", "confidence": 0.2}]',
        "open_questions": "[]",
    }
    diagnosis = parse_submission("i", arguments)
    assert diagnosis.primary.confidence == 0.2


def test_plain_strings_and_broken_json_are_left_alone() -> None:
    assert decode_json_fields({"a": "text", "b": "[not json"}) == {"a": "text", "b": "[not json"}


def test_decoded_content_is_still_validated() -> None:
    with pytest.raises(ValidationError):
        parse_submission("i", {"hypotheses": '[{"cause": "aliens"}]'})


def test_submit_tools_have_self_contained_schemas() -> None:
    from dq_rca.agents.diagnoser import submit_tool
    from dq_rca.agents.proposer import submit_plan_tool

    for tool in (submit_tool(), submit_plan_tool()):
        assert "$ref" not in json.dumps(tool)
        assert "$defs" not in tool["input_schema"]


def test_malformed_submissions_are_shown_the_expected_shape() -> None:
    from dq_rca.agents.diagnoser import critique

    assert "top-level field" in critique(["hypotheses.1.cause: Field required"], malformed=True)
    assert "top-level field" not in critique(["cited evidence that does not exist: x"])


def test_stray_closing_brackets_after_an_encoded_array_are_dropped() -> None:
    # Observed from claude-haiku-5-5 in `open_questions`.
    assert decode_json_fields({"q": '["a", "b"]}]'}) == {"q": ["a", "b"]}
    assert decode_json_fields({"q": '["a"] trailing'}) == {"q": '["a"] trailing'}


def test_annotated_citations_are_reduced_to_their_ids() -> None:
    # Observed from claude-haiku-5-5 with tools: ids followed by the model's comments.
    from dq_rca.agents.diagnoser import citation_ids

    assert citation_ids("run:8e098050-07a0: input src.orders_service removed customer_id") == [
        "run:8e098050-07a0"
    ]
    assert citation_ids("lineage:raw.orders: fed by src.orders_service only") == [
        "lineage:raw.orders"
    ]
    assert citation_ids("run:4ec4 and finding:staging.orders_enriched/b0030: null rate 1.0") == [
        "run:4ec4",
        "finding:staging.orders_enriched/b0030",
    ]
    assert citation_ids("change:chg-0011: deployed 2.3.0 at 2026-03-03 05:34") == [
        "change:chg-0011"
    ]
    assert citation_ids("compare_schemas: no change") == ["compare_schemas: no change"]


def test_parsed_diagnosis_carries_clean_ids() -> None:
    diagnosis = parse_submission(
        "i",
        {
            "hypotheses": [
                {
                    "cause": "upstream_delay",
                    "statement": "s",
                    "confidence": 0.7,
                    "supporting_evidence": ["run:a1: completed", "run:a1"],
                    "ruled_out": [
                        {"alternative": "x", "reason": "y", "evidence": ["change:c1: off"]}
                    ],
                }
            ]
        },
    )
    assert diagnosis.primary.supporting_evidence == ["run:a1"]
    assert diagnosis.primary.ruled_out[0].evidence == ["change:c1"]

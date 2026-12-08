from dq_rca.domain import LineageEdge, LineageGraph


def pipeline() -> LineageGraph:
    edges = [
        ("src.orders_service", "raw.orders", "ingest_orders"),
        ("src.payments_api", "raw.payments", "ingest_payments"),
        ("raw.orders", "staging.orders_enriched", "build_staging"),
        ("raw.payments", "staging.orders_enriched", "build_staging"),
        ("staging.orders_enriched", "mart.daily_revenue", "build_revenue"),
        ("staging.orders_enriched", "mart.customer_segments", "build_segments"),
    ]
    return LineageGraph(LineageEdge(upstream=u, downstream=d, job_name=j) for u, d, j in edges)


def test_upstream_is_transitive() -> None:
    assert pipeline().upstream("mart.daily_revenue") == {
        "staging.orders_enriched",
        "raw.orders",
        "raw.payments",
        "src.orders_service",
        "src.payments_api",
    }


def test_depth_limit() -> None:
    assert pipeline().upstream("mart.daily_revenue", max_depth=1) == {"staging.orders_enriched"}


def test_blast_radius() -> None:
    assert pipeline().downstream("raw.orders") == {
        "staging.orders_enriched",
        "mart.daily_revenue",
        "mart.customer_segments",
    }


def test_origin_of_cascading_findings_is_most_upstream() -> None:
    symptoms = {"raw.orders", "staging.orders_enriched", "mart.daily_revenue"}
    assert pipeline().most_upstream(symptoms) == {"raw.orders"}


def test_independent_findings_are_all_origins() -> None:
    assert pipeline().most_upstream({"raw.orders", "raw.payments"}) == {
        "raw.orders",
        "raw.payments",
    }


def test_cycle_members_are_all_origins() -> None:
    graph = LineageGraph(
        [
            LineageEdge(upstream="a", downstream="b", job_name="j1"),
            LineageEdge(upstream="b", downstream="a", job_name="j2"),
        ]
    )
    assert graph.most_upstream({"a", "b"}) == {"a", "b"}


def test_empty_graph_degrades_gracefully() -> None:
    graph = LineageGraph()
    assert graph.is_empty
    assert graph.most_upstream({"raw.orders", "mart.daily_revenue"}) == {
        "raw.orders",
        "mart.daily_revenue",
    }

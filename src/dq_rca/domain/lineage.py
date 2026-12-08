"""Dataset-level lineage graph.

Edges are derived from runtime run events (``meta.lineage_edges``, ADR-0008), not
maintained by hand. Lineage drives correlation, origin localization, effective tier,
blast radius and backfill scope. When it is empty (integration level L0), DQ-RCA
runs in degraded mode.
"""

from collections import defaultdict, deque
from collections.abc import Iterable, Mapping

from dq_rca.domain._base import DomainModel


class LineageEdge(DomainModel):
    upstream: str
    downstream: str
    job_name: str


class LineageGraph:
    """Immutable directed graph over dataset names. Tolerates cycles."""

    def __init__(self, edges: Iterable[LineageEdge] = ()) -> None:
        self._edges = tuple(edges)
        downstream: defaultdict[str, set[str]] = defaultdict(set)
        upstream: defaultdict[str, set[str]] = defaultdict(set)
        for edge in self._edges:
            downstream[edge.upstream].add(edge.downstream)
            upstream[edge.downstream].add(edge.upstream)
        self._downstream: Mapping[str, set[str]] = dict(downstream)
        self._upstream: Mapping[str, set[str]] = dict(upstream)

    @property
    def edges(self) -> tuple[LineageEdge, ...]:
        return self._edges

    @property
    def is_empty(self) -> bool:
        return not self._edges

    def upstream(self, dataset: str, max_depth: int | None = None) -> set[str]:
        """All transitive producers of ``dataset``, excluding itself unless in a cycle."""
        return _walk(dataset, self._upstream, max_depth)

    def downstream(self, dataset: str, max_depth: int | None = None) -> set[str]:
        """All transitive consumers of ``dataset``; its blast radius."""
        return _walk(dataset, self._downstream, max_depth)

    def is_connected(self, a: str, b: str) -> bool:
        return a in self.upstream(b) or a in self.downstream(b)

    def most_upstream(self, datasets: Iterable[str]) -> set[str]:
        """Members of ``datasets`` that no other member is strictly upstream of.

        Used to pick an incident's origin among correlated findings. Members of a cycle
        are not strictly upstream of each other, so all of them are returned.
        """
        candidates = set(datasets)
        result = set()
        for dataset in candidates:
            producers = self.upstream(dataset)
            strictly_upstream = {
                other
                for other in candidates - {dataset}
                if other in producers and dataset not in self.upstream(other)
            }
            if not strictly_upstream:
                result.add(dataset)
        return result


def _walk(start: str, adjacency: Mapping[str, set[str]], max_depth: int | None) -> set[str]:
    visited: set[str] = set()
    queue = deque([(start, 0)])
    while queue:
        node, depth = queue.popleft()
        if max_depth is not None and depth >= max_depth:
            continue
        for neighbour in adjacency.get(node, ()):
            if neighbour not in visited:
                visited.add(neighbour)
                queue.append((neighbour, depth + 1))
    return visited

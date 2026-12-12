import copy
import json
from pathlib import Path

import pytest

from data_ontology_graph.builder import build_snapshot_from_yaml
from data_ontology_graph.model import derivation
from data_ontology_graph.model.dataset import ColumnMetadata
from data_ontology_graph.model.enums import EntityUniverse, MatchExistence, Multiplicity
from data_ontology_graph.model.intermediary import LogicalIdentity
from data_ontology_graph.model.relationship import JoinAnnotation
from data_ontology_graph.model.snapshot import GraphSnapshot, snapshot_version
from data_ontology_graph.store.snapshot_store import CurrentArtifactStore
from testkit import STATED, VALID_EXAMPLE, snapshot_of
from testkit.builders import dataset_node, definition
from testkit.records import first_relationship


def test_snapshot_round_trip(tmp_path: Path) -> None:
    snapshot = snapshot_of(VALID_EXAMPLE)
    canonical = first_relationship(snapshot)
    snapshot.annotations = [
        JoinAnnotation(edge_id=canonical.edge_id, description="customer relationship", tags=["core"])
    ]
    store = CurrentArtifactStore(tmp_path / "current")
    store.publish(snapshot)
    loaded = store.load()

    assert loaded.model_dump(mode="json") == snapshot.model_dump(mode="json")
    assert loaded.entity_link_index.links == snapshot.entity_link_index.links
    assert loaded.hydrated_entity_relationships() == snapshot.hydrated_entity_relationships()
    assert loaded.annotations[0].tags == ["core"]
    assert loaded.nodes[0].qualified_name == "example.main.dataset_a"
    assert loaded.nodes[0].description == "Customer identity source"
    item = loaded.nodes[0].entity_definitions[0]
    assert item.dataset_columns == ["c1", "c2", "c3"]
    assert item.expression == "[c1, xxhash64(c2, c3)] (Spark SQL)"
    assert item.entity_universe == EntityUniverse.PARTIAL
    assert loaded.nodes[0].grain.columns == ["c1", "c2", "c3"]
    derived = first_relationship(loaded)
    assert (derived.endpoint_a.node_id, derived.endpoint_b.node_id) == ("dataset_a", "dataset_b")
    assert derived.model_dump(mode="json") == canonical.model_dump(mode="json")
    assert "expression" not in json.dumps(derived.model_dump(mode="json"))


def test_build_publish_load_and_reporting_do_not_enumerate_pairs(tmp_path, monkeypatch) -> None:
    def unexpected_pair(*args, **kwargs):
        pytest.fail("build, persistence, validation, and reports must not construct pairs")

    monkeypatch.setattr(derivation, "JoinRelationship", unexpected_pair)
    snapshot, report = build_snapshot_from_yaml(VALID_EXAMPLE)
    assert report.entity_definition_count == 2
    assert report.entity_relationship_count == 1
    assert report.entity_link_count == 1
    left, right = snapshot.memberships.by_identity["customer_identity"]
    edge_id = snapshot.memberships.edge_id(left, right)
    snapshot.annotations = [JoinAnnotation(edge_id=edge_id, description="selected pair")]
    store = CurrentArtifactStore(tmp_path / "current")
    store.publish(snapshot)
    loaded = store.load()
    assert loaded.annotations[0].edge_id == edge_id
    assert loaded.memberships.entity_definition_count == 2
    assert set(path.name for path in store.directory.iterdir()) == {
        "nodes.json", "annotations.json", "entity_relationships.json"
    }


def test_load_builds_membership_index_exactly_once(tmp_path, monkeypatch) -> None:
    snapshot = snapshot_of(STATED)
    store = CurrentArtifactStore(tmp_path / "current")
    store.publish(snapshot)

    calls = 0
    original_init = derivation.MembershipIndex.__init__

    def counted_init(self, *args, **kwargs):
        nonlocal calls
        calls += 1
        return original_init(self, *args, **kwargs)

    monkeypatch.setattr(derivation.MembershipIndex, "__init__", counted_init)
    loaded = store.load()
    assert calls == 1
    assert loaded.entity_link_index.link_count == 7


def test_sparse_annotations_require_a_resolvable_unique_pair() -> None:
    snapshot = snapshot_of(VALID_EXAMPLE)
    edge_id = first_relationship(snapshot).edge_id
    for annotations, message in [
        ([{"edge_id": "missing"}], "unknown edge"),
        ([{"edge_id": edge_id}, {"edge_id": edge_id}], "annotation edge_id values must be unique"),
    ]:
        with pytest.raises(ValueError, match=message):
            type(snapshot).model_validate({**snapshot.model_dump(), "annotations": annotations})


def test_normalized_entity_links_round_trip_and_rebuild_indexes(tmp_path) -> None:
    snapshot = snapshot_of(STATED)
    store = CurrentArtifactStore(tmp_path / "current")
    store.publish(snapshot)

    # Verify normalized persistence format on disk (no duplicated entities table).
    raw = json.loads((store.directory / "entity_relationships.json").read_text(encoding="utf-8"))
    assert set(raw) == {"version", "links"}
    assert raw["version"] == snapshot.version
    assert len(raw["links"]) == 7
    pivoted = [row for row in raw["links"] if "pivots" in row]
    assert len(pivoted) == 3
    assert all("node_id" not in row for row in pivoted)

    loaded = store.load()
    assert loaded.entity_link_index.links == snapshot.entity_link_index.links
    assert loaded.hydrated_entity_relationships() == snapshot.hydrated_entity_relationships()
    index = loaded.entity_link_index
    assert index.pair_count == 6
    assert index.link_count == 7
    hashed_id = index.entity_id_of("hashed_id_identity")
    click_id = index.entity_id_of("click_identity")
    conv_id = index.entity_id_of("conversion_identity")
    emp_id = index.entity_id_of("employee_identity")
    assert index.related_entity_ids(hashed_id) == (click_id, conv_id)
    assert index.related_entity_ids(emp_id) == (emp_id,)

    day_id = index.entity_id_of("calendar_day_identity")
    order_id = index.entity_id_of("order_identity")
    assert index.links_for_pair(day_id, order_id) == (1, 2)
    ship_from_order = index.readings_from(2, order_id)[0]
    assert ship_from_order.relation == "is shipped on"
    assert ship_from_order.condition == "the order has shipped"
    assert ship_from_order.reversed_relation is False
    assert ship_from_order.multiplicity == Multiplicity.MANY_TO_ONE
    assert ship_from_order.match_existence == MatchExistence.ALWAYS

    click_imp_links = index.links_for_pair(click_id, index.entity_id_of("impression_identity"))
    assert len(click_imp_links) == 1
    assert index.pivot_ordinals(click_imp_links[0]) == ((1, 2),)


def test_self_pair_pivot_order_survives_publish_and_load(tmp_path) -> None:
    snapshot = GraphSnapshot(
        version=snapshot_version(),
        logical_identities=[LogicalIdentity(identity_id="employee", name="Employee")],
        nodes=[
            dataset_node(
                "employee",
                [
                    definition(["manager_id"], identity_id="employee", unique=False, total=False, conforms=True),
                    definition(["emp_id"], identity_id="employee", unique=True, total=True, conforms=True),
                ],
                columns=[ColumnMetadata(name="manager_id"), ColumnMetadata(name="emp_id")],
            )
        ],
        entity_relationships=[
            {
                "endpoints": ["employee", "employee"],
                "links": [
                    {
                        "relation": "reports to",
                        "labels": ["reporting employee", "manager"],
                        "multiplicity": "many:1",
                        "match_existence": ["optional", "optional"],
                        "pivots": [
                            {"node_id": "dataset:employee", "definitions": [["emp_id"], ["manager_id"]]}
                        ],
                    }
                ],
            }
        ],
    )
    # D1 = manager_id, D2 = emp_id -> pivot must preserve ordered pair (2, 1) (not swapped to (1, 2)).
    assert snapshot.entity_link_index.pivot_ordinals(1) == ((2, 1),)

    store = CurrentArtifactStore(tmp_path / "current")
    store.publish(snapshot)
    loaded = store.load()
    assert loaded.entity_link_index.pivot_ordinals(1) == ((2, 1),)
    hydrated = loaded.hydrated_entity_relationships()
    assert hydrated[0].links[0].pivots[0].definitions == (["emp_id"], ["manager_id"])


def test_artifact_without_cross_entity_relationship_file_has_none(tmp_path) -> None:
    snapshot = snapshot_of(STATED)
    store = CurrentArtifactStore(tmp_path / "current")
    store.publish(snapshot)
    (store.directory / "entity_relationships.json").unlink()
    loaded = store.load()
    assert loaded.hydrated_entity_relationships() == []
    assert loaded.entity_link_index.link_count == 0
    assert loaded.entity_link_index.pair_count == 0
    assert loaded.entity_link_index.entity_count == len(snapshot.logical_identities)


def test_cross_entity_relationship_file_must_match_the_snapshot_version(tmp_path) -> None:
    snapshot = snapshot_of(STATED)
    store = CurrentArtifactStore(tmp_path / "current")
    store.publish(snapshot)
    path = store.directory / "entity_relationships.json"
    document = json.loads(path.read_text(encoding="utf-8"))
    document["version"] = "2000-01-01T00:00:00Z"
    path.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(ValueError, match="entity_relationships.json version does not match"):
        store.load()


@pytest.mark.parametrize(
    ("mutate", "expected"),
    [
        (lambda d: d.pop("links"), "must contain a 'links' list"),
        (lambda d: d.__setitem__("links", "not-a-list"), "must contain a 'links' list"),
        (lambda d: d["links"][0].__setitem__("endpoint_a", -1), "out of range"),
        (lambda d: d["links"][0].__setitem__("endpoint_b", 999), "out of range"),
        (lambda d: d["links"][0].__setitem__("endpoint_a", True), "must be an integer"),
        (lambda d: d["links"][0].update({"endpoint_a": 8, "endpoint_b": 1}), "ascending order"),
        (lambda d: d["links"][0].__setitem__("multiplicity", "bogus"), "multiplicity is invalid"),
        (lambda d: d["links"][0].__setitem__("match_existence", ["always"]), "two valid values"),
        (lambda d: d["links"][6].__setitem__("reverse", True), "reverse is not allowed on self pair"),
        (lambda d: d["links"][6].__setitem__("reverse", False), "reverse is not allowed on self pair"),
        (lambda d: d["links"][6].pop("labels"), "self pair requires labels"),
        (lambda d: d["links"][6].__setitem__("labels", ["a  b", "a b"]), "labels must be distinct"),
        (lambda d: d["links"][3].__setitem__("pivots", [[1, 9999]]), "ordinal out of range"),
        (lambda d: d["links"][3].__setitem__("pivots", [[1, 4]]), "different datasets"),
        (lambda d: d["links"][3].__setitem__("pivots", [[2, 1]]), "do not match link endpoints"),
        (lambda d: d["links"][3].__setitem__("pivots", [[1, 2], [1, 2]]), "duplicate pivot"),
        (lambda d: d["links"][6].__setitem__("pivots", [[1, 1]]), "self pair definitions must differ"),
        (lambda d: d["links"].insert(1, copy.deepcopy(d["links"][0])), "duplicate entity link"),
        (lambda d: d["links"].append({**copy.deepcopy(d["links"][0]), "relation": "is cancelled on"}), "must be contiguous"),
    ],
)
def test_corrupted_normalized_entity_relationships_always_raises_value_error(
    tmp_path: Path, mutate, expected: str
) -> None:
    snapshot = snapshot_of(STATED)
    store = CurrentArtifactStore(tmp_path / "current")
    store.publish(snapshot)
    path = store.directory / "entity_relationships.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    mutate(doc)
    path.write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(ValueError, match=expected):
        store.load()

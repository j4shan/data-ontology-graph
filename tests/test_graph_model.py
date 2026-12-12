import pytest
from pydantic import ValidationError

from data_ontology_graph.model.dataset import (
    MAX_COLUMNS_PER_NODE,
    ColumnMetadata,
    DatasetGrain,
    DatasetNode,
    EntityDefinition,
    validate_node_invariants,
)
from data_ontology_graph.model.entity_relationship import (
    EntityLink,
    EntityRelationship,
    NormalizedEntityLink,
)
from data_ontology_graph.model.enums import (
    EntityUniverse,
    MatchExistence,
    Multiplicity,
)
from data_ontology_graph.model.intermediary import LogicalIdentity
from data_ontology_graph.model.relationship import (
    JoinEndpoint,
    JoinRelationship,
    RelationshipDirection,
)
from data_ontology_graph.model.snapshot import GraphSnapshot, snapshot_version
from testkit.builders import dataset_node, definition


def _node(name: str, *, universe: EntityUniverse = EntityUniverse.PARTIAL) -> DatasetNode:
    """A dataset whose single customer definition is also its grain."""
    return dataset_node(
        name,
        [definition(identity_id="customer", universe=universe, unique=True, conforms=True)],
        grain=DatasetGrain(columns=["id"]),
    )


def test_duplicate_column_names_are_rejected() -> None:
    payload = _node("customer").model_dump(mode="python")
    payload["columns"].append({"name": "id"})
    with pytest.raises(ValidationError, match="column names within a dataset must be unique"):
        DatasetNode.model_validate(payload)


def test_blank_node_id_and_column_name_are_rejected() -> None:
    payload = _node("customer").model_dump(mode="python")
    with pytest.raises(ValidationError):
        DatasetNode.model_validate({**payload, "node_id": "   "})
    with pytest.raises(ValidationError):
        ColumnMetadata.model_validate({"name": "   "})


def test_entity_definition_columns_must_exist_and_are_unordered_sets() -> None:
    payload = _node("customer").model_dump(mode="python")
    payload["entity_definitions"][0]["dataset_columns"] = ["missing"]
    with pytest.raises(ValidationError, match="uses missing columns"):
        DatasetNode.model_validate(payload)

    # Unordered columns are accepted; duplicate definitions with reordered columns are rejected.
    node = dataset_node(
        "composite",
        [definition(["b", "a"], identity_id="pair")],
        columns=[ColumnMetadata(name="a"), ColumnMetadata(name="b")],
    )
    assert node.definition_column_positions(0) == (0, 1)

    with pytest.raises(ValidationError, match="unique by identity_id and dataset_columns"):
        dataset_node(
            "composite_dup",
            [definition(["a", "b"], identity_id="pair"), definition(["b", "a"], identity_id="pair")],
            columns=[ColumnMetadata(name="a"), ColumnMetadata(name="b")],
        )


def test_grain_is_row_key_column_set_and_derives_boundary_entities() -> None:
    node = dataset_node(
        "apple_basket_hist",
        [
            definition(["apple_id"], identity_id="apple", unique=False, conforms=True),
            definition(["apple_id"], identity_id="fruit", unique=False, conforms=True),
            definition(["basket_id"], identity_id="basket", unique=False, conforms=True),
            definition(["apple_id", "basket_id"], identity_id="placement", unique=False, conforms=True),
        ],
        columns=[
            ColumnMetadata(name="valid_from", description="Start of version."),
            ColumnMetadata(name="apple_id", description="Apple identifier."),
            ColumnMetadata(name="basket_id", description="Basket identifier."),
        ],
        grain=DatasetGrain(columns=["apple_id", "valid_from"], description="One row per apple per version."),
    )
    # Column positions follow YAML order: valid_from=0, apple_id=1, basket_id=2.
    assert node.column_position("valid_from") == 0
    assert node.column_position("apple_id") == 1
    assert node.column_position("basket_id") == 2
    # Grain and definition column sets are stored as interned sorted tuples of positions.
    assert node.grain_column_positions() == (0, 1)
    assert node.definition_column_positions(0) == (1,)
    assert node.definition_column_positions(0) is node.definition_column_positions(1)
    assert node.definition_column_positions(3) == (1, 2)
    # Both entities sharing [apple_id] belong to the grain; basket and placement do not.
    assert [d.identity_id for d in node.grain_entity_definitions()] == ["apple", "fruit"]


def test_max_columns_per_node_boundary_enforced() -> None:
    cols = [ColumnMetadata(name=f"c{i}") for i in range(MAX_COLUMNS_PER_NODE + 1)]
    with pytest.raises(ValueError, match=f"at most {MAX_COLUMNS_PER_NODE} columns"):
        validate_node_invariants(cols, [], "unknown")


def test_grain_rejects_missing_duplicate_or_empty_columns() -> None:
    payload = _node("customer").model_dump(mode="python")
    payload["grain"] = {"columns": ["missing"]}
    with pytest.raises(ValidationError, match="grain uses missing columns"):
        DatasetNode.model_validate(payload)

    payload["grain"] = {"columns": ["id", "id"]}
    with pytest.raises(ValidationError, match="must not contain duplicate"):
        DatasetNode.model_validate(payload)

    payload["grain"] = {"columns": []}
    with pytest.raises(ValidationError):
        DatasetNode.model_validate(payload)


def test_removed_dataset_column_and_definition_fields_are_rejected() -> None:
    payload = _node("customer").model_dump(mode="python")
    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        DatasetNode.model_validate({**payload, "descriptor": {"qualified_name": "x"}})
    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        ColumnMetadata.model_validate({"name": "id", "value_description": "x"})
    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        ColumnMetadata.model_validate({"name": "id", "synonyms": ["x"]})
    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        EntityDefinition.model_validate({
            "identity_id": "customer", "dataset_columns": ["id"],
            "entity_universe": "partial", "unique": True, "total": True, "conforms": True,
            "entity_expression": ["id"],
        })


def test_entity_definition_expression_and_role_description() -> None:
    cols = [
        ColumnMetadata(name="order_date", description="Date the order was placed."),
        ColumnMetadata(name="ship_date", description=""),
    ]
    bare = definition(["order_date"], identity_id="day")
    assert bare.expression is None
    assert bare.role_description(cols) == "Date the order was placed."

    explicit = EntityDefinition(
        identity_id="day",
        dataset_columns=["order_date"],
        expression="date_trunc('day', order_ts); order date",
        entity_universe=EntityUniverse.PARTIAL,
        unique=False,
        total=True,
        conforms=True,
    )
    assert explicit.role_description(cols) == "date_trunc('day', order_ts); order date"

    composite = definition(["order_date", "ship_date"], identity_id="day_pair")
    assert composite.role_description(cols) is None

    empty_col = definition(["ship_date"], identity_id="day")
    assert empty_col.role_description(cols) is None

    with pytest.raises(ValidationError):
        EntityDefinition(
            identity_id="day",
            dataset_columns=["order_date"],
            expression="   ",
            entity_universe=EntityUniverse.PARTIAL,
            unique=False,
            total=True,
            conforms=True,
        )


def test_entity_universe_is_scoped_to_each_definition() -> None:
    subset = _node("events", universe=EntityUniverse.PARTIAL)
    universe = _node("customers", universe=EntityUniverse.COMPLETE)
    unassessed = _node("orders", universe=EntityUniverse.UNKNOWN)
    assert subset.entity_definitions[0].entity_universe == EntityUniverse.PARTIAL
    assert universe.entity_definitions[0].entity_universe == EntityUniverse.COMPLETE
    assert unassessed.entity_definitions[0].unknown_fields() == ["entity_universe"]
    assert subset.entity_definitions[0].unknown_fields() == []


def test_grain_is_required_and_may_be_explicitly_unknown() -> None:
    payload = _node("customer").model_dump(mode="python")
    payload.pop("grain")
    with pytest.raises(ValidationError, match="grain"):
        DatasetNode.model_validate(payload)

    payload["grain"] = "unknown"
    node = DatasetNode.model_validate(payload)
    assert node.unknown_fields() == ["grain"]
    assert node.grain_column_positions() is None
    assert node.grain_entity_definitions() == []
    assert node.model_dump(mode="json")["grain"] == "unknown"


def test_descriptive_text_is_free_text_including_unknown_placeholders() -> None:
    column = ColumnMetadata(name="code", description=" Unknown ")
    assert column.description == " Unknown "
    assert not hasattr(column, "unknown_fields")


def test_unknown_fields_cover_typed_claims_only() -> None:
    item = EntityDefinition(
        identity_id="customer",
        dataset_columns=["id"],
        entity_universe=EntityUniverse.UNKNOWN,
        unique="unknown",
        total=False,
        conforms="unknown",
    )
    assert item.unknown_fields() == ["conforms", "entity_universe", "unique"]
    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        ColumnMetadata.model_validate({"name": "code", "notes": "unresolved"})


def test_canonical_edge_order_swaps_directions_and_relative_unknowns() -> None:
    later = JoinEndpoint(node_id="dataset:z", identity_id="customer", dataset_columns=["id"])
    earlier = JoinEndpoint(node_id="dataset:a", identity_id="customer", dataset_columns=["id"])
    relationship = JoinRelationship(
        edge_id="D1-D2",
        endpoint_a=later,
        endpoint_b=earlier,
        a_to_b=RelationshipDirection(
            multiplicity=Multiplicity.MANY_TO_ONE,
            match_existence=MatchExistence.UNKNOWN,
        ),
        b_to_a=RelationshipDirection(
            multiplicity=Multiplicity.ONE_TO_MANY,
            match_existence=MatchExistence.OPTIONAL,
        ),
    )

    assert relationship.endpoint_a.node_id == "dataset:a"
    assert relationship.unknown_fields() == ["b_to_a.match_existence"]
    assert relationship.unknown_fields_from("dataset:z") == ["direction.match_existence"]
    assert relationship.unknown_fields_from("dataset:a") == [
        "reverse_direction.match_existence"
    ]


def test_column_ids_follow_node_id_order_then_yaml_column_order() -> None:
    node_b = dataset_node(
        "b",
        [definition(["z_col"], identity_id="customer")],
        columns=[ColumnMetadata(name="z_col"), ColumnMetadata(name="a_col")],
    )
    node_a = dataset_node(
        "a",
        [definition(["second"], identity_id="customer")],
        columns=[ColumnMetadata(name="second"), ColumnMetadata(name="first")],
    )
    snapshot = GraphSnapshot(
        version=snapshot_version(),
        logical_identities=[LogicalIdentity(identity_id="customer", name="Customer")],
        nodes=[node_b, node_a],
    )
    assert snapshot.column_base_ordinal("dataset:a") == 1
    assert snapshot.column_id("dataset:a", "second") == "C1"
    assert snapshot.column_id("dataset:a", "first") == "C2"
    assert snapshot.column_id_by_position("dataset:a", 1) == "C2"

    assert snapshot.column_base_ordinal("dataset:b") == 3
    assert snapshot.column_id("dataset:b", "z_col") == "C3"
    assert snapshot.column_id("dataset:b", "a_col") == "C4"


def _link(
    relation: str = "relates to",
    *,
    reverse: bool | None = None,
    condition: str | None = None,
    multiplicity: str = "many:1",
    match_existence: tuple[str, str] = ("always", "optional"),
    labels: tuple[str, str] | None = None,
    pivots: list[dict] | None = None,
) -> dict:
    item: dict = {
        "relation": relation,
        "multiplicity": multiplicity,
        "match_existence": list(match_existence),
    }
    if reverse is not None:
        item["reverse"] = reverse
    if condition is not None:
        item["condition"] = condition
    if labels is not None:
        item["labels"] = list(labels)
    if pivots is not None:
        item["pivots"] = pivots
    return item


def _stated_snapshot(relationships: list[dict], *, nodes: list[DatasetNode] | None = None) -> GraphSnapshot:
    return GraphSnapshot(
        version=snapshot_version(),
        logical_identities=[
            LogicalIdentity(identity_id="order", name="Order"),
            LogicalIdentity(identity_id="calendar_day", name="Calendar day"),
            LogicalIdentity(identity_id="employee", name="Employee"),
        ],
        nodes=nodes or [
            dataset_node(
                "fact_order",
                [
                    definition(["order_id"], identity_id="order", unique=True, conforms=True),
                    definition(["order_date"], identity_id="calendar_day", unique=False, conforms=True),
                    definition(["ship_date"], identity_id="calendar_day", unique=False, total=False, conforms=True),
                ],
                columns=[
                    ColumnMetadata(name="order_id"),
                    ColumnMetadata(name="order_date"),
                    ColumnMetadata(name="ship_date"),
                ],
            ),
            dataset_node(
                "employee",
                [
                    definition(["emp_id"], identity_id="employee", unique=True, conforms=True),
                    definition(["manager_id"], identity_id="employee", unique=False, total=False, conforms=True),
                ],
                columns=[ColumnMetadata(name="emp_id"), ColumnMetadata(name="manager_id")],
            ),
        ],
        entity_relationships=relationships,
    )


def test_normalized_entity_link_index_document_order_readings_and_pivots() -> None:
    snapshot = _stated_snapshot([
        {
            "endpoints": ["employee", "employee"],
            "links": [
                _link(
                    "reports to",
                    labels=("reporting employee", "manager"),
                    multiplicity="many:1",
                    match_existence=("unknown", "optional"),
                    pivots=[{"node_id": "dataset:employee", "definitions": [["emp_id"], ["manager_id"]]}],
                )
            ],
        },
        {
            "endpoints": ["calendar_day", "order"],
            "links": [
                _link(
                    "is placed on",
                    reverse=True,
                    labels=("order day", "placed order"),
                    multiplicity="many:1",
                    match_existence=("always", "optional"),
                    pivots=[{"node_id": "dataset:fact_order", "definitions": [["order_date"], ["order_id"]]}],
                ),
                _link(
                    "is shipped on",
                    reverse=True,
                    condition="the order has shipped",
                    multiplicity="many:1",
                    match_existence=("always", "optional"),
                    pivots=[{"node_id": "dataset:fact_order", "definitions": [["ship_date"], ["order_id"]]}],
                ),
            ],
        },
    ])
    # Single source of truth: GraphSnapshot retains no duplicate authored entity_relationships list.
    assert not hasattr(snapshot, "entity_relationships")
    index = snapshot.entity_link_index
    assert isinstance(index.link(1), NormalizedEntityLink)
    assert index.identity_to_entity_id == {"calendar_day": 1, "employee": 2, "order": 3}
    assert index.entity_count == 3
    assert index.pair_count == 2
    assert index.link_count == 3

    # Links numbered L1..L3 in YAML document order.
    assert index.link_id(1) == "L1"
    assert index.link_id(2) == "L2"
    assert index.link_id(3) == "L3"
    assert index.ordinal_of_link_id("L2") == 2

    emp_id = index.entity_id_of("employee")
    day_id = index.entity_id_of("calendar_day")
    order_id = index.entity_id_of("order")

    # Single nested adjacency map serves pair, entity, and sorted partner lookups.
    assert index.link_range_for_pair(order_id, day_id) == (2, 4)
    assert index.links_for_pair(order_id, day_id) == (2, 3)
    assert index.links_for_pair(day_id, order_id) == (2, 3)
    assert index.links_for_pair(emp_id, emp_id) == (1,)
    assert index.links_for_entity(emp_id) == (1,)
    assert index.links_for_entity(day_id) == (2, 3)
    assert index.related_entity_ids(day_id) == (order_id,)
    assert index.related_entity_ids(emp_id) == (emp_id,)

    # Self-pair dual readings.
    emp_fwd, emp_rev = index.readings_from(1, emp_id)
    assert emp_fwd.entity_link_id == "L1"
    assert emp_fwd.reading == "forward"
    assert emp_fwd.reversed_relation is False
    assert emp_fwd.multiplicity == Multiplicity.MANY_TO_ONE
    assert (emp_fwd.match_existence, emp_fwd.reverse_match_existence) == (
        MatchExistence.UNKNOWN, MatchExistence.OPTIONAL,
    )
    assert (emp_fwd.from_label, emp_fwd.to_label) == ("reporting employee", "manager")
    assert emp_fwd.unknown_fields() == ["match_existence"]

    assert emp_rev.reading == "reverse"
    assert emp_rev.reversed_relation is True
    assert emp_rev.multiplicity == Multiplicity.ONE_TO_MANY
    assert (emp_rev.match_existence, emp_rev.reverse_match_existence) == (
        MatchExistence.OPTIONAL, MatchExistence.UNKNOWN,
    )
    assert (emp_rev.from_label, emp_rev.to_label) == ("manager", "reporting employee")
    assert emp_rev.unknown_fields() == ["reverse_match_existence"]

    # Non-self readings (reversed link + optional labels).
    [place_from_order] = index.readings_from(2, order_id)
    assert (place_from_order.from_label, place_from_order.to_label) == ("placed order", "order day")

    [ship_from_day] = index.readings_from(3, day_id)
    assert ship_from_day.reading == "forward"
    assert ship_from_day.reversed_relation is True
    assert ship_from_day.relation == "is shipped on"
    assert ship_from_day.condition == "the order has shipped"
    assert ship_from_day.multiplicity == Multiplicity.ONE_TO_MANY
    assert (ship_from_day.match_existence, ship_from_day.reverse_match_existence) == (
        MatchExistence.OPTIONAL, MatchExistence.ALWAYS,
    )

    [ship_from_order] = index.readings_from(3, order_id)
    assert ship_from_order.reading == "reverse"
    assert ship_from_order.reversed_relation is False
    assert ship_from_order.multiplicity == Multiplicity.MANY_TO_ONE
    assert (ship_from_order.match_existence, ship_from_order.reverse_match_existence) == (
        MatchExistence.ALWAYS, MatchExistence.OPTIONAL,
    )

    # Invalid reading / non-endpoint entity_id errors.
    with pytest.raises(ValueError, match="not an endpoint"):
        index.readings_from(1, day_id)
    with pytest.raises(ValueError, match="not an endpoint"):
        index.readings_from(2, emp_id)
    with pytest.raises(ValueError, match="invalid reading direction"):
        index.reading(1, "sideways")  # type: ignore[arg-type]

    # Pivots are pairs of definition ordinals in endpoint order.
    assert index.pivot_ordinals(1) == ((1, 2),)
    assert index.pivot_ordinals(2) == ((4, 3),)
    assert index.pivot_ordinals(3) == ((5, 3),)


def test_all_duplicate_link_groups_in_pair_are_reported_together() -> None:
    with pytest.raises(ValidationError) as exc_info:
        EntityRelationship.model_validate({
            "endpoints": ["calendar_day", "order"],
            "links": [
                _link("is placed on", reverse=True),
                _link("is  placed  on", reverse=True),
                _link("is shipped on", reverse=True, condition="shipped"),
                _link(" is shipped on ", reverse=True, condition=" shipped "),
            ],
        })
    messages = [err["msg"] for err in exc_info.value.errors()]
    assert len(messages) == 2
    assert any("relation='is placed on', reverse=true, condition=<none>" in m and "links[0], links[1]" in m for m in messages)
    assert any("relation='is shipped on', reverse=true, condition='shipped'" in m and "links[2], links[3]" in m for m in messages)


def test_self_pair_links_differing_only_by_labels_are_duplicates() -> None:
    with pytest.raises(ValidationError, match="duplicate entity link"):
        EntityRelationship.model_validate({
            "endpoints": ["employee", "employee"],
            "links": [
                _link("reports to", labels=("direct report", "manager")),
                _link("reports to", labels=("subordinate", "supervisor")),
            ],
        })


@pytest.mark.parametrize(
    ("relationships", "message"),
    [
        ([{"endpoints": ["calendar_day", "missing"], "links": [_link()]}], "unknown logical entities"),
        ([{"endpoints": ["calendar_day", "order"], "links": [_link()]}] * 2, "listed more than once"),
        ([{"endpoints": ["order", "calendar_day"], "links": [_link()]}], "ascending lexical order"),
        (
            [{"endpoints": ["employee", "employee"], "links": [_link(reverse=True, labels=("a", "b"))]}],
            "reverse is not allowed on self pair",
        ),
        (
            [{"endpoints": ["employee", "employee"], "links": [_link(reverse=False, labels=("a", "b"))]}],
            "reverse is not allowed on self pair",
        ),
        (
            [{"endpoints": ["employee", "employee"], "links": [_link()]}],
            "requires two distinct non-blank labels",
        ),
        (
            [{"endpoints": ["employee", "employee"], "links": [_link(labels=("team  lead", "team lead"))]}],
            "labels must be distinct",
        ),
        (
            [{"endpoints": ["calendar_day", "order"], "links": [_link(labels=(" ", "order"))]}],
            "pattern",
        ),
        (
            [{"endpoints": ["calendar_day", "order"], "links": [{**_link(), "labels": ["only_one"]}]}],
            "Field required",
        ),
        (
            [{"endpoints": ["calendar_day", "order"], "links": [{**_link(), "labels": ["a", "b", "c"]}]}],
            "at most 2 items",
        ),
        (
            [{
                "endpoints": ["calendar_day", "order"],
                "links": [
                    _link("is  placed on", reverse=True),
                    _link("  is placed   on ", reverse=True),
                ],
            }],
            r"duplicate entity link.*links\[0\], links\[1\]",
        ),
        (
            [{
                "endpoints": ["calendar_day", "order"],
                "links": [_link(pivots=[{"node_id": "missing_ds", "definitions": [["a"], ["b"]]}])],
            }],
            "unknown dataset",
        ),
        (
            [{
                "endpoints": ["calendar_day", "order"],
                "links": [_link(pivots=[{"node_id": "dataset:fact_order", "definitions": [["wrong"], ["order_id"]]}])],
            }],
            "has no entity definition",
        ),
        (
            [{
                "endpoints": ["employee", "employee"],
                "links": [_link(
                    labels=("a", "b"),
                    pivots=[{"node_id": "dataset:employee", "definitions": [["emp_id"], ["emp_id"]]}],
                )],
            }],
            "self pair pivot definitions.*must differ",
        ),
    ],
)
def test_snapshot_rejects_invalid_cross_entity_relationships(relationships, message) -> None:
    with pytest.raises(ValidationError, match=message):
        _stated_snapshot(relationships)


def test_build_preserves_authored_claims_without_filling_grain_implications() -> None:
    node = dataset_node(
        "current_apples",
        [definition(["apple_id"], identity_id="apple", unique=False, total="unknown", conforms="unknown")],
        columns=[ColumnMetadata(name="apple_id")],
        grain=DatasetGrain(columns=["apple_id"]),
    )
    assert node.entity_definitions[0].unique is False
    assert node.entity_definitions[0].total.value == "unknown"


def test_authored_entity_link_id_is_rejected() -> None:
    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        EntityLink.model_validate({
            "entity_link_id": "L1",
            "relation": "places",
            "multiplicity": "1:many",
            "match_existence": ["optional", "always"],
        })


def test_blank_logical_identity_name_is_rejected() -> None:
    with pytest.raises(ValidationError, match="pattern"):
        LogicalIdentity(identity_id="customer", name="   ")

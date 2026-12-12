import json
import os
import shutil
import tempfile
import uuid
from pathlib import Path

from data_ontology_graph.model.dataset import DatasetNode
from data_ontology_graph.model.intermediary import LogicalIdentity
from data_ontology_graph.model.relationship import JoinAnnotation
from data_ontology_graph.model.snapshot import GraphSnapshot


class SnapshotStore:
    def __init__(self, root: Path) -> None:
        self.root = Path(root)

    def load(self, directory: Path) -> GraphSnapshot:
        nodes_doc = json.loads((directory / "nodes.json").read_text(encoding="utf-8"))
        logical_identities = [
            LogicalIdentity.model_validate(item)
            for item in nodes_doc.get("logical_identities", [])
        ]
        nodes = [DatasetNode.model_validate(item) for item in nodes_doc["nodes"]]

        annotations_path = directory / "annotations.json"
        annotations = []
        if annotations_path.exists():
            annotations_doc = json.loads(annotations_path.read_text(encoding="utf-8"))
            _require_same_envelope(nodes_doc, annotations_doc, "annotations.json")
            annotations = [
                JoinAnnotation.model_validate(item) for item in annotations_doc["annotations"]
            ]

        relationships_path = directory / "entity_relationships.json"
        relationships_doc = None
        if relationships_path.exists():
            relationships_doc = json.loads(relationships_path.read_text(encoding="utf-8"))
            _require_same_envelope(nodes_doc, relationships_doc, "entity_relationships.json")

        return GraphSnapshot.from_serialized_parts(
            version=nodes_doc["version"],
            logical_identities=logical_identities,
            nodes=nodes,
            annotations=annotations,
            relationships_doc=relationships_doc,
        )


ARTIFACT_FILES = frozenset({"nodes.json", "annotations.json", "entity_relationships.json"})
"""File names a current artifact holds."""


class CurrentArtifactStore:
    """Publish one complete current artifact without retaining prior releases."""

    def __init__(self, directory: Path) -> None:
        self.directory = Path(directory)
        self.warnings: list[str] = []
        """Warnings from the last publication, such as unrelated files it replaced."""

    def load(self) -> GraphSnapshot:
        return SnapshotStore(self.directory.parent).load(self.directory)

    def publish(self, snapshot: GraphSnapshot) -> Path:
        target = self.directory
        parent = target.parent
        parent.mkdir(parents=True, exist_ok=True)
        if target.exists() and not target.is_dir():
            raise RuntimeError(f"current artifact path is not a directory: {target}")
        self.warnings = []
        if target.exists():
            existing_names = {path.name for path in target.iterdir()}
            if not (existing_names & ARTIFACT_FILES):
                raise RuntimeError(
                    f"refusing to replace a directory that is not a loadable artifact: {target}"
                )
            unrelated = sorted(existing_names - ARTIFACT_FILES)
            if unrelated:
                self.warnings.append(
                    f"{target}: replacing the artifact also removes files that are not artifact files: "
                    + ", ".join(unrelated)
                )

        staging = Path(tempfile.mkdtemp(prefix=f".{target.name}.candidate-", dir=parent))
        backup = parent / f".{target.name}.previous-{uuid.uuid4().hex}"
        moved_current = False
        try:
            _write_snapshot_directory(staging, snapshot)
            SnapshotStore(parent).load(staging)
            if target.exists():
                os.replace(target, backup)
                moved_current = True
            try:
                os.replace(staging, target)
            except Exception:
                if moved_current:
                    os.replace(backup, target)
                    moved_current = False
                raise
        finally:
            if staging.exists():
                shutil.rmtree(staging)

        if moved_current:
            shutil.rmtree(backup)
        return target


def _serialize_node(node: DatasetNode) -> dict:
    return node.model_dump(
        mode="json",
        by_alias=True,
        exclude_none=True,
        exclude_defaults=True,
    )


def _write_snapshot_directory(directory: Path, snapshot: GraphSnapshot) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    envelope = {"version": snapshot.version}
    nodes_doc = {
        **envelope,
        "logical_identities": [
            identity.model_dump(mode="json", exclude_defaults=True)
            for identity in snapshot.logical_identities
        ],
        "nodes": [_serialize_node(node) for node in snapshot.nodes],
    }
    annotations_doc = {
        **envelope,
        "annotations": [
            annotation.model_dump(mode="json", exclude_defaults=True)
            for annotation in snapshot.annotations
        ],
    }
    relationships_doc = snapshot.entity_link_index.to_serialized(snapshot.version)
    (directory / "nodes.json").write_text(json.dumps(nodes_doc, indent=2), encoding="utf-8")
    (directory / "annotations.json").write_text(
        json.dumps(annotations_doc, indent=2),
        encoding="utf-8",
    )
    (directory / "entity_relationships.json").write_text(
        json.dumps(relationships_doc, indent=2),
        encoding="utf-8",
    )


def _require_same_envelope(reference: dict, candidate: dict, filename: str) -> None:
    if not isinstance(candidate, dict) or candidate.get("version") != reference.get("version"):
        raise ValueError(f"{filename} version does not match nodes.json")

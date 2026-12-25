#!/usr/bin/env python3
"""Maintain the fake's explicit coverage map for Bitbucket's full Swagger spec."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
CATALOG_PATH = ROOT / "spec/bitbucket-cloud-operations.json"
MANIFEST_PATH = ROOT / "spec/operations.json"
SPEC_URL = "https://api.bitbucket.org/swagger.json"
METHODS = ("get", "post", "put", "patch", "delete")

# This initial list reflects the handlers currently implemented in src/api.rs.
# After the first manifest is generated, the manifest is the source of these labels.
IMPLEMENTED = {
    ("GET", "/2.0/repositories/{workspace}"),
    ("GET", "/2.0/repositories/{workspace}/{repo_slug}"),
    ("GET", "/2.0/repositories/{workspace}/{repo_slug}/pullrequests"),
    ("POST", "/2.0/repositories/{workspace}/{repo_slug}/pullrequests"),
    (
        "GET",
        "/2.0/repositories/{workspace}/{repo_slug}/pullrequests/{pull_request_id}",
    ),
    (
        "PUT",
        "/2.0/repositories/{workspace}/{repo_slug}/pullrequests/{pull_request_id}",
    ),
    (
        "GET",
        "/2.0/repositories/{workspace}/{repo_slug}/pullrequests/{pull_request_id}/statuses",
    ),
    ("GET", "/2.0/repositories/{workspace}/{repo_slug}/src/{commit}/{path}"),
    ("GET", "/2.0/user"),
    ("GET", "/2.0/workspaces/{workspace}/pullrequests/{selected_user}"),
}


def _sort_status(status: str) -> tuple[int, int | str]:
    return (0, int(status)) if status.isdigit() else (1, status)


def operations_from_spec(spec: dict[str, object]) -> list[dict[str, object]]:
    base_path = str(spec.get("basePath", "")).rstrip("/")
    paths = spec.get("paths")
    if not isinstance(paths, dict):
        raise TypeError("Swagger spec must contain a paths object")

    operations: list[dict[str, object]] = []
    for path, path_item in sorted(paths.items()):
        if not isinstance(path_item, dict):
            continue
        for method in METHODS:
            operation = path_item.get(method)
            if not isinstance(operation, dict):
                continue
            operation_path = f"{base_path}/{path.lstrip('/')}"
            responses = operation.get("responses", {})
            if not isinstance(responses, dict):
                responses = {}
            key = (method.upper(), operation_path)
            operations.append({
                "method": key[0],
                "path": key[1],
                "operation_id": operation.get("operationId"),
                "response_statuses": sorted(
                    (str(status) for status in responses), key=_sort_status
                ),
            })
    return operations


def build_catalog(spec_bytes: bytes) -> dict[str, object]:
    spec = json.loads(spec_bytes)
    operations = operations_from_spec(spec)
    return {
        "source": {
            "url": SPEC_URL,
            "sha256": hashlib.sha256(spec_bytes).hexdigest(),
            "version": str(spec.get("swagger", "unknown")),
        },
        "operations": operations,
    }


def build_manifest(
    catalog: dict[str, object], previous: dict[str, object] | None = None
) -> dict[str, object]:
    previous_operations = {
        (item["method"], item["path"]): item
        for item in (previous or {}).get("operations", [])
        if isinstance(item, dict)
    }
    operations = catalog["operations"]
    if not isinstance(operations, list):
        raise TypeError("operation catalog must contain an operations list")
    for operation in operations:
        if not isinstance(operation, dict):
            raise TypeError("each catalog operation must be an object")
        key = (operation["method"], operation["path"])
        old = previous_operations.get(key, {})
        implementation = old.get("implementation")
        if implementation not in {"supported", "unsupported"}:
            implementation = "supported" if key in IMPLEMENTED else "unsupported"
        operation["implementation"] = implementation

    catalog_bytes = json.dumps(
        catalog["operations"], sort_keys=True, separators=(",", ":")
    ).encode()
    source = catalog.get("source")
    if not isinstance(source, dict):
        raise TypeError("operation catalog must contain source metadata")
    return {
        "sources": [{**source, "catalog_sha256": hashlib.sha256(catalog_bytes).hexdigest()}],
        "operations": operations,
    }


def check() -> None:
    catalog = json.loads(CATALOG_PATH.read_text())
    actual = json.loads(MANIFEST_PATH.read_text())
    expected = build_manifest(catalog, actual)
    if actual != expected:
        raise ValueError(
            "spec/operations.json is stale or incomplete; run "
            "python scripts/bitbucket_spec_coverage.py --refresh"
        )
    unsupported = sum(item["implementation"] == "unsupported" for item in actual["operations"])
    print(
        f"Bitbucket Swagger coverage: {len(actual['operations'])} operations "
        f"({len(actual['operations']) - unsupported} supported, {unsupported} return 501)"
    )


def write_catalog(spec_bytes: bytes) -> None:
    catalog = build_catalog(spec_bytes)
    CATALOG_PATH.write_text(json.dumps(catalog, indent=2) + "\n")


def write_manifest() -> None:
    catalog = json.loads(CATALOG_PATH.read_text())
    previous = json.loads(MANIFEST_PATH.read_text()) if MANIFEST_PATH.exists() else None
    manifest = build_manifest(catalog, previous)
    MANIFEST_PATH.write_text(json.dumps(manifest, indent=2) + "\n")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument(
        "--check", action="store_true", help="check the pinned spec and coverage map"
    )
    action.add_argument(
        "--refresh", action="store_true", help="rebuild coverage from the vendored spec"
    )
    action.add_argument(
        "--update-upstream", action="store_true", help="fetch and pin the current upstream spec"
    )
    args = parser.parse_args()

    try:
        if args.check:
            check()
        elif args.refresh:
            write_manifest()
            check()
        else:
            with urlopen(SPEC_URL, timeout=30) as response:
                spec_bytes = response.read()
            write_catalog(spec_bytes)
            write_manifest()
            check()
    except (OSError, TypeError, ValueError) as error:
        print(f"Bitbucket spec coverage check failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

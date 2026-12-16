"""Delete expired, non-release versions from the repository's GHCR package."""
from __future__ import annotations

import json
import os
import re
from datetime import datetime, timedelta, timezone
from urllib.parse import quote
from urllib.request import Request, urlopen
from typing import Any, Iterator

_PROTECTED_VERSION_TAG = re.compile(
    r"^v?\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?$",
    re.IGNORECASE,
)
_PAGE_SIZE = 100


def is_protected_tag(tag: str) -> bool:
    """Return whether a tag must be retained as a release or latest tag."""
    return tag.casefold() == "latest" or _PROTECTED_VERSION_TAG.fullmatch(tag) is not None


def should_delete_version(version: dict[str, Any], cutoff: datetime) -> bool:
    """Select only expired package versions that have no protected tags."""
    created_at = datetime.fromisoformat(version["created_at"].replace("Z", "+00:00"))
    if created_at.tzinfo is None:
        raise ValueError("Package version created_at must include a timezone")
    if created_at >= cutoff:
        return False

    metadata = version.get("metadata") or {}
    container = metadata.get("container") or {}
    tags = container.get("tags") or []
    if not isinstance(tags, list) or not all(isinstance(tag, str) for tag in tags):
        raise ValueError("Package version has invalid container tags metadata")
    return not any(is_protected_tag(tag) for tag in tags)


def _request_json(url: str, token: str, method: str = "GET") -> Any:
    """Call the GitHub Packages REST API and return its JSON response."""
    request = Request(
        url,
        method=method,
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {token}",
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )
    with urlopen(request, timeout=30) as response:
        if method == "DELETE":
            return None
        return json.load(response)


def _list_versions(package_url: str, token: str) -> Iterator[dict[str, Any]]:
    """Yield every package version using the REST API's page-based pagination."""
    page = 1
    while True:
        url = f"{package_url}/versions?per_page={_PAGE_SIZE}&page={page}"
        versions = _request_json(url, token)
        if not isinstance(versions, list):
            raise ValueError("GitHub returned an unexpected package version response")
        for version in versions:
            if not isinstance(version, dict):
                raise ValueError("GitHub returned an invalid package version")
            yield version
        if len(versions) < _PAGE_SIZE:
            return
        page += 1


def cleanup_old_versions(
    repository: str,
    token: str,
    api_url: str,
    retention_days: int,
    dry_run: bool,
) -> tuple[int, int]:
    """Delete old unprotected versions and return the scanned and selected counts."""
    if retention_days < 1:
        raise ValueError("Retention days must be at least one")
    parts = repository.split("/")
    if len(parts) != 2 or not all(parts):
        raise ValueError("Repository must have the form owner/name")
    owner, package_name = parts
    api_url = api_url.rstrip("/")
    owner_path = quote(owner, safe="")
    owner_data = _request_json(f"{api_url}/users/{owner_path}", token)
    owner_type = owner_data.get("type") if isinstance(owner_data, dict) else None
    if owner_type not in {"User", "Organization"}:
        raise ValueError("GitHub returned an unexpected owner type")
    owner_prefix = "orgs" if owner_type == "Organization" else "users"
    package_path = quote(package_name.lower(), safe="")
    package_url = f"{api_url}/{owner_prefix}/{owner_path}/packages/container/{package_path}"
    cutoff = datetime.now(timezone.utc) - timedelta(days=retention_days)
    scanned = 0
    selected = 0

    for version in _list_versions(package_url, token):
        scanned += 1
        if not should_delete_version(version, cutoff):
            continue

        selected += 1
        version_id = version["id"]
        metadata = version.get("metadata") or {}
        container = metadata.get("container") or {}
        tags = container.get("tags") or []
        action = "Would delete" if dry_run else "Deleting"
        print(
            "%s GHCR version %s (created %s, tags: %s)"
            % (action, version_id, version["created_at"], ", ".join(tags) or "untagged")
        )
        if not dry_run:
            _request_json(f"{package_url}/versions/{version_id}", token, method="DELETE")

    print(
        "Scanned %s GHCR versions; %s %s."
        % (scanned, selected, "would be deleted" if dry_run else "deleted")
    )
    return scanned, selected


def main() -> None:
    """Run cleanup using GitHub Actions environment variables."""
    repository = os.environ.get("GITHUB_REPOSITORY", "")
    token = os.environ.get("GH_TOKEN", "")
    if repository.count("/") != 1 or not token:
        raise ValueError("GITHUB_REPOSITORY and GH_TOKEN are required")

    retention_days = int(os.environ.get("RETENTION_DAYS", "120"))
    dry_run = os.environ.get("DRY_RUN", "false").casefold() in {"true", "1", "yes"}
    api_url = os.environ.get("GITHUB_API_URL", "https://api.github.com")
    cleanup_old_versions(repository, token, api_url, retention_days, dry_run)


if __name__ == "__main__":
    main()

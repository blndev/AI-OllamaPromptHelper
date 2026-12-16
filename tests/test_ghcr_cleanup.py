"""Tests for selecting expired GHCR versions while protecting release tags."""
from datetime import datetime, timedelta, timezone
from typing import Any
from unittest.mock import patch

from app.services.ghcr_cleanup import (
    cleanup_old_versions,
    is_protected_tag,
    should_delete_version,
)


def _version(created_at: str, tags: list[str] | None = None) -> dict[str, Any]:
    """Build a GHCR package version fixture."""
    return {
        "created_at": created_at,
        "metadata": {"container": {"tags": tags or []}},
    }


class TestProtectedTags:
    def test_latest_and_semver_tags_are_protected(self):
        assert is_protected_tag("latest")
        assert is_protected_tag("v1.10.0")
        assert is_protected_tag("1.10.0")
        assert is_protected_tag("v1.10.0-rc.1")

    def test_non_version_tags_are_not_protected(self):
        assert not is_protected_tag("main")
        assert not is_protected_tag("sha-123abc")


class TestCleanupSelection:
    def test_old_non_version_and_untagged_versions_are_selected(self):
        cutoff = datetime(2026, 1, 1, tzinfo=timezone.utc)

        assert should_delete_version(_version("2025-12-31T23:59:59Z", ["sha-123"]), cutoff)
        assert should_delete_version(_version("2025-12-31T23:59:59Z"), cutoff)

    def test_release_latest_and_recent_versions_are_kept(self):
        cutoff = datetime(2026, 1, 1, tzinfo=timezone.utc)

        assert not should_delete_version(
            _version("2025-01-01T00:00:00Z", ["sha-123", "v1.10.0"]), cutoff
        )
        assert not should_delete_version(
            _version("2025-01-01T00:00:00Z", ["latest", "main"]), cutoff
        )
        assert not should_delete_version(_version("2026-01-01T00:00:00Z", ["main"]), cutoff)

    @patch("app.services.ghcr_cleanup._request_json")
    def test_dry_run_selects_old_versions_without_deleting(self, request_json):
        created_at = (datetime.now(timezone.utc) - timedelta(days=121)).isoformat()
        request_json.return_value = [
            {"id": 42, **_version(created_at, ["sha-123"])},
            {"id": 43, **_version(created_at, ["v1.2.3"])},
        ]

        scanned, selected = cleanup_old_versions(
            "owner/Example-Image",
            "token",
            "https://api.github.com",
            retention_days=120,
            dry_run=True,
        )

        assert (scanned, selected) == (2, 1)
        assert request_json.call_count == 1
        assert request_json.call_args_list[0].args[1:] == ("token",)

    @patch("app.services.ghcr_cleanup._request_json")
    def test_cleanup_deletes_old_untagged_version_but_not_latest(self, request_json):
        created_at = (datetime.now(timezone.utc) - timedelta(days=121)).isoformat()
        request_json.side_effect = [
            [
                {"id": 42, **_version(created_at, ["sha-123"])},
                {"id": 43, **_version(created_at, ["latest"])},
            ],
            None,
        ]

        scanned, selected = cleanup_old_versions(
            "owner/Example-Image",
            "token",
            "https://api.github.com",
            retention_days=120,
            dry_run=False,
        )

        assert (scanned, selected) == (2, 1)
        assert request_json.call_count == 2
        assert request_json.call_args_list[1].args[0].endswith("/example-image/versions/42")

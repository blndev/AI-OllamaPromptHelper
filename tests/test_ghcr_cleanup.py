"""Tests for selecting expired GHCR versions while protecting release tags."""
import importlib.util
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

spec = importlib.util.spec_from_file_location(
    "ghcr_cleanup", Path(__file__).resolve().parents[1] / ".github" / "scripts" / "ghcr_cleanup.py"
)
assert spec is not None and spec.loader is not None
ghcr_cleanup = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ghcr_cleanup)


def _version(created_at: str, tags: list[str] | None = None) -> dict[str, Any]:
    """Build a GHCR package version fixture."""
    return {
        "created_at": created_at,
        "metadata": {"container": {"tags": tags or []}},
    }


class TestProtectedTags:
    def test_latest_and_semver_tags_are_protected(self):
        assert ghcr_cleanup.is_protected_tag("latest")
        assert ghcr_cleanup.is_protected_tag("v1.10.0")
        assert ghcr_cleanup.is_protected_tag("1.10.0")
        assert ghcr_cleanup.is_protected_tag("v1.10.0-rc.1")

    def test_non_version_tags_are_not_protected(self):
        assert not ghcr_cleanup.is_protected_tag("main")
        assert not ghcr_cleanup.is_protected_tag("sha-123abc")


class TestCleanupSelection:
    def test_old_non_version_and_untagged_versions_are_selected(self):
        cutoff = datetime(2026, 1, 1, tzinfo=timezone.utc)

        assert ghcr_cleanup.should_delete_version(_version("2025-12-31T23:59:59Z", ["sha-123"]), cutoff)
        assert ghcr_cleanup.should_delete_version(_version("2025-12-31T23:59:59Z"), cutoff)

    def test_release_latest_and_recent_versions_are_kept(self):
        cutoff = datetime(2026, 1, 1, tzinfo=timezone.utc)

        assert not ghcr_cleanup.should_delete_version(
            _version("2025-01-01T00:00:00Z", ["sha-123", "v1.10.0"]), cutoff
        )
        assert not ghcr_cleanup.should_delete_version(
            _version("2025-01-01T00:00:00Z", ["latest", "main"]), cutoff
        )
        assert not ghcr_cleanup.should_delete_version(_version("2026-01-01T00:00:00Z", ["main"]), cutoff)

    @patch.object(ghcr_cleanup, "_request_json")
    def test_dry_run_selects_old_versions_without_deleting(self, request_json):
        created_at = (datetime.now(timezone.utc) - timedelta(days=121)).isoformat()
        request_json.side_effect = [
            {"type": "User"},
            [
                {"id": 42, **_version(created_at, ["sha-123"])},
                {"id": 43, **_version(created_at, ["v1.2.3"])},
            ],
        ]

        scanned, selected = ghcr_cleanup.cleanup_old_versions(
            "owner/Example-Image",
            "token",
            "https://api.github.com",
            retention_days=120,
            dry_run=True,
        )

        assert (scanned, selected) == (2, 1)
        assert request_json.call_count == 2
        assert request_json.call_args_list[0].args == ("https://api.github.com/users/owner", "token")
        assert request_json.call_args_list[1].args == (
            "https://api.github.com/users/owner/packages/container/example-image/versions?per_page=100&page=1",
            "token",
        )

    @pytest.mark.parametrize(("owner_type", "owner_prefix"), [("User", "users"), ("Organization", "orgs")])
    @patch.object(ghcr_cleanup, "_request_json")
    def test_cleanup_deletes_old_version_but_not_latest(self, request_json, owner_type, owner_prefix):
        created_at = (datetime.now(timezone.utc) - timedelta(days=121)).isoformat()
        request_json.side_effect = [
            {"type": owner_type},
            [
                {"id": 42, **_version(created_at, ["sha-123"])},
                {"id": 43, **_version(created_at, ["latest"])},
            ],
            None,
        ]

        scanned, selected = ghcr_cleanup.cleanup_old_versions(
            "owner/Example-Image",
            "token",
            "https://api.github.com",
            retention_days=120,
            dry_run=False,
        )

        assert (scanned, selected) == (2, 1)
        assert request_json.call_count == 3
        assert request_json.call_args_list[1].args[0] == (
            f"https://api.github.com/{owner_prefix}/owner/packages/container/"
            "example-image/versions?per_page=100&page=1"
        )
        assert request_json.call_args_list[2].args == (
            f"https://api.github.com/{owner_prefix}/owner/packages/container/example-image/versions/42",
            "token",
        )
        assert request_json.call_args_list[2].kwargs == {"method": "DELETE"}

    @patch.object(ghcr_cleanup, "_request_json")
    def test_unrecognized_owner_type_fails_before_listing_or_deleting(self, request_json):
        request_json.return_value = {"type": "Unexpected"}

        with pytest.raises(ValueError, match="owner type"):
            ghcr_cleanup.cleanup_old_versions("owner/example", "token", "https://api.github.com", 120, False)

        assert request_json.call_count == 1

# Copyright © 2027 Mattia Verga
#
# This file is part of Bodhi.
#
# This program is free software; you can redistribute it and/or
# modify it under the terms of the GNU General Public License
# as published by the Free Software Foundation; either version 2
# of the License, or (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program; if not, write to the Free Software
# Foundation, Inc., 51 Franklin Street, Fifth Floor, Boston, MA  02110-1301, USA.
"""
This module contains tests for the bodhi.server.tasks.make_security_digests module.
"""

import gzip
import importlib.resources
import json
import os
from datetime import UTC, datetime
from unittest.mock import patch

import jsonschema
import pytest
from bodhi.server import models
from bodhi.server.config import config
from bodhi.server.tasks import make_security_digests, make_security_digests_task
from bodhi.server.tasks.make_security_digests import main as make_security_digests_main

from ..base import BasePyTestCase
from .base import BaseTaskTestCase


def _load_schema():
    """Return the digest schema, as shipped in the bodhi.server static directory."""
    schema = importlib.resources.files("bodhi.server").joinpath(
        "static_schemas", make_security_digests.SCHEMA_FILENAME
    )
    return json.loads(schema.read_text(encoding="utf-8"))


class TestTask(BasePyTestCase):
    """Test the task in bodhi.server.tasks."""

    @patch("bodhi.server.tasks.bugs")
    @patch("bodhi.server.tasks.buildsys")
    @patch("bodhi.server.tasks.initialize_db")
    @patch("bodhi.server.tasks.config")
    @patch("bodhi.server.tasks.make_security_digests.main")
    def test_task(self, main_function, config_mock, init_db_mock, buildsys, bugs):
        make_security_digests_task()
        config_mock.load_config.assert_called_with()
        init_db_mock.assert_called_with(config_mock)
        buildsys.setup_buildsystem.assert_called_with(config_mock)
        bugs.set_bugtracker.assert_called_with()
        main_function.assert_called_with()


class TestSchema:
    """Test the JSON Schema of the digest."""

    def test_schema_is_valid(self):
        """The schema file is shipped in the static directory and is a valid JSON Schema."""
        jsonschema.Draft202012Validator.check_schema(_load_schema())

    def test_severity_matches_the_model(self):
        """The severities allowed by the schema are the ones known to Bodhi."""
        schema = _load_schema()
        allowed = schema["$defs"]["update"]["properties"]["severity"]["enum"]
        assert set(allowed) == set(models.UpdateSeverity.values())

    def test_schema_version_matches_the_task(self):
        """The format version written by the task is the one described by the schema."""
        schema = _load_schema()
        version = schema["properties"]["schema_version"]["const"]
        assert version == make_security_digests.SCHEMA_VERSION


class TestHelpers:
    """Test the helper functions of the module."""

    @pytest.mark.parametrize(
        ("titles", "expected"),
        [
            # The usual case: the title starts with the CVE id
            (["CVE-2026-137717 foo: overflow"], ["CVE-2026-137717"]),
            # More than one CVE in the same title, sorted by number and not alphabetically
            (["CVE-2026-12345 CVE-2026-1234 foo: leak"], ["CVE-2026-1234", "CVE-2026-12345"]),
            # Sorted by year first
            (["CVE-2026-1000 foo", "CVE-2025-9999 bar"], ["CVE-2025-9999", "CVE-2026-1000"]),
            # CVE ids are normalized to upper case
            (["foo: crash (cve-2026-1234)"], ["CVE-2026-1234"]),
            # The same CVE in more bugs is reported once
            (["CVE-2026-1234 foo", "CVE-2026-1234 bar"], ["CVE-2026-1234"]),
            # Titles without CVE ids
            (["foo: no cve here", "issue 2026-1234"], []),
            # Too few digits, or not a standalone word
            (["CVE-2026-123 foo", "XCVE-2026-1234 bar"], []),
            # The title of a bug can be missing
            ([None], []),
            ([], []),
        ],
    )
    def test_cves(self, titles, expected):
        """CVE ids are extracted from the bug titles, without duplicates and sorted."""
        bugs = [models.Bug(title=title) for title in titles]

        assert make_security_digests._cves(bugs) == expected

    @pytest.mark.parametrize(
        ("value", "expected"),
        [
            (None, None),
            (datetime(2026, 12, 1, 10, 30, 5, tzinfo=UTC), "2026-12-01T10:30:05Z"),
            # Microseconds are dropped
            (datetime(2026, 12, 1, 10, 30, 5, 123456, tzinfo=UTC), "2026-12-01T10:30:05Z"),
            # Naive datetimes are considered UTC
            (datetime(2026, 12, 1, 10, 30, 5), "2026-12-01T10:30:05Z"),
        ],
    )
    def test_iso(self, value, expected):
        """Datetimes are converted to ISO 8601 in UTC with the Z suffix."""
        assert make_security_digests._iso(value) == expected

    def test_write_atomic(self, tmp_path):
        """The file is written with the right permissions and no temporary file is left."""
        path = tmp_path / "digest.json.gz"

        make_security_digests._write_atomic(str(path), b"content")

        assert path.read_bytes() == b"content"
        assert path.stat().st_mode & 0o777 == 0o644
        assert list(tmp_path.iterdir()) == [path]

    def test_write_atomic_replaces_existing_file(self, tmp_path):
        """An existing file is replaced."""
        path = tmp_path / "digest.json.gz"
        path.write_bytes(b"old")

        make_security_digests._write_atomic(str(path), b"new")

        assert path.read_bytes() == b"new"

    def test_write_atomic_failure(self, tmp_path):
        """If the final move fails, the old file is untouched and the temporary one is removed."""
        path = tmp_path / "digest.json.gz"
        path.write_bytes(b"old")

        with (
            patch("os.replace", side_effect=OSError("disk full")),
            pytest.raises(OSError, match="disk full"),
        ):
            make_security_digests._write_atomic(str(path), b"new")

        assert path.read_bytes() == b"old"
        assert list(tmp_path.iterdir()) == [path]


class TestSchemaUrl(BasePyTestCase):
    """Test the _schema_url() function."""

    @pytest.mark.parametrize(
        "base_address", ("https://bodhi.example.com", "https://bodhi.example.com/")
    )
    def test_schema_url(self, base_address):
        """The URL points to the schema served by the running Bodhi version."""
        config["base_address"] = base_address

        assert make_security_digests._schema_url() == (
            f"https://bodhi.example.com/schemas/{make_security_digests.SCHEMA_FILENAME}"
        )


class TestMain(BaseTaskTestCase):
    """
    This class contains tests for the main() function.
    """

    def setup_method(self, method):
        """
        Get an update to work with and make it a stable security update.

        The update comes with the bug 12345, which gets a title referring to a CVE.
        """
        super().setup_method(method)
        self.update = self.db.query(models.Update).all()[0]
        self.update.type = models.UpdateType.security
        self.update.status = models.UpdateStatus.stable
        self.update.severity = models.UpdateSeverity.high
        self.update.date_stable = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
        self.update.bugs[0].title = "CVE-2026-137717 bodhi: overflow"
        self.db.flush()

    def _configure(self, tmp_path):
        """Make the task write in tmp_path."""
        config["security_digest_dir"] = str(tmp_path)
        config["base_address"] = "https://bodhi.example.com/"

    def _new_update(self, nvr, release_name="F17", date_stable=None):
        """Create a stable security update, pushed to stable on the given date."""
        update = self.create_update([nvr], release_name=release_name)
        update.type = models.UpdateType.security
        update.status = models.UpdateStatus.stable
        update.date_stable = date_stable
        self.db.flush()
        return update

    def _new_release(self, version, state):
        """Create a release in the given state."""
        release = self.create_release(version)
        release.state = state
        self.db.flush()
        return release

    def _digest_path(self, tmp_path, release_name="F17"):
        """Return the path where the digest of the given release is expected."""
        return tmp_path / f"security-digest-{release_name.lower()}.json.gz"

    def _read_digest(self, tmp_path, release_name="F17"):
        """Read and return the digest of the given release."""
        path = self._digest_path(tmp_path, release_name)
        return json.loads(gzip.decompress(path.read_bytes()))

    def test_digest_content(self, tmp_path):
        """The digest contains the details of the security updates, and follows the schema."""
        self._configure(tmp_path)
        before = datetime.now(UTC).replace(microsecond=0)

        make_security_digests_main()

        after = datetime.now(UTC)
        doc = self._read_digest(tmp_path)
        jsonschema.validate(doc, _load_schema())
        assert doc["schema_version"] == make_security_digests.SCHEMA_VERSION
        assert doc["schema_url"] == (
            f"https://bodhi.example.com/schemas/{make_security_digests.SCHEMA_FILENAME}"
        )
        assert doc["release"] == "F17"
        assert doc["count"] == 1
        generated_at = datetime.strptime(doc["generated_at"], "%Y-%m-%dT%H:%M:%SZ")
        assert before <= generated_at.replace(tzinfo=UTC) <= after
        assert doc["updates"] == [
            {
                "id": self.update.alias,
                "title": self.update.title,
                "builds": ["bodhi-2.0-1.fc17"],
                "severity": "high",
                "bugs": [
                    {
                        "id": 12345,
                        "title": "CVE-2026-137717 bodhi: overflow",
                        "url": config["buglink"] % 12345,
                    }
                ],
                "cves": ["CVE-2026-137717"],
                "date_submitted": "1984-11-02T00:00:00Z",
                "date_stable": "2026-12-01T12:00:00Z",
            }
        ]

    def test_only_the_digest_is_written(self, tmp_path):
        """Only the digest file is left in the directory, readable by everyone."""
        self._configure(tmp_path)

        make_security_digests_main()

        path = self._digest_path(tmp_path)
        assert list(tmp_path.iterdir()) == [path]
        assert path.stat().st_mode & 0o777 == 0o644

    def test_cves_from_all_the_bugs(self, tmp_path):
        """CVE ids are collected from all the bugs of the update."""
        bug = models.Bug(bug_id=54321, title="CVE-2026-1111 CVE-2026-2222 foo: leak")
        self.db.add(bug)
        self.update.bugs.append(bug)
        other_bug = models.Bug(bug_id=54322, title="Please update to the new version")
        self.db.add(other_bug)
        self.update.bugs.append(other_bug)
        self.db.flush()
        self._configure(tmp_path)

        make_security_digests_main()

        update = self._read_digest(tmp_path)["updates"][0]
        assert update["cves"] == ["CVE-2026-1111", "CVE-2026-2222", "CVE-2026-137717"]
        assert {bug["id"] for bug in update["bugs"]} == {12345, 54321, 54322}

    def test_update_without_bugs(self, tmp_path):
        """An update without bugs has empty lists."""
        self.update.bugs = []
        self.db.flush()
        self._configure(tmp_path)

        make_security_digests_main()

        update = self._read_digest(tmp_path)["updates"][0]
        assert update["bugs"] == []
        assert update["cves"] == []

    def test_severity_not_set(self, tmp_path):
        """An update without severity is reported as unspecified."""
        self.update.severity = None
        self.db.flush()
        self._configure(tmp_path)

        make_security_digests_main()

        assert self._read_digest(tmp_path)["updates"][0]["severity"] == "unspecified"

    def test_only_stable_security_updates(self, tmp_path):
        """Updates which are not security, or not stable, are left out."""
        bugfix = self._new_update(
            "bodhi2-2.0-1.fc17", date_stable=datetime(2026, 12, 2, tzinfo=UTC)
        )
        bugfix.type = models.UpdateType.bugfix
        testing = self._new_update("bodhi3-2.0-1.fc17")
        testing.status = models.UpdateStatus.testing
        obsolete = self._new_update("bodhi4-2.0-1.fc17")
        obsolete.status = models.UpdateStatus.obsolete
        self.db.flush()
        self._configure(tmp_path)

        make_security_digests_main()

        doc = self._read_digest(tmp_path)
        assert doc["count"] == 1
        assert [update["id"] for update in doc["updates"]] == [self.update.alias]

    def test_order(self, tmp_path):
        """Updates are sorted from the most recently pushed to stable, undated ones last."""
        newer = self._new_update("bodhi2-2.0-1.fc17", date_stable=datetime(2026, 12, 2, tzinfo=UTC))
        no_date = self._new_update("bodhi3-2.0-1.fc17")
        self._configure(tmp_path)

        make_security_digests_main()

        doc = self._read_digest(tmp_path)
        assert doc["count"] == 3
        assert [update["id"] for update in doc["updates"]] == [
            newer.alias,
            self.update.alias,
            no_date.alias,
        ]
        assert doc["updates"][2]["date_stable"] is None

    def test_no_security_updates(self, tmp_path):
        """A release without security updates still gets an (empty) digest."""
        self.update.type = models.UpdateType.bugfix
        self.db.flush()
        self._configure(tmp_path)

        make_security_digests_main()

        doc = self._read_digest(tmp_path)
        jsonschema.validate(doc, _load_schema())
        assert doc["count"] == 0
        assert doc["updates"] == []

    def test_active_releases_only(self, tmp_path):
        """Digests are made for current, pending and frozen releases only."""
        self._new_release("18", models.ReleaseState.pending)
        self._new_release("19", models.ReleaseState.frozen)
        self._new_release("20", models.ReleaseState.archived)
        self._new_release("21", models.ReleaseState.disabled)
        self._configure(tmp_path)

        make_security_digests_main()

        assert sorted(path.name for path in tmp_path.iterdir()) == [
            "security-digest-f17.json.gz",
            "security-digest-f18.json.gz",
            "security-digest-f19.json.gz",
        ]

    def test_updates_are_split_by_release(self, tmp_path):
        """Each digest contains only the updates of its release."""
        self._new_release("18", models.ReleaseState.current)
        f18_update = self._new_update(
            "bodhi5-2.0-1.fc18", release_name="F18", date_stable=datetime(2026, 12, 3, tzinfo=UTC)
        )
        self._configure(tmp_path)

        make_security_digests_main()

        f17_doc = self._read_digest(tmp_path, "F17")
        f18_doc = self._read_digest(tmp_path, "F18")
        assert f17_doc["release"] == "F17"
        assert [update["id"] for update in f17_doc["updates"]] == [self.update.alias]
        assert f18_doc["release"] == "F18"
        assert [update["id"] for update in f18_doc["updates"]] == [f18_update.alias]

    def test_directory_does_not_exist(self, tmp_path):
        """The task fails if the directory does not exist, and it does not create it."""
        missing = tmp_path / "missing"
        config["security_digest_dir"] = str(missing)

        with pytest.raises(RuntimeError, match="does not exist"):
            make_security_digests_main()

        assert not missing.exists()

    @patch("bodhi.server.tasks.make_security_digests.os.access", return_value=False)
    def test_directory_not_writable(self, access, tmp_path):
        """The task fails if the directory is not writable."""
        self._configure(tmp_path)

        with pytest.raises(RuntimeError, match="not writable"):
            make_security_digests_main()

        access.assert_called_once_with(str(tmp_path), os.W_OK)
        assert list(tmp_path.iterdir()) == []

    @patch("bodhi.server.tasks.make_security_digests.log")
    def test_error_on_a_release(self, log, tmp_path):
        """An error on a release is logged and does not stop the other releases."""
        self._new_release("18", models.ReleaseState.current)
        self._configure(tmp_path)
        real_write_atomic = make_security_digests._write_atomic

        def write_atomic(path, data):
            if path.endswith("security-digest-f17.json.gz"):
                raise OSError("disk full")
            real_write_atomic(path, data)

        with patch(
            "bodhi.server.tasks.make_security_digests._write_atomic", side_effect=write_atomic
        ):
            make_security_digests_main()

        log.exception.assert_called_once_with("Failed to build security digest for %s", "F17")
        assert not self._digest_path(tmp_path, "F17").exists()
        assert self._digest_path(tmp_path, "F18").exists()

    def test_excluded_releases(self, tmp_path):
        """Releases listed in security_digest_excluded_rels are skipped."""
        self._new_release("18", models.ReleaseState.current)
        self._configure(tmp_path)
        config["security_digest_excluded_rels"] = ["F18"]

        make_security_digests_main()

        assert [path.name for path in tmp_path.iterdir()] == ["security-digest-f17.json.gz"]

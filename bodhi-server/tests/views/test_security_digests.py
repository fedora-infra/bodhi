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
"""This module contains tests for the bodhi.server.views.security_digests module."""

import gzip
import json

import pytest
from bodhi.server.config import config

from .. import base

DIGEST_NAME = "security-digest-f43.json.gz"
DIGEST = gzip.compress(json.dumps({"release": "F43", "updates": []}).encode(), mtime=0)


class TestSecurityDigest(base.BasePyTestCase):
    """Test the security_digest() view."""

    def _setup_directory(self, tmp_path):
        """
        Fill tmp_path with a digest and with other files, and make the view serve it.

        The other files must never be served.
        """
        (tmp_path / DIGEST_NAME).write_bytes(DIGEST)
        (tmp_path / "secret.txt").write_text("secret")
        subdirectory = tmp_path / "sub"
        subdirectory.mkdir()
        (subdirectory / DIGEST_NAME).write_bytes(DIGEST)
        config["security_digest_dir"] = str(tmp_path)

    def test_digest(self, tmp_path):
        """The digest is served as it is, and it is labeled as a compressed file."""
        self._setup_directory(tmp_path)

        res = self.app.get(f"/security-digests/{DIGEST_NAME}")

        assert res.content_type == "application/gzip"
        assert "Content-Encoding" not in res.headers
        assert res.body == DIGEST
        assert json.loads(gzip.decompress(res.body)) == {"release": "F43", "updates": []}

    def test_cache_headers(self, tmp_path):
        """Clients are allowed to cache the digest for a limited time."""
        self._setup_directory(tmp_path)

        res = self.app.get(f"/security-digests/{DIGEST_NAME}")

        assert "max-age=3600" in res.headers["Cache-Control"]
        assert "Last-Modified" in res.headers

    def test_not_modified(self, tmp_path):
        """A conditional request for an unchanged digest gets an empty 304 response."""
        self._setup_directory(tmp_path)
        url = f"/security-digests/{DIGEST_NAME}"
        last_modified = self.app.get(url).headers["Last-Modified"]

        res = self.app.get(url, headers={"If-Modified-Since": last_modified}, status=304)

        assert res.body == b""

    def test_head(self, tmp_path):
        """HEAD requests report the size of the digest, without the body."""
        self._setup_directory(tmp_path)

        res = self.app.head(f"/security-digests/{DIGEST_NAME}")

        assert res.status_code == 200
        assert res.content_type == "application/gzip"
        assert int(res.headers["Content-Length"]) == len(DIGEST)
        assert res.body == b""

    @pytest.mark.parametrize(
        "name",
        (
            # A digest which does not exist
            "security-digest-f44.json.gz",
            # Files which are not digests
            "secret.txt",
            # Anything which is not directly in the digests directory
            "sub/security-digest-f43.json.gz",
            "..%2Fsecret.txt",
        ),
    )
    def test_not_served(self, name, tmp_path):
        """Only the digests in the configured directory are served."""
        self._setup_directory(tmp_path)

        self.app.get(f"/security-digests/{name}", status=404)

    def test_no_directory_listing(self, tmp_path):
        """The content of the directory can't be listed."""
        self._setup_directory(tmp_path)

        self.app.get("/security-digests/", status=404)

    def test_directory_does_not_exist(self, tmp_path):
        """If the directory does not exist the digest is not found, there is no server error."""
        config["security_digest_dir"] = str(tmp_path / "missing")

        self.app.get(f"/security-digests/{DIGEST_NAME}", status=404)

    def test_symlink_outside_directory(self, tmp_path):
        """A symbolic link pointing outside of the digests directory is not followed."""
        digests = tmp_path / "digests"
        digests.mkdir()
        (tmp_path / "secret").write_text("secret")
        (digests / DIGEST_NAME).symlink_to(tmp_path / "secret")
        config["security_digest_dir"] = str(digests)

        self.app.get(f"/security-digests/{DIGEST_NAME}", status=404)

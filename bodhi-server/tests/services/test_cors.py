# Copyright © 2026 Red Hat, Inc. and others.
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
"""This module contains tests for bodhi.server.services.cors."""

from unittest import mock

import pytest

from .. import base

ORIGINS = {"cors_origins_rw": "https://one.example, https://*.two.example"}


class TestCors(base.BasePyTestCase):
    """Test the CORS handling of the API."""

    @pytest.mark.parametrize("origin", ["https://one.example", "https://a.two.example"])
    def test_allowed_origin(self, origin):
        """Any of the configured origins should be allowed to read the response."""
        with mock.patch.dict(self.registry.settings, ORIGINS):
            res = self.app.get("/comments/", headers={"Origin": origin})

        assert res.headers["Access-Control-Allow-Origin"] == origin

    def test_rejected_origin(self):
        """Requests from other origins should be rejected before reaching the view."""
        with mock.patch.dict(self.registry.settings, ORIGINS):
            res = self.app.post_json(
                "/comments/", {}, headers={"Origin": "https://evil.example"}, status=400
            )

        assert res.json_body["errors"][0] == {
            "location": "header",
            "name": "Origin",
            "description": "https://evil.example not allowed",
        }
        assert "Access-Control-Allow-Origin" not in res.headers

    def test_no_origin(self):
        """A request without an Origin header gets no CORS headers."""
        res = self.app.get("/comments/")

        assert "Access-Control-Allow-Origin" not in res.headers

    @pytest.mark.parametrize("path", ["/composes/", "/healthz/live", "/does-not-exist"])
    def test_route_without_cors(self, path):
        """Routes without CORS support should ignore the Origin header."""
        res = self.app.get(path, headers={"Origin": "https://evil.example"}, status="*")

        assert "Access-Control-Allow-Origin" not in res.headers

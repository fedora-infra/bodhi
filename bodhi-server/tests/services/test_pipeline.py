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
"""This module contains tests for bodhi.server.services.pipeline."""

from unittest import mock

import pytest
from bodhi.server.services import pipeline
from pyramid.exceptions import PredicateMismatch
from pyramid.request import Request

from .. import base


class TestPipeline(base.BasePyTestCase):
    """Test the request handling shared by the API views."""

    def test_nosniff(self):
        """Every response should forbid content type sniffing."""
        res = self.app.get("/healthz/live")

        assert res.headers["X-Content-Type-Options"] == "nosniff"

    @pytest.mark.parametrize(
        "path,allowed",
        [
            ("/updates/", "GET, HEAD, POST, OPTIONS"),
            ("/composes/", "GET, HEAD"),
        ],
    )
    def test_method_not_allowed(self, path, allowed):
        """An unsupported method should get a 405 listing the supported ones."""
        res = self.app.put(path, status=405)

        assert res.headers["Allow"] == allowed

    def test_not_acceptable(self):
        """An Accept header that no view can satisfy should get a 406 listing the options."""
        res = self.app.get("/csrf", headers={"Accept": "text/csv"}, status=406)

        assert res.json_body == {
            "status": "error",
            "errors": [
                {
                    "location": "header",
                    "name": "Accept",
                    "description": "Accept header should be one of "
                    "['application/json', 'text/html', 'text/json']",
                }
            ],
        }

    def test_fallback_predicate_mismatch(self):
        """The fallback should defer to Pyramid if it cannot explain the failure."""
        request = Request.blank("/csrf", headers={"Accept": "application/json"})
        request.registry = self.registry
        request.matched_route = mock.Mock()
        request.matched_route.name = "csrf"

        with pytest.raises(PredicateMismatch):
            pipeline.fallback_view(request)

    def test_preflight(self):
        """A preflight request should describe what is allowed."""
        res = self.app.options(
            "/updates/",
            headers={
                "Origin": "https://example.com",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "Content-Type, X-Foo",
            },
        )

        assert res.json_body is None
        assert res.headers["Access-Control-Allow-Origin"] == "https://example.com"
        assert res.headers["Access-Control-Allow-Methods"] == "GET,HEAD,POST,OPTIONS"
        assert res.headers["Access-Control-Allow-Headers"] == "Content-Type,X-Foo"

    def test_preflight_without_headers(self):
        """A preflight request does not need to request any headers."""
        res = self.app.options(
            "/updates/",
            headers={"Origin": "https://example.com", "Access-Control-Request-Method": "GET"},
        )

        assert res.headers["Access-Control-Allow-Headers"] == ""

    def test_preflight_missing_headers(self):
        """The Origin and Access-Control-Request-Method headers are mandatory."""
        res = self.app.options("/updates/", status=400)

        assert [e["name"] for e in res.json_body["errors"]] == [
            "Origin",
            "Access-Control-Request-Method",
        ]

    def test_preflight_method_not_allowed(self):
        """A preflight request for an unsupported method should be rejected."""
        res = self.app.options(
            "/updates/",
            headers={"Origin": "https://example.com", "Access-Control-Request-Method": "PUT"},
            status=400,
        )

        assert res.json_body["errors"] == [
            {
                "location": "header",
                "name": "Access-Control-Request-Method",
                "description": "Method not allowed",
            }
        ]

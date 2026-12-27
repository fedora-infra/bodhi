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
"""This module contains tests for bodhi.server.validation."""

from unittest import mock

import colander
import pytest
from bodhi.server import validation
from pyramid.request import Request


class Schema(colander.MappingSchema):
    """A schema with one field."""

    name = colander.SchemaNode(colander.String())


def make_request(url="/", **kwargs):
    """Return a request carrying the state that the validators expect."""
    request = Request.blank(url, **kwargs)
    request.errors = validation.Errors()
    request.validated = {}
    request.localizer = mock.Mock(translate=str)
    return request


class TestErrors:
    """Test the Errors class."""

    def test_add(self):
        """add() should record the error, and the status should default to 400."""
        errors = validation.Errors()

        errors.add("body", "name", "Bad name")

        assert errors == [{"location": "body", "name": "name", "description": "Bad name"}]
        assert errors.status == 400


class TestColanderBodyValidator:
    """Test colander_body_validator()."""

    @pytest.mark.parametrize(
        "content_type,body",
        [
            ("application/json", b'{"name": "bodhi"}'),
            ("application/vnd.api+json", b'{"name": "bodhi"}'),
            (None, b'{"name": "bodhi"}'),
            ("application/x-www-form-urlencoded", b"name=bodhi"),
        ],
    )
    def test_valid(self, content_type, body):
        """JSON and form encoded bodies should be validated."""
        request = make_request(method="POST", body=body, content_type=content_type)

        validation.colander_body_validator(request, schema=Schema())

        assert request.errors == []
        assert request.validated == {"name": "bodhi"}

    def test_empty_body(self):
        """An empty body should be validated as an empty object."""
        request = make_request(method="POST", content_type="application/json")

        validation.colander_body_validator(request, schema=Schema())

        assert request.errors == [{"location": "body", "name": "name", "description": "Required"}]
        assert request.validated == {}

    @pytest.mark.parametrize(
        "body,message",
        [
            (b"{bad", "Invalid JSON: "),
            (b'"a string"', "Should be a JSON object or an array"),
        ],
    )
    def test_undecodable(self, body, message):
        """A body that cannot be decoded should be reported."""
        request = make_request(method="POST", body=body, content_type="application/json")

        validation.colander_body_validator(request, schema=Schema())

        assert request.errors[0]["location"] == "body"
        assert request.errors[0]["description"].startswith(message)
        assert request.errors[1] == {"location": "body", "name": "", "description": "Required"}

    def test_other_content_type(self):
        """A body that is neither JSON nor a form should be rejected by the schema."""
        request = make_request(method="POST", body=b"name=bodhi", content_type="text/plain")

        validation.colander_body_validator(request, schema=Schema())

        assert request.errors[0]["location"] == "body"
        assert "is not a mapping type" in request.errors[0]["description"]


class TestColanderQuerystringValidator:
    """Test colander_querystring_validator()."""

    def test_valid(self):
        """The query string should be validated."""
        request = make_request("/?name=bodhi")

        validation.colander_querystring_validator(request, schema=Schema())

        assert request.errors == []
        assert request.validated == {"name": "bodhi"}

    def test_invalid(self):
        """Errors should be reported against the query string."""
        request = make_request("/")

        validation.colander_querystring_validator(request, schema=Schema())

        assert request.errors == [
            {"location": "querystring", "name": "name", "description": "Required"}
        ]

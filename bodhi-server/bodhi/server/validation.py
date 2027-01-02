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
"""Request errors and colander validators."""

import re

import colander

FORM_CONTENT_TYPES = ("application/x-www-form-urlencoded", "multipart/form-data")
JSON_CONTENT_TYPE = re.compile(r"^application/(.*?)json$")


class Errors(list):
    """Errors of a request, and the HTTP status to report them with."""

    def __init__(self, status: int = 400):
        """
        Initialize an empty list of errors.

        Args:
            status: The HTTP status code of the error response.
        """
        super().__init__()
        self.status = status

    def add(self, location: str, name: str | None = None, description: str | None = None):
        """
        Record an error.

        Args:
            location: The part of the request at fault, such as "body" or "querystring".
            name: The name of the field at fault.
            description: A human readable explanation of the error.
        """
        self.append({"location": location, "name": name, "description": description})


def _extract_body(request):
    """
    Decode the request body according to its content type.

    Args:
        request (pyramid.request.Request): The current request.
    Returns:
        The decoded body, or ``colander.null`` if it could not be decoded.
    """
    if request.content_type in FORM_CONTENT_TYPES:
        return request.POST.mixed()

    if request.content_type and not JSON_CONTENT_TYPE.match(request.content_type):
        return request.body

    if not request.body:
        return {}

    try:
        body = request.json_body
    except ValueError as e:
        request.errors.add("body", "", f"Invalid JSON: {e}")
        return colander.null

    if not isinstance(body, (dict, list)):
        request.errors.add("body", "", "Should be a JSON object or an array")
        return colander.null

    return body


def _deserialize(request, schema: colander.SchemaNode, location: str, cstruct):
    """
    Deserialize data with a schema, storing the result or errors on the request.

    Args:
        request (pyramid.request.Request): The current request.
        schema: The schema to apply.
        location: The part of the request the data came from, used to report errors.
        cstruct: The data to deserialize.
    """
    try:
        data = schema.deserialize(cstruct)
    except colander.Invalid as e:
        for name, message in e.asdict(translate=request.localizer.translate).items():
            request.errors.add(location, name, message)
    else:
        request.validated.update(data)


def colander_body_validator(request, schema: colander.SchemaNode = None, **kwargs):
    """
    Validate the request body against the schema.

    Args:
        request (pyramid.request.Request): The current request.
        schema: The schema of the view.
        kwargs (dict): Unused.
    """
    _deserialize(request, schema, "body", _extract_body(request))


def colander_querystring_validator(request, schema: colander.SchemaNode = None, **kwargs):
    """
    Validate the query string against the schema.

    Args:
        request (pyramid.request.Request): The current request.
        schema: The schema of the view.
        kwargs (dict): Unused.
    """
    _deserialize(request, schema, "querystring", request.GET.mixed())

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
"""CORS handling for the API."""

from fnmatch import fnmatchcase


def _check(request):
    """
    Check the request's Origin against those allowed for its route.

    Args:
        request (pyramid.request.Request): The current request.
    Returns:
        tuple or None: The origin and whether it is allowed, or None if CORS does not apply.
    """
    origin = request.headers.get("Origin")
    route = request.matched_route
    if not origin or route is None:
        return None

    setting = request.registry.cors_origin_settings.get(route.name)
    if setting is None:
        return None

    patterns = request.registry.settings.get(setting, "localhost").split(",")
    return origin, any(fnmatchcase(origin, pattern.strip()) for pattern in patterns)


def check_origin(request):
    """
    Add an error if the request's origin is not allowed.

    Args:
        request (pyramid.request.Request): The current request.
    """
    result = _check(request)
    if result and not result[1]:
        request.errors.add("header", "Origin", f"{result[0]} not allowed")


def add_cors_headers(request, response):
    """
    Set the CORS header if the request's origin is allowed.

    Args:
        request (pyramid.request.Request): The current request.
        response (pyramid.response.Response): The response being sent.
    """
    result = _check(request)
    if result and result[1]:
        response.headers["Access-Control-Allow-Origin"] = result[0]

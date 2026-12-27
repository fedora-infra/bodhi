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
"""Request handling shared by the API views."""

from bodhi.server.services import cors, errors
from bodhi.server.validation import Errors
from pyramid.exceptions import PredicateMismatch
from pyramid.httpexceptions import HTTPMethodNotAllowed, HTTPNotAcceptable

METHODS = ("GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS")


def _finalize_response(request, response):
    """
    Set the headers that every response needs.

    Args:
        request (pyramid.request.Request): The current request.
        response (pyramid.response.Response): The response being sent.
    """
    cors.add_cors_headers(request, response)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")


def prepare_request(event):
    """
    Attach the validation state to a new request.

    Args:
        event (pyramid.events.NewRequest): The new request event.
    """
    event.request.errors = Errors()
    event.request.validated = {}
    event.request.add_response_callback(_finalize_response)


def validation_view(view, info):
    """
    View deriver running the validators and rendering errors.

    Args:
        view (callable): The view being wrapped.
        info (pyramid.config.views.ViewDeriverInfo): The configuration of the view.
    Returns:
        callable: The wrapped view.
    """
    if info.original_view is fallback_view:
        return view

    validators = info.options.get("validators", ())
    schema = info.options.get("schema")
    renderer = info.options.get("renderer")
    is_json = renderer is not None and renderer.name in ("json", "jsonp")

    def wrapper(context, request):
        if request.exception is not None:
            # Exception views render the errors themselves.
            return view(context, request)

        cors.check_origin(request)
        for validator in validators:
            validator(request, schema=schema)

        result = None
        if not request.errors:
            result = view(context, request)

        if request.errors:
            handler = errors.json_handler if is_json else errors.html_handler
            return handler(request)

        return result

    return wrapper


validation_view.options = ("validators", "schema")


def _route_views(request) -> list:
    """
    Return the views of the request's route, excluding the fallback.

    Args:
        request (pyramid.request.Request): The current request.
    Returns:
        A list of view introspectables, excluding the fallback view.
    """
    views = (item["introspectable"] for item in request.registry.introspector.get_category("views"))
    return [
        view
        for view in views
        if view["route_name"] == request.matched_route.name and view["callable"] != fallback_view
    ]


def _view_methods(view) -> set:
    """
    Return the HTTP methods a view answers to.

    Args:
        view (pyramid.interfaces.IIntrospectable): The configuration of the view.
    Returns:
        The names of the methods.
    """
    methods = view["request_methods"]
    methods = {methods} if isinstance(methods, str) else set(methods)
    if "GET" in methods:
        methods.add("HEAD")
    return methods


def _route_methods(views: list) -> list:
    """
    Return the HTTP methods supported by the views.

    Args:
        views: The view introspectables.
    Returns:
        The names of the methods.
    """
    supported = set().union(*(_view_methods(view) for view in views))
    return [method for method in METHODS if method in supported]


def fallback_view(request):
    """
    Explain why no view of a route matched the request.

    Args:
        request (pyramid.request.Request): The current request.
    Raises:
        pyramid.httpexceptions.HTTPMethodNotAllowed: If the route does not support the method.
        pyramid.httpexceptions.HTTPError: A 406 if the route cannot produce an accepted type.
        pyramid.exceptions.PredicateMismatch: Otherwise.
    """
    views = _route_views(request)
    methods = _route_methods(views)
    if request.method not in methods:
        raise HTTPMethodNotAllowed(allow=methods)

    offers = sorted(
        {
            view["accept"]
            for view in views
            if view["accept"] and request.method in _view_methods(view)
        }
    )
    if offers and not request.accept.acceptable_offers(offers):
        request.errors.add("header", "Accept", f"Accept header should be one of {offers}")
        request.errors.status = HTTPNotAcceptable.code
        raise errors.json_handler(request)

    raise PredicateMismatch(request.matched_route.name)


def preflight_view(request):
    """
    Answer a CORS preflight request.

    Args:
        request (pyramid.request.Request): The current request.
    """
    origin = request.headers.get("Origin")
    requested_method = request.headers.get("Access-Control-Request-Method")
    if not origin:
        request.errors.add("header", "Origin", "this header is mandatory")
    if not requested_method:
        request.errors.add("header", "Access-Control-Request-Method", "this header is mandatory")
    if not (origin and requested_method):
        return

    methods = _route_methods(_route_views(request))
    if requested_method not in methods:
        request.errors.add("header", "Access-Control-Request-Method", "Method not allowed")

    requested_headers = request.headers.get("Access-Control-Request-Headers")
    allowed_headers = (
        dict.fromkeys(header.strip() for header in requested_headers.split(","))
        if requested_headers
        else []
    )
    request.response.headers["Access-Control-Allow-Headers"] = ",".join(allowed_headers)
    request.response.headers["Access-Control-Allow-Methods"] = ",".join(methods)

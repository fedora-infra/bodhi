# Copyright © 2017 Red Hat, Inc.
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
"""Bodhi's API routes."""

from pyramid.events import NewRequest
from pyramid.security import NO_PERMISSION_REQUIRED
from pyramid.viewderivers import VIEW

READ_ONLY = "cors_origins_ro"
READ_WRITE = "cors_origins_rw"

_PACKAGER = "bodhi.server.security.PackagerACLFactory"
_ADMIN = "bodhi.server.security.AdminACLFactory"
_QA = "bodhi.server.security.QAACLFactory"
_COMPOSES = "bodhi.server.services.composes.Composes"
_SCHEMAS = "bodhi.server.services.schemas.MessageSchemasV1"

#: (name, pattern, CORS setting, ACL factory), in matching order.
ROUTES = (
    ("build", "/builds/{nvr}", READ_ONLY, None),
    ("builds", "/builds/", READ_ONLY, None),
    ("comment", "/comments/{id}", READ_ONLY, None),
    ("comments", "/comments/", READ_WRITE, None),
    ("comments_rss", "/rss/comments/", READ_ONLY, None),
    ("composes", "/composes/{release_name}/{request}", None, _COMPOSES),
    ("collection_composes", "/composes/", None, _COMPOSES),
    ("csrf", "/csrf", READ_WRITE, None),
    ("markdowner", "/markdown", READ_ONLY, None),
    ("override", "/overrides/{nvr}", READ_ONLY, None),
    ("overrides", "/overrides/", READ_WRITE, _PACKAGER),
    ("overrides_rss", "/rss/overrides/", READ_ONLY, None),
    ("packages", "/packages/", READ_ONLY, None),
    ("release", "/releases/{name}", READ_ONLY, None),
    ("releases", "/releases/", READ_WRITE, _ADMIN),
    ("list_releases", "/list_releases/", READ_ONLY, None),
    ("messageschemasv1", "/message-schemas/v1/{topic}", None, _SCHEMAS),
    ("collection_messageschemasv1", "/message-schemas/v1/", None, _SCHEMAS),
    ("update", "/updates/{id}", READ_ONLY, _PACKAGER),
    ("update_edit", "/updates/{id}/edit", READ_WRITE, _PACKAGER),
    ("updates", "/updates/", READ_ONLY, _PACKAGER),
    ("updates_rss", "/rss/updates/", READ_ONLY, _PACKAGER),
    ("update_request", "/updates/{id}/request", READ_WRITE, _PACKAGER),
    ("update_waive_test_results", "/updates/{id}/waive-test-results", READ_WRITE, _QA),
    ("update_get_test_results", "/updates/{id}/get-test-results", READ_ONLY, None),
    ("update_trigger_tests", "/updates/{id}/trigger-tests", READ_WRITE, _QA),
    ("user", r"/users/{name:\S+}", READ_ONLY, None),
    ("users", "/users/", READ_ONLY, None),
    ("users_rss", "/rss/users/", READ_ONLY, None),
)


def includeme(config):
    """
    Register the API routes and their request handling.

    Args:
        config (pyramid.config.Configurator): The application configuration.
    """
    from bodhi.server.services import pipeline

    config.add_subscriber(pipeline.prepare_request, NewRequest)
    config.add_view_deriver(
        pipeline.validation_view, name="bodhi_validation", under="rendered_view", over=VIEW
    )

    config.registry.cors_origin_settings = {}
    for name, pattern, cors_setting, factory in ROUTES:
        config.add_route(name, pattern, factory=factory)
        config.add_view(
            pipeline.fallback_view,
            route_name=name,
            permission=NO_PERMISSION_REQUIRED,
            require_csrf=False,
        )
        if cors_setting:
            config.registry.cors_origin_settings[name] = cors_setting
            config.add_view(
                pipeline.preflight_view,
                route_name=name,
                request_method="OPTIONS",
                renderer="json",
                permission=NO_PERMISSION_REQUIRED,
            )

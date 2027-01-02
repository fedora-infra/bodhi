# Copyright © 2019 Red Hat, Inc.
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
"""Defines service endpoints for our message schemas."""

import typing
from importlib import metadata

from pyramid import httpexceptions
from pyramid.authorization import Allow, Everyone
from pyramid.view import view_config

if typing.TYPE_CHECKING:  # pragma: no cover
    import pyramid.request.Request


READ_ACL = "view_schemas"


class MessageSchemasV1:
    """
    Defines resources for serving Bodhi's message schemas.

    Operations acting on the collection are served at ``/message-schemas/v1/`` and operations acting
    on a single schema are served at ``/message-schemas/v1/<topic>``.
    """

    def __init__(self, request: "pyramid.request.Request", context: None = None):
        """
        Initialize the MessageSchemas resource.

        Args:
            request: The current web request.
            context: Unused.
        """
        self.request = request

    @staticmethod
    def __acl__() -> typing.Iterable[tuple[str, str, str]]:
        """
        Define ACLs for the MessageSchemas resource.

        Returns:
            A list of ACLs for this Resource.
        """
        return [(Allow, Everyone, READ_ACL)]

    @view_config(
        route_name="collection_messageschemasv1",
        request_method="GET",
        accept="application/json",
        renderer="json",
        permission=READ_ACL,
    )
    @view_config(
        route_name="collection_messageschemasv1",
        request_method="GET",
        accept="text/json",
        renderer="json",
        permission=READ_ACL,
    )
    def collection_get(self) -> typing.Iterable[str]:
        """
        List schemas.

        This method responds to the ``/message-schemas/v1/`` endpoint.

        Returns:
            A list of message topics that Bodhi supports.
        """
        return [
            m.load().topic
            for m in metadata.entry_points(group="fedora.messages")
            if m.value.startswith("bodhi.")
        ]

    @view_config(
        route_name="messageschemasv1",
        request_method="GET",
        accept="application/json",
        renderer="json",
        permission=READ_ACL,
    )
    @view_config(
        route_name="messageschemasv1",
        request_method="GET",
        accept="text/json",
        renderer="json",
        permission=READ_ACL,
    )
    def get(self) -> dict:
        """
        Retrieve and render a single message schema.

        This API responses to the ``/message_schemas/v1/<topic>`` endpoint.

        Returns:
            The requested message schema.
        """
        try:
            (ep,) = metadata.entry_points(
                group="fedora.messages", name=f"{self.request.matchdict['topic']}.v1"
            )
            return ep.load().body_schema
        except ValueError:
            # The user has requested a topic that does not exist
            raise httpexceptions.HTTPNotFound()

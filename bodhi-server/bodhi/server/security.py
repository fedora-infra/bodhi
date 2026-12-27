# Copyright © 2013-2019 Red Hat, Inc. and others.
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
"""A collection of authentication and authorization functions and classes."""

import typing

from bodhi.server.validation import Errors
from munch import munchify
from pyramid.authentication import AuthTktCookieHelper
from pyramid.authorization import (
    ALL_PERMISSIONS,
    DENY_ALL,
    ACLHelper,
    Allow,
    Authenticated,
    Everyone,
)
from pyramid.request import RequestLocalCache

if typing.TYPE_CHECKING:  # pragma: no cover
    import pyramid.request.Request


class BodhiSecurityPolicy:  # pragma: no cover
    """Define a custom Pyramid security policy."""

    def __init__(self, secret, secure, hashalg, timeout, max_age, samesite):
        """Initialize the security policy."""
        self.helper = AuthTktCookieHelper(
            secret,
            secure=secure,
            hashalg=hashalg,
            timeout=timeout,
            max_age=max_age,
            samesite=samesite,
        )
        self.identity_cache = RequestLocalCache(self.load_identity)
        self.acl = ACLHelper()

    def load_identity(self, request):
        """Load authenticated user from database and returns a munch."""
        from bodhi.server.models import User

        identity = self.helper.identify(request)
        if identity is None:
            return None
        user = request.db.query(User).filter_by(name=str(identity["userid"])).first()
        if user is None:
            return None
        # Why munch?  https://github.com/fedora-infra/bodhi/issues/473
        return munchify(user.__json__(request=request))

    def identity(self, request):
        """Load identity from cache if already loaded."""
        return self.identity_cache.get_or_create(request)

    def authenticated_userid(self, request):
        """Return user name or None."""
        # defer to the identity logic to determine if the user id logged in
        # and return None if they are not
        identity = self.identity(request)
        if identity is not None:
            return identity.name
        return None

    def permits(self, request, context, permission):
        """Perform authorization on current request."""
        # use the identity to build a list of principals, and pass them
        # to the ACLHelper to determine allowed/denied
        identity = self.identity(request)
        principals = {Everyone}
        if identity is not None:
            principals.add(Authenticated)
            principals.add(identity.name)
            principals.update(["group:" + group.name for group in identity.groups])
        return self.acl.permits(context, principals, permission)

    def remember(self, request, userid, **kw):
        """Call helper function."""
        return self.helper.remember(request, userid, **kw)

    def forget(self, request, **kw):
        """Call helper function."""
        return self.helper.forget(request, **kw)


#
# Pyramid ACL factories
#
class ACLFactory:
    """Define an ACL factory base class to share the __init__()."""

    def __init__(self, request: "pyramid.request.Request", context: None = None):
        """
        Initialize the Factory.

        Args:
            request: The current request.
            context: The request's context (unused).
        """
        self.request = request


class AdminACLFactory(ACLFactory):
    """Define the ACLs for the admin only views below."""

    def __acl__(self) -> list:
        """
        Generate our admin-only ACL.

        Returns:
            A list of ACLs that allow all permissions for the admin_groups defined in
                settings.
        """
        return [
            (Allow, "group:" + group, ALL_PERMISSIONS)
            for group in self.request.registry.settings["admin_groups"]
        ] + [DENY_ALL]


class PackagerACLFactory(ACLFactory):
    """Define an ACL factory for packagers."""

    def __acl__(self) -> list:
        """
        Generate an ACL for update submission.

        Returns:
            A list of ACLs that allow all permissions for the mandatory_packager_groups
                defined in settings.
        """
        groups = self.request.registry.settings["mandatory_packager_groups"]
        return [(Allow, "group:" + group, ALL_PERMISSIONS) for group in groups] + [DENY_ALL]


class QAACLFactory(ACLFactory):
    """
    Define an ACL factory for QA engineers.

    We want to allow some groups of users to be able to trigger and/or waive
    tests on all updates without being packagers/provenpackagers.
    """

    def __acl__(self) -> list:
        """
        Define an ACL factory for trigger/waive tests.

        We want to allow some groups of users to be able to trigger and/or waive
        tests on all updates without being packagers/provenpackagers.

        Returns:
            A list of ACLs that allow all permissions for the qa_groups
                defined in settings.
        """
        # Here we want to allow both packagers and QA engineers
        # More granular authorization will be performed within validators
        groups = set(
            self.request.registry.settings["mandatory_packager_groups"]
            + self.request.registry.settings["qa_groups"]
        )
        return [(Allow, "group:" + group, ALL_PERMISSIONS) for group in groups] + [DENY_ALL]


class ProtectedRequest:
    """
    A proxy to the request object.

    The point here is that you can set 'errors' on this request, but they
    will be sent to /dev/null and hidden from the real request.  Otherwise, this
    object behaves just like a normal request object.
    """

    def __init__(self, real_request: "pyramid.request.Request"):
        """
        Initialize the object to look a lot like the real_request, but hiding the errors.

        Args:
            real_request: The request we are trying to mimic, while hiding
                its errors.
        """
        # Hide errors added to this from the real request
        self.errors = Errors()
        # But proxy other attributes to the real request
        self.real_request = real_request
        for attr in ["db", "registry", "validated", "buildinfo", "identity"]:
            setattr(self, attr, getattr(self.real_request, attr))

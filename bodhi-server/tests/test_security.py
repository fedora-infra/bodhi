# Copyright 2014-2019 Red Hat, Inc. and others.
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
"""Test the bodhi.server.security module."""

from unittest import mock

from bodhi.server import security
from bodhi.server.validation import Errors
from pyramid import testing

from . import base

try:
    # Pyramid >= 2.0
    from pyramid.authorization import ALL_PERMISSIONS, DENY_ALL, Allow
except ImportError:
    # Pyramid < 2.0
    from pyramid.security import ALL_PERMISSIONS, DENY_ALL, Allow


class TestACLFactory:
    """Test the ACLFactory object."""

    def test___init__(self):
        """Ensure correct operation of the __init__() method."""
        r = testing.DummyRequest()

        f = security.ACLFactory(r)

        assert f.request is r


class TestAdminACLFactory(base.BasePyTestCase):
    """Test the AdminACLFactory object."""

    def test___acl__(self):
        """Test correct return value from the __acl__() method."""
        r = testing.DummyRequest()
        r.registry.settings = {"admin_groups": ["cool_gals", "cool_guys"]}
        f = security.AdminACLFactory(r)

        acls = f.__acl__()

        assert acls == (
            [
                (Allow, "group:cool_gals", ALL_PERMISSIONS),
                (Allow, "group:cool_guys", ALL_PERMISSIONS),
            ]
            + [DENY_ALL]
        )


class TestQAACLFactory(base.BaseTestCase):
    """Test the QAACLFactory object."""

    def test___acl__(self):
        """Test correct return value from the __acl__() method."""
        r = testing.DummyRequest()
        r.registry.settings = {
            "mandatory_packager_groups": ["packagers"],
            "qa_groups": ["fedora-ci-users"],
        }
        f = security.QAACLFactory(r)

        acls = f.__acl__()

        self.assertCountEqual(
            acls,
            [
                (Allow, "group:packagers", ALL_PERMISSIONS),
                (Allow, "group:fedora-ci-users", ALL_PERMISSIONS),
                DENY_ALL,
            ],
        )


class TestPackagerACLFactory(base.BasePyTestCase):
    """Test the PackagerACLFactory object."""

    def test___acl__(self):
        """Test correct return value from the __acl__() method."""
        r = testing.DummyRequest()
        r.registry.settings = {"mandatory_packager_groups": ["cool_gals", "cool_guys"]}
        f = security.PackagerACLFactory(r)

        acls = f.__acl__()

        assert acls == (
            [
                (Allow, "group:cool_gals", ALL_PERMISSIONS),
                (Allow, "group:cool_guys", ALL_PERMISSIONS),
            ]
            + [DENY_ALL]
        )


class TestProtectedRequest:
    """Test the ProtectedRequest class."""

    def test___init__(self):
        """Assert that __init__() properly shadows the given Request."""
        request = testing.DummyRequest()
        request.buildinfo = mock.MagicMock()
        request.db = mock.MagicMock()
        request.validated = mock.MagicMock()
        # This one shouldn't get copied.
        request.dontcopy = mock.MagicMock()

        pr = security.ProtectedRequest(request)

        for attr in ("db", "registry", "validated", "buildinfo", "identity"):
            assert getattr(pr, attr) == getattr(request, attr)

        assert isinstance(pr.errors, Errors)
        assert pr.real_request is request
        assert not hasattr(pr, "dontcopy")

# Copyright © 2018-2019 Red Hat, Inc.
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
"""Tests for bodhi.server.webapp."""

from types import SimpleNamespace
from unittest import mock

import pytest
from bodhi.server import bugs, webapp


class TestCompleteDatabaseSession:
    """Test the _complete_database_session() function."""

    def test_cleanup_exception(self):
        """Test for rollback() when there is an Exception."""
        request = SimpleNamespace(
            exception=OSError("The Internet ran out of cats."),
            unpush_bugzilla_comments=[(12345, "Update was unpushed")],
        )

        with (
            mock.patch("bodhi.server.Session") as Session_mock,
            mock.patch.object(bugs, "bugtracker") as bugtracker,
        ):
            webapp._complete_database_session(request)

        # Since there was an Exception, the session should have been rolled back and closed.
        assert Session_mock.return_value.rollback.mock_calls == [mock.call()]
        assert Session_mock.return_value.commit.mock_calls == []
        assert Session_mock.return_value.close.mock_calls == [mock.call()]
        assert Session_mock.remove.mock_calls == [mock.call()]
        bugtracker.comment.assert_not_called()

    def test_cleanup_no_exception(self):
        """Test cleanup() when there is not an Exception."""
        request = SimpleNamespace(exception=None)

        with mock.patch("bodhi.server.Session") as Session:
            webapp._complete_database_session(request)

        # Since there was no Exception, the session should have been committed and closed.
        assert Session.return_value.rollback.mock_calls == []
        assert Session.return_value.commit.mock_calls == [mock.call()]
        assert Session.return_value.close.mock_calls == [mock.call()]
        assert Session.remove.mock_calls == [mock.call()]

    def test_notify_bugzilla_after_commit(self):
        """Send unpush comments after the request commits its transaction."""
        request = SimpleNamespace(
            exception=None, unpush_bugzilla_comments=[(12345, "Update was unpushed")]
        )
        calls = mock.Mock()

        with (
            mock.patch("bodhi.server.Session") as session,
            mock.patch.object(bugs, "bugtracker") as bugtracker,
        ):
            calls.attach_mock(session.return_value.commit, "commit")
            calls.attach_mock(bugtracker.comment, "comment")
            webapp._complete_database_session(request)

        assert calls.mock_calls == [
            mock.call.commit(),
            mock.call.comment(12345, "Update was unpushed"),
        ]

    def test_failed_commit_skips_bugzilla(self):
        """Skip Bugzilla delivery and close the session if the commit fails."""
        request = SimpleNamespace(
            exception=None, unpush_bugzilla_comments=[(12345, "Update was unpushed")]
        )
        with (
            mock.patch("bodhi.server.Session") as session,
            mock.patch.object(bugs, "bugtracker") as bugtracker,
        ):
            session.return_value.commit.side_effect = OSError("Database unavailable")
            with pytest.raises(OSError, match="Database unavailable"):
                webapp._complete_database_session(request)

        bugtracker.comment.assert_not_called()
        session.return_value.close.assert_called_once_with()
        session.remove.assert_called_once_with()

    def test_bugzilla_delivery_failure_keeps_commit_and_continues(self):
        """A Bugzilla transport failure leaves the commit and other recipients intact."""
        comment = "Update was unpushed"
        request = SimpleNamespace(
            exception=None, unpush_bugzilla_comments=[(12345, comment), (67890, comment)]
        )
        remote_bug = mock.Mock()
        client = mock.Mock()
        client.getbug.side_effect = [OSError("Bugzilla unavailable"), remote_bug]

        with (
            mock.patch("bodhi.server.Session") as session,
            mock.patch.object(bugs, "bugtracker", bugs.Bugzilla()),
            mock.patch.object(
                bugs.Bugzilla, "bz", new_callable=mock.PropertyMock, return_value=client
            ),
        ):
            webapp._complete_database_session(request)

        session.return_value.commit.assert_called_once_with()
        session.return_value.rollback.assert_not_called()
        session.return_value.close.assert_called_once_with()
        assert client.getbug.call_args_list == [mock.call(12345), mock.call(67890)]
        remote_bug.addcomment.assert_called_once_with(comment)


class TestPrepareRequest:
    """Test the _prepare_request() function."""

    def test_adds_db_cleanup_callback(self):
        event = mock.MagicMock()

        webapp._prepare_request(event)

        event.request.add_finished_callback.assert_called_once_with(
            webapp._complete_database_session
        )

# Copyright © 2014-2019 Red Hat, Inc. and others.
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
"""Define the service endpoints that handle Comments."""

import math
import warnings

import bodhi.server.schemas
from bodhi.server import log
from bodhi.server.models import Build, Comment, Update, User
from bodhi.server.validation import colander_body_validator, colander_querystring_validator
from bodhi.server.validators import (
    validate_bug_feedback,
    validate_comment_id,
    validate_ignore_user,
    validate_packages,
    validate_testcase_feedback,
    validate_update,
    validate_update_owner,
    validate_updates,
    validate_username,
)
from pyramid.httpexceptions import HTTPForbidden
from pyramid.view import view_config
from sqlalchemy import LABEL_STYLE_TABLENAME_PLUS_COL, distinct, func
from sqlalchemy.sql import and_, or_

_get_comment = dict(
    request_method="GET",
    validators=(validate_comment_id,),
)
@view_config(route_name="comment", accept="application/json", renderer="json", **_get_comment)
@view_config(route_name="comment", accept="text/json", renderer="json", **_get_comment)
@view_config(
    route_name="comment",
    accept="application/javascript",
    renderer="jsonp",
    **_get_comment,
)
@view_config(route_name="comment", accept="application/atom+xml", renderer="rss", **_get_comment)
@view_config(route_name="comment", accept="text/html", renderer="comment.html", **_get_comment)
def get_comment(request):
    """
    Return a single comment from an id.

    Args:
        request (pyramid.request): The current request.
    Return:
        dict: A dictionary with key "comment" indexing the requested comment.
    """
    return dict(comment=request.validated["comment"])


validators = (
    colander_querystring_validator,
    validate_username,
    validate_update_owner,
    validate_ignore_user,
    validate_updates,
    validate_packages,
)


_list_comments = dict(
    request_method="GET",
    schema=bodhi.server.schemas.ListCommentSchema(),
    validators=validators,
)
@view_config(route_name="comments_rss", renderer="rss", **_list_comments)
@view_config(route_name="comments", accept="application/atom+xml", renderer="rss", **_list_comments)
@view_config(route_name="comments", accept="application/json", renderer="json", **_list_comments)
@view_config(route_name="comments", accept="text/json", renderer="json", **_list_comments)
@view_config(
    route_name="comments",
    accept="application/javascript",
    renderer="jsonp",
    **_list_comments,
)
@view_config(route_name="comments", accept="text/html", renderer="comments.html", **_list_comments)
def query_comments(request):
    """
    Search for comments matching given search parameters.

    Args:
        request (pyramid.request): The current request.
    Return:
        dict: A dictionary with the following key-value pairs:
            comments: An iterable with the current page of matched comments.
            page: The current page number.
            pages: The total number of pages.
            rows_per_page: The number of rows per page.
            total: The number of items matching the search terms.
            chrome: A boolean indicating whether to paginate or not.
    """
    db = request.db
    data = request.validated
    query = db.query(Comment)

    like = data.get("like")
    if like is not None:
        query = query.filter(or_(*[Comment.text.like(f"%{like}%")]))

    packages = data.get("packages")
    if packages is not None:
        query = query.join(Comment.update).join(Update.builds).join(Build.package)
        query = query.filter(or_(*[Build.package == pkg for pkg in packages]))

    since = data.get("since")
    if since is not None:
        query = query.filter(Comment.timestamp >= since)

    updates = data.get("updates")
    if updates is not None:
        query = query.filter(or_(*[Comment.update == u for u in updates]))

    update_owner = data.get("update_owner")
    if update_owner is not None:
        query = query.join(Comment.update)
        query = query.filter(or_(*[Update.user == u for u in update_owner]))

    ignore_user = data.get("ignore_user")
    if ignore_user is not None:
        query = query.filter(and_(*[Comment.user != u for u in ignore_user]))

    # don't show bodhi user comments in the web interface
    if data.get("chrome"):
        query = query.filter(and_(*[Comment.user != User.get("bodhi")]))

    user = data.get("user")
    if user is not None:
        query = query.filter(or_(*[Comment.user == u for u in user]))

    query = query.order_by(Comment.timestamp.desc())

    # We can't use ``query.count()`` here because it is naive with respect to
    # all the joins that we're doing above.
    count_query = (
        query.set_label_style(LABEL_STYLE_TABLENAME_PLUS_COL)
        .statement.with_only_columns(func.count(distinct(Comment.id)))
        .order_by(None)
    )
    total = db.execute(count_query).scalar()

    page = data.get("page")
    rows_per_page = data.get("rows_per_page")
    pages = math.ceil(total / int(rows_per_page))
    query = query.offset(rows_per_page * (page - 1)).limit(rows_per_page)

    return dict(
        comments=query.all(),
        page=page,
        pages=pages,
        rows_per_page=rows_per_page,
        total=total,
        chrome=data.get("chrome"),
    )


@view_config(
    route_name="comments",
    request_method="POST",
    schema=bodhi.server.schemas.SaveCommentSchema(),
    renderer="json",
    validators=(
        colander_body_validator,
        validate_update,
        validate_bug_feedback,
        validate_testcase_feedback,
    ),
)
def new_comment(request):
    """
    Add a new comment to an update.

    Args:
        request (pyramid.request): The current request.
    Returns:
        dict: A dictionary with two keys. "comment" indexes the new comment, and "caveats" indexes
            an iterable of messages to display to the user.
    """
    data = request.validated

    # This has already been validated at this point, but we need to ditch
    # it since the models don't care about a csrf argument.
    data.pop("csrf_token")

    update = data.pop("update")
    author = request.identity and request.identity.name
    if not author:
        # this can happen if we have a stale cached session, a 403
        # response will trigger the client to reauth:
        # https://github.com/fedora-infra/bodhi/issues/3298
        request.errors.add("body", "email", "You must provide an author")
        request.errors.status = HTTPForbidden.code
        return

    if data.get("karma_critpath", None):
        data.pop("karma_critpath")
        warnings.warn(
            "karma_critpath is not used anymore and should not be passed in new comments; "
            "date=2024-11-16",
            DeprecationWarning,
            stacklevel=2,
        )

    try:
        comment, caveats = update.comment(session=request.db, author=author, **data)
    except ValueError as e:
        request.errors.add("body", "comment", str(e))
        return
    except Exception as e:  # noqa: BLE001
        log.exception(e)
        request.errors.add("body", "comment", "Unable to create comment")
        return

    return dict(comment=comment, caveats=caveats)

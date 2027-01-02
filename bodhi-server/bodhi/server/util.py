# Copyright © 2007-2019 Red Hat, Inc. and others.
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
"""Random functions that don't fit elsewhere."""

import bz2
import configparser
import errno
import functools
import gzip
import hashlib
import json
import lzma
import os
import re
import socket
import subprocess
import tempfile
import time
import types
from collections import defaultdict
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from importlib import import_module
from textwrap import TextWrapper
from urllib.parse import urlencode

import arrow
import bleach
import colander
import libcomps
import libravatar
import librepo
import markdown
import packaging
import requests
import rpm
import zstandard
from bodhi.server import (
    DIGEST_CHARS,
    DIGEST_PREFIX,
    DIGEST_SUFFIX,
    Session,
    __version__,
    buildsys,
    ffmarkdown,
    log,
)
from bodhi.server.config import config
from bodhi.server.exceptions import RepodataException
from bs4 import BeautifulSoup
from munch import munchify
from pyramid.i18n import TranslationStringFactory

try:
    import libdnf5

    use_libdnf5 = True
except ImportError:
    use_libdnf5 = False

_ = TranslationStringFactory("bodhi")

http_session = requests.Session()


def header(x):
    """Display a given message as a heading."""
    return f"{'=' * 80}\n     {x}\n{'=' * 80}\n"


def get_rpm_header(nvr, tries=0):
    """
    Get the rpm header for a given build.

    Args:
        nvr (str): The name-version-release string of the build you want headers for.
        tries (int): The number of attempts that have been made to retrieve the nvr so far. Defaults
            to 0.
    Returns:
        dict: A dictionary mapping RPM header names to their values, as returned by the Koji client.
    Raises:
        ValueError: If no rpm headers found in koji.
    """
    tries += 1
    headers = [
        "name",
        "summary",
        "version",
        "release",
        "url",
        "description",
        "changelogtime",
        "changelogname",
        "changelogtext",
    ]
    rpmID = nvr + ".src"
    koji_session = buildsys.get_session()
    try:
        result = koji_session.getRPMHeaders(rpmID=rpmID, headers=headers)
    except Exception as e:
        msg = "Failed %i times to get rpm header data from koji for %s:  %s"
        log.warning(msg, tries, nvr, str(e))
        if tries < 3:
            # Try again...
            return get_rpm_header(nvr, tries=tries)
        else:
            # Give up for good and re-raise the failure...
            raise

    if result:
        return result

    raise ValueError(f"No rpm headers found in koji for {nvr!r}")


def build_evr(build):
    """
    Return a tuple of strings of the given build's epoch, version, and release.

    Args:
        build (dict): A dictionary representing a Koji build with keys 'epoch', 'version', and
            'release'.
    Returns:
        tuple: A 3-tuple of strings representing the given build's epoch, version, and release,
            respectively.
    """
    if not build["epoch"]:
        build["epoch"] = 0
    return tuple(map(str, (build["epoch"], build["version"], build["release"])))


def get_grouped_critpath_components(collection="master", component_type="rpm", components=None):
    """
    Return a dictionary of critical path components by group for a given collection.

    Args:
        collection (str): The collection/branch to search. Defaults to 'master'.
        component_type (str): The component type to search for. Defaults to 'rpm'.
        components (frozenset or None): The list of components we are interested in. If None (the
            default), all components for the given collection and type are returned.
    Returns:
        dict: The critpath components for the given collection and type, by group.
    Raises:
        ValueError: if the configured critpath.type does not support groups.
    """
    critpath_type = config.get("critpath.type")
    if critpath_type != "json":
        if not critpath_type:
            critpath_type = "(default)"
        raise ValueError(f"critpath.type {critpath_type} does not support groups")
    critpath_components = {}
    try:
        critpath_components = read_critpath_json(collection).get(component_type, {})
    except FileNotFoundError:
        log.warning(f"No JSON file found for collection {collection}")
    except json.JSONDecodeError:
        log.warning(f"JSON file for collection {collection} is invalid")
    if components and critpath_components:
        filtered_dict = defaultdict(list)
        for group, groupcomps in critpath_components.items():
            filteredcomps = [gcomp for gcomp in groupcomps if gcomp in components]
            if filteredcomps:
                filtered_dict[group].extend(filteredcomps)
        critpath_components = dict(filtered_dict)
    return critpath_components


def get_critpath_components(collection="master", component_type="rpm", components=None):
    """
    Return a list of critical path packages for a given collection, filtered by components.

    Args:
        collection (str): The collection/branch to search. Defaults to 'master'. Only
            has any effect when critpath_type is json.
        component_type (str): The component type to search for. Defaults to 'rpm'. Only
            has any effect when critpath_type is json.
        components (frozenset or None): The list of components we are interested in. If None (the
            default), all components for the given collection and type are returned.
    Returns:
        list: The critpath components for the given collection and type.
    """
    critpath_components = []
    critpath_type = config.get("critpath.type")
    if critpath_type != "json" and component_type != "rpm":
        log.warning(
            'The critpath.type of "%s" does not support searching for non-RPM components',
            critpath_type or "(default)",
        )

    if critpath_type == "json":
        try:
            critpath_components_grouped = read_critpath_json(collection).get(component_type, {})
            for compgroup in critpath_components_grouped.values():
                critpath_components.extend(compgroup)
        except FileNotFoundError:
            log.warning(f"No JSON file found for collection {collection}")
        except json.JSONDecodeError:
            log.warning(f"JSON file for collection {collection} is invalid")
    else:
        critpath_components = config.get("critpath_pkgs")

    # Filter the list of components down to what was requested, in case the specific path did
    # not take our request into account.
    if components is not None:
        critpath_components = [c for c in critpath_components if c in components]

    return critpath_components


def get_ccp_components(collection="rawhide", component_type="rpm", components=None):
    """
    Return a dictionary of compose-critical packages for a given collection.

    Args:
        collection (str): The collection/branch to search. Defaults to 'rawhide'.
        component_type (str): The component type to search for. Defaults to 'rpm'. Only
            has any effect when critpath_type is json.
        components (frozenset or None): The list of components we are interested in. If None (the
            default), all components for the given collection are returned.
    Returns:
        dict: The compose-critical components for the given collection and type, by variant, arch
            and type ('buildroot' or 'image'). If components is specified, only elements of the
            dict that contain any of the specified components will be present. Will be empty
            if the underlying metadata is not available.
    """
    ccp_components = {}
    try:
        ccp_components = read_ccp_json(collection).get(component_type, {})
    except FileNotFoundError:
        log.warning(f"No JSON file found for collection {collection}")
    except json.JSONDecodeError:
        log.warning(f"JSON file for collection {collection} is invalid")
    if components and ccp_components:
        filtered_dict = {}
        for variant in ccp_components:
            for arch in ccp_components[variant]:
                for typ, packages in ccp_components[variant][arch].items():
                    filtered = [pkg for pkg in packages if pkg in components]
                    if filtered:
                        if variant not in filtered_dict:
                            filtered_dict[variant] = {arch: {typ: filtered}}
                        elif arch not in filtered_dict[variant]:
                            filtered_dict[variant][arch] = {typ: filtered}
                        else:
                            filtered_dict[variant][arch][typ] = filtered
        return filtered_dict
    return ccp_components


def sanity_check_repodata(myurl, repo_type, drpms=True):
    """
    Sanity check the repodata for a given repository.

    Args:
        myurl (str): A path to a repodata directory.
        repo_type (str): This should be set to 'yum' for Yum repositories, 'module' for module
            repositories, or 'source' for source repositories.
        drpms (bool): A boolean to express if DRPMs generation is enabled.
    Raises:
        RepodataException: If the repodata is not valid or does not exist.
        ValueError: If repo_type is not an acceptable value.
    """
    if repo_type not in ("module", "source", "yum"):
        raise ValueError("repo_type must be one of module, source, or yum.")

    with tempfile.TemporaryDirectory(prefix="bodhi_repotest_") as tmpdir:
        os.mkdir(os.path.join(tmpdir, "lrodir"))

        h = librepo.Handle()
        h.setopt(librepo.LRO_REPOTYPE, librepo.LR_YUMREPO)
        h.setopt(librepo.LRO_DESTDIR, os.path.join(tmpdir, "lrodir"))

        if myurl[-1] != "/":
            myurl += "/"
        if myurl.endswith("repodata/"):
            myurl = myurl.replace("repodata/", "")

        h.setopt(librepo.LRO_URLS, [myurl])
        h.setopt(librepo.LRO_LOCAL, True)
        h.setopt(librepo.LRO_CHECKSUM, True)
        h.setopt(librepo.LRO_IGNOREMISSING, False)
        r = librepo.Result()
        try:
            h.perform(r)
        except librepo.LibrepoException as e:
            _rc, msg, _general_msg = e.args
            raise RepodataException(msg)

        repo_info = r.getinfo(librepo.LRR_YUM_REPO)
        reqparts = ["filelists", "primary", "repomd", "updateinfo"]
        # Source and module repos don't have DRPMs.
        if repo_type == "yum":
            if drpms:
                reqparts.append("prestodelta")
            reqparts.append("group")
        elif repo_type == "module":
            reqparts.append("modules")
        missing = []
        for part in reqparts:
            if part not in repo_info:
                missing.append(part)
        if missing:
            raise RepodataException(f"Required parts not in repomd.xml: {', '.join(missing)}")

        # Only yum repos have comps
        if repo_type == "yum":
            # Test comps
            comps = libcomps.Comps()
            try:
                # These are opened as context managers so that the file is closed on the way out
                # even when parsing raises. Without that, the traceback keeps this frame -- and
                # therefore the file object -- alive until it is dropped.
                #
                # createrepo_c >= 1.0 also compresses the comps file
                if repo_info["group"].endswith("xz"):
                    with lzma.open(repo_info["group"]) as comps_file:
                        xml_content = comps_file.read()
                    ret = comps.fromxml_str(xml_content.decode())
                elif repo_info["group"].endswith("gz"):
                    with gzip.open(repo_info["group"]) as comps_file:
                        xml_content = comps_file.read()
                    ret = comps.fromxml_str(xml_content.decode())
                elif repo_info["group"].endswith("zst"):
                    with zstandard.open(repo_info["group"]) as comps_file:
                        xml_content = comps_file.read()
                    ret = comps.fromxml_str(xml_content.decode())
                elif repo_info["group"].endswith("bz2"):
                    with bz2.open(repo_info["group"]) as comps_file:
                        xml_content = comps_file.read()
                    ret = comps.fromxml_str(xml_content.decode())
                else:
                    ret = comps.fromxml_f(repo_info["group"])
            except Exception:  # noqa: BLE001
                raise RepodataException("Comps file unable to be parsed")
            if len(comps.groups) < 1:
                raise RepodataException("Comps file empty")

        # Test updateinfo
        ret = subprocess.call(["zgrep", "<id/>", repo_info["updateinfo"]])
        if not ret:
            raise RepodataException("updateinfo.xml.gz contains empty ID tags")

        if use_libdnf5:
            try:
                testdir = tempfile.mkdtemp(dir=tmpdir)
                load_repo_libdnf5(testdir, myurl)
            except Exception as e:  # noqa: BLE001
                raise RepodataException(f"Error loading the repository: {e}")
        else:
            # Now call out to DNF to check if the repo is usable
            # "tests" is a list of tuples with (dnf args, expected output) to run.
            # For every test, DNF is run with the arguments, and if the expected output
            # is not found, an error is raised.
            tests = []

            if repo_type in ("yum", "source"):
                tests.append((["list", "--available"], "testrepo"))
            else:  # repo_type == 'module', verified above
                tests.append((["module", "list"], ".*"))

            for test in tests:
                dnfargs, expout = test

                # Make sure every DNF test runs in a new temp dir
                testdir = tempfile.mkdtemp(dir=tmpdir)
                output = sanity_check_repodata_dnf(testdir, myurl, *dnfargs)
                if (expout == ".*" and len(output.strip()) != 0) or (expout in output):
                    continue
                else:
                    raise RepodataException(
                        "DNF did not return expected output when running test!"
                        + f" Test: {dnfargs}, expected: {expout}, output: {output}"
                    )


def sanity_check_repodata_dnf(tempdir, myurl, *dnf_args):
    """
    Call DNF to try to parse and sanity check the repository.

    Because DNF does not provide any usable API they won't break in a year time, we just shell out
    to run some repository actions on it.

    Args:
        tempdir (str): Temporary directory that will be removed at the end.
        myurl (str): A path to a repodata directory.
        dnf_args (list): A list of arguments after DNF is set up to use the repo under test.
            Example would be ["search", "kernel"] or ["module", "list"].
    Raises:
        Exception: If the repodata is not valid or does not exist.
    """
    cmd = [
        "dnf4",
        "--disablerepo=*",
        f"--repofrompath=testrepo,{myurl}",
        "--enablerepo=testrepo",
        "--setopt=skip_if_unavailable=0",
        "--setopt=testrepo.skip_if_unavailable=0",
        "--refresh",
        "--nogpgcheck",
    ] + list(dnf_args)

    return subprocess.check_output(cmd, encoding="utf-8", stderr=subprocess.STDOUT)


def load_repo_libdnf5(tempdir, myurl):
    """
    Use libdnf5 python bindings to try to load a repository.

    Args:
        tempdir (str): Temporary directory for libdnf cache.
        myurl (str): A path to a repodata directory.
    Raises:
        Exception: If the repodata is not valid or does not exist.
    """
    base = libdnf5.base.Base()
    base_config = base.get_config()
    base_config.plugins = False
    base_config.cachedir = tempdir
    base.setup()
    repo_sack = base.get_repo_sack()
    repo = repo_sack.create_repo("testrepo")
    repo.get_config().baseurl = myurl
    repo_sack.load_repos(libdnf5.repo.Repo.Type_AVAILABLE)
    query = libdnf5.repo.RepoQuery(base)
    query.filter_enabled(True)
    repos = [r.get_id() for r in query]
    assert len(repos) == 1
    assert repos[0] == "testrepo"
    return True


def age(context, date, only_distance=False):
    """
    Return a human readable age since the given date.

    Args:
        context (mako.runtime.Context): The current template rendering context.
        date (datetime.datetime): A date you wish a human readable age since.
        nuke_ago (bool): If True, remove " ago" from the age. Defaults to False.
    Returns:
        str: A human readable age since the given date.
    """
    return arrow.get(date).humanize(only_distance=only_distance)


hardcoded_avatars = {
    "bodhi": "https://apps.fedoraproject.org/img/icons/bodhi-{size}.png",
}


def avatar(context, username, usermail, size):
    """
    Return a URL of an avatar for the given username of the given size.

    Args:
        context (mako.runtime.Context): The current template rendering context.
        username (str): The username to return an avatar URL for.
        usermail (str): The user email to return an avatar URL for.
        size (int): The size of the avatar you wish to retrieve, in unknown libravatar units.
    Returns:
        str: A URL to an avatar for the given username.
    """
    # Handle some system users
    # https://github.com/fedora-infra/bodhi/issues/308
    if username in hardcoded_avatars:
        return hardcoded_avatars[username].format(size=size)

    # context is a mako context object
    request = context["request"]
    https = request.registry.settings.get("libravatar_prefer_tls")
    email = "default" if not usermail else usermail

    @request.cache.cache_on_arguments()
    def get_libravatar_url(email, https, size):
        log.debug(f"Refreshing avatar cache for {email}")
        return libravatar.libravatar_url(
            email=email,
            https=https,
            size=size,
            default="retro",
        )

    def work(email, size):
        if config.get("libravatar_enabled"):
            if config.get("libravatar_dns"):
                return get_libravatar_url(email, https, size)
            else:
                query = urlencode({"s": size, "d": "retro"})
                hash = hashlib.sha256(email.lower().encode("utf-8")).hexdigest()
                template = "https://seccdn.libravatar.org/avatar/%s?%s"
                return template % (hash, query)

        return "libravatar.org"

    return work(email, size)


def splitter(value):
    """
    Parse a string or list of comma or space delimited builds, returning a list of the values.

    Examples:
        >>> util.splitter('one,two,,three,')
        ['one', 'two', 'three']
        >>> util.splitter(['one,two,,three,,', 'four'])
        ['one', 'two', 'three', 'four']

    Args:
        value (str, colander.null, or iterable): The value to interpret as a list.
    Returns:
        list: A list of strings.
    """
    if value == colander.null:
        return
    if isinstance(value, str):
        value = [value]

    items = []
    for v in value:
        if isinstance(v, str):
            for item in v.replace(",", " ").split():
                items.append(item)  # noqa: PERF402

        elif v is not None:
            items.append(v)

    return items


def version(context=None):
    """
    Return the Bodhi server's version.

    Args:
        context (mako.runtime.Context or None): Unused. Defaults to None.
    Returns:
        str: The Bodhi server's version.
    """
    return __version__


def hostname(context=None):
    """
    Return the Bodhi server's hostname.

    Args:
        context (mako.runtime.Context or None): Unused. Defaults to None.
    Returns:
        str: The Bodhi server's hostname.
    """
    return socket.gethostname()


def markup(context, text, bodhi=True):
    """
    Return HTML from a markdown string.

    Args:
        context (mako.runtime.Context): Unused.
        text (str): Markdown text to be converted to HTML.
        bodhi (bool): Enable or disable Bodhi markup extensions.
    Returns:
        str: HTML representation of the markdown text.
    """
    markdown_attrs = {
        "img": ["src", "alt", "title"],
        "a": ["href", "alt", "title"],
        "div": ["class"],
    }
    markdown_tags = [
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "b",
        "i",
        "strong",
        "em",
        "tt",
        "p",
        "br",
        "span",
        "div",
        "blockquote",
        "code",
        "hr",
        "pre",
        "ul",
        "ol",
        "li",
        "dd",
        "dt",
        "img",
        "a",
    ]
    if packaging.version.parse(bleach.__version__) >= packaging.version.parse("6.0.0"):
        markdown_tags = set(markdown_tags)

    extensions = ["pymdownx.superfences"]
    if bodhi is True:
        extensions.append(ffmarkdown.BodhiExtension())
    markdown_text = markdown.markdown(text, extensions=extensions)

    # previously, we linkified text in ffmarkdown.py, but this was causing issues like #1721
    # so now we use the bleach linkifier to do this for us.
    markdown_text = bleach.linkify(markdown_text, parse_email=True)

    # previously, we used the Safe Mode in python-markdown to strip all HTML
    # tags. Safe Mode is deprecated, so we now use Bleach to sanitize all HTML
    # tags after running it through the markdown parser
    return bleach.clean(markdown_text, tags=markdown_tags, attributes=markdown_attrs)


def type2color(context, t):
    """
    Return a color to render the given UpdateType with.

    Args:
        context (mako.runtime.Context): The current template rendering context.
        t (bodhi.server.models.UpdateType): The UpdateType you wish to choose a color for.
    Returns:
        str: A string in the format rgba(RED, GREEN, BLUE, ALPHA), where RED, GREEN, BLUE,
            and ALPHA are replaced with numerical values to represent a color.
    """
    t = str(t)
    cls = {
        "bugfix": "rgba(150,180,205,0.5)",
        "security": "rgba(205,150,180,0.5)",
        "newpackage": "rgba(150,205,180,0.5)",
        "enhancement": "rgba(205,205,150,0.5)",
        "default": "rgba(200,200,200,0.5)",
    }
    return cls[t] if t in cls else cls["default"]


def type2icon(context, kind):
    """
    Render the given UpdateType as a span containing an icon.

    Args:
        context (mako.runtime.Context): Unused.
        severity (bodhi.server.models.UpdateType): The UpdateType to render as a span
            tag.
    Returns:
        str: An HTML span tag representing the UpdateType.
    """
    kind = str(kind)

    if kind[0].lower() in "aeiou":
        kind_article = "an"
    else:
        kind_article = "a"

    fontawesome = {
        "security": "fa-shield",
        "bugfix": "fa-bug",
        "newpackage": "fa-archive",
        "enhancement": "fa-bolt",
        "unspecified": "fa-circle-o",
    }.get(kind)

    span = (
        "<span data-toggle='tooltip' "
        "title='This is %s %s update'><i class='fa fa-fw %s'></i></span>"
    )
    return span % (kind_article, kind, fontawesome)


def pages_list(context, page, pages):
    """
    Return a list of page numbers to display in pagination lists.

    Args:
        context (mako.runtime.Context): Unused.
        page (int): The current page number.
        pages (int): The total number of pages.
    Returns:
        list: A list of page numbers that should be displayed to the user.
    """
    margin = 4
    num_pages = (2 * margin) + 1

    if page <= margin + 1:
        # Current `page` is close to the beginning of `pages`
        min_page = 1
        max_page = min(pages, num_pages)

    elif (pages - page) >= margin:
        min_page = max(page - margin, 1)
        max_page = min(page + margin, pages)

    else:
        # Current `page` is close to the end of `pages`
        max_page = min(pages, page + margin)
        min_page = max(max_page - (num_pages - 1), 1)

    therange = list(range(min_page, max_page + 1))
    if max_page != pages:
        therange = therange + ["...", pages]
    if min_page != 1:
        therange = [1, "..."] + therange

    return therange


def page_url(context, page):
    """
    Return a paginated version of the request URL with the given page.

    Args:
        context (mako.runtime.Context): The current template context, used to get the current path
            URL.
        page (str): The requested page number.
    Returns:
        str: The current path appended with a GET query for the requested page.
    """
    request = context.get("request")
    params = request.params.mixed()
    params["page"] = page
    return f"{request.path_url}?{urlencode(params, doseq=True)}"


def bug_link(context, bug, short=False):
    """
    Form a URL to a given bugzilla bug.

    Args:
        context: Unused.
        short (bool): If False, includes the title of the bug in the response, or a spinner if the
            title is unknown. If True, only returns the anchor tag. Defaults to False.
    Returns:
        str: The requested link.
    """
    url = config.get("buglink") % str(bug.bug_id)
    link = f"<a target='_blank' href='{url}' class='notblue'>BZ#{bug.bug_id}</a>"
    if not short:
        if bug.title:
            # We're good, but we do need to clean the bug title in case it contains malicious
            # tags. See CVE-2017-1002152: https://github.com/fedora-infra/bodhi/issues/1740
            link = link + " " + bleach.clean(bug.title, tags=[], attributes=[])
        else:
            # Otherwise, the backend is async grabbing the title from rhbz, so
            link = link + " <i class='fa fa-spinner fa-spin fa-fw'></i>"

    return link


def testcase_link(context, test, short=False):
    """
    Form a URL to a given test description.

    Args:
        context: Unused.
        test (bodhi.server.models.TestCase): The test case you wish to have a link to.
        short (bool): If False, returns "Test Case " then the HTML anchor tag with the link. If
            True, only returns the anchor tag. Defaults to False.
    Returns:
        str: The requested link.
    """
    url = config.get("test_case_base_url") + test.name
    display = test.name.replace("QA:Testcase ", "")
    link = f"<a target='_blank' href='{url}' class='font-weight-bolder'>{display}</a>"
    if not short:
        link = "Test Case " + link
    return link


def can_waive_test_results(context, update):
    """
    Return True or False if the test results can be waived on an update.

    Args:
        context (mako.runtime.Context): The current template rendering context. Unused.
        update (bodhi.server.models.Update): The Update on which we are going to waive test results.
    Returns:
        bool: Indicating if the test results can be waived on the given update.
    """
    return (
        config.get("test_gating.required")
        and not update.test_gating_passed
        and config.get("waiverdb.access_token")
        and update.status.description != "stable"
    )


def can_trigger_tests(context, update):
    """
    Return True or False if we should be able to trigger tests.

    Args:
        context (mako.runtime.Context): The current template rendering context. Unused.
        update (bodhi.server.models.Update): The Update on which we are going to waive test results.
    Returns:
        bool: Indicating if the test results can be triggered on the given update.
    """
    return config.get("test_gating.required")


def sorted_builds(builds):
    """
    Sort the given builds by their NVRs.

    Args:
        builds (iterable): The builds you wish to sort by NVR.
    Returns:
        list: A list of Builds sorted by NVR.
    """
    key_function = functools.cmp_to_key(rpm.labelCompare)
    return sorted(builds, key=lambda x: key_function(x.get_n_v_r()), reverse=True)


def sorted_updates(updates):
    """
    Sort the given iterable of Updates so the highest version appears last.

    Order our updates so that the highest version gets tagged last so that
    it appears as the 'latest' in koji.

    Args:
        updates (iterable): An iterable of bodhi.server.models.Update objects to be sorted.
    Returns:
        tuple: A 2-tuple of lists. The first list contains builds that should be tagged
            synchronously in a specific order. The second list can be tagged asynchronously in koji
            with a multicall.
    """
    builds = defaultdict(set)
    sync, async_ = [], []
    for update in updates:
        for build in update.builds:
            builds[build.nvr_name].add(build)
    # The sorted here is so we actually have a way to test this
    # Otherwise, we would be depending on the way Python orders dict keys
    for package in sorted(builds.keys()):
        if len(builds[package]) > 1:
            for build in sorted_builds(builds[package])[::-1]:
                if build.update not in sync:
                    sync.append(build.update)
                if build.update in async_:
                    async_.remove(build.update)
        else:
            build = next(iter(builds[package]))
            if build.update not in async_ and build.update not in sync:
                async_.append(build.update)
    log.info("sync = %s", [up.alias for up in sync])
    log.info("async_ = %s", [up.alias for up in async_])
    if not (len(set(sync) & set(async_)) == 0 and len(set(sync) | set(async_)) == len(updates)):
        # There should be absolutely no way to hit this code path, but let's be paranoid, and check
        # every run, to make sure no update gets left behind.
        # It makes sure that there is no update in sync AND async, and that the combination of
        # sync OR async_ is the full set of updates.
        raise Exception("ERROR! SYNC+ASYNC != UPDATES! sorted_updates failed")  # noqa: TRY002
    return sync, async_


def cmd(cmd, cwd=None, raise_on_error=False):
    """
    Run the given command in a subprocess.

    Args:
        cmd (list): The command to be run. This is expressed as a list to be
            passed directly to subprocess.Popen().
        cwd (str or None): The current working directory to use when launching the
            subprocess.
        raise_on_error (bool): If True, raise a RuntimeError if the command's exit code is non-0.
            Defaults to False.
    Returns:
        tuple: A 3-tuple of the standard output (str), standard error (str), and the
            process's return code (int).
    Raises:
        RuntimeError: If exception is True and the command's exit code is non-0.
    """
    log.debug("Running {}".format(" ".join(cmd)))
    # Popen is used as a context manager so that stdout and stderr are closed and the child is
    # reaped even if communicate() raises. Otherwise the Popen object would be abandoned with its
    # pipes still open, and CPython would park the still-running child in subprocess._active,
    # holding both file descriptors for the lifetime of this process.
    with subprocess.Popen(
        cmd, cwd=cwd, shell=False, stdout=subprocess.PIPE, stderr=subprocess.PIPE
    ) as p:
        out, err = p.communicate()
    output = f"{out}\n{err}"
    if p.returncode != 0:
        msg = "{} returned a non-0 exit code: {}".format(" ".join(cmd), p.returncode)
        log.error(msg)
        log.error(output)
        if raise_on_error:
            raise RuntimeError(msg)
    elif out or err:
        log.debug(f"subprocess output: {output}")
    return out, err, p.returncode


class TransactionalSessionMaker:
    """Provide a transactional database scope around a series of operations."""

    @contextmanager
    def __call__(self):
        """
        Manage a database Session object for the life of the context.

        Yields a database Session object, then either commits the transaction if there were no
        Exceptions or rolls back the transaction. In either case, it also will close and remove the
        Session.
        """
        session = Session()
        try:
            yield session
            session.commit()
        except Exception:
            # It is possible for session.rollback() to raise Exceptions, so we will wrap it in an
            # Exception handler as well so we can log the rollback failure and still raise the
            # original Exception.
            try:
                session.rollback()
            except Exception:  # noqa: BLE001
                log.exception("An Exception was raised while rolling back a transaction.")
            raise
        finally:
            self._end_session()

    def _end_session(self):
        """
        Close and remove the session.

        This has been split off the main __call__ method to make it easier to
        mock it out in unit tests.
        """
        Session.remove()


transactional_session_maker = TransactionalSessionMaker


def sort_severity(value):
    """
    Map a given UpdateSeverity string representation to a numerical severity value.

    This is used to sort severities from low to high.

    Args:
        value (str): The human readable UpdateSeverity string.
    Returns:
        int: A number representing the sorting order of the given UpdateSeverity string, or 99 if an
            unknown value is given.
    """
    value_map = {"unspecified": 1, "low": 2, "medium": 3, "high": 4, "urgent": 5}

    return value_map.get(value, 99)


def severity_updateinfo_str(value):
    """
    Convert a severity level into one apt for inclusion in the updateinfo XML.

    These values are compatible with RHEL repodata to make it easier to write
    portable clients.

    Args:
        value (str): The Bodhi severity to be mapped to a repodata severity string.
    Returns:
        str: A severity string to be included in repodata.
    """
    severity_map = {
        "unspecified": "None",
        "low": "Low",
        "medium": "Moderate",
        "high": "Important",
        "urgent": "Critical",
    }
    return severity_map.get(value, "None")


def read_critpath_json(collection):
    """
    Read the JSON format critical path information for the collection.

    Args:
        collection (str): The collection to read information for.
    Returns:
        dict: A dict with critpath groups as keys, and lists of packages as values.
    Raises:
        FileNotFoundError: If there is no file for the requested collection.
        json.JSONDecodeError: If the file is not valid JSON.
    """
    jsonpath = config.get("critpath.jsonpath")
    jsonfile = os.path.join(jsonpath, f"{collection}.json")
    with open(jsonfile, "r", encoding="utf-8") as jsonfh:
        return json.load(jsonfh)


def read_ccp_json(collection):
    """
    Read the JSON format compose critical package information for the collection.

    Args:
        collection (str): The collection to read information for.
    Returns:
        dict: A dict with variants as keys. The values are themselves dicts, with arches as
            keys. The values are again dicts, each with two keys - "buildroot" and "image" -
            and values as lists, containing the compose critical source package names of that
            type, for that arch, for that variant.
    Raises:
        FileNotFoundError: If there is no file for the requested collection.
        json.JSONDecodeError: If the file is not valid JSON.
    """
    jsonpath = config.get("critpath.jsonpath")
    jsonfile = os.path.join(jsonpath, f"{collection}-ccp-source.json")
    with open(jsonfile, "r", encoding="utf-8") as jsonfh:
        return json.load(jsonfh)


def call_api(
    api_url, service_name, error_key=None, method="GET", data=None, headers=None, retries=0
):
    """
    Perform an HTTP request with response type and error handling.

    Args:
        api_url (str): The URL to query.
        service_name (str): The service name being queried (used to form human friendly error
            messages).
        error_key (str): The key that indexes error messages in the JSON body for the given
            service. If this is set to None, the JSON response will be used as the error message.
        method (str): The HTTP method to use for the request. Defaults to ``GET``.
        data (dict): Query string parameters that will be sent along with the request to the server.
        headers (dict): The headers to send along with the request.
        retries (int): The number of times to retry, each after a 1 second sleep, if we get a
            non-200 HTTP code. Defaults to 3.
    Returns:
        dict: A dictionary representing the JSON response from the remote service.
    Raises:
        RuntimeError: If the server did not give us a 200 code.
    """
    if data is None:
        data = {}
    log.debug("Querying url: %s", api_url)
    if method == "POST":
        if headers is None:
            headers = {"Content-Type": "application/json"}
        base_error_msg = (
            "Bodhi failed to send POST request to {0} at the following URL "
            '"{1}". The status code was "{2}".'
        )
        rv = http_session.post(api_url, headers=headers, data=json.dumps(data), timeout=60)
    else:
        base_error_msg = (
            "Bodhi failed to get a resource from {0} at the following URL "
            '"{1}". The status code was "{2}".'
        )
        rv = http_session.get(api_url, timeout=60)

    if rv.status_code >= 200 and rv.status_code < 300:
        return rv.json()
    elif retries:
        time.sleep(1)
        return call_api(api_url, service_name, error_key, method, data, headers, retries - 1)
    elif rv.status_code == 500:
        log.debug(rv.text)
        # There will be no JSON with an error message here
        error_msg = base_error_msg.format(service_name, api_url, rv.status_code)
        log.error(error_msg)
        raise RuntimeError(error_msg)
    else:
        log.debug(rv.text)
        # If it's not a 500 error, we can assume that the API returned an error
        # message in JSON that we can log
        try:
            rv_error = rv.json()
            if error_key is not None:
                rv_error = rv_error.get(error_key)
        except ValueError:
            rv_error = ""
        error_msg = base_error_msg.format(service_name, api_url, rv.status_code)
        error_msg = f'{error_msg} The error was "{rv_error}".'
        log.error(error_msg)
        raise RuntimeError(error_msg)


def pagure_api_get(pagure_api_url):
    """
    Perform a GET request against Pagure.

    Args:
        pagure_api_url (str): The URL to GET, including query parameters.
    Returns:
        dict: A dictionary response representing the API response's JSON.
    Raises:
        RuntimeError: If the server did not give us a 200 code.
    """
    return call_api(pagure_api_url, service_name="Pagure", error_key="error", retries=3)


def greenwave_api_post(greenwave_api_url, data):
    """
    Post a request to Greenwave.

    Args:
        greenwave_api_url (str): The URL to query.
        data (dict): The parameters to send along with the request.
    Returns:
        dict: A dictionary response representing the API response's JSON.
    Raises:
        RuntimeError: If the server did not give us a 200 code.
    """
    # There is no error_key specified because the error key is not consistent
    # based on the error message
    return call_api(
        greenwave_api_url, service_name="Greenwave", method="POST", data=data, retries=3
    )


def waiverdb_api_post(waiverdb_api_url, data):
    """
    Post a request to WaiverDB.

    Args:
        waiverdb_api_url (str): The URL to query.
        data (dict): The parameters to send along with the request.
    Returns:
        dict: A dictionary response representing the API response's JSON.
    Raises:
        RuntimeError: If the server did not give us a 200 code.
    """
    # There is no error_key specified because the error key is not consistent
    # based on the error message
    return call_api(
        waiverdb_api_url,
        service_name="WaiverDB",
        method="POST",
        data=data,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {config.get('waiverdb.access_token')}",
        },
    )


class no_autoflush:
    """
    A content manager that disables sqlalchemy's autoflush, restoring it afterwards.

    Adapted from https://bitbucket.org/zzzeek/sqlalchemy/wiki/UsageRecipes/DisableAutoflush
    """

    def __init__(self, session):
        """
        Store the session and remember its entrant state.

        Args:
            session (sqlalchemy.orm.session.Session): The session to disable autoflush on.
        """
        self.session = session
        self.autoflush = session.autoflush

    def __enter__(self):
        """Disable autoflush."""
        self.session.autoflush = False

    def __exit__(self, *args, **kwargs):
        """Restore autoflush to its entrant state. Args unused."""
        self.session.autoflush = self.autoflush


def _get_build_repository_and_digest(build):
    """
    Return the registry repository and container digest from the container's pull string.

    Example -
    'candidate-registry.fedoraproject.org/myrepo@sha256:<hash>' => 'myrepo', 'sha256:<hash>.

    Args:
        build (bodhi.server.models.Build): A Build representing a container or flatpak.
    Returns:
        str: The registry repository name for the build.
    """
    koji = buildsys.get_session()
    koji_build = koji.getBuild(build.nvr)

    pull_specs = koji_build["extra"]["typeinfo"]["image"]["index"]["pull"]
    digest_pull_spec = next(spec for spec in pull_specs if "@" in spec)

    base, digest = digest_pull_spec.split("@", 1)
    _server, repository = base.split("/", 1)

    return repository, digest


def make_valid_container_tag(original_tag):
    """
    Create a valid container tag from an arbitrary string.

    Turns an arbitrary string (typically a koji 'version' or 'version-release' string),
    into a valid OCI registry tag. This operation isn't reversable - multiple
    tags might end up as the same thing. For example, 1.0_a5', '1.0^a5', and '1.0~a5'
    all end up as '1.0_a5'.

    Args:
        original_tag: str: an arbitrary string
    Returns:
        str: a valid OCI registry tag based on original tag
    """
    # https://github.com/opencontainers/distribution-spec/blob/main/spec.md#pulling-manifests
    #
    #    Throughout this document, <reference> as a tag MUST be at most 128 characters in length
    #    and MUST match the following regular expression
    #
    #  [a-zA-Z0-9_][a-zA-Z0-9._-]{0,127}

    # Replace invalid characters with _
    new_tag = re.sub(r"^[^a-zA-Z0-9_]|[^a-zA-Z0-9._-]", "_", original_tag)

    # Truncate to 128 characters
    return new_tag[0:128]


def copy_container(build, destination_registry=None, destination_tag=None):
    """
    Copy a ContainerBuild from the source registry to a destination registry under the given tag.

    Args:
        build (bodhi.server.models.ContainerBuild): The build you wish to copy from the source tag
            to the destination tag.
        destination_registry (str or None): The registry to copy the build into. If None (the
            default), the container.destination_registry setting is used.
        destination_tag (str or None): The destination tag you wish to copy the source image to. If
            None (the default), the build's version and release are used to form the destination
            tag.
    Raises:
        RuntimeError: If skopeo returns a non-0 exit code.
    """
    source_registry = config["container.source_registry"]

    repository, digest = _get_build_repository_and_digest(build)
    source_url = _container_image_url(source_registry, repository, digest=digest)

    if destination_tag is None:
        destination_tag = f"{build.nvr_version}-{build.nvr_release}"

    destination_registry_list = []
    if destination_registry:
        destination_registry_list.append(destination_registry)
    else:
        destination_registry_list = config["container.destination_registry"]

    for dr in destination_registry_list:
        destination_url = _container_image_url(
            dr, repository, tag=make_valid_container_tag(destination_tag)
        )

        skopeo_cmd = [config.get("skopeo.cmd"), "copy", source_url, destination_url]
        if config.get("skopeo.extra_copy_flags"):
            for flag in reversed(config.get("skopeo.extra_copy_flags").split(",")):
                skopeo_cmd.insert(2, flag)
        cmd(skopeo_cmd, raise_on_error=True)


def _container_image_url(registry, repository, *, tag=None, digest=None):
    """
    Return a URL suitable for use in Skopeo for copying or deleting container images.

    For example, this can return a URL like
    docker://registry.fedoraproject.org/f27/httpd:0-3.f27container if tag is None, or
    docker://registry.fedoraproject.org/f27/httpd:build is tag is 'build'.

    Args:
        repository (str): the repository name in the registry, extracted from Koji metadata
        registry (str): The registry you want a URL for.
        tag (str or None): The tag in the registry you want to reference.
    Returns:
        str: A URL referencing the given build and tag in the given registry.
    """
    if tag:
        return f"docker://{registry}/{repository}:{tag}"
    else:
        return f"docker://{registry}/{repository}@{digest}"


def get_absolute_path(location):
    """
    Return an absolute path in filesystem for a relative path value.

    For example, location 'bodhi.server:templates' can return something like:
        /home/bodhi/bodhi/server/templates/

    Args:
        location (str): The relative path you want to convert.
    Returns:
        str: An absolute path in the filesystem referencing to the given directory.
    """
    module, final = location.split(":")
    base = os.path.dirname(import_module(module).__file__)
    return base + "/" + final


def pyfile_to_module(filename: str, modname: str, silent: bool = False) -> types.ModuleType | bool:
    """Create a Python module from a Python file.

    This function behaves as if the file was imported as module. Copied from Flask's
    ``flask.config.Config.from_pyfile`` method.

    Args:
        filename: the filename to load.  This can either be an
                  absolute filename or a filename relative to the
                  current working directory.
        modname: the name of the module that will be produced.
        silent: set to ``True`` if you want silent failure for missing
                files.
    """
    filename = os.path.join(os.getcwd(), filename)
    d = types.ModuleType(modname)
    d.__file__ = filename
    try:
        with open(filename) as config_file:
            exec(compile(config_file.read(), filename, "exec"), d.__dict__)  # noqa: S102
    except OSError as e:
        if silent and e.errno in (errno.ENOENT, errno.EISDIR):
            return False
        e.strerror = f"Unable to load file ({e.strerror})"
        raise
    return d


def json_escape(text: str) -> str:
    """Escape double quotes for JSON.parse compatibility.

    Args:
        text: The text to sanitize.
    Returns:
        Escaped text.
    """
    return text.replace('"', '\\"')


def build_names_by_type(builds: list) -> defaultdict:
    """Produce a dict of package names by type from a list of builds.

    Args:
        builds (list): The list of builds to parse.
    Returns:
        defaultdict: A dict with package types as keys and lists of names as values.
    """
    components = defaultdict(list)
    for build in builds:
        ptype = build.package.type.value
        pname = build.package.name
        components[ptype].append(pname)
    return components


def eol_releases(days: int = 30) -> list:
    """
    Return a list of releases that are approaching EOL.

    Args:
        days: days before EOL
    Returns:
        A list of tuples in the format (release.long_name, release.eol).
    """
    from bodhi.server.models import Release, ReleaseState

    active_releases = (
        Release.query.filter(Release.state.not_in([ReleaseState.disabled, ReleaseState.archived]))
        .filter(Release.eol.is_not(None))
        .order_by(Release.eol.asc())
    )

    eol_releases = []
    for release in active_releases:
        if release.eol - datetime.now(UTC).date() < timedelta(days=days):
            eol_releases.append((release.long_name, release.eol))

    return eol_releases


def markdown_to_text(markdown_string: str) -> str:
    """
    Convert a markdown string to plaintext.

    Credit about this method goes to Github gist at
    https://gist.github.com/lorey/eb15a7f3338f959a78cc3661fbc255fe

    Args:
        markdown_string: a markdown formatted text.
    Returns:
        Text with markdown tags stripped out.
    """
    html = markdown.markdown(markdown_string, extensions=["fenced_code"])

    # extract text
    soup = BeautifulSoup(html, "html.parser")
    text = "".join(soup.find_all(string=True))

    return text


def wrap_text(
    text: str, width: int = 80, initial_indent: str = "", subsequent_indent: str = "", **kwargs
) -> str:
    """
    Wrap text to the specified line length preserving existing newlines.

    Args:
        text: the text that needs to be wrapped.
        width: the maximum line length.
    Returns:
        Text wrapped at the desired length.
    """
    wrapper = TextWrapper(width=width, subsequent_indent=subsequent_indent, **kwargs)

    paragraphs = []
    for i, paragraph in enumerate(text.splitlines()):
        paragraphs.extend(
            wrapper.wrap(
                f"{not i and initial_indent or ''}{i and subsequent_indent or ''}{paragraph}"
            )
        )

    return "\n".join(paragraphs)


def get_createrepo_config(rel):
    """
    Load and return createrepo_c settings defined for a Release.

    Args:
        rel: the Release for which we want to retrieve settings.
    Returns:
        A munchified object with createrepo_c settings.
    """
    configfile = None
    configpath = config.get("createrepo_c_config")
    if os.path.exists(configpath):
        try:
            configfile = configparser.ConfigParser()
            configfile.read(configpath)
            log.info(f"Loaded createrepo_c config from {configpath}.")
        except Exception:  # noqa: BLE001
            configfile = None
            log.error(f"Error reading {configpath}.")
    if not configfile:
        log.warning("No createrepo_c config file found.")
        return munchify(
            {
                "uinfo_comp": "XZ",
                "repodata_comp": "",
                "general_comp": False,
                "zchunk": True,
                "drpms_enabled": True,
                "sqlite_enabled": True,
                "compatibility": False,
            }
        )
    if f"release.{rel.name}" in configfile.sections():
        log.info(f"Using custom createrepo_c config for {rel.name}.")
        return munchify(
            {
                "uinfo_comp": configfile[f"release.{rel.name}"].get("updateinfo-compress-type"),
                "repodata_comp": configfile[f"release.{rel.name}"].get(
                    "repodata-compress-type", None
                ),
                "general_comp": configfile[f"release.{rel.name}"].getboolean("general-compress"),
                "zchunk": configfile[f"release.{rel.name}"].getboolean("zchunk"),
                "drpms_enabled": configfile[f"release.{rel.name}"].getboolean("drpms_enabled"),
                "sqlite_enabled": configfile[f"release.{rel.name}"].getboolean("sqlite_enabled"),
                "compatibility": configfile[f"release.{rel.name}"].getboolean("compatibility"),
            }
        )
    elif f"prefix.{rel.id_prefix}" in configfile.sections():
        log.info(f"Using custom createrepo_c config for {rel.id_prefix}.")
        return munchify(
            {
                "uinfo_comp": configfile[f"prefix.{rel.id_prefix}"].get("updateinfo-compress-type"),
                "repodata_comp": configfile[f"prefix.{rel.id_prefix}"].get(
                    "repodata-compress-type", None
                ),
                "general_comp": configfile[f"prefix.{rel.id_prefix}"].getboolean(
                    "general-compress"
                ),
                "zchunk": configfile[f"prefix.{rel.id_prefix}"].getboolean("zchunk"),
                "drpms_enabled": configfile[f"prefix.{rel.id_prefix}"].getboolean("drpms_enabled"),
                "sqlite_enabled": configfile[f"prefix.{rel.id_prefix}"].getboolean(
                    "sqlite_enabled"
                ),
                "compatibility": configfile[f"prefix.{rel.id_prefix}"].getboolean("compatibility"),
            }
        )
    else:
        log.info("Using createrepo_c defaults config.")
        return munchify(
            {
                "uinfo_comp": configfile["DEFAULT"].get("updateinfo-compress-type"),
                "repodata_comp": configfile["DEFAULT"].get("repodata-compress-type", None),
                "general_comp": configfile["DEFAULT"].getboolean("general-compress"),
                "zchunk": configfile["DEFAULT"].getboolean("zchunk"),
                "drpms_enabled": configfile["DEFAULT"].getboolean("drpms_enabled"),
                "sqlite_enabled": configfile["DEFAULT"].getboolean("sqlite_enabled"),
                "compatibility": configfile["DEFAULT"].getboolean("compatibility"),
            }
        )


def security_digest_filename(release_name: str) -> str:
    """Return the name of the security digest file of a release."""
    return f"{DIGEST_PREFIX}{release_name.lower()}{DIGEST_SUFFIX}"


def security_digest_path(name: str) -> str | None:
    """Return the path of the digest with the given name, or None if it can't be served."""
    if (
        not name.startswith(DIGEST_PREFIX)
        or not name.endswith(DIGEST_SUFFIX)
        or len(name) <= len(DIGEST_PREFIX) + len(DIGEST_SUFFIX)
        or not set(name) <= DIGEST_CHARS
    ):
        return None
    base = os.path.realpath(config["security_digest_dir"])
    path = os.path.realpath(os.path.join(base, name))
    if not path.startswith(base + os.sep):
        return None
    return path


def has_security_digest(context, release_name):
    """
    Check if a security digest file exists for the Release.

    Args:
        context (mako.runtime.Context): Unused.
        release_name (bodhi.server.models.Release): The release to look for.
    Returns:
        bool: True if the digest file exists and can be served, False otherwise.
    """
    path = security_digest_path(security_digest_filename(release_name))
    return path is not None and os.path.isfile(path)


def security_digest_url(context, release_name):
    """
    Return the URL of the security digest of the Release.

    Args:
        context (mako.runtime.Context): The current template rendering context.
        release_name (str): The name of the release the digest refers to.
    Returns:
        str: The URL of the digest file.
    """
    return context["request"].route_url(
        "security_digest", filename=security_digest_filename(release_name)
    )

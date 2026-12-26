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
import gzip
import os
import shutil
import subprocess
import sys
import tempfile
from datetime import UTC, datetime, timedelta
from unittest import mock
from xml.etree import ElementTree

import bleach
import createrepo_c
import packaging
import pytest
from bodhi.server import models, util
from bodhi.server.config import config
from bodhi.server.exceptions import RepodataException
from bodhi.server.models import ReleaseState, TestGatingStatus, Update
from munch import munchify
from webob.multidict import MultiDict

from . import base


class TestAvatar:
    """Test the avatar() function."""

    def test_libravatar_disabled(self):
        """If libravatar_enabled is False, libravatar.org should be returned."""
        config["libravatar_enabled"] = False
        context = {"request": mock.MagicMock()}
        context["request"].identity = munchify(
            {
                "name": "bowlofeggs",
                "email": "bowlofeggs@bodhi-dev.example.com",
            }
        )

        def cache_on_arguments():
            """A fake cache - we aren't testing this so let's just return f."""
            return lambda x: x

        context["request"].cache.cache_on_arguments = cache_on_arguments

        avatar = util.avatar(context, "bowlofeggs", "bowlofeggs@bodhi-dev.example.com", 50)
        assert avatar == "libravatar.org"

    @mock.patch("bodhi.server.util.libravatar.libravatar_url", return_value="cool url")
    def test_libravatar_dns_set_ssl_false(self, libravatar_url):
        """Test the correct return value when libravatar_dns is set in config."""
        config.update(
            {
                "libravatar_enabled": True,
                "libravatar_dns": True,
                "libravatar_prefer_tls": False,
            }
        )
        context = {"request": mock.MagicMock()}
        context["request"].registry.settings = config
        context["request"].identity = munchify(
            {
                "name": "bowlofeggs",
                "email": "bowlofeggs@bodhi-dev.example.com",
            }
        )

        def cache_on_arguments():
            """A fake cache - we aren't testing this so let's just return f."""
            return lambda x: x

        context["request"].cache.cache_on_arguments = cache_on_arguments

        avatar = util.avatar(context, "bowlofeggs", "bowlofeggs@bodhi-dev.example.com", 50)
        assert avatar == "cool url"
        libravatar_url.assert_called_once_with(
            email="bowlofeggs@bodhi-dev.example.com", https=False, size=50, default="retro"
        )

    @mock.patch("bodhi.server.util.libravatar.libravatar_url", return_value="cool url")
    def test_libravatar_dns_set_ssl_true(self, libravatar_url):
        """Test the correct return value when libravatar_dns is set in config."""
        config.update(
            {
                "libravatar_enabled": True,
                "libravatar_dns": True,
                "libravatar_prefer_tls": True,
            }
        )
        context = {"request": mock.MagicMock()}
        context["request"].registry.settings = config
        context["request"].identity = munchify(
            {
                "name": "bowlofeggs",
                "email": "bowlofeggs@bodhi-dev.example.com",
            }
        )

        def cache_on_arguments():
            """A fake cache - we aren't testing this so let's just return f."""
            return lambda x: x

        context["request"].cache.cache_on_arguments = cache_on_arguments

        avatar = util.avatar(context, "bowlofeggs", "bowlofeggs@bodhi-dev.example.com", 50)
        assert avatar == "cool url"
        libravatar_url.assert_called_once_with(
            email="bowlofeggs@bodhi-dev.example.com", https=True, size=50, default="retro"
        )

    @mock.patch("bodhi.server.util.libravatar.libravatar_url", return_value="cool url")
    def test_libravatar_user_without_email(self, libravatar_url):
        """Test the correct default value when retrieving avatar for user without email in db."""
        config.update(
            {
                "libravatar_enabled": True,
                "libravatar_dns": True,
                "libravatar_prefer_tls": True,
            }
        )
        context = {"request": mock.MagicMock()}
        context["request"].registry.settings = config
        context["request"].identity = munchify(
            {
                "name": "guest",
                "email": "guest@bodhi-dev.example.com",
            }
        )

        def cache_on_arguments():
            """A fake cache - we aren't testing this so let's just return f."""
            return lambda x: x

        context["request"].cache.cache_on_arguments = cache_on_arguments

        avatar = util.avatar(context, "bowlofeggs", None, 50)
        assert avatar == "cool url"
        libravatar_url.assert_called_once_with(
            email="default", https=True, size=50, default="retro"
        )

    @mock.patch("bodhi.server.util.libravatar.libravatar_url", return_value="cool url")
    def test_user_with_hardcoded_avatar(self, libravatar_url):
        """Test the correct return value when retrieving avatar for user with hardcoded avatar."""
        context = {"request": mock.MagicMock()}
        avatar = util.avatar(context, "bodhi", None, 50)
        assert avatar == "https://apps.fedoraproject.org/img/icons/bodhi-50.png"
        libravatar_url.assert_not_called()


class TestBugLink:
    """Tests for the bug_link() function."""

    def test_short_false_with_title(self):
        """Test a call to bug_link() with short=False on a Bug that has a title."""
        bug = mock.MagicMock()
        bug.bug_id = 1234567
        bug.title = "Lucky bug number"

        link = util.bug_link(None, bug)

        assert link == (
            "<a target='_blank' href='https://bugzilla.redhat.com/show_bug.cgi?id=1234567' "
            "class='notblue'>BZ#1234567</a> Lucky bug number"
        )

    def test_short_false_with_title_sanitizes_safe_tags(self):
        """
        Test that a call to bug_link() with short=False on a Bug that has a title sanitizes even
        safe tags because really they should be rendered human readable.
        """
        bug = mock.MagicMock()
        bug.bug_id = 1234567
        bug.title = "Check <b>this</b> out"

        link = util.bug_link(None, bug)

        assert link == (
            "<a target='_blank' href='https://bugzilla.redhat.com/show_bug.cgi?id=1234567' "
            "class='notblue'>BZ#1234567</a> Check &lt;b&gt;this&lt;/b&gt; out"
        )

    def test_short_false_with_title_sanitizes_unsafe_tags(self):
        """
        Test that a call to bug_link() with short=False on a Bug that has a title sanitizes unsafe
        tags.
        """
        bug = mock.MagicMock()
        bug.bug_id = 1473091
        bug.title = '<disk> <driver name="..."> should be optional'

        link = util.bug_link(None, bug)
        # bleach v3 fixed a bug that closed out tags when sanitizing. so we check for
        # either possible results here.
        # https://github.com/mozilla/bleach/issues/392
        if packaging.version.parse(bleach.__version__) >= packaging.version.parse("3.0.0"):
            assert link == (
                "<a target='_blank' href='https://bugzilla.redhat.com/show_bug.cgi?id=1473091' "
                "class='notblue'>BZ#1473091</a> &lt;disk&gt; &lt;driver name=\"...\"&gt; should "
                "be optional"
            )
        else:
            assert link == (
                "<a target='_blank' href='https://bugzilla.redhat.com/show_bug.cgi?id=1473091' "
                "class='notblue'>BZ#1473091</a> &lt;disk&gt; &lt;driver name=\"...\"&gt; should "
                "be optional&lt;/driver&gt;&lt;/disk&gt;"
            )

    def test_short_false_without_title(self):
        """Test a call to bug_link() with short=False on a Bug that has no title."""
        bug = mock.MagicMock()
        bug.bug_id = 1234567
        bug.title = None

        link = util.bug_link(None, bug)

        assert link == (
            "<a target='_blank' href='https://bugzilla.redhat.com/show_bug.cgi?id=1234567' "
            "class='notblue'>BZ#1234567</a> <i class='fa fa-spinner fa-spin fa-fw'></i>"
        )

    def test_short_true(self):
        """Test a call to bug_link() with short=True."""
        bug = mock.MagicMock()
        bug.bug_id = 1234567
        bug.title = "Lucky bug number"

        link = util.bug_link(None, bug, True)

        assert link == (
            "<a target='_blank' href='https://bugzilla.redhat.com/show_bug.cgi?id=1234567' "
            "class='notblue'>BZ#1234567</a>"
        )


@mock.patch("bodhi.server.util.time.sleep")
class TestCallAPI:
    """Test the call_api() function."""

    @mock.patch("bodhi.server.util.http_session.get")
    def test_retries_failure(self, get, sleep):
        """Assert correct operation of the retries argument when they never succeed."""

        class FakeResponse:
            def __init__(self, status_code):
                self.status_code = status_code

            @property
            def text(self):
                return "Some stuff"

            def json(self):
                return {"some": "stuff"}

        get.side_effect = [FakeResponse(503), FakeResponse(503)]

        with pytest.raises(RuntimeError) as exc:
            util.call_api("url", "service_name", retries=1)

        assert str(exc.value) == (
            "Bodhi failed to get a resource from "
            'service_name at the following URL "url". The '
            "status code was \"503\". The error was \"{'some': 'stuff'}\"."
        )
        assert get.mock_calls == [mock.call("url", timeout=60), mock.call("url", timeout=60)]
        sleep.assert_called_once_with(1)

    @mock.patch("bodhi.server.util.http_session.get")
    def test_retries_success(self, get, sleep):
        """Assert correct operation of the retries argument when they succeed eventually."""

        class FakeResponse:
            def __init__(self, status_code):
                self.status_code = status_code

            def json(self):
                return {"some": "stuff"}

        get.side_effect = [FakeResponse(503), FakeResponse(200)]

        res = util.call_api("url", "service_name", retries=1)

        assert res == {"some": "stuff"}
        assert get.mock_calls == [mock.call("url", timeout=60), mock.call("url", timeout=60)]
        sleep.assert_called_once_with(1)


class TestNoAutoflush:
    """Test the no_autoflush context manager."""

    def test_autoflush_disabled(self):
        """Test correct behavior when autoflush is disabled."""
        session = mock.MagicMock()
        session.autoflush = False

        with util.no_autoflush(session):
            assert session.autoflush is False

        # autoflush should still be False since that was the starting condition.
        assert session.autoflush is False

    def test_autoflush_enabled(self):
        """Test correct behavior when autoflush is enabled."""
        session = mock.MagicMock()
        session.autoflush = True

        with util.no_autoflush(session):
            assert not session.autoflush

        # autoflush should again be True since that was the starting condition.
        assert session.autoflush


class TestCanWaiveTestResults(base.BasePyTestCase):
    """Test the can_waive_test_results() function."""

    def test_access_token_undefined(self):
        """If Bodhi is not configured with an access token, the result should be False."""
        config.update({"test_gating.required": True, "waiverdb.access_token": None})
        u = Update.query.all()[0]
        u.test_gating_status = TestGatingStatus.failed
        u.status = models.UpdateStatus.testing

        assert not util.can_waive_test_results(None, u)

    def test_can_waive_test_results(self):
        config.update({"test_gating.required": True, "waiverdb.access_token": "secret"})
        u = Update.query.all()[0]
        u.test_gating_status = TestGatingStatus.failed
        u.status = models.UpdateStatus.testing
        assert util.can_waive_test_results(None, u)

    def test_gating_required_false(self):
        """
        Assert that it should return false if test_gating is not enabled, even if
        other conditions are met.
        """
        config.update({"test_gating.required": False, "waiverdb.access_token": "secret"})
        u = Update.query.all()[0]
        u.test_gating_status = TestGatingStatus.failed
        u.status = models.UpdateStatus.testing
        assert not util.can_waive_test_results(None, u)

    def test_all_tests_passed(self):
        """
        Assert that it should return false if all tests passed, even if
        other conditions are met.
        """
        config.update({"test_gating.required": True, "waiverdb.access_token": "secret"})
        u = Update.query.all()[0]
        u.test_gating_status = TestGatingStatus.passed
        u.status = models.UpdateStatus.testing
        assert not util.can_waive_test_results(None, u)

    def test_update_is_stable(self):
        """
        Assert that it should return false if the update is stable, even if
        other conditions are met.
        """
        config.update({"test_gating.required": True, "waiverdb.access_token": "secret"})
        u = Update.query.all()[0]
        u.test_gating_status = TestGatingStatus.failed
        u.status = models.UpdateStatus.stable
        assert not util.can_waive_test_results(None, u)


class TestPagesList:
    """Test the pages_list() function."""

    def test_page_in_middle(self):
        """Test for when the current page is in the middle of the pages."""
        val = util.pages_list(mock.MagicMock(), 15, 30)
        assert val == [1, "..."] + list(range(11, 20)) + ["...", 30]

    def test_page_near_end(self):
        """Test for when the current page is near the end of the pages."""
        val = util.pages_list(mock.MagicMock(), 6, 7)

        assert val == list(range(1, 8))


class TestSanityCheckRepodata(base.BasePyTestCase):
    """Test the sanity_check_repodata() function."""

    def setup_method(self, method):
        super().setup_method(method)
        self.tempdir = tempfile.mkdtemp("bodhi")

    def teardown_method(self, method):
        shutil.rmtree(self.tempdir)
        super().teardown_method(method)

    def test_correct_yum_repo_with_xz_compress(self):
        """No Exception should be raised if the repo is normal.

        This is using default XZ compression.
        """
        base.mkmetadatadir(self.tempdir, compress_type="xz")

        # No exception should be raised here.
        util.sanity_check_repodata(self.tempdir, repo_type="yum", drpms=False)

    @mock.patch("bodhi.server.util.load_repo_libdnf5", side_effect=Exception("Exception message"))
    def test_invalid_repo_exception(self, *args):
        """An exception should be raised if repo data is corrupted."""
        pytest.importorskip(
            "libdnf5", reason="This tests correct behavior with libdnf5 which is not installed"
        )
        base.mkmetadatadir(self.tempdir, compress_type="xz")

        with pytest.raises(util.RepodataException) as exc:
            util.sanity_check_repodata(self.tempdir, repo_type="yum", drpms=False)
        assert str(exc.value) == "Error loading the repository: Exception message"

    def test_correct_yum_repo_with_gz_compress(self):
        """No Exception should be raised if the repo is normal.

        This is using GZ compression.
        """
        base.mkmetadatadir(self.tempdir, compress_type="gz")

        # No exception should be raised here.
        util.sanity_check_repodata(self.tempdir, repo_type="yum", drpms=False)

    def test_correct_yum_repo_with_bz2_compress(self):
        """No Exception should be raised if the repo is normal.

        This is using BZ2 compression.
        """
        base.mkmetadatadir(self.tempdir, compress_type="bz2")

        # No exception should be raised here.
        util.sanity_check_repodata(self.tempdir, repo_type="yum", drpms=False)

    @pytest.mark.skipif(
        packaging.version.parse(createrepo_c.VERSION) < packaging.version.parse("1.0.0"),
        reason="ZSTD compression requires createrepo_c 1.0.0 or higher",
    )
    def test_correct_yum_repo_with_zstd_compress(self):
        """No Exception should be raised if the repo is normal.

        This is using ZSTD compression.
        """
        base.mkmetadatadir(self.tempdir, compress_type="zstd")

        # No exception should be raised here.
        util.sanity_check_repodata(self.tempdir, repo_type="yum", drpms=False)

    def test_invalid_repo_type(self):
        """A ValueError should be raised with invalid repo type."""
        with pytest.raises(ValueError) as excinfo:
            util.sanity_check_repodata("so", "wrong", drpms=False)
        assert str(excinfo.value) == "repo_type must be one of module, source, or yum."

    @mock.patch("bodhi.server.util.librepo")
    def test_librepo_exception(self, librepo):
        """Verify that LibrepoExceptions are re-wrapped."""

        class MockException(Exception):
            pass

        librepo.LibrepoException = MockException
        librepo.Handle.return_value.perform.side_effect = MockException(-1, "msg", "general_msg")

        with pytest.raises(RepodataException) as excinfo:
            util.sanity_check_repodata("/tmp/", "yum", drpms=False)
        assert str(excinfo.value) == "msg"

    def _mkmetadatadir_w_modules(self):
        base.mkmetadatadir(self.tempdir)
        # We need to add a modules tag to repomd.
        repomd_path = os.path.join(self.tempdir, "repodata", "repomd.xml")
        repomd_tree = ElementTree.parse(repomd_path)
        ElementTree.register_namespace("", "http://linux.duke.edu/metadata/repo")
        root = repomd_tree.getroot()
        modules_elem = ElementTree.SubElement(root, "data", type="modules")
        # ensure librepo finds something
        ElementTree.SubElement(modules_elem, "location", href="repodata/modules.yaml.gz")
        with gzip.open(os.path.join(self.tempdir, "repodata", "modules.yaml.gz"), "w"):
            pass
        for data in root.findall("{http://linux.duke.edu/metadata/repo}data"):
            # module repos don't have drpms or comps.
            if data.attrib["type"] in ("group", "prestodelta"):
                root.remove(data)
        repomd_tree.write(repomd_path, encoding="UTF-8", xml_declaration=True)

    @pytest.mark.skipif(
        "libdnf5" in sys.modules, reason="This can only be tested if lidnf5 is not installed"
    )
    @mock.patch("subprocess.check_output", return_value="Some output")
    def test_correct_module_repo(self, *args):
        """No Exception should be raised if the repo is a normal module repo."""
        self._mkmetadatadir_w_modules()
        # No exception should be raised here.
        util.sanity_check_repodata(self.tempdir, repo_type="module", drpms=False)

    @pytest.mark.skipif(
        "libdnf5" in sys.modules, reason="This can only be tested if lidnf5 is not installed"
    )
    @mock.patch("subprocess.check_output", return_value="")
    def test_module_repo_no_dnf_output(self, *args):
        """An Exception should be raised if the repo is invalid module repo."""
        self._mkmetadatadir_w_modules()

        with pytest.raises(util.RepodataException) as exc:
            util.sanity_check_repodata(self.tempdir, repo_type="module", drpms=False)
        assert str(exc.value) == (
            "DNF did not return expected output when running test!"
            " Test: ['module', 'list'], expected: .*, output: "
        )

    def test_updateinfo_empty_tags(self):
        """RepodataException should be raised if <id/> is found in updateinfo."""
        updateinfo = os.path.join(self.tempdir, "updateinfo.xml")
        with open(updateinfo, "w") as uinfo:
            uinfo.write("<id/>")
        base.mkmetadatadir(self.tempdir, updateinfo=updateinfo)

        with pytest.raises(util.RepodataException) as exc:
            util.sanity_check_repodata(self.tempdir, repo_type="yum", drpms=False)
        assert str(exc.value) == "updateinfo.xml.gz contains empty ID tags"

    def test_comps_invalid_notxml(self):
        """RepodataException should be raised if comps is invalid."""
        comps = os.path.join(self.tempdir, "comps.xml")
        with open(comps, "w") as uinfo:
            uinfo.write("this is not even xml")
        base.mkmetadatadir(self.tempdir, comps=comps)

        with pytest.raises(util.RepodataException) as exc:
            util.sanity_check_repodata(self.tempdir, repo_type="yum", drpms=False)
        assert str(exc.value) == "Comps file unable to be parsed"

    def test_comps_invalid_nonsense(self):
        """RepodataException should be raised if comps is invalid."""
        comps = os.path.join(self.tempdir, "comps.xml")
        with open(comps, "w") as uinfo:
            uinfo.write("<whatever />")
        base.mkmetadatadir(self.tempdir, comps=comps)

        with pytest.raises(util.RepodataException) as exc:
            util.sanity_check_repodata(self.tempdir, repo_type="yum", drpms=False)
        assert str(exc.value) == "Comps file empty"

    def test_repomd_missing_updateinfo(self):
        """If the updateinfo data tag is missing in repomd.xml, an Exception should be raised."""
        base.mkmetadatadir(self.tempdir)
        repomd_path = os.path.join(self.tempdir, "repodata", "repomd.xml")
        repomd = ElementTree.parse(repomd_path)
        ElementTree.register_namespace("", "http://linux.duke.edu/metadata/repo")
        root = repomd.getroot()
        # Find the <data type="updateinfo"> tag and delete it
        for data in root.findall("{http://linux.duke.edu/metadata/repo}data"):
            if data.attrib["type"] == "updateinfo":
                root.remove(data)
        repomd.write(repomd_path, encoding="UTF-8", xml_declaration=True)

        with pytest.raises(util.RepodataException) as exc:
            util.sanity_check_repodata(self.tempdir, repo_type="yum", drpms=False)
        assert str(exc.value) == "Required parts not in repomd.xml: updateinfo"

    def test_repomd_missing_prestodelta(self):
        """If the prestodelta data tag is missing in repomd.xml, an Exception should be raised."""
        base.mkmetadatadir(self.tempdir)
        repomd_path = os.path.join(self.tempdir, "repodata", "repomd.xml")
        repomd = ElementTree.parse(repomd_path)
        ElementTree.register_namespace("", "http://linux.duke.edu/metadata/repo")
        root = repomd.getroot()
        for data in root.findall("{http://linux.duke.edu/metadata/repo}data"):
            if data.attrib["type"] == "prestodelta":
                root.remove(data)
        repomd.write(repomd_path, encoding="UTF-8", xml_declaration=True)

        with pytest.raises(util.RepodataException) as exc:
            util.sanity_check_repodata(self.tempdir, repo_type="yum", drpms=True)
        assert str(exc.value) == "Required parts not in repomd.xml: prestodelta"

    def test_repomd_drpms_disabled(self):
        """If the prestodelta data tag is missing in a repo without DRPMs is fine."""
        base.mkmetadatadir(self.tempdir)
        repomd_path = os.path.join(self.tempdir, "repodata", "repomd.xml")
        repomd = ElementTree.parse(repomd_path)
        ElementTree.register_namespace("", "http://linux.duke.edu/metadata/repo")
        root = repomd.getroot()
        for data in root.findall("{http://linux.duke.edu/metadata/repo}data"):
            if data.attrib["type"] == "prestodelta":
                root.remove(data)
        repomd.write(repomd_path, encoding="UTF-8", xml_declaration=True)

        # No exception should be raised.
        util.sanity_check_repodata(self.tempdir, repo_type="yum", drpms=False)

    def test_source_true(self):
        """It should not fail source repos for missing prestodelta or comps."""
        base.mkmetadatadir(self.tempdir)
        repomd_path = os.path.join(self.tempdir, "repodata", "repomd.xml")
        repomd = ElementTree.parse(repomd_path)
        ElementTree.register_namespace("", "http://linux.duke.edu/metadata/repo")
        root = repomd.getroot()
        for data in root.findall("{http://linux.duke.edu/metadata/repo}data"):
            # Source repos don't have drpms or comps.
            if data.attrib["type"] in ("group", "prestodelta"):
                root.remove(data)
        repomd.write(repomd_path, encoding="UTF-8", xml_declaration=True)

        # No exception should be raised.
        util.sanity_check_repodata(self.tempdir, repo_type="source", drpms=True)


class TestTestcaseLink(base.BasePyTestCase):
    """Test the testcase_link() function."""

    base_url = "http://example.com/"
    displayed_name = "test case name"

    def setup_method(self, method):
        super().setup_method(method)
        self.test = mock.Mock()
        self.test.name = "QA:Testcase " + self.displayed_name

    @property
    def expected_url(self):
        return self.base_url + self.test.name

    @pytest.mark.parametrize("short", (False, True))
    def test_fn(self, short):
        """Test the function."""
        print(self.base_url)
        config["test_case_base_url"] = self.base_url
        print(config["test_case_base_url"])
        retval = util.testcase_link(None, self.test, short=short)

        if short:
            assert not retval.startswith("Test Case ")
        else:
            assert retval.startswith("Test Case ")
        assert f"href='{self.expected_url}'" in retval
        assert f">{self.displayed_name}<" in retval


class TestType2Color:
    """Test the type2color() function."""

    def test_colors(self):
        """Test type2color() output."""
        context = {"request": mock.MagicMock()}
        assert util.type2color(context, "bugfix") == "rgba(150,180,205,0.5)"
        assert util.type2color(context, "security") == "rgba(205,150,180,0.5)"
        assert util.type2color(context, "newpackage") == "rgba(150,205,180,0.5)"
        assert util.type2color(context, "enhancement") == "rgba(205,205,150,0.5)"
        assert util.type2color(context, "something_else") == "rgba(200,200,200,0.5)"


class TestType2Icon:
    """Test the type2icon() function."""

    def test_consonant(self):
        """Test type2icon() with a kind that starts with a consonant."""
        assert util.type2icon(None, "security") == (
            "<span data-toggle='tooltip' title='This is a security update'>"
            "<i class='fa fa-fw fa-shield'></i></span>"
        )

    def test_vowel(self):
        """Test type2icon() with a kind that starts with a vowel."""
        assert util.type2icon(None, "enhancement") == (
            "<span data-toggle='tooltip' title='This is an enhancement update'>"
            "<i class='fa fa-fw fa-bolt'></i></span>"
        )


class TestUtils(base.BasePyTestCase):
    def test_get_critpath_components_dummy(self):
        """Ensure that critpath packages can be found using the hardcoded
        list.
        """
        config.update({"critpath.type": None, "critpath_pkgs": ["kernel", "glibc"]})
        assert util.get_critpath_components() == ["kernel", "glibc"]

    @mock.patch("bodhi.server.util.log")
    def test_get_critpath_components_not_json_not_rpm(self, mock_log):
        """Ensure a warning is logged when the critpath system is not json
        and the type of components to search for is not rpm.
        """
        config.update({"critpath.type": None, "critpath_pkgs": ["kernel", "glibc"]})
        pkgs = util.get_critpath_components("f25", "module")
        assert "kernel" in pkgs
        mock_log.warning.assert_called_once_with(
            'The critpath.type of "%s" does not support searching for non-RPM components',
            "(default)",
        )

    @mock.patch("bodhi.server.util.log")
    def test_get_critpath_components_json_no_file(self, mock_log, critpath_json_config):
        """Ensure we log a warning and return an empty list when
        trying to retrieve critpath info from a non-existent JSON
        file.
        """
        config.update({"critpath.type": "json"})
        pkgs = util.get_critpath_components("f34")
        assert pkgs == []
        warning = "No JSON file found for collection f34"
        mock_log.warning.assert_called_once_with(warning)

    @mock.patch("bodhi.server.util.log")
    def test_get_critpath_components_json_bad_file(self, mock_log, critpath_json_config):
        """Ensure we log a warning and return an empty list when
        trying to retrieve critpath info from an invalid JSON
        file.
        """
        (tempdir, _) = critpath_json_config
        config.update({"critpath.type": "json", "critpath.jsonpath": tempdir})
        pkgs = util.get_critpath_components("f35")
        assert pkgs == []
        warning = "JSON file for collection f35 is invalid"
        mock_log.warning.assert_called_once_with(warning)

    def test_get_critpath_components_json_success(self, critpath_json_config):
        """Ensure that critpath packages can be found using JSON
        files.
        """
        (tempdir, _) = critpath_json_config
        config.update({"critpath.type": "json", "critpath.jsonpath": tempdir})
        pkgs = util.get_critpath_components("f36")
        assert sorted(pkgs) == [
            "ModemManager-glib",
            "NetworkManager",
            "TurboGears",
            "abattis-cantarell-fonts",
            "adobe-source-code-pro-fonts",
        ]

    @mock.patch("bodhi.server.util.log")
    def test_get_grouped_critpath_components_json_no_file(self, mock_log, critpath_json_config):
        """Ensure we log a warning and return an empty list when
        trying to retrieve critpath info from a non-existent JSON
        file (from get_grouped_critpath_components).
        """
        config.update({"critpath.type": "json"})
        pkgs = util.get_grouped_critpath_components("f34")
        assert pkgs == {}
        warning = "No JSON file found for collection f34"
        mock_log.warning.assert_called_once_with(warning)

    @mock.patch("bodhi.server.util.log")
    def test_get_grouped_critpath_components_json_bad_file(self, mock_log, critpath_json_config):
        """Ensure we log a warning and return an empty list when
        trying to retrieve critpath info from an invalid JSON
        file (from get_grouped_critpath_components).
        """
        (tempdir, _) = critpath_json_config
        config.update({"critpath.type": "json", "critpath.jsonpath": tempdir})
        pkgs = util.get_grouped_critpath_components("f35")
        assert pkgs == {}
        warning = "JSON file for collection f35 is invalid"
        mock_log.warning.assert_called_once_with(warning)

    def test_get_grouped_critpath_components_not_supported(self):
        """Ensure that get_grouped_critpath_components raises
        ValueError when critpath.type doesn't support groups.
        """
        config.update({"critpath.type": None})
        with pytest.raises(ValueError) as exc:
            util.get_grouped_critpath_components("f36")
        error = "critpath.type (default) does not support groups"
        assert str(exc.value) == error

    def test_get_grouped_critpath_components_success(self, critpath_json_config):
        """Ensure that get_grouped_critpath_components works when
        using JSON files.
        """
        (tempdir, testdata) = critpath_json_config
        config.update({"critpath.type": "json", "critpath.jsonpath": tempdir})
        grouped = util.get_grouped_critpath_components("f36")
        assert grouped == testdata["rpm"]
        # now test with components arg
        filtered = util.get_grouped_critpath_components("f36", components=["ModemManager-glib"])
        assert filtered == {"core": ["ModemManager-glib"]}
        # now test against 'f35' to confirm we get an empty dict if
        # there are no matches
        grouped = util.get_grouped_critpath_components("f35")
        assert grouped == {}

    @mock.patch("bodhi.server.util.log")
    def test_get_ccp_components_json_no_file(self, mock_log, ccp_json_config):
        """Ensure we log a warning and return an empty list when
        trying to retrieve ccp info from a non-existent JSON
        file (from get_ccp_components).
        """
        pkgs = util.get_ccp_components("f34")
        assert pkgs == {}
        warning = "No JSON file found for collection f34"
        mock_log.warning.assert_called_once_with(warning)

    @mock.patch("bodhi.server.util.log")
    def test_get_ccp_components_json_bad_file(self, mock_log, ccp_json_config):
        """Ensure we log a warning and return an empty list when
        trying to retrieve ccp info from an invalid JSON
        file (from get_ccp_components).
        """
        (tempdir, _) = ccp_json_config
        config.update({"critpath.jsonpath": tempdir})
        pkgs = util.get_ccp_components("f35")
        assert pkgs == {}
        warning = "JSON file for collection f35 is invalid"
        mock_log.warning.assert_called_once_with(warning)

    def test_get_ccp_components_success(self, ccp_json_config):
        """Ensure that get_ccp_components works when
        using JSON files.
        """
        (tempdir, testdata) = ccp_json_config
        config.update({"critpath.jsonpath": tempdir})
        grouped = util.get_ccp_components("f36")
        assert grouped == testdata["rpm"]
        # now test with components arg
        filtered = util.get_ccp_components("f36", components=["ModemManager"])
        assert filtered == {
            "Everything": {
                "aarch64": {
                    "image": [
                        "ModemManager",
                    ],
                },
            },
        }

    @mock.patch("bodhi.server.util.http_session")
    def test_pagure_api_get(self, session):
        """Ensure that an API request to Pagure works as expected."""
        session.get.return_value.status_code = 200
        expected_json = {
            "access_groups": {"admin": [], "commit": [], "ticket": []},
            "access_users": {"admin": [], "commit": [], "owner": ["mprahl"], "ticket": []},
            "close_status": [],
            "custom_keys": [],
            "date_created": "1494947106",
            "description": "Python",
            "fullname": "rpms/python",
            "id": 2,
            "milestones": {},
            "name": "python",
            "namespace": "rpms",
            "parent": None,
            "priorities": {},
            "tags": [],
            "user": {"fullname": "Matt Prahl", "name": "mprahl"},
        }
        session.get.return_value.json.return_value = expected_json
        rv = util.pagure_api_get("http://domain.local/api/0/rpms/python")
        assert rv == expected_json

    @mock.patch("bodhi.server.util.http_session")
    @mock.patch("bodhi.server.util.time.sleep")
    def test_pagure_api_get_non_500_error(self, sleep, session):
        """Ensure that an API request to Pagure that raises an error that is
        not a 500 error returns the actual error message from the JSON.
        """
        session.get.return_value.status_code = 404
        session.get.return_value.json.return_value = {
            "error": "Project not found",
            "error_code": "ENOPROJECT",
        }
        with pytest.raises(RuntimeError) as exc:
            util.pagure_api_get("http://domain.local/api/0/rpms/python")
        expected_error = (
            "Bodhi failed to get a resource from Pagure at the following URL "
            '"http://domain.local/api/0/rpms/python". The status code was '
            '"404". The error was "Project not found".'
        )
        assert str(exc.value) == expected_error
        assert sleep.mock_calls == [mock.call(1), mock.call(1), mock.call(1)]

    @mock.patch("bodhi.server.util.http_session")
    @mock.patch("bodhi.server.util.time.sleep")
    def test_pagure_api_get_500_error(self, sleep, session):
        """Ensure that an API request to Pagure that triggers a 500 error
        raises the expected error message.
        """
        session.get.return_value.status_code = 500
        with pytest.raises(RuntimeError) as exc:
            util.pagure_api_get("http://domain.local/api/0/rpms/python")

        expected_error = (
            "Bodhi failed to get a resource from Pagure at the following URL "
            '"http://domain.local/api/0/rpms/python". The status code was '
            '"500".'
        )
        assert str(exc.value) == expected_error
        assert sleep.mock_calls, [mock.call(1), mock.call(1), mock.call(1)]

    @mock.patch("bodhi.server.util.http_session")
    @mock.patch("bodhi.server.util.time.sleep")
    def test_pagure_api_get_non_500_error_no_json(self, sleep, session):
        """Ensure that an API request to Pagure that raises an error that is
        not a 500 error and has no JSON returns an error.
        """
        session.get.return_value.status_code = 404
        session.get.return_value.json.side_effect = ValueError("Not JSON")
        with pytest.raises(RuntimeError) as exc:
            util.pagure_api_get("http://domain.local/api/0/rpms/python")

        expected_error = (
            "Bodhi failed to get a resource from Pagure at the following URL "
            '"http://domain.local/api/0/rpms/python". The status code was '
            '"404". The error was "".'
        )
        assert str(exc.value) == expected_error
        assert sleep.mock_calls, [mock.call(1), mock.call(1), mock.call(1)]

    @mock.patch("bodhi.server.util.http_session")
    def test_greenwave_api_post(self, session):
        """Ensure that a POST request to Greenwave works as expected."""
        session.post.return_value.status_code = 200
        expected_json = {
            "policies_satisfied": True,
            "summary": "All tests passed",
            "applicable_policies": ["bodhiupdate_bodhipush_openqa_workstation"],
            "unsatisfied_requirements": [],
        }
        session.post.return_value.json.return_value = expected_json
        data = {
            "product_version": "fedora-26",
            "decision_context": "bodhi_push_update_stable",
            "subjects": ["foo-1.0.0-1.f26"],
        }
        decision = util.greenwave_api_post("http://domain.local/api/v1.0/decision", data)
        assert decision == expected_json

    @mock.patch("bodhi.server.util.http_session")
    @mock.patch("bodhi.server.util.time.sleep")
    def test_greenwave_api_post_500_error(self, sleep, session):
        """Ensure that a POST request to Greenwave that triggers a 500 error
        raises the expected error message.
        """
        session.post.return_value.status_code = 500
        with pytest.raises(RuntimeError) as exc:
            data = {
                "product_version": "fedora-26",
                "decision_context": "bodhi_push_update_stable",
                "subjects": ["foo-1.0.0-1.f26"],
            }
            util.greenwave_api_post("http://domain.local/api/v1.0/decision", data)

        expected_error = (
            "Bodhi failed to send POST request to Greenwave at the following URL "
            '"http://domain.local/api/v1.0/decision". The status code was "500".'
        )
        assert str(exc.value) == expected_error
        assert sleep.mock_calls == [mock.call(1), mock.call(1), mock.call(1)]

    @mock.patch("bodhi.server.util.http_session")
    @mock.patch("bodhi.server.util.time.sleep")
    def test_greenwave_api_post_non_500_error(self, sleep, session):
        """Ensure that a POST request to Greenwave that raises an error that is
        not a 500 error returns the returned JSON.
        """
        session.post.return_value.status_code = 404
        session.post.return_value.json.return_value = {"message": "Not found."}
        with pytest.raises(RuntimeError) as exc:
            data = {
                "product_version": "fedora-26",
                "decision_context": "bodhi_push_update_stable",
                "subjects": ["foo-1.0.0-1.f26"],
            }
            util.greenwave_api_post("http://domain.local/api/v1.0/decision", data)

        expected_error = (
            "Bodhi failed to send POST request to Greenwave at the following URL "
            '"http://domain.local/api/v1.0/decision". The status code was "404". '
            "The error was \"{'message': 'Not found.'}\"."
        )
        assert str(exc.value) == expected_error
        assert sleep.mock_calls == [mock.call(1), mock.call(1), mock.call(1)]

    @mock.patch("bodhi.server.util.http_session")
    @mock.patch("bodhi.server.util.time.sleep")
    def test_greenwave_api_post_non_500_error_no_json(self, sleep, session):
        """Ensure that a POST request to Greenwave that raises an error that is
        not a 500 error and has no JSON returns an error.
        """
        session.post.return_value.status_code = 404
        session.post.return_value.json.side_effect = ValueError("Not JSON")
        with pytest.raises(RuntimeError) as exc:
            data = {
                "product_version": "fedora-26",
                "decision_context": "bodhi_push_update_stable",
                "subjects": ["foo-1.0.0-1.f26"],
            }
            util.greenwave_api_post("http://domain.local/api/v1.0/decision", data)

        expected_error = (
            "Bodhi failed to send POST request to Greenwave at the following URL "
            '"http://domain.local/api/v1.0/decision". The status code was "404". '
            'The error was "".'
        )
        assert str(exc.value) == expected_error
        assert sleep.mock_calls == [mock.call(1), mock.call(1), mock.call(1)]

    @mock.patch("bodhi.server.util.http_session")
    def test_waiverdb_api_post(self, session):
        """Ensure that a POST request to WaiverDB works as expected."""
        session.post.return_value.status_code = 200
        expected_json = {
            "comment": "this is not true!",
            "id": 15,
            "product_version": "fedora-26",
            "result_subject": {"productmd.compose.id": "Fedora-9000-19700101.n.18"},
            "result_testcase": "compose.install_no_user",
            "timestamp": "2017-11-28T17:42:04.209638",
            "username": "foo",
            "waived": True,
            "proxied_by": "bodhi",
        }
        session.post.return_value.json.return_value = expected_json
        data = {
            "product_version": "fedora-26",
            "waived": True,
            "proxy_user": "foo",
            "result_subject": {"productmd.compose.id": "Fedora-9000-19700101.n.18"},
            "result_testcase": "compose.install_no_user",
            "comment": "this is not true!",
        }
        waiver = util.waiverdb_api_post("http://domain.local/api/v1.0/waivers/", data)
        assert waiver == expected_json

    def test_markup_escapes(self):
        """Ensure we correctly parse markdown & escape HTML"""
        text = '# this is a header\nthis is some **text**\n<script>alert("pants")</script>'
        html = util.markup(None, text)

        # Markdown has changed html parser between 3.2.2 and 3.3.0
        from markdown import __version_info__ as mvi

        if mvi[0] >= 3 and mvi[1] >= 3:
            assert html == (
                '<div class="markdown"><h1>this is a header</h1>\n'
                "<p>this is some <strong>text</strong></p>\n"
                '&lt;script&gt;alert("pants")&lt;/script&gt;\n</div>'
            )
        else:
            assert html == (
                '<div class="markdown"><h1>this is a header</h1>\n'
                "<p>this is some <strong>text</strong>\n"
                '&lt;script&gt;alert("pants")&lt;/script&gt;</p></div>'
            )

    @mock.patch("bodhi.server.util.bleach.clean", return_value="cleaned text")
    def test_markup_with_bleach(self, clean):
        """Use mocking to ensure we correctly use the bleach 2 API."""
        text = "# this is a header\nthis is some **text**"

        result = util.markup(None, text)

        assert result == "cleaned text"
        expected_text = (
            '<div class="markdown"><h1>this is a header</h1>\n<p>this is some <strong>text'
            "</strong></p></div>"
        )
        expected_tags = [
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
        expected_attributes = {
            "img": ["src", "alt", "title"],
            "a": ["href", "alt", "title"],
            "div": ["class"],
        }
        if packaging.version.parse(bleach.__version__) >= packaging.version.parse("6.0.0"):
            expected_tags = set(expected_tags)
        # The bleach 2 API should get these attrs passed.
        clean.assert_called_once_with(
            expected_text, tags=expected_tags, attributes=expected_attributes
        )

    def test_markup_without_bodhi_extensions(self):
        """Ensure Bodhi extensions are not used with bodhi=False"""
        text = "rhbz#12345\n@mattia\nFEDORA-EPEL-2019-1a2b3c4d5e"
        html = util.markup(None, text, bodhi=False)
        assert html == ("<p>rhbz#12345\n@mattia\nFEDORA-EPEL-2019-1a2b3c4d5e</p>")

    def test_rpm_header(self):
        h = util.get_rpm_header("libseccomp")
        assert h["name"] == "libseccomp"

    def test_rpm_header_exception(self):
        with pytest.raises(Exception):  # noqa: B017
            util.get_rpm_header("raise-exception")

    def test_rpm_header_not_found(self):
        with pytest.raises(ValueError) as exc:
            util.get_rpm_header("do-not-find-anything")
        expected_error = "No rpm headers found in koji for 'do-not-find-anything'"
        assert str(exc.value) == expected_error

    def test_cmd_failure_exceptions_off(self):
        ret = util.cmd("false", raise_on_error=False)
        assert (b"", b"", 1) == ret

    def test_cmd_failure_exceptions_on(self):
        with pytest.raises(RuntimeError) as exc:
            util.cmd("false", raise_on_error=True)
        assert str(exc.value) == "f a l s e returned a non-0 exit code: 1"

    def test_cmd_closes_pipes_when_communicate_raises(self):
        """The child's stdout and stderr should be closed even if communicate() raises.

        Otherwise the Popen object is abandoned with its pipes still open, and CPython parks the
        still running child in subprocess._active, which holds both descriptors for the lifetime
        of this process.
        """
        processes = []

        class RecordingPopen(subprocess.Popen):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                processes.append(self)

            def communicate(self, *args, **kwargs):
                raise OSError("The pipes, the pipes are calling.")

        with (
            mock.patch("bodhi.server.util.subprocess.Popen", RecordingPopen),
            pytest.raises(OSError),
        ):
            util.cmd(["true"])

        assert len(processes) == 1
        assert processes[0].stdout.closed
        assert processes[0].stderr.closed

    def test_sorted_updates_async_removal(self):
        u1 = self.create_update(["bodhi-1.0-1.fc24", "somepkg-2.0-3.fc24"])
        u2 = self.create_update(["somepkg-1.0-3.fc24"])

        us = [u1, u2]
        sync, async_ = util.sorted_updates(us)

        assert len(sync) == 2
        assert len(async_) == 0
        assert sync[0] == u2
        assert sync[1] == u1

    def test_sorted_updates_general(self):
        u1 = self.create_update(["bodhi-1.0-1.fc24", "somepkg-2.0-3.fc24"])
        u2 = self.create_update(["somepkg-1.0-3.fc24"])
        u3 = self.create_update(["pkga-1.0-3.fc24"])
        u4 = self.create_update(["pkgb-1.0-3.fc24"])
        u5 = self.create_update(["pkgc-1.0-3.fc24", "pkgd-1.0-3.fc24"])
        u6 = self.create_update(["pkgd-2.0-3.fc24"])

        us = [u1, u2, u3, u4, u5, u6]
        sync, async_ = util.sorted_updates(us)

        # This ordering is because:
        #  u5 contains pkgd-1.0, which is < pkgd-2.0 from u6
        #  u2 contains somepkg-1.0, which is < somepkg-2.0 from u1
        assert sync == [u5, u6, u2, u1]
        # This ordering is because neither u3 nor u4 overlap with other updates
        assert async_ == [u3, u4]

    def test_sorted_updates_insanity(self):
        """
        Test that sorted_updates is predictable in the case of insanity.

        The updates as submitted should never be done, as this is a purely insane combination,
        but we want to make sure that we at least don't crash, and produce predictable ordering.
        """
        u1 = self.create_update(["bodhi-1.0-1.fc24", "somepkg-2.0-3.fc24"])
        u2 = self.create_update(["pkga-1.0-3.fc24", "pkgb-2.0-1.fc24"])  # Newer pkgb, thus >u3
        u3 = self.create_update(["pkga-2.0-1.fc24", "pkgb-1.0-3.fc24"])  # Newer pkga, thus >u2

        us = [u1, u2, u3]
        sync, async_ = util.sorted_updates(us)

        # This ordering is actually insane, since both u2 and u3 contain a newer and an older build
        assert sync == [u2, u3]
        # This ordering is because u1 doesn't overlap with anything
        assert async_ == [u1]

    def test_splitter(self):
        splitlist = util.splitter(["build-0.1", "build-0.2"])
        assert splitlist == ["build-0.1", "build-0.2"]

        splitcommastring = util.splitter("build-0.1, build-0.2")
        assert splitcommastring == ["build-0.1", "build-0.2"]

        splitspacestring = util.splitter("build-0.1 build-0.2")
        assert splitspacestring == ["build-0.1", "build-0.2"]


class TestCMDFunctions:
    @mock.patch("bodhi.server.log.debug")
    @mock.patch("bodhi.server.log.error")
    @mock.patch("subprocess.Popen")
    def test_no_err_out_zero_return_code(self, mock_popen, mock_error, mock_debug):
        """
        Verify behavior without any output and a zero exit code.
        """
        mock_popen.return_value = mock.MagicMock()
        mock_popen_obj = mock_popen.return_value
        # A real Popen.__enter__() returns self, so the mock should too.
        mock_popen_obj.__enter__.return_value = mock_popen_obj
        mock_popen_obj.communicate.return_value = (None, None)
        mock_popen_obj.returncode = 0

        assert util.cmd(["/bin/true"], '"home/imgs/catpix"') == (None, None, 0)

        mock_popen.assert_called_once_with(
            ["/bin/true"],
            cwd='"home/imgs/catpix"',
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            shell=False,
        )

        mock_error.assert_not_called()
        mock_debug.assert_called_once_with("Running /bin/true")

    @mock.patch("bodhi.server.log.debug")
    @mock.patch("bodhi.server.log.error")
    @mock.patch("subprocess.Popen")
    def test_err_nonzero_return_code(self, mock_popen, mock_error, mock_debug):
        """
        Ensures proper behavior when there is err output and the exit code isn't 0.
        See https://github.com/fedora-infra/bodhi/issues/1412
        """
        mock_popen.return_value = mock.MagicMock()
        mock_popen_obj = mock_popen.return_value
        # A real Popen.__enter__() returns self, so the mock should too.
        mock_popen_obj.__enter__.return_value = mock_popen_obj
        mock_popen_obj.communicate.return_value = ("output", "error")
        mock_popen_obj.returncode = 1

        util.cmd(["/bin/echo"], '"home/imgs/catpix"')

        mock_popen.assert_called_once_with(
            ["/bin/echo"],
            cwd='"home/imgs/catpix"',
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            shell=False,
        )

        assert mock_error.mock_calls == [
            mock.call("/bin/echo returned a non-0 exit code: 1"),
            mock.call("output\nerror"),
        ]
        mock_debug.assert_called_once_with("Running /bin/echo")
        assert mock_error.mock_calls == [
            mock.call("/bin/echo returned a non-0 exit code: 1"),
            mock.call("output\nerror"),
        ]

    @mock.patch("bodhi.server.log.debug")
    @mock.patch("bodhi.server.log.error")
    @mock.patch("subprocess.Popen")
    def test_no_err_zero_return_code(self, mock_popen, mock_error, mock_debug):
        """
        Ensures proper behavior when there is no err output and the exit code is 0.
        See https://github.com/fedora-infra/bodhi/issues/1412
        """
        mock_popen.return_value = mock.MagicMock()
        mock_popen_obj = mock_popen.return_value
        # A real Popen.__enter__() returns self, so the mock should too.
        mock_popen_obj.__enter__.return_value = mock_popen_obj
        mock_popen_obj.communicate.return_value = ("output", None)
        mock_popen_obj.returncode = 0

        util.cmd(["/bin/echo"], '"home/imgs/catpix"')

        mock_popen.assert_called_once_with(
            ["/bin/echo"],
            cwd='"home/imgs/catpix"',
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            shell=False,
        )
        mock_error.assert_not_called()
        assert mock_debug.mock_calls == [
            mock.call("Running /bin/echo"),
            mock.call("subprocess output: output\nNone"),
        ]

    @mock.patch("bodhi.server.log.debug")
    @mock.patch("bodhi.server.log.error")
    @mock.patch("subprocess.Popen")
    def test_err_zero_return_code(self, mock_popen, mock_error, mock_debug):
        """
        Ensures proper behavior when there is err output, but the exit code is 0.
        See https://github.com/fedora-infra/bodhi/issues/1412
        """
        mock_popen.return_value = mock.MagicMock()
        mock_popen_obj = mock_popen.return_value
        # A real Popen.__enter__() returns self, so the mock should too.
        mock_popen_obj.__enter__.return_value = mock_popen_obj
        mock_popen_obj.communicate.return_value = ("output", "error")
        mock_popen_obj.returncode = 0

        util.cmd(["/bin/echo"], '"home/imgs/catpix"')

        mock_popen.assert_called_once_with(
            ["/bin/echo"],
            cwd='"home/imgs/catpix"',
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            shell=False,
        )
        mock_error.assert_not_called()
        mock_debug.assert_called_with("subprocess output: output\nerror")

    @mock.patch("bodhi.server.buildsys.get_session")
    def test__get_build_repository_and_digest(self, session):
        pull_specs = [
            "candidate-registry.fedoraproject.org/f29/cockpit:176-5.fc28",
            "candidate-registry.fedoraproject.org/myrepo@sha256:abcdefg123456",
        ]

        session.return_value = mock.Mock()
        session.return_value.getBuild.return_value = {
            "extra": {"typeinfo": {"image": {"index": {"pull": pull_specs}}}}
        }

        build = mock.Mock()
        build.nvr = "cockpit-167-5"
        assert util._get_build_repository_and_digest(build) == ("myrepo", "sha256:abcdefg123456")
        session.return_value.getBuild.assert_called_with("cockpit-167-5")

    def test_build_evr(self):
        """Test the test_build_evr() function."""
        build = {"epoch": None, "version": "1", "release": "2.fc30"}

        assert util.build_evr(build) == ("0", "1", "2.fc30")

        build["epoch"] = 2
        assert util.build_evr(build) == ("2", "1", "2.fc30")


class TestMakeValidContainerTag(base.BasePyTestCase):
    """Test the make_valid_container_tag() function."""

    def test_valid_tag(self):
        def E(input, result):
            assert util.make_valid_container_tag(input) == result

        # Invalid characters turned to _
        E("%{foo}-%{bar}", "__foo_-__bar_")
        # . is only invalid when leading
        E(".f-.g", "_f-.g")
        # truncate to 128 characters
        E("x" * 129, "x" * 128)


@mock.patch("bodhi.server.util.cmd", autospec=True)
@mock.patch(
    "bodhi.server.util._container_image_url",
    new=lambda sr, r, tag=None, digest=None: f"{sr}:{r}:{tag}" if tag else f"{sr}:{r}@{digest}",
)
@mock.patch(
    "bodhi.server.util._get_build_repository_and_digest",
    new=lambda b: ("testrepo", "sha256:f00d00"),
)
class TestCopyContainer(base.BasePyTestCase):
    """Test the copy_container() function."""

    def setup_method(self, method):
        super().setup_method(method)
        self.build = mock.Mock()
        self.build.nvr_version = "1"
        self.build.nvr_release = "1"
        config.update(
            {
                "container.source_registry": "src",
                "container.destination_registry": ["dest1", "dest2"],
                "skopeo.cmd": "skopeo",
            }
        )

    def test_default(self, cmd):
        """Test the default code path."""
        util.copy_container(self.build)

        assert (
            mock.call(
                ["skopeo", "copy", "src:testrepo@sha256:f00d00", "dest1:testrepo:1-1"],
                raise_on_error=True,
            )
            in cmd.mock_calls
        )

        assert (
            mock.call(
                ["skopeo", "copy", "src:testrepo@sha256:f00d00", "dest2:testrepo:1-1"],
                raise_on_error=True,
            )
            in cmd.mock_calls
        )

    def test_with_destination_registry(self, cmd):
        """Test with specified destination_registry."""
        util.copy_container(self.build, destination_registry="boo")

        cmd.assert_called_once_with(
            ["skopeo", "copy", "src:testrepo@sha256:f00d00", "boo:testrepo:1-1"],
            raise_on_error=True,
        )

    def test_with_destination_tag(self, cmd):
        """Test with specified destination_tag."""
        util.copy_container(self.build, destination_tag="2-2")

        assert (
            mock.call(
                ["skopeo", "copy", "src:testrepo@sha256:f00d00", "dest1:testrepo:2-2"],
                raise_on_error=True,
            )
            in cmd.mock_calls
        )
        assert (
            mock.call(
                ["skopeo", "copy", "src:testrepo@sha256:f00d00", "dest2:testrepo:2-2"],
                raise_on_error=True,
            )
            in cmd.mock_calls
        )

    def test_with_extra_copy_flags(self, cmd):
        """Test with extra copy flags configured."""
        config["skopeo.extra_copy_flags"] = "--quiet,--remove-signatures"
        util.copy_container(self.build)

        assert (
            mock.call(
                [
                    "skopeo",
                    "copy",
                    "--quiet",
                    "--remove-signatures",
                    "src:testrepo@sha256:f00d00",
                    "dest1:testrepo:1-1",
                ],
                raise_on_error=True,
            )
            in cmd.mock_calls
        )
        assert (
            mock.call(
                [
                    "skopeo",
                    "copy",
                    "--quiet",
                    "--remove-signatures",
                    "src:testrepo@sha256:f00d00",
                    "dest2:testrepo:1-1",
                ],
                raise_on_error=True,
            )
            in cmd.mock_calls
        )


class TestTransactionalSessionMaker(base.BasePyTestCase):
    """This class contains tests on the TransactionalSessionMaker class."""

    @mock.patch("bodhi.server.util.log.exception")
    @mock.patch("bodhi.server.util.Session")
    def test___call___fail_rollback_failure(self, Session, log_exception):
        """
        Ensure that __call__() correctly handles the failure case when rolling back itself fails.

        If the wrapped code raises an Exception *and* session.rollback() itself raises an Exception,
        __call__() should log the failure to roll back, and then close and remove the Session, and
        should raise the original Exception again.
        """
        tsm = util.TransactionalSessionMaker()
        exception = ValueError("u can't do that lol")
        # Now let's make it super bad by having rollback raise an Exception
        Session.return_value.rollback.side_effect = OSError("lol now u can't connect to the db")

        with pytest.raises(ValueError) as exc_context, tsm():
            raise exception
        assert exc_context.value is exception

        log_exception.assert_called_once_with(
            "An Exception was raised while rolling back a transaction."
        )
        assert Session.return_value.commit.call_count == 0
        Session.return_value.rollback.assert_called_once_with()
        Session.remove.assert_called_once_with()

    @mock.patch("bodhi.server.util.log.exception")
    @mock.patch("bodhi.server.util.Session")
    def test___call___fail_rollback_success(self, Session, log_exception):
        """
        Ensure that __call__() correctly handles the failure case when rolling back is successful.

        If the wrapped code raises an Exception, __call__() should roll back the transaction, and
        close and remove the Session, and should raise the original Exception again.
        """
        tsm = util.TransactionalSessionMaker()
        exception = ValueError("u can't do that lol")

        with pytest.raises(ValueError) as exc_context, tsm():
            raise exception
        assert exc_context.value is exception

        assert log_exception.call_count == 0
        assert Session.return_value.commit.call_count == 0
        Session.return_value.rollback.assert_called_once_with()
        Session.remove.assert_called_once_with()

    @mock.patch("bodhi.server.util.log.exception")
    @mock.patch("bodhi.server.util.Session")
    def test___call___success(self, Session, log_exception):
        """
        Ensure that __call__() correctly handles the success case.

        __call__() should commit the transaction, and close and remove the Session upon a successful
        operation.
        """
        tsm = util.TransactionalSessionMaker()

        with tsm():
            pass

        assert log_exception.call_count == 0
        assert Session.return_value.rollback.call_count == 0
        Session.return_value.commit.assert_called_once_with()
        Session.remove.assert_called_once_with()


class TestPyfileToModule(base.BasePyTestCase):
    """Test the pyfile_to_module() function."""

    def setup_method(self, method):
        super().setup_method(method)
        self.tempdir = tempfile.mkdtemp("bodhi")

    def teardown_method(self, method):
        shutil.rmtree(self.tempdir)
        super().teardown_method(method)

    def test_basic_call(self):
        filepath = os.path.join(self.tempdir, "testfile.py")
        with open(filepath, "w") as fh:
            fh.write("FOO = 'bar'\n")
        result = util.pyfile_to_module(filepath, "testfile")
        assert result.FOO == "bar"
        assert result.__file__ == filepath
        assert result.__name__ == "testfile"

    def test_invalid_path(self):
        filepath = os.path.join(self.tempdir, "does-not-exist.py")
        with pytest.raises(IOError) as cm:
            util.pyfile_to_module(filepath, "testfile")
        assert str(cm.value) == (
            "[Errno 2] Unable to load file (No such file or directory):"
            f" '{self.tempdir}/does-not-exist.py'"
        )

    def test_invalid_path_silent(self):
        filepath = os.path.join(self.tempdir, "does-not-exist.py")
        try:
            result = util.pyfile_to_module(filepath, "testfile", silent=True)
        except OSError as e:
            self.fail(f"pyfile_to_module raised an exception in silent mode: {e}")
        assert not result


class TestJsonEscape:
    """Tests for the json_escape() function."""

    def test_doublequotes_escaped(self):
        """Test that double quotes are escaped correctly for JSON.parse()."""
        title = 'This is a "terrible" bug title!'
        assert util.json_escape(title) == 'This is a \\"terrible\\" bug title!'


class TestPageUrl:
    """Tests for the page_url() method."""

    def test_multi_values_parameter(self):
        """Ensure correct url is generated from multiple values for same filter."""
        context = mock.Mock()
        context.get().path_url = "http://localhost:6543"
        context.get().params = MultiDict(
            [("search", ""), ("status", "pending"), ("status", "testing")]
        )
        page = 2
        expected_url = "http://localhost:6543?search=&status=pending&status=testing&page=2"
        assert util.page_url(context, page) == expected_url


class TestEOLReleases(base.BasePyTestCase):
    """Tests for the eol_releases() function."""

    def setup_method(self, method):
        super().setup_method(method)
        self.f37 = self.create_release("37")

    def test_approaching_eol(self):
        """Test that a release approaching EOL is reported."""
        self.f37.eol = datetime.now(UTC).date() + timedelta(days=20)
        self.db.commit()
        assert util.eol_releases() == [("Fedora 37", self.f37.eol)]

    def test_eol_far_away(self):
        """Test that a release not approaching EOL is not reported."""
        self.f37.eol = datetime.now(UTC).date() + timedelta(days=31)
        self.db.commit()
        assert util.eol_releases() == []

    def test_archived_release(self):
        """Test that an archived release past EOL is not reported."""
        self.f37.state = ReleaseState.archived
        self.f37.eol = datetime.now(UTC).date() - timedelta(days=20)
        self.db.commit()
        assert util.eol_releases() == []


class TestGetCreaterepoConfig(base.BasePyTestCase):
    """Tests for the get_createrepo_config() method."""

    def setup_method(self, method):
        super().setup_method(method)
        self.tempdir = tempfile.mkdtemp("bodhi")
        self.createrepo_config = os.path.join(self.tempdir, "createrepo_c.ini")
        with open(self.createrepo_config, "w") as crconf:
            crconf.write(
                "[DEFAULT]\n"
                "updateinfo-compress-type = XZ\n"
                "repodata-compress-type =\n"
                "general-compress = False\n"
                "zchunk = True\n"
                "[prefix.FEDORA]\n"
                "updateinfo-compress-type = BZ2\n"
                "zchunk = False\n"
                "[release.F40]\n"
                "repodata-compress-type = xz\n"
                "zchunk = False\n"
            )
        self.f40 = self.create_release("40")

    @mock.patch("bodhi.server.util.log.info")
    def test_load_defaults(self, info_log):
        """Ensure defaults from config file are returned if no override match."""
        self.f40.name = "F39"
        self.f40.id_prefix = "DONT-MATCH"
        self.db.commit()
        with mock.patch.dict(config, {"createrepo_c_config": self.createrepo_config}):
            cr_config = util.get_createrepo_config(self.f40)
        assert cr_config.uinfo_comp == "XZ"
        assert cr_config.repodata_comp == ""
        assert cr_config.general_comp is False
        assert cr_config.zchunk is True
        info_log.assert_any_call("Using createrepo_c defaults config.")

    @mock.patch("bodhi.server.util.log.info")
    def test_load_prefix_override(self, info_log):
        """Ensure Release.id_prefix override defaults."""
        self.f40.name = "F39"
        self.db.commit()
        with mock.patch.dict(config, {"createrepo_c_config": self.createrepo_config}):
            cr_config = util.get_createrepo_config(self.f40)
        assert cr_config.uinfo_comp == "BZ2"
        assert cr_config.repodata_comp == ""
        assert cr_config.general_comp is False
        assert cr_config.zchunk is False
        info_log.assert_any_call(f"Using custom createrepo_c config for {self.f40.id_prefix}.")

    @mock.patch("bodhi.server.util.log.info")
    def test_load_release_override(self, info_log):
        """Ensure Release.name override defaults and NOT inherit from id_prefix also."""
        with mock.patch.dict(config, {"createrepo_c_config": self.createrepo_config}):
            cr_config = util.get_createrepo_config(self.f40)
        assert cr_config.uinfo_comp == "XZ"
        assert cr_config.repodata_comp == "xz"
        assert cr_config.general_comp is False
        assert cr_config.zchunk is False
        info_log.assert_any_call(f"Using custom createrepo_c config for {self.f40.name}.")

    @mock.patch("bodhi.server.util.log.warning")
    def test_config_file_not_found(self, warn_log):
        """Ensure hardcoded defaults are returned if no config file is found."""
        with mock.patch.dict(config, {"createrepo_c_config": "./no_conf.ini"}):
            cr_config = util.get_createrepo_config(self.f40)
        assert cr_config.uinfo_comp == "XZ"
        assert cr_config.repodata_comp == ""
        assert cr_config.general_comp is False
        assert cr_config.zchunk is True
        warn_log.assert_any_call("No createrepo_c config file found.")

    @mock.patch("bodhi.server.util.log")
    def test_bad_config_file(self, mock_log):
        """Ensure hardcoded defaults are returned with an error using a bad config file."""
        broken_config = os.path.join(self.tempdir, "broken_conf.ini")
        with open(broken_config, "w") as crconf:
            crconf.write("bad file\n")
        with mock.patch.dict(config, {"createrepo_c_config": broken_config}):
            cr_config = util.get_createrepo_config(self.f40)
        assert cr_config.uinfo_comp == "XZ"
        assert cr_config.repodata_comp == ""
        assert cr_config.general_comp is False
        assert cr_config.zchunk is True
        mock_log.error.assert_any_call(f"Error reading {broken_config}.")
        mock_log.warning.assert_any_call("No createrepo_c config file found.")


class TestHasSecurityDigest(base.BasePyTestCase):
    """Test the has_security_digest() function."""

    def test_digest_exists(self, tmp_path):
        """The function returns True if the digest of the release exists."""
        (tmp_path / "security-digest-f43.json.gz").write_bytes(b"digest")

        with mock.patch.dict(config, {"security_digest_dir": str(tmp_path)}):
            assert util.has_security_digest(None, "F43") is True

    def test_digest_of_another_release(self, tmp_path):
        """The function returns False if only the digests of other releases exist."""
        (tmp_path / "security-digest-f42.json.gz").write_bytes(b"digest")

        with mock.patch.dict(config, {"security_digest_dir": str(tmp_path)}):
            assert util.has_security_digest(None, "F43") is False

    def test_directory_does_not_exist(self, tmp_path):
        """A missing directory is not an error: there is just no digest."""

        with mock.patch.dict(config, {"security_digest_dir": str(tmp_path / "missing")}):
            assert util.has_security_digest(None, "F43") is False

    def test_not_a_file(self, tmp_path):
        """Something which is not a regular file is not a digest."""
        (tmp_path / "security-digest-f43.json.gz").mkdir()

        with mock.patch.dict(config, {"security_digest_dir": str(tmp_path)}):
            assert util.has_security_digest(None, "F43") is False

    def test_name_that_can_not_be_served(self, tmp_path):
        """No link is shown for a digest which the view would refuse to serve."""
        (tmp_path / "security-digest-f 43.json.gz").write_bytes(b"digest")

        with mock.patch.dict(config, {"security_digest_dir": str(tmp_path)}):
            assert util.has_security_digest(None, "F 43") is False

    def test_symlink_outside_directory(self, tmp_path):
        """A symbolic link pointing outside of the digests directory is not a digest."""
        digests = tmp_path / "digests"
        digests.mkdir()
        (tmp_path / "secret").write_text("secret")
        (digests / "security-digest-f43.json.gz").symlink_to(tmp_path / "secret")

        with mock.patch.dict(config, {"security_digest_dir": str(digests)}):
            assert util.has_security_digest(None, "F43") is False


class TestSecurityDigestFilename:
    """Test the security_digest_filename() function."""

    @pytest.mark.parametrize(
        ("release_name", "expected"),
        (
            ("F43", "security-digest-f43.json.gz"),
            ("EPEL-10.1", "security-digest-epel-10.1.json.gz"),
            ("ELN", "security-digest-eln.json.gz"),
        ),
    )
    def test_filename(self, release_name, expected):
        """The name of the file is built from the lower case name of the release."""
        assert util.security_digest_filename(release_name) == expected


class TestSecurityDigestPath(base.BasePyTestCase):
    """Test the security_digest_path() function."""

    def test_valid_name(self, tmp_path):
        """A valid name gives the path in the digests directory, even if the file is missing."""
        with mock.patch.dict(config, {"security_digest_dir": str(tmp_path)}):
            path = util.security_digest_path("security-digest-f43.json.gz")

        assert path == str(tmp_path.resolve() / "security-digest-f43.json.gz")

    def test_name_with_dots(self, tmp_path):
        """Names of releases like EPEL-10.1, which contain a dot, are valid."""
        with mock.patch.dict(config, {"security_digest_dir": str(tmp_path)}):
            path = util.security_digest_path("security-digest-epel-10.1.json.gz")

        assert path == str(tmp_path.resolve() / "security-digest-epel-10.1.json.gz")

    @pytest.mark.parametrize(
        "name",
        (
            "",
            # Not a digest
            "secret.txt",
            "security-digest-f43.json",
            "security-digest-f43.json.gz.tmp",
            "tmpab12cd.tmp",
            # No release in the name
            "security-digest-.json.gz",
            # Characters which are not allowed
            "Security-Digest-F43.json.gz",
            "security-digest-f 43.json.gz",
            "security-digest-\u00e9.json.gz",
            # Anything which is not directly in the digests directory
            "sub/security-digest-f43.json.gz",
            "../security-digest-f43.json.gz",
            "security-digest-f43.json.gz/",
        ),
    )
    def test_invalid_name(self, name, tmp_path):
        """Names which are not the ones of the digests are refused."""
        with mock.patch.dict(config, {"security_digest_dir": str(tmp_path)}):
            assert util.security_digest_path(name) is None

    def test_symlink_outside_directory(self, tmp_path):
        """A symbolic link pointing outside of the digests directory is refused."""
        digests = tmp_path / "digests"
        digests.mkdir()
        (tmp_path / "secret").write_text("secret")
        (digests / "security-digest-f43.json.gz").symlink_to(tmp_path / "secret")

        with mock.patch.dict(config, {"security_digest_dir": str(digests)}):
            assert util.security_digest_path("security-digest-f43.json.gz") is None

    def test_symlink_inside_directory(self, tmp_path):
        """A symbolic link which stays in the digests directory gives the real path."""
        (tmp_path / "security-digest-f43.json.gz").write_bytes(b"digest")
        (tmp_path / "security-digest-latest.json.gz").symlink_to(
            tmp_path / "security-digest-f43.json.gz"
        )

        with mock.patch.dict(config, {"security_digest_dir": str(tmp_path)}):
            path = util.security_digest_path("security-digest-latest.json.gz")

        assert path == str(tmp_path.resolve() / "security-digest-f43.json.gz")

    def test_directory_is_a_symlink(self, tmp_path):
        """The configured directory can be a symbolic link."""
        digests = tmp_path / "digests"
        digests.mkdir()
        link = tmp_path / "link"
        link.symlink_to(digests)

        with mock.patch.dict(config, {"security_digest_dir": str(link)}):
            path = util.security_digest_path("security-digest-f43.json.gz")

        assert path == str(digests.resolve() / "security-digest-f43.json.gz")


class TestSecurityDigestUrl:
    """Test the security_digest_url() function."""

    def test_url(self):
        """The URL is the one of the route serving the digest of the release."""
        request = mock.MagicMock()
        request.route_url.return_value = "https://example.com/security-digests/digest"
        context = {"request": request}

        url = util.security_digest_url(context, "F43")

        assert url == "https://example.com/security-digests/digest"
        request.route_url.assert_called_once_with(
            "security_digest", filename="security-digest-f43.json.gz"
        )

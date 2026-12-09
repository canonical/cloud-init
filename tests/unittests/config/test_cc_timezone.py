# Copyright (C) 2013 Hewlett-Packard Development Company, L.P.
#
# Author: Juerg Haefliger <juerg.haefliger@hp.com>
#
# This file is part of cloud-init. See LICENSE file for license information.

import logging
from io import BytesIO

import pytest
from configobj import ConfigObj

from cloudinit import util
from cloudinit.config import cc_timezone
from tests.unittests.util import get_cloud

LOG = logging.getLogger(__name__)


class TestTimezone:

    def test_set_timezone_sles(self, fake_filesystem):
        cfg = {
            "timezone": "Tatooine/Bestine",
        }
        cc = get_cloud("sles")
        # Create a dummy timezone file
        dummy_contents = "0123456789abcdefgh"
        util.write_file(
            "/usr/share/zoneinfo/%s" % cfg["timezone"], dummy_contents
        )
        cc_timezone.handle("cc_timezone", cfg, cc, [])

        contents = util.load_binary_file("/etc/sysconfig/clock")
        n_cfg = ConfigObj(BytesIO(contents))

        assert {"TIMEZONE": cfg["timezone"]} == dict(n_cfg)

        localtime_contents = util.load_text_file("/etc/localtime")
        assert dummy_contents == localtime_contents.strip()

    @pytest.mark.parametrize("timezone", [None, False, "", "false"])
    def test_disabled_timezone_is_not_applied(
        self, fake_filesystem, mocker, timezone
    ):
        """False-like values must not be used as a timezone name.

        YAML renders an empty ``timezone:`` as None and ``timezone: false``
        as a boolean. Neither is a timezone name, so the module must skip
        them instead of passing "None"/"False" to the distro.
        """
        cc = get_cloud("ubuntu")
        m_set_timezone = mocker.patch.object(cc.distro, "set_timezone")

        cc_timezone.handle("cc_timezone", {"timezone": timezone}, cc, [])

        m_set_timezone.assert_not_called()

    def test_timezone_is_applied(self, fake_filesystem, mocker):
        cc = get_cloud("ubuntu")
        m_set_timezone = mocker.patch.object(cc.distro, "set_timezone")

        cc_timezone.handle(
            "cc_timezone", {"timezone": "America/New_York"}, cc, []
        )

        m_set_timezone.assert_called_once_with("America/New_York")

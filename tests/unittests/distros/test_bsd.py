# This file is part of cloud-init. See LICENSE file for license information.

"""Tests for cloudinit/distros/bsd.py"""

import pytest

from tests.unittests.helpers import get_distro, mock

M_PATH = "cloudinit.distros.bsd."


@pytest.fixture
def distro():
    """Return a fresh FreeBSD Distro, a concrete subclass of BSD."""
    return get_distro("freebsd")


class TestGenerateFallbackConfig:
    INTERFACES_BY_MAC = {
        "00:11:22:33:44:55": "vtnet0",
        "aa:bb:cc:dd:ee:ff": "vtnet1",
    }

    FALLBACK_CFG = {
        "version": 1,
        "config": [
            {
                "type": "physical",
                "name": "vtnet0",
                "mac_address": "00:11:22:33:44:55",
                "subnets": [{"type": "dhcp"}],
            },
            {
                "type": "physical",
                "name": "vtnet1",
                "mac_address": "aa:bb:cc:dd:ee:ff",
                "subnets": [{"type": "dhcp"}],
            },
        ],
    }

    skiplog = (
        "Skipping generating fallback_config as "
        "disable_fallback_netcfg is: True"
    )

    @pytest.mark.parametrize(
        "cfg",
        [
            pytest.param({}, id="unset_defaults_to_enabled"),
            pytest.param(
                {"disable_fallback_netcfg": False}, id="explicitly_false"
            ),
        ],
    )
    def test_fallback_generated_when_not_disabled(self, cfg, distro, caplog):
        distro._cfg.pop("disable_fallback_netcfg", None)
        distro._cfg.update(cfg)
        with mock.patch(
            M_PATH + "net.get_interfaces_by_mac",
            return_value=self.INTERFACES_BY_MAC,
        ) as m_macs:
            assert distro.generate_fallback_config() == self.FALLBACK_CFG
        m_macs.assert_called_once_with()
        assert self.skiplog not in caplog.text

    def test_fallback_skipped_when_disabled(self, distro, caplog):
        distro._cfg["disable_fallback_netcfg"] = True
        with mock.patch(M_PATH + "net.get_interfaces_by_mac") as m_macs:
            assert distro.generate_fallback_config() is None
        m_macs.assert_not_called()
        assert self.skiplog in caplog.text

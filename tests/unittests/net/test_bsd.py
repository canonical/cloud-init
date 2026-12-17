# This file is part of cloud-init. See LICENSE file for license information.

from unittest import mock

import pytest

from cloudinit.net import freebsd, network_state


@pytest.fixture
def rc_conf(tmp_path):
    """Return a FreeBSD renderer which records rc.conf values."""
    values = {}

    def record(key, value):
        values[key] = value

    renderer = freebsd.Renderer()
    renderer.target = str(tmp_path)
    with mock.patch(
        "cloudinit.net.bsd.net.get_interfaces_by_mac", return_value={}
    ), mock.patch.object(renderer, "set_rc_config_value", side_effect=record):
        yield renderer, values


def _render(renderer, network_config):
    ns = network_state.parse_net_config_data(network_config)
    renderer._ifconfig_entries(ns)
    renderer._route_entries(ns)
    renderer.write_config()


class TestFreeBSDRenderer:
    def test_v2_mixed_ipv4_ipv6_addresses_and_gateways(self, rc_conf):
        """IPv6 addresses from a v2 config render as inet6 (GH-5319)."""
        renderer, values = rc_conf
        _render(
            renderer,
            {
                "version": 2,
                "ethernets": {
                    "ens192": {
                        "gateway4": "10.0.0.1",
                        "gateway6": "2a02:abc:9::1",
                        "addresses": [
                            "10.0.0.5/24",
                            "2a02:abc:9::7e6/64",
                        ],
                    }
                },
            },
        )

        assert (
            "inet 10.0.0.5 netmask 255.255.255.0" == values["ifconfig_ens192"]
        )
        assert "inet6 2a02:abc:9::7e6/64" == values["ifconfig_ens192_ipv6"]
        assert "10.0.0.1" == values["defaultrouter"]
        assert "2a02:abc:9::1" == values["ipv6_defaultrouter"]

    def test_v1_static6_address_and_gateway(self, rc_conf):
        """An explicit v1 static6 subnet keeps rendering as inet6."""
        renderer, values = rc_conf
        _render(
            renderer,
            {
                "version": 1,
                "config": [
                    {
                        "type": "physical",
                        "name": "ens192",
                        "mac_address": "52:54:00:12:34:00",
                        "subnets": [
                            {
                                "type": "static6",
                                "address": "2a02:abc:9::7e6/64",
                                "gateway": "2a02:abc:9::1",
                            }
                        ],
                    }
                ],
            },
        )

        assert "inet6 2a02:abc:9::7e6/64" == values["ifconfig_ens192_ipv6"]
        assert "2a02:abc:9::1" == values["ipv6_defaultrouter"]

    def test_v2_ipv6_default_route(self, rc_conf):
        """A v2 default route to ::/0 sets ipv6_defaultrouter."""
        renderer, values = rc_conf
        _render(
            renderer,
            {
                "version": 2,
                "ethernets": {
                    "ens192": {
                        "addresses": ["2a02:abc:9::7e6/64"],
                        "routes": [{"to": "::/0", "via": "2a02:abc:9::1"}],
                    }
                },
            },
        )

        assert "inet6 2a02:abc:9::7e6/64" == values["ifconfig_ens192_ipv6"]
        assert "2a02:abc:9::1" == values["ipv6_defaultrouter"]

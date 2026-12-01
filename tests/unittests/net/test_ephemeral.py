# This file is part of cloud-init. See LICENSE file for license information.

from typing import Any
from unittest import mock

import pytest

from cloudinit.net.ephemeral import EphemeralIPNetwork, EphemeralIPv6Network
from cloudinit.subp import ProcessExecutionError
from cloudinit.url_helper import UrlError
from tests.unittests.helpers import does_not_raise
from tests.unittests.util import MockDistro

M_PATH = "cloudinit.net.ephemeral."


class TestEphemeralIPNetwork:
    @pytest.mark.parametrize(
        "ipv6",
        [
            pytest.param(False, id="no_ipv6"),
            pytest.param(True, id="ipv6"),
        ],
    )
    @pytest.mark.parametrize(
        "ipv4",
        [
            pytest.param(False, id="no_ipv4"),
            pytest.param(True, id="ipv4"),
        ],
    )
    @pytest.mark.parametrize(
        "has_connectivity",
        [
            pytest.param(True, id="has_connectivity"),
            pytest.param(False, id="no_connectivity"),
        ],
    )
    @mock.patch(M_PATH + "contextlib.ExitStack")
    @mock.patch(M_PATH + "EphemeralIPv6Network")
    @mock.patch(M_PATH + "EphemeralDHCPv4")
    def test_stack_order(
        self,
        m_ephemeral_dhcp_v4,
        m_ephemeral_ip_v6_network,
        m_exit_stack,
        has_connectivity,
        ipv4,
        ipv6,
        caplog,
    ):
        interface = object()
        distro = MockDistro()
        with mock.patch(
            M_PATH + "_check_connectivity_to_imds"
        ) as m_check_connectivity_to_imds:
            m_check_connectivity_to_imds.return_value = (
                "http://fake_url" if has_connectivity else None
            )
            with EphemeralIPNetwork(
                distro,
                interface,
                ipv4=ipv4,
                ipv6=ipv6,
                connectivity_urls_data=[{"url": "http://fake_url"}],
            ) as ephemeral_net:
                pass
        # assert that the connectivity check was called if either ipv4 or ipv6
        # is enabled (__enter__ exits early if both are disabled)
        if ipv4 or ipv6:
            assert m_check_connectivity_to_imds.call_count == (
                2 if ipv4 and ipv6 and not has_connectivity else 1
            )
            # check caplog for appropriate messages based on connectivity
            if has_connectivity:
                url = "http://fake_url"
                assert (
                    f"We already have connectivity to IMDS at {url}"
                    ", skipping DHCP." in caplog.text
                )
            else:
                assert (
                    "No connectivity to IMDS, attempting DHCP setup."
                    in caplog.text
                )

        expected_call_args_list = []
        # ipv4 should only be attempted if it is enabled and there is no
        # connectivity before the ephemeral network is brought up
        if ipv4 and not has_connectivity:
            expected_call_args_list.append(
                mock.call(m_ephemeral_dhcp_v4.return_value)
            )
            assert [
                mock.call(
                    distro=distro,
                    iface=interface,
                )
            ] == m_ephemeral_dhcp_v4.call_args_list
        # otherwise, assert that ephemeral_dhcp_v4 was not called
        else:
            assert [] == m_ephemeral_dhcp_v4.call_args_list

        # likewise, ipv6 should only be attempted if it is enabled and there is
        # no connectivity before the ephemeral network is brought up
        if ipv6 and not has_connectivity:
            expected_call_args_list.append(
                mock.call(m_ephemeral_ip_v6_network.return_value)
            )
            assert [
                mock.call(distro, interface)
            ] == m_ephemeral_ip_v6_network.call_args_list
        else:
            assert [] == m_ephemeral_ip_v6_network.call_args_list

        if ipv4 and ipv6 and not has_connectivity:
            expected_call_args_list.reverse()
        assert (
            expected_call_args_list
            == m_exit_stack.return_value.enter_context.call_args_list
        )
        # if we had to bring up ephemeral ipv6 and we have no ipv4,
        # the state message should reflect that we are using link-local ipv6
        if ipv6 and (not ipv4 and not has_connectivity):
            assert "using link-local ipv6" == ephemeral_net.state_msg

    @pytest.mark.parametrize(
        "m_v4, m_v6, m_context, m_side_effects",
        [
            pytest.param(
                False, True, does_not_raise(), [None, None], id="v6_only"
            ),
            pytest.param(
                True, False, does_not_raise(), [None, None], id="v4_only"
            ),
            pytest.param(
                True,
                True,
                does_not_raise(),
                [ProcessExecutionError, None],
                id="v4_error",
            ),
            pytest.param(
                True,
                True,
                does_not_raise(),
                [None, ProcessExecutionError],
                id="v6_error",
            ),
            pytest.param(
                True,
                True,
                pytest.raises(ProcessExecutionError),
                [
                    ProcessExecutionError,
                    ProcessExecutionError,
                ],
                id="v4_v6_error",
            ),
        ],
    )
    def test_interface_init_failures(
        self, m_v4, m_v6, m_context, m_side_effects, mocker
    ):
        mocker.patch(
            "cloudinit.net.ephemeral.EphemeralDHCPv4"
        ).return_value.__enter__.side_effect = m_side_effects[0]
        mocker.patch(
            "cloudinit.net.ephemeral.EphemeralIPv6Network"
        ).return_value.__enter__.side_effect = m_side_effects[1]
        distro = MockDistro()
        with m_context:
            with EphemeralIPNetwork(distro, "eth0", ipv4=m_v4, ipv6=m_v6):
                pass

    @pytest.mark.parametrize(
        [
            "connectivity_urls_data",
            "has_connectivity",
        ],
        [
            pytest.param(
                [{"url": "http://fake_url"}],
                True,
                id="basic_has_connectivity",
            ),
            pytest.param(
                [{"url": "http://fake_url"}],
                False,
                id="basic_no_connectivity",
            ),
            pytest.param(
                [],
                None,
                id="exits_early_no_urls",
            ),
            pytest.param(
                [{"url": "http://fake_url"}],
                False,
                id="basic_url_error",
            ),
            pytest.param(
                [
                    {"url": "http://fake_url"},
                    {"url": "http://fake_url2", "headers": {"key": "value"}},
                ],
                True,
                id="headers_has_connectivity",
            ),
        ],
    )
    # mock out _do_ipv4 and _do_ipv6
    @mock.patch(
        M_PATH + "EphemeralIPNetwork._perform_ephemeral_network_setup",
        return_value=(True, None),
    )
    @mock.patch(
        M_PATH + "EphemeralIPNetwork._perform_ephemeral_network_setup",
        return_value=(True, None),
    )
    def test_check_connectivity_to_imds(
        self,
        m_do_ipv6,
        m_do_ipv4,
        connectivity_urls_data,
        has_connectivity,
        caplog,
    ):

        def wait_for_url_side_effect(
            urls,
            headers_cb,
            timeout,
            connect_synchronously,
            max_wait,
        ):
            assert urls == [
                url_data["url"] for url_data in connectivity_urls_data
            ]
            for entry in connectivity_urls_data:
                assert headers_cb(entry["url"]) == entry.get("headers")
            if not has_connectivity:
                raise UrlError("fake error")
            return urls[0], b"{}"

        # how wait_for_url is imported in the module:
        # from cloudinit.url_helper import UrlError, wait_for_url

        distro = MockDistro()
        with mock.patch(M_PATH + "wait_for_url") as m_wait_for_url:
            m_wait_for_url.side_effect = wait_for_url_side_effect
            with EphemeralIPNetwork(
                distro,
                "eth0",
                connectivity_urls_data=connectivity_urls_data,
            ):
                pass

        if not connectivity_urls_data:
            assert not m_wait_for_url.called
        elif has_connectivity:
            assert m_wait_for_url.called
        else:
            assert (
                "Failed to reach IMDS without ephemeral network setup: "
                "fake error" in caplog.text
            )
            assert m_wait_for_url.called
        # check caplog for appropriate messages based on connectivity
        if has_connectivity:
            url = [url_data["url"] for url_data in connectivity_urls_data][0]
            assert (
                f"We already have connectivity to IMDS at {url}, "
                "skipping DHCP." in caplog.text
            )
        else:
            assert (
                "No connectivity to IMDS, attempting DHCP setup."
                in caplog.text
            )


def test_ipv6_imds_reachability_avoids_ipv4_dhcp(mocker):
    """Reachable IPv6 metadata must bypass IPv4 DHCP on IPv6-only OCI."""
    reachable = {"ipv6": False}
    url = "http://[fd00:c1::a9fe:a9fe]/opc/v2/instance/"

    def link_up(*_args):
        reachable["ipv6"] = True

    m_ipv4 = mocker.patch(M_PATH + "EphemeralDHCPv4")
    m_ipv6 = mocker.patch(M_PATH + "EphemeralIPv6Network")
    m_ipv6.return_value.__enter__.side_effect = link_up
    mocker.patch(
        M_PATH + "_check_connectivity_to_imds",
        side_effect=lambda _: url if reachable["ipv6"] else None,
    )
    with EphemeralIPNetwork(
        MockDistro(),
        "test-nic",
        ipv4=True,
        ipv6=True,
        connectivity_urls_data=[{"url": url}],
    ):
        pass
    assert reachable["ipv6"], "Precondition: IPv6 link was not brought up"
    assert m_ipv4.call_count == 0, "IPv4 DHCP delayed reachable IPv6 metadata"


@pytest.mark.parametrize(
    "v6_error, v6_reachable, v4_error",
    [
        pytest.param(True, False, False, id="ipv6-link-fails-ipv4-fallback"),
        pytest.param(False, False, False, id="ipv6-imds-fails-ipv4-fallback"),
        pytest.param(False, True, True, id="ipv6-imds-skips-failing-ipv4"),
        pytest.param(True, False, True, id="both-links-fail"),
        pytest.param(False, False, True, id="ipv6-link-up-ipv4-fails"),
    ],
)
def test_ipv6_first_preserves_fallback_and_cleanup(
    v6_error, v6_reachable, v4_error, mocker
):
    m_v4 = mocker.patch(M_PATH + "EphemeralDHCPv4").return_value
    m_v6 = mocker.patch(M_PATH + "EphemeralIPv6Network").return_value
    error4 = ProcessExecutionError()
    if v4_error:
        m_v4.__enter__.side_effect = error4
    if v6_error:
        m_v6.__enter__.side_effect = ProcessExecutionError()
    url = "http://[fd00:c1::a9fe:a9fe]/opc/v2/instance/"
    mocker.patch(
        M_PATH + "_check_connectivity_to_imds",
        side_effect=[None, url if v6_reachable else None],
    )
    context = (
        pytest.raises(ProcessExecutionError)
        if v4_error and v6_error
        else does_not_raise()
    )
    with context as caught:
        with EphemeralIPNetwork(
            MockDistro(),
            "test-nic",
            ipv4=True,
            ipv6=True,
            connectivity_urls_data=[{"url": url}],
        ):
            pass
    if v4_error and v6_error:
        assert caught.value is error4
    skipped_v4 = v6_reachable and not v6_error
    assert m_v4.__enter__.call_count == (0 if skipped_v4 else 1)
    assert m_v6.__exit__.call_count == (0 if v6_error else 1)
    assert m_v4.__exit__.call_count == (0 if skipped_v4 or v4_error else 1)


@pytest.mark.parametrize("link_up", [True, False])
@pytest.mark.parametrize("body_fails", [True, False])
def test_owned_ipv6_metadata_route_cleanup(link_up, body_fails, mocker):
    mocker.patch.object(EphemeralIPv6Network, "_wait_for_link_local")
    mocker.patch(
        M_PATH + "net.read_sys_net", return_value="up" if link_up else "down"
    )
    m_subp = mocker.patch(M_PATH + "subp.subp")
    distro = MockDistro()
    m_link = mocker.patch.object(distro.net_ops, "link_up")
    context = pytest.raises(ValueError) if body_fails else does_not_raise()
    with context:
        with EphemeralIPv6Network(distro, "nic-two", "fd00:c1::a9fe:a9fe"):
            if body_fails:
                raise ValueError("metadata fetch failed")
    assert m_link.call_count == (0 if link_up else 1)
    assert m_subp.call_args_list == [
        mock.call(
            [
                "ip",
                "-6",
                "route",
                "add",
                "fd00:c1::a9fe:a9fe/128",
                "dev",
                "nic-two",
                "metric",
                "42760",
                "proto",
                "static",
            ]
        ),
        mock.call(
            [
                "ip",
                "-6",
                "route",
                "del",
                "fd00:c1::a9fe:a9fe/128",
                "dev",
                "nic-two",
                "metric",
                "42760",
                "proto",
                "static",
            ]
        ),
    ]


def test_existing_ipv6_metadata_route_is_preserved(mocker):
    mocker.patch.object(EphemeralIPv6Network, "_wait_for_link_local")
    mocker.patch(M_PATH + "net.read_sys_net", return_value="up")
    m_subp = mocker.patch(
        M_PATH + "subp.subp",
        side_effect=ProcessExecutionError(
            stderr="RTNETLINK answers: File exists", exit_code=2
        ),
    )
    with EphemeralIPv6Network(MockDistro(), "nic-two", "fd00:c1::a9fe:a9fe"):
        pass
    assert m_subp.call_count == 1


def test_ipv6_route_add_failure_keeps_ipv4_fallback(mocker):
    mocker.patch.object(EphemeralIPv6Network, "_wait_for_link_local")
    mocker.patch(M_PATH + "net.read_sys_net", return_value="up")
    mocker.patch(
        M_PATH + "subp.subp",
        side_effect=ProcessExecutionError(stderr="not permitted", exit_code=2),
    )
    m_v4 = mocker.patch(M_PATH + "EphemeralDHCPv4")
    mocker.patch(M_PATH + "_check_connectivity_to_imds", return_value=None)
    with EphemeralIPNetwork(
        MockDistro(),
        "nic-two",
        ipv6=True,
        connectivity_urls_data=[{"url": "http://metadata"}],
        ipv6_metadata_route="fd00:c1::a9fe:a9fe",
    ):
        pass
    assert m_v4.call_count == 1


def test_invalid_ipv6_metadata_route_is_rejected():
    with pytest.raises(ValueError):
        EphemeralIPv6Network(MockDistro(), "nic-two", "169.254.169.254")


@pytest.mark.parametrize("tentative", [True, False])
def test_metadata_route_waits_for_usable_link_local(tentative, mocker):
    import json

    waiting = [{"addr_info": [{"local": "fe80::1", "tentative": True}]}]
    ready = [{"addr_info": [{"local": "fe80::1"}]}]
    sequence = (
        [([], ""), (waiting, ""), (ready, "")] if tentative else [(ready, "")]
    )
    m_subp = mocker.patch(
        M_PATH + "subp.subp",
        side_effect=[(json.dumps(a), b) for a, b in sequence],
    )
    m_sleep = mocker.patch(M_PATH + "time.sleep")
    network = EphemeralIPv6Network(
        MockDistro(), "nic-two", "fd00:c1::a9fe:a9fe"
    )
    network._wait_for_link_local()
    assert m_subp.call_count == (3 if tentative else 1)
    assert m_sleep.call_count == (2 if tentative else 0)


@pytest.mark.parametrize(
    "address",
    [
        {},
        {"local": "fe80::1", "dadfailed": True},
        {"local": "fe80::1", "flags": ["tentative"]},
    ],
)
def test_unusable_link_local_has_bounded_wait(address, mocker):
    import json

    mocker.patch(
        M_PATH + "subp.subp",
        return_value=(json.dumps([{"addr_info": [address]}]), ""),
    )
    m_sleep = mocker.patch(M_PATH + "time.sleep")
    network = EphemeralIPv6Network(
        MockDistro(), "nic-two", "fd00:c1::a9fe:a9fe"
    )
    with pytest.raises(ProcessExecutionError, match="within 3s"):
        network._wait_for_link_local()
    assert m_sleep.call_count == 30


@pytest.mark.parametrize("ipv4_works", [True, False])
def test_oracle_probe_route_does_not_delay_working_ipv4(ipv4_works, mocker):
    """A failed speculative IPv6 route must not slow IPv4 metadata reads."""
    mocker.patch(M_PATH + "net.read_sys_net", return_value="up")
    mocker.patch.object(EphemeralIPv6Network, "_wait_for_link_local")
    m_commands = mocker.patch(M_PATH + "subp.subp", return_value=("", ""))
    m_dhcp = mocker.patch(M_PATH + "EphemeralDHCPv4").return_value
    if not ipv4_works:
        m_dhcp.__enter__.side_effect = ProcessExecutionError(stderr="no IPv4")
    m_probe = mocker.patch(
        M_PATH + "_check_connectivity_to_imds", return_value=None
    )
    urls = [{"url": "http://[fd00:c1::a9fe:a9fe]/", "timeout": 5}]
    route_delete = [
        "ip",
        "-6",
        "route",
        "del",
        "fd00:c1::a9fe:a9fe/128",
        "dev",
        "nic-two",
        "metric",
        "42760",
        "proto",
        "static",
    ]
    with EphemeralIPNetwork(
        MockDistro(),
        "nic-two",
        ipv4=True,
        ipv6=True,
        connectivity_urls_data=urls,
        ipv6_metadata_route="fd00:c1::a9fe:a9fe",
    ):
        deletes = [
            call
            for call in m_commands.call_args_list
            if call.args[0] == route_delete
        ]
        assert len(deletes) == int(ipv4_works)
        # Failed IPv4 retains the IPv6 path for the normal metadata retry.
        assert m_probe.call_args_list[0].args[0] == urls
        assert urls[0]["timeout"] == 5, "Probe must not mutate caller budgets"
    assert (
        sum(call.args[0] == route_delete for call in m_commands.call_args_list)
        == 1
    )


def test_post_ipv6_probe_budget_does_not_change_normal_metadata_budget(mocker):
    mocker.patch(M_PATH + "EphemeralIPv6Network")
    mocker.patch(M_PATH + "EphemeralDHCPv4")
    m_probe = mocker.patch(
        M_PATH + "_check_connectivity_to_imds", return_value=None
    )
    urls: list[dict[str, Any]] = [
        {"url": "http://v6-one/", "timeout": 0.2},
        {"url": "http://v6-two/", "timeout": 5},
        {"url": "http://v6-three/"},
    ]
    with EphemeralIPNetwork(
        MockDistro(),
        "nic-two",
        ipv4=True,
        ipv6=True,
        connectivity_urls_data=urls,
        ipv6_connectivity_timeout=1,
    ):
        pass
    assert m_probe.call_args_list[0].args[0] == urls
    assert [d["timeout"] for d in m_probe.call_args_list[1].args[0]] == [
        0.2,
        1,
        1,
    ]
    assert urls[1]["timeout"] == 5 and "timeout" not in urls[2]


def test_route_cleanup_error_does_not_leak_ipv4_context(mocker):
    mocker.patch(M_PATH + "net.read_sys_net", return_value="up")
    mocker.patch.object(EphemeralIPv6Network, "_wait_for_link_local")
    original = ProcessExecutionError(stderr="route delete blocked")
    mocker.patch(
        M_PATH + "subp.subp", side_effect=[("", ""), original, ("", "")]
    )
    m_dhcp = mocker.patch(M_PATH + "EphemeralDHCPv4").return_value
    mocker.patch(M_PATH + "_check_connectivity_to_imds", return_value=None)
    with pytest.raises(ProcessExecutionError) as caught:
        with EphemeralIPNetwork(
            MockDistro(),
            "nic-two",
            ipv4=True,
            ipv6=True,
            connectivity_urls_data=[{"url": "http://metadata/"}],
            ipv6_metadata_route="fd00:c1::a9fe:a9fe",
        ):
            pytest.fail("Route cleanup error should propagate")
    assert caught.value is original
    assert m_dhcp.__exit__.call_count == 1


def test_owned_route_already_removed_does_not_fail_boot(mocker):
    mocker.patch.object(EphemeralIPv6Network, "_wait_for_link_local")
    mocker.patch(M_PATH + "net.read_sys_net", return_value="up")
    m_calls = mocker.patch(
        M_PATH + "subp.subp",
        side_effect=[
            ("", ""),
            ProcessExecutionError(stderr="No such process"),
        ],
    )
    with EphemeralIPv6Network(MockDistro(), "nic-two", "fd00:c1::a9fe:a9fe"):
        pass
    assert m_calls.call_count == 2

"""Opt-in OCI IPv6-only boot regressions, independent of the smoke test.

Run both contracts on untouched first boot and on a clean boot with an early
network snapshot. Failures are deliberately not xfailed: these are TDD gates.
"""

import json
import os
import re
from pathlib import Path

import pytest

from tests.integration_tests.integration_settings import PLATFORM

pytestmark = [
    pytest.mark.skipif(PLATFORM != "oci", reason="Test is OCI specific"),
    pytest.mark.skipif(
        os.environ.get("OCI_IPV6_ONLY_TEST") != "1",
        reason="Requires an explicitly selected true IPv6-only OCI subnet",
    ),
]

SNAPSHOT = """#!/bin/sh
set -u
out=/var/tmp/oracle-ipv6-early/$(cat /proc/sys/kernel/random/boot_id)
mkdir -p "$out"
{
    date -u
    cat /proc/uptime /proc/cmdline
    ip -details link
    ip -4 address
    ip -6 address
    ip -6 route show table all
    ip -6 route get fd00:c1::a9fe:a9fe
    for nic in /proc/sys/net/ipv6/conf/*; do
        for key in disable_ipv6 accept_ra autoconf forwarding; do
            printf '%s=' "$nic/$key"
            cat "$nic/$key"
        done
    done
    for file in /run/systemd/network/*.network; do
        [ -f "$file" ] || continue
        printf '\\nFILE %s\\n' "$file"
        cat "$file"
    done
} > "$out/network.txt" 2>&1
exit 0
"""

SERVICE = """[Unit]
Description=Read-only early Oracle IPv6 boot snapshot
DefaultDependencies=no
After=local-fs.target
Before=cloud-init-local.service
[Service]
Type=oneshot
ExecStart=/usr/local/sbin/oracle-ipv6-snapshot
[Install]
WantedBy=cloud-init-local.service
"""


@pytest.fixture(scope="module")
def boot_evidence(module_client, tmp_path_factory):
    """Collect both boots so one red gate cannot hide another."""
    client = module_client
    instance = client.instance
    options = instance.compute_client.get_instance(
        instance.id
    ).data.launch_options
    assert (
        getattr(options, "boot_volume_type", None) == "PARAVIRTUALIZED"
    ), "Removing generated networking is restricted to a PV boot volume"
    attachments = instance.compute_client.list_vnic_attachments(
        compartment_id=instance.compartment_id, instance_id=instance.id
    ).data
    primary = next(
        vnic
        for item in attachments
        if (
            vnic := instance.network_client.get_vnic(item.vnic_id).data
        ).is_primary
    )
    subnet = instance.network_client.get_subnet(primary.subnet_id).data
    assert subnet.cidr_block in (None, "<null>")
    assert not primary.private_ip and not primary.public_ip
    assert primary.ipv6_addresses and ":" in instance.ip
    directory = Path(
        os.environ.get(
            "OCI_LAB_EVIDENCE", str(tmp_path_factory.mktemp("oracle-ipv6"))
        )
    )
    directory.mkdir(parents=True, exist_ok=True)
    evidence = {}
    for boot in ("first-boot", "clean-boot"):
        if boot == "clean-boot":
            client.write_to_file(
                "/usr/local/sbin/oracle-ipv6-snapshot", SNAPSHOT
            )
            client.write_to_file(
                "/etc/systemd/system/oracle-ipv6-snapshot.service", SERVICE
            )
            assert client.execute(
                "chmod +x /usr/local/sbin/oracle-ipv6-snapshot && "
                "systemctl daemon-reload && "
                "systemctl enable oracle-ipv6-snapshot.service"
            ).ok
            # Remove generated netplan too, matching a fresh-image boot rather
            # than leaving previous cloud-init networking to mask discovery.
            assert client.execute(
                "cloud-init clean --logs --configs network"
            ).ok
            client.restart()
        log = client.read_from_file("/var/log/cloud-init.log")
        (directory / f"{boot}-cloud-init.log").write_text(log)
        commands = {
            "versions": "uname -a; cat /etc/os-release /proc/cmdline; "
            "dpkg-query -W cloud-init cloud-init-base systemd "
            "dracut dracut-core "
            "initramfs-tools open-iscsi netplan.io dhcpcd-base",
            "network": "ip -j address; ip -6 route show table all; "
            "networkctl status --all --no-pager",
            "journal": "journalctl -b -o short-monotonic --no-pager "
            "-u cloud-init-local -u cloud-init-network "
            "-u systemd-networkd -u systemd-network-generator",
            "early": "cat /var/tmp/oracle-ipv6-early/*/network.txt",
        }
        for name, command in commands.items():
            result = client.execute(command)
            (directory / f"{boot}-{name}.txt").write_text(
                result.stdout + result.stderr
            )
            if boot == "clean-boot" and name == "early":
                assert result.ok, "Early boot snapshot did not run"
        addresses = client.execute("ip -j -4 address show scope global")
        assert addresses.ok
        assert not any(
            item["addr_info"] for item in json.loads(addresses.stdout)
        )
        evidence[boot] = log
    return evidence


@pytest.mark.parametrize("boot", ["first-boot", "clean-boot"])
def test_ipv6_imds_without_ipv4_dhcp_wait(boot, boot_evidence):
    """IPv6-only metadata discovery must not wait for doomed IPv4 DHCP."""
    log = boot_evidence[boot]
    success = re.search(
        r"Successfully fetched instance metadata from IMDS at: http://\[", log
    )
    assert success, "Precondition: guest never fetched IPv6 instance metadata"
    before_metadata = log[: success.start()]
    assert "Performing a dhcp discovery on" not in before_metadata, (
        f"{boot}: IPv4 DHCP attempted before working IPv6 IMDS; "
        "this is the avoidable ~30 second timeout"
    )


@pytest.mark.parametrize("boot", ["first-boot", "clean-boot"])
def test_ipv6_metadata_discovered_in_local_stage(boot, boot_evidence):
    """Oracle must discover metadata locally, before netplan takes over."""
    log = boot_evidence[boot]
    local_finish = next(
        (
            line
            for line in log.splitlines()
            if "finish: init-local/search-Oracle:" in line
        ),
        "",
    )
    assert local_finish, "Precondition: no Oracle local discovery event"
    assert (
        "found local data from DataSourceOracle" in local_finish
    ), f"{boot}: Oracle local discovery failed: {local_finish}"
    local_log = log.split(local_finish, 1)[0]
    assert "Successfully fetched instance metadata from IMDS at: http://[" in (
        local_log
    ), f"{boot}: IPv6 IMDS only became usable after the local stage"

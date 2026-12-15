# This file is part of cloud-init. See LICENSE file for license information.

"""Tests for reporting and event handling."""

import json
import time
from typing import List

import pytest

from tests.integration_tests.instances import IntegrationInstance
from tests.integration_tests.util import (
    ASSETS_DIR,
    verify_clean_boot,
    verify_clean_log,
)

URL = "http://127.0.0.1:55555"
OUTPUT_FILE = "/var/tmp/echo_server_output"
MODULES_CFG = "/etc/cloud/cloud.cfg.d/99_webhook_reporting_test.cfg"

USER_DATA = f"""\
#cloud-config
write_files:
    - path: /test.out
      content: check
reporting:
  webserver:
    type: webhook
    endpoint: "{URL}"
    timeout: 1
    retries: 1

"""

# The reporting event names cloud-init posts for each boot stage are
# hardcoded in cloudinit/cmd/main.py. Which module events appear
# depends on the module lists packaged in the image's
# /etc/cloud/cloud.cfg, which vary per distro and change over time.
# Pin the module config lists via a cloud.cfg.d drop-in
# (assets/dropins/99_webhook_reporting_test.cfg) so expected events
# are a static constant. Keep both in lockstep.

EXPECTED_MODULES = {
    # cloud_init_modules, run by `cloud-init init`
    "init-network": ["write-files"],
    # cloud_config_modules, run by `cloud-init modules --mode=config`
    "modules-config": ["ssh"],
    # cloud_final_modules, run by `cloud-init modules --mode=final`
    "modules-final": ["final-message"],
}


def _wait_for_endpoint(client: IntegrationInstance, timeout: int = 60) -> None:
    """Block until the echo server accepts TCP connections.

    `systemctl start` returns once the unit's process is spawned, not
    once the HTTP server has bound its socket. Events posted before the
    socket is listening fail delivery, and the webhook handler cancels
    all remaining queued events after repeated delivery failures during
    a flush (cloudinit/reporting/handlers.py), so events posted by the
    first stage would silently be lost. Poll the port to guard that race.
    """
    result = client.execute(
        f"timeout {timeout} bash -c "
        "'until echo > /dev/tcp/127.0.0.1/55555 2>/dev/null; "
        "do sleep 0.5; done'"
    )
    assert result.ok, (
        f"echo_server did not accept connections within {timeout}s; "
        "unit status: "
        f"{client.execute('systemctl status echo_server.service')}"
    )


def _parse_events(output: str) -> List[dict]:
    """Parse echo server output, one JSON reporting event per line.

    A trailing line may be observed mid-append while a POST body is
    being written; unparseable lines are skipped here and retried by
    _wait_for_events, which surfaces the raw output if delivery never
    completes.
    """
    events = []
    for line in output.splitlines():
        if not line.strip():
            continue
        try:
            events.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return events


def _wait_for_events(
    client: IntegrationInstance, timeout: int = 60
) -> List[dict]:
    """Read the posted events, waiting until delivery is complete.

    Each cloud-init stage invocation flushes its queued webhook events
    before exiting, so the `modules-final` finish event is the last line
    written by the stage sequence run in this test.

    Wait on the finish event so the output file is never read
    while events are still being delivered.
    """
    deadline = time.monotonic() + timeout
    while True:
        output = client.read_from_file(OUTPUT_FILE)
        events = _parse_events(output)
        if any(
            event.get("name") == "modules-final"
            and event.get("event_type") == "finish"
            for event in events
        ):
            return events
        if time.monotonic() >= deadline:
            raise AssertionError(
                f"Timed out after {timeout}s waiting for the "
                f"modules-final finish event in {OUTPUT_FILE}; "
                f"raw output:\n{output}"
            )
        time.sleep(1)


def _assert_reporting_contract(events: List[dict]) -> None:
    """Assert the webhook reporter delivered the expected events."""
    assert events, "no events were posted to the webhook endpoint"

    for event in events:
        # Every event is a JSON serialized reporting event
        assert isinstance(event, dict), event
        assert {
            "name",
            "description",
            "event_type",
            "origin",
            "timestamp",
        } <= set(event), event
        assert event["event_type"] in ("start", "finish"), event
        if event["event_type"] == "finish":
            assert event["result"] in ("SUCCESS", "WARN", "FAIL"), event
            assert "duration" in event, event

    # Each boot stage posts exactly one finish event, all successful
    for stage in EXPECTED_MODULES:
        finishes = [
            event
            for event in events
            if event["name"] == stage and event["event_type"] == "finish"
        ]
        assert len(finishes) == 1, f"{stage}: unexpected events: {events}"
        assert finishes[0]["result"] == "SUCCESS", finishes

    # The datasource is activated exactly once (start + finish) during
    # `cloud-init init`
    ds_events = [
        event
        for event in events
        if event["name"] == "init-network/activate-datasource"
    ]
    assert len(ds_events) == 2, ds_events

    # Each pinned module ran in its stage, posting paired start + finish
    # events, all successful, with no additional module events
    for stage, modules in EXPECTED_MODULES.items():
        expected = {f"{stage}/config-{module}" for module in modules}
        starts = {
            event["name"]
            for event in events
            if event["name"].startswith(f"{stage}/config-")
            and event["event_type"] == "start"
        }
        finishes = {
            event["name"]
            for event in events
            if event["name"].startswith(f"{stage}/config-")
            and event["event_type"] == "finish"
        }
        assert starts == expected, f"{stage}: unexpected events: {events}"
        assert finishes == expected, f"{stage}: unexpected events: {events}"
        for event in events:
            if event["name"] in expected and event["event_type"] == "finish":
                assert event["result"] == "SUCCESS", event


@pytest.mark.user_data(USER_DATA)
def test_webhook_reporting(client: IntegrationInstance):
    """Test that webhook reporting posts each reporting event as JSON.

    A simple echo server records each POST body to a file, one JSON
    event per line. The config module lists exercised by the stage
    sequence below are pinned by a cloud.cfg.d drop-in pushed before
    the stages run, so the expected events are the static set in
    EXPECTED_MODULES rather than whatever the image's cloud.cfg
    contains.
    """
    client.push_file(ASSETS_DIR / "echo_server.py", "/var/tmp/echo_server.py")
    client.push_file(
        ASSETS_DIR / "echo_server.service",
        "/etc/systemd/system/echo_server.service",
    )
    client.push_file(
        ASSETS_DIR / "dropins/99_webhook_reporting_test.cfg", MODULES_CFG
    )
    client.execute("cloud-init clean --logs")
    client.execute("systemctl start echo_server.service")
    _wait_for_endpoint(client)
    # Run through cloud-init boot stages here. This removes any uncertainty
    # around messages transmitting during pre-network boot.
    client.execute(
        "cloud-init init --local; "
        "cloud-init init; "
        "cloud-init modules --mode=config; "
        "cloud-init modules --mode=final; "
        "cloud-init status --wait"
    )
    verify_clean_log(client.read_from_file("/var/log/cloud-init.log"))
    verify_clean_boot(client)

    events = _wait_for_events(client)
    _assert_reporting_contract(events)

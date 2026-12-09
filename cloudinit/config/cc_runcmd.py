# Copyright (C) 2009-2010 Canonical Ltd.
# Copyright (C) 2012 Hewlett-Packard Development Company, L.P.
#
# Author: Scott Moser <scott.moser@canonical.com>
# Author: Juerg Haefliger <juerg.haefliger@hp.com>
#
# This file is part of cloud-init. See LICENSE file for license information.

"""Runcmd: run arbitrary commands at rc.local with output to the console"""

import logging
import os

from cloudinit import util
from cloudinit.cloud import Cloud
from cloudinit.config import Config
from cloudinit.config.schema import MetaSchema
from cloudinit.distros import ALL_DISTROS
from cloudinit.settings import PER_INSTANCE

# The schema definition for each cloud-config module is a strict contract for
# describing supported configuration parameters for each cloud-config section.
# It allows cloud-config to validate and alert users to invalid or ignored
# configuration options before actually attempting to deploy with said
# configuration.

meta: MetaSchema = {
    "id": "cc_runcmd",
    "distros": [ALL_DISTROS],
    "frequency": PER_INSTANCE,
    "activate_by_schema_keys": ["runcmd"],
}

LOG = logging.getLogger(__name__)


def _write_runcmd_script(out_fn: str, content: str) -> None:
    """Write the runcmd script atomically and durably.

    The once-per-instance semaphore for this module is persisted before
    the script is complete. If the machine is rebooted at that point,
    scripts_user still executes whatever is left at out_fn, and a
    truncated script fails with "Exec format error". Write to a
    non-executable temporary file, sync it and rename it into place so
    out_fn is either absent or a complete script.
    """
    tmp_fn = out_fn + ".tmp"
    try:
        util.write_file(tmp_fn, content, 0o600)
        with open(tmp_fn, "rb+") as fh:
            try:
                os.fsync(fh.fileno())
            except OSError as e:
                LOG.warning("Failed to sync %s to disk: %s", out_fn, e)
        os.rename(tmp_fn, out_fn)
    finally:
        util.del_file(tmp_fn)
    util.chmod(out_fn, 0o700)


def handle(name: str, cfg: Config, cloud: Cloud, args: list) -> None:
    if "runcmd" not in cfg:
        LOG.debug(
            "Skipping module named %s, no 'runcmd' key in configuration", name
        )
        return

    out_fn = os.path.join(cloud.get_ipath("scripts"), "runcmd")
    cmd = cfg["runcmd"]
    try:
        content = util.shellify(cmd)
        _write_runcmd_script(out_fn, content)
    except Exception as e:
        raise type(e)("Failed to shellify {} into file {}".format(cmd, out_fn))

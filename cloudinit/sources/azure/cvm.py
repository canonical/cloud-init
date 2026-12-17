# Copyright (C) 2026 Microsoft Corporation.
#
# This file is part of cloud-init. See LICENSE file for license information.
"""Azure Confidential VM detection, not yet wired into the datasource.

Prefer the Hyper-V isolation type from /dev/cpu/0/cpuid, falling back to
azure-protected-secrets-tool only when the device cannot be read. AMD SEV-SNP
and Intel TDX are CVMs; VBS is not.
"""

import logging
import os
import struct
from typing import Tuple

from cloudinit import subp

LOG = logging.getLogger(__name__)

CPUID_DEVICE = "/dev/cpu/0/cpuid"
SECRETS_TOOL = "azure-protected-secrets-tool"

# Hyper-V CPUID leaves, matching azure-protected-secrets-tool.
_HV_VENDOR_LEAF = 0x40000000
_HV_ISOLATION_LEAF = 0x4000000C
_HV_VENDOR = (0x7263694D, 0x666F736F, 0x76482074)  # "Microsoft Hv"
_SNP, _TDX = 0x2, 0x3


class CvmDetectionError(Exception):
    """CVM isolation could not be determined."""


def _cpuid(leaf: int) -> Tuple[int, int, int, int]:
    """Read (eax, ebx, ecx, edx) from the CPUID device."""
    fd = os.open(CPUID_DEVICE, os.O_RDONLY)
    try:
        data = os.pread(fd, 16, leaf)
        if len(data) != 16:
            raise OSError("Incomplete CPUID read: expected 16 bytes")
        return struct.unpack("<4I", data)
    finally:
        os.close(fd)


def _is_cvm_native() -> bool:
    """Read Hyper-V isolation, loading the cpuid module if needed.

    :raises CvmDetectionError: if the cpuid device cannot be read.
    """
    if not os.path.exists(CPUID_DEVICE):
        try:
            subp.subp(["modprobe", "cpuid"])
        except subp.ProcessExecutionError as error:
            LOG.debug("Failed to load cpuid module: %s", error)

    try:
        eax, ebx, ecx, edx = _cpuid(_HV_VENDOR_LEAF)
        if (ebx, ecx, edx) != _HV_VENDOR or eax < _HV_ISOLATION_LEAF:
            return False
        # The isolation type occupies EBX bits 0 through 3.
        return (_cpuid(_HV_ISOLATION_LEAF)[1] & 0xF) in (_SNP, _TDX)
    except OSError as error:
        raise CvmDetectionError(
            "cpuid device unreadable: %s" % error
        ) from error


def _is_cvm_tool() -> bool:
    """Run the tool fallback: exit 0 means CVM, exit 1 means non-CVM.

    :raises CvmDetectionError: if the tool cannot run or exits unexpectedly.
    """
    try:
        subp.subp([SECRETS_TOOL, "is-cvm"])
    except subp.ProcessExecutionError as error:
        if error.exit_code == 1:
            return False
        raise CvmDetectionError(
            "%s is-cvm could not determine isolation: %s"
            % (SECRETS_TOOL, error)
        ) from error
    return True


def is_cvm() -> bool:
    """Return whether this is an Azure Confidential VM (SNP or TDX).

    Prefer the native CPUID read. A definite non-CVM result does not invoke
    the tool; an unreadable device does.

    :raises CvmDetectionError: when neither native detection nor the tool
        can determine isolation. Callers must distinguish this from False.
    """
    try:
        return _is_cvm_native()
    except CvmDetectionError as error:
        LOG.debug("Native CVM detection undetermined, trying tool: %s", error)

    return _is_cvm_tool()

# This file is part of cloud-init. See LICENSE file for license information.

import os
import struct
from unittest import mock

import pytest

from cloudinit import subp
from cloudinit.sources.azure import cvm

_VENDOR_LEAF = 0x40000000
_ISOLATION_LEAF = 0x4000000C
_VENDOR_REGS = (
    _ISOLATION_LEAF,
    0x7263694D,
    0x666F736F,
    0x76482074,
)


@pytest.fixture(autouse=True)
def mock_subp():
    with mock.patch.object(cvm.subp, "subp") as m_subp:
        yield m_subp


@pytest.fixture
def mock_device():
    with mock.patch.object(
        cvm.os.path, "exists", return_value=True
    ) as m_exists:
        yield m_exists


@pytest.fixture
def mock_cpuid():
    with mock.patch.object(cvm, "_cpuid", autospec=True) as m_cpuid:
        yield m_cpuid


class TestCpuid:
    def test_reads_registers_and_closes_device(self):
        registers = (1, 2, 3, 4)
        with mock.patch.object(cvm.os, "open", return_value=42) as m_open:
            with mock.patch.object(
                cvm.os, "pread", return_value=struct.pack("<4I", *registers)
            ) as m_pread:
                with mock.patch.object(cvm.os, "close") as m_close:
                    assert cvm._cpuid(_VENDOR_LEAF) == registers

        m_open.assert_called_once_with("/dev/cpu/0/cpuid", os.O_RDONLY)
        m_pread.assert_called_once_with(42, 16, _VENDOR_LEAF)
        m_close.assert_called_once_with(42)

    @pytest.mark.parametrize("data", [b"", b"\0" * 15])
    def test_short_read_closes_device_and_falls_back(
        self, data, mock_device, mock_subp
    ):
        with mock.patch.object(cvm.os, "open", return_value=42):
            with mock.patch.object(cvm.os, "pread", return_value=data):
                with mock.patch.object(cvm.os, "close") as m_close:
                    assert cvm.is_cvm() is True

        m_close.assert_called_once_with(42)
        mock_subp.assert_called_once_with(
            ["azure-protected-secrets-tool", "is-cvm"]
        )

    def test_read_error_closes_device(self):
        with mock.patch.object(cvm.os, "open", return_value=42):
            with mock.patch.object(
                cvm.os, "pread", side_effect=OSError("read failed")
            ):
                with mock.patch.object(cvm.os, "close") as m_close:
                    with pytest.raises(OSError, match="read failed"):
                        cvm._cpuid(_VENDOR_LEAF)

        m_close.assert_called_once_with(42)


class TestIsCvm:
    @pytest.mark.parametrize(
        "isolation,expected",
        [
            (0, False),
            (1, False),
            (2, True),
            (3, True),
            (4, False),
            (0x102, True),
            (0x103, True),
            (0x101, False),
        ],
    )
    def test_native_isolation(
        self, isolation, expected, mock_device, mock_cpuid, mock_subp
    ):
        mock_cpuid.side_effect = [
            _VENDOR_REGS,
            (0, isolation, 0, 0),
        ]

        assert cvm.is_cvm() is expected

        assert mock_cpuid.call_args_list == [
            mock.call(_VENDOR_LEAF),
            mock.call(_ISOLATION_LEAF),
        ]
        mock_subp.assert_not_called()

    @pytest.mark.parametrize(
        "registers",
        [
            (_ISOLATION_LEAF, 0, 0, 0),
            (_VENDOR_LEAF,) + _VENDOR_REGS[1:],
        ],
    )
    def test_non_hyperv_or_missing_leaf_skips_tool(
        self, registers, mock_device, mock_cpuid, mock_subp
    ):
        mock_cpuid.return_value = registers

        assert cvm.is_cvm() is False

        mock_cpuid.assert_called_once_with(_VENDOR_LEAF)
        mock_subp.assert_not_called()

    @pytest.mark.parametrize("modprobe_fails", [False, True])
    def test_missing_device_attempts_modprobe_then_reads(
        self, modprobe_fails, mock_device, mock_cpuid, mock_subp
    ):
        mock_device.return_value = False
        if modprobe_fails:
            mock_subp.side_effect = subp.ProcessExecutionError(
                cmd=["modprobe", "cpuid"], exit_code=1
            )
        mock_cpuid.side_effect = [_VENDOR_REGS, (0, 2, 0, 0)]

        assert cvm.is_cvm() is True

        mock_subp.assert_called_once_with(["modprobe", "cpuid"])

    @pytest.mark.parametrize("failed_leaf", [0, 1])
    @pytest.mark.parametrize("tool_exit", [0, 1])
    def test_unreadable_device_falls_back_to_tool(
        self, failed_leaf, tool_exit, mock_device, mock_cpuid, mock_subp
    ):
        mock_cpuid.side_effect = [_VENDOR_REGS] * failed_leaf + [
            OSError("unreadable")
        ]
        if tool_exit:
            mock_subp.side_effect = subp.ProcessExecutionError(
                exit_code=tool_exit
            )

        assert cvm.is_cvm() is (tool_exit == 0)

        mock_subp.assert_called_once_with(
            ["azure-protected-secrets-tool", "is-cvm"]
        )

    @pytest.mark.parametrize("tool_exit", [2, 127, -9, None])
    def test_undetermined_raises(
        self, tool_exit, mock_device, mock_cpuid, mock_subp
    ):
        mock_cpuid.side_effect = PermissionError("permission denied")
        error = subp.ProcessExecutionError(
            exit_code=tool_exit,
            reason="tool not executable" if tool_exit is None else None,
        )
        mock_subp.side_effect = error

        with pytest.raises(
            cvm.CvmDetectionError, match="could not determine isolation"
        ) as exc_info:
            cvm.is_cvm()

        assert exc_info.value.__cause__ is error

    def test_missing_device_and_modprobe_and_tool_raise(
        self, mock_device, mock_cpuid, mock_subp
    ):
        mock_device.return_value = False
        mock_cpuid.side_effect = FileNotFoundError("no cpuid device")
        mock_subp.side_effect = subp.ProcessExecutionError(
            reason="command not found", errno=2
        )

        with pytest.raises(cvm.CvmDetectionError):
            cvm.is_cvm()

        assert mock_subp.call_args_list == [
            mock.call(["modprobe", "cpuid"]),
            mock.call(["azure-protected-secrets-tool", "is-cvm"]),
        ]

# This file is part of cloud-init. See LICENSE file for license information.
import tempfile
from itertools import count, cycle
from unittest import mock

import pytest

from cloudinit import helpers, subp
from cloudinit.distros.package_management import apt
from cloudinit.distros.package_management.apt import APT_GET_COMMAND, Apt
from tests.unittests.util import FakeDataSource

M_PATH = "cloudinit.distros.package_management.apt.Apt."
TMP_DIR = tempfile.TemporaryDirectory()


@mock.patch.dict("os.environ", {}, clear=True)
@mock.patch("cloudinit.distros.debian.subp.which", return_value=True)
@mock.patch("cloudinit.distros.debian.subp.subp")
class TestPackageCommand:
    @mock.patch(
        "cloudinit.distros.package_management.apt.Apt._apt_lock_available",
        return_value=True,
    )
    def test_simple_command(self, m_apt_avail, m_subp, m_which):
        apt = Apt(runner=mock.Mock(), apt_get_wrapper_command=["eatmydata"])
        apt.run_package_command("update")
        expected_call = {
            "args": ["eatmydata"] + list(APT_GET_COMMAND) + ["update"],
            "capture": False,
            "update_env": {"DEBIAN_FRONTEND": "noninteractive"},
        }
        assert m_subp.call_args == mock.call(**expected_call)

    @mock.patch(
        "cloudinit.distros.package_management.apt.Apt._apt_lock_available",
        side_effect=[False, False, True],
    )
    @mock.patch("cloudinit.distros.package_management.apt.time.sleep")
    def test_wait_for_lock(self, m_sleep, m_apt_avail, m_subp, m_which):
        apt = Apt(runner=mock.Mock(), apt_get_wrapper_command=("dontcare",))
        apt._wait_for_apt_command({"args": "stub2"})
        assert m_sleep.call_args_list == [mock.call(1), mock.call(1)]
        assert m_subp.call_args_list == [mock.call(args="stub2")]

    @mock.patch(
        "cloudinit.distros.package_management.apt.Apt._apt_lock_available",
        return_value=False,
    )
    @mock.patch("cloudinit.distros.package_management.apt.time.sleep")
    @mock.patch(
        "cloudinit.distros.package_management.apt.time.time",
        side_effect=count(),
    )
    def test_lock_wait_timeout(
        self, m_time, m_sleep, m_apt_avail, m_subp, m_which
    ):
        apt = Apt(runner=mock.Mock(), apt_get_wrapper_command=("dontcare",))
        with pytest.raises(TimeoutError):
            apt._wait_for_apt_command({"args": "stub2"}, timeout=5)
        assert m_subp.call_args_list == []

    @mock.patch(
        "cloudinit.distros.package_management.apt.Apt._apt_lock_available",
        side_effect=cycle([True, False]),
    )
    @mock.patch("cloudinit.distros.package_management.apt.time.sleep")
    def test_lock_exception_wait(self, m_sleep, m_apt_avail, m_subp, m_which):
        apt = Apt(runner=mock.Mock(), apt_get_wrapper_command=("dontcare",))
        exception = subp.ProcessExecutionError(
            exit_code=100, stderr="Could not get apt lock"
        )
        m_subp.side_effect = [exception, exception, "return_thing"]
        ret = apt._wait_for_apt_command({"args": "stub2"})
        assert ret == "return_thing"

    @mock.patch(
        "cloudinit.distros.package_management.apt.Apt._apt_lock_available",
        side_effect=cycle([True, False]),
    )
    @mock.patch("cloudinit.distros.package_management.apt.time.sleep")
    @mock.patch(
        "cloudinit.distros.package_management.apt.time.time",
        side_effect=count(),
    )
    def test_lock_exception_timeout(
        self, m_time, m_sleep, m_apt_avail, m_subp, m_which
    ):
        apt = Apt(runner=mock.Mock(), apt_get_wrapper_command=("dontcare",))
        m_subp.side_effect = subp.ProcessExecutionError(
            exit_code=100, stderr="Could not get apt lock"
        )
        with pytest.raises(TimeoutError):
            apt._wait_for_apt_command({"args": "stub2"}, timeout=5)

    def test_search_stem(self, m_subp, m_which, mocker):
        """Test that containing `-`, `^`, `/`, or `=` is handled correctly."""
        mocker.patch(f"{M_PATH}update_package_sources")
        mocker.patch(
            f"{M_PATH}get_all_packages",
            return_value=["cloud-init", "pkg2", "pkg3", "pkg4", "pkg5"],
        )
        m_install = mocker.patch(f"{M_PATH}run_package_command")

        apt = Apt(runner=mock.Mock())
        apt.install_packages(
            ["cloud-init", "pkg2-", "pkg3/jammy-updates", "pkg4=1.2", "pkg5^"]
        )
        m_install.assert_called_with(
            "install",
            pkgs=[
                "cloud-init",
                "pkg2-",
                "pkg3/jammy-updates",
                "pkg4=1.2",
                "pkg5^",
            ],
        )

    @pytest.mark.parametrize(
        "pkgs,expected_install,expected_unavailable",
        [
            pytest.param(
                ["hello", "nosuchpkg"], ["hello"], ["nosuchpkg"], id="name"
            ),
            pytest.param(
                ["hello", ["nosuchpkg", "1.2"]],
                ["hello"],
                ["nosuchpkg"],
                id="name_version_list",
            ),
            pytest.param(
                ["hello", "nosuchpkg=1.2"],
                ["hello"],
                ["nosuchpkg"],
                id="name_version_string",
            ),
            pytest.param(
                [["hello", "2.10"], ["nosuchpkg", "1.2"]],
                ["hello=2.10"],
                ["nosuchpkg"],
                id="available_version_kept",
            ),
            pytest.param(
                [["nosuchpkg", "1.2"]],
                None,
                ["nosuchpkg"],
                id="all_unavailable",
            ),
        ],
    )
    def test_unavailable_packages_skipped(
        self,
        m_subp,
        m_which,
        pkgs,
        expected_install,
        expected_unavailable,
        mocker,
    ):
        """Unavailable packages are not installed, with or without version."""
        mocker.patch(f"{M_PATH}update_package_sources")
        mocker.patch(f"{M_PATH}get_all_packages", return_value=["hello"])
        m_install = mocker.patch(f"{M_PATH}run_package_command")

        apt = Apt(runner=mock.Mock())
        assert expected_unavailable == apt.install_packages(pkgs)
        if expected_install is None:
            assert 0 == m_install.call_count
        else:
            assert [
                mock.call("install", pkgs=expected_install)
            ] == m_install.call_args_list


@pytest.fixture(scope="function")
def apt_paths(paths, tmpdir):
    with mock.patch.object(
        apt,
        "APT_LOCK_FILES",
        [f"{tmpdir}/{FILE}" for FILE in apt.APT_LOCK_FILES],
    ):
        paths.datasource = FakeDataSource()
        yield paths


class TestUpdatePackageSources:
    @mock.patch.object(apt.subp, "which", return_value=True)
    @mock.patch.object(apt.subp, "subp")
    def test_force_update_calls_twice(self, m_subp, m_which, apt_paths):
        """Ensure that force=true calls apt update again"""
        instance = apt.Apt(helpers.Runners(apt_paths))
        instance.update_package_sources()
        instance.update_package_sources(force=True)
        assert 2 == len(m_subp.call_args_list)
        TMP_DIR.cleanup()

    @mock.patch.object(apt.subp, "which", return_value=True)
    @mock.patch.object(apt.subp, "subp")
    def test_force_update_twice_calls_twice(self, m_subp, m_which, apt_paths):
        """Ensure that force=true calls apt update again when called twice"""
        instance = apt.Apt(helpers.Runners(apt_paths))
        instance.update_package_sources(force=True)
        instance.update_package_sources(force=True)
        assert 2 == len(m_subp.call_args_list)
        TMP_DIR.cleanup()

    @mock.patch.object(apt.subp, "which", return_value=True)
    @mock.patch.object(apt.subp, "subp")
    def test_no_force_update_calls_once(self, m_subp, m_which, apt_paths):
        """Ensure that apt-get update calls are deduped unless expected"""
        instance = apt.Apt(helpers.Runners(apt_paths))
        instance.update_package_sources()
        instance.update_package_sources()
        assert 1 == len(m_subp.call_args_list)
        TMP_DIR.cleanup()


class TestGetAllPackages:
    @mock.patch.object(apt.subp, "which", return_value=True)
    @mock.patch.object(apt.subp, "subp")
    def test_joins_foreign_architecture_packages(self, m_subp, m_which):
        """Foreign-arch packages are included in the available set."""

        def fake_subp(args, **kwargs):
            if args == ["apt-cache", "pkgnames"]:
                return mock.Mock(stdout="amd64-only\n")
            if args == ["dpkg", "--print-foreign-architectures"]:
                return mock.Mock(stdout="i386\narm64\n")
            if args == [
                "apt-cache",
                "-o",
                "APT::Architecture=i386",
                "pkgnames",
            ]:
                return mock.Mock(stdout="i386-only\n")
            if args == [
                "apt-cache",
                "-o",
                "APT::Architecture=arm64",
                "pkgnames",
            ]:
                return mock.Mock(stdout="arm64-only\n")
            raise AssertionError(f"unexpected args: {args}")

        m_subp.side_effect = fake_subp
        instance = apt.Apt(mock.Mock())
        assert {
            "amd64-only",
            "i386-only",
            "arm64-only",
        } == instance.get_all_packages()

    @mock.patch.object(apt.subp, "which", return_value=True)
    @mock.patch.object(apt.subp, "subp")
    def test_no_foreign_architectures(self, m_subp, m_which):
        """An empty foreign-arch list leaves the primary set untouched."""

        def fake_subp(args, **kwargs):
            if args == ["apt-cache", "pkgnames"]:
                return mock.Mock(stdout="amd64-only\n")
            if args == ["dpkg", "--print-foreign-architectures"]:
                return mock.Mock(stdout="")
            raise AssertionError(f"unexpected args: {args}")

        m_subp.side_effect = fake_subp
        instance = apt.Apt(mock.Mock())
        assert {"amd64-only"} == instance.get_all_packages()

    @mock.patch.object(apt.subp, "which", return_value=True)
    @mock.patch.object(apt.subp, "subp")
    def test_dpkg_failure_falls_back_to_primary(self, m_subp, m_which):
        """A dpkg query failure only yields the primary architecture."""

        def fake_subp(args, **kwargs):
            if args == ["apt-cache", "pkgnames"]:
                return mock.Mock(stdout="amd64-only\n")
            if args == ["dpkg", "--print-foreign-architectures"]:
                raise subp.ProcessExecutionError(stderr="boom")
            raise AssertionError(f"unexpected args: {args}")

        m_subp.side_effect = fake_subp
        instance = apt.Apt(mock.Mock())
        assert {"amd64-only"} == instance.get_all_packages()

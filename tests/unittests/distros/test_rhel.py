# This file is part of cloud-init. See LICENSE file for license information.

"""Tests for cloudinit/distros/rhel.py"""

import copy
from typing import Any, Dict, cast
from unittest import mock

import pytest

from cloudinit import distros, helpers, settings, util
from cloudinit.distros import rhel_util
from cloudinit.settings import PER_ALWAYS, PER_INSTANCE

M_PATH = "cloudinit.distros.rhel."


@pytest.fixture
def distro(tmp_path):
    """Return a fresh RHEL Distro whose cloud_dir lives under tmp_path."""
    system_info = copy.deepcopy(
        cast(Dict[str, Any], settings.CFG_BUILTIN["system_info"])
    )
    system_info["distro"] = "rhel"
    system_info["paths"]["cloud_dir"] = str(tmp_path / "cloud")
    paths = helpers.Paths(system_info["paths"])
    cls = distros.fetch("rhel")
    return cls("rhel", system_info, paths)


@pytest.fixture
def systemd(distro):
    with mock.patch.object(distro, "uses_systemd", return_value=True):
        yield distro


@pytest.fixture
def sysvinit(distro):
    with mock.patch.object(distro, "uses_systemd", return_value=False):
        yield distro


def _read_sysconfig(fn):
    _exists, contents = rhel_util.read_sysconfig_file(fn)
    return contents


class TestInit:
    def test_attributes(self, distro):
        assert distro.osfamily == "redhat"
        assert distro.default_locale == "en_US.UTF-8"
        assert distro.system_locale is None
        assert distro._cfg["ssh_svcname"] == "sshd"
        assert isinstance(distro._runner, helpers.Runners)
        assert distro.prefer_fqdn is True

    def test_renderer_configs(self, distro):
        sysconfig = distro.renderer_configs["sysconfig"]
        assert sysconfig["control"] == "etc/sysconfig/network"
        assert (
            sysconfig["iface_templates"]
            == "%(base)s/network-scripts/ifcfg-%(name)s"
        )
        assert sysconfig["route_templates"] == {
            "ipv4": "%(base)s/network-scripts/route-%(name)s",
            "ipv6": "%(base)s/network-scripts/route6-%(name)s",
        }


class TestInstallPackages:
    def test_install_packages_calls_package_command(self, distro):
        with mock.patch.object(distro, "package_command") as m_pkg:
            distro.install_packages(["vim", "git"])
        m_pkg.assert_called_once_with("install", pkgs=["vim", "git"])


class TestPackageCommand:
    @pytest.mark.parametrize(
        "has_dnf, prefix",
        [
            pytest.param(True, ["dnf", "-y"], id="dnf"),
            pytest.param(False, ["yum", "-t", "-y"], id="yum"),
        ],
    )
    @mock.patch(M_PATH + "subp.subp")
    @mock.patch(M_PATH + "subp.which")
    def test_package_manager_selection(
        self, m_which, m_subp, has_dnf, prefix, distro
    ):
        m_which.return_value = "/usr/bin/dnf" if has_dnf else None
        distro.package_command("install", pkgs=["vim"])
        m_which.assert_called_once_with("dnf")
        m_subp.assert_called_once_with(
            prefix + ["install", "vim"], capture=False
        )

    @pytest.mark.parametrize(
        "args, expected",
        [
            pytest.param(None, ["dnf", "-y", "upgrade"], id="no_args"),
            pytest.param("", ["dnf", "-y", "upgrade"], id="empty_str_args"),
            pytest.param([], ["dnf", "-y", "upgrade"], id="empty_list_args"),
            pytest.param(
                "--refresh", ["dnf", "-y", "--refresh", "upgrade"], id="str"
            ),
            pytest.param(
                ["--refresh", "--nogpgcheck"],
                ["dnf", "-y", "--refresh", "--nogpgcheck", "upgrade"],
                id="list",
            ),
        ],
    )
    @mock.patch(M_PATH + "subp.subp")
    @mock.patch(M_PATH + "subp.which", return_value="/usr/bin/dnf")
    def test_args_handling(self, _m_which, m_subp, args, expected, distro):
        distro.package_command("upgrade", args=args)
        m_subp.assert_called_once_with(expected, capture=False)

    @mock.patch(M_PATH + "subp.subp")
    @mock.patch(M_PATH + "subp.which", return_value="/usr/bin/dnf")
    def test_versioned_packages_are_expanded(self, _m_which, m_subp, distro):
        distro.package_command(
            "install", pkgs=["vim", ["httpd", "2.4.57"], ["git"]]
        )
        m_subp.assert_called_once_with(
            ["dnf", "-y", "install", "vim", "httpd-2.4.57", "git"],
            capture=False,
        )

    @mock.patch(M_PATH + "subp.subp")
    @mock.patch(M_PATH + "subp.which", return_value="/usr/bin/dnf")
    def test_no_packages(self, _m_which, m_subp, distro):
        distro.package_command("makecache")
        m_subp.assert_called_once_with(
            ["dnf", "-y", "makecache"], capture=False
        )


class TestUpdatePackageSources:
    @pytest.mark.parametrize(
        "force, freq", [(False, PER_INSTANCE), (True, PER_ALWAYS)]
    )
    def test_runner_frequency(self, force, freq, distro):
        with mock.patch.object(distro._runner, "run") as m_run:
            distro.update_package_sources(force=force)
        m_run.assert_called_once_with(
            "update-sources",
            distro.package_command,
            ["makecache"],
            freq=freq,
        )

    @mock.patch(M_PATH + "subp.subp")
    @mock.patch(M_PATH + "subp.which", return_value="/usr/bin/dnf")
    def test_force_runs_every_time(self, _m_which, m_subp, distro):
        distro.update_package_sources(force=True)
        distro.update_package_sources(force=True)
        assert m_subp.call_count == 2


class TestApplyLocale:
    def test_systemd_writes_locale_conf(self, systemd, tmp_path):
        locale_fn = tmp_path / "locale.conf"
        systemd.systemd_locale_conf_fn = str(locale_fn)
        systemd.apply_locale("de_DE.UTF-8")
        assert _read_sysconfig(str(locale_fn))["LANG"] == "de_DE.UTF-8"

    def test_sysvinit_writes_i18n(self, sysvinit, tmp_path):
        locale_fn = tmp_path / "i18n"
        sysvinit.locale_conf_fn = str(locale_fn)
        sysvinit.apply_locale("fr_FR.UTF-8")
        assert _read_sysconfig(str(locale_fn))["LANG"] == "fr_FR.UTF-8"

    @pytest.mark.parametrize("use_systemd", [True, False])
    def test_explicit_out_fn_overrides_default(
        self, use_systemd, distro, tmp_path
    ):
        out_fn = str(tmp_path / "custom")
        with mock.patch(
            M_PATH + "rhel_util.update_sysconfig_file"
        ) as m_update, mock.patch.object(
            distro, "uses_systemd", return_value=use_systemd
        ):
            distro.apply_locale("C.UTF-8", out_fn=out_fn)
        m_update.assert_called_once_with(out_fn, {"LANG": "C.UTF-8"})

    def test_preserves_existing_keys(self, systemd, tmp_path):
        locale_fn = tmp_path / "locale.conf"
        locale_fn.write_text("LC_TIME=en_GB.UTF-8\nLANG=en_US.UTF-8\n")
        systemd.systemd_locale_conf_fn = str(locale_fn)
        systemd.apply_locale("ja_JP.UTF-8")
        contents = _read_sysconfig(str(locale_fn))
        assert contents["LANG"] == "ja_JP.UTF-8"
        assert contents["LC_TIME"] == "en_GB.UTF-8"


class TestReadSystemLocale:
    def test_systemd_reads_locale_conf(self, systemd, tmp_path):
        locale_fn = tmp_path / "locale.conf"
        locale_fn.write_text("LANG=de_DE.UTF-8\n")
        systemd.systemd_locale_conf_fn = str(locale_fn)
        assert systemd._read_system_locale() == "de_DE.UTF-8"

    def test_sysvinit_reads_i18n(self, sysvinit, tmp_path):
        locale_fn = tmp_path / "i18n"
        locale_fn.write_text('LANG="fr_FR.UTF-8"\n')
        sysvinit.locale_conf_fn = str(locale_fn)
        assert sysvinit._read_system_locale() == "fr_FR.UTF-8"

    def test_custom_keyname(self, systemd, tmp_path):
        locale_fn = tmp_path / "locale.conf"
        locale_fn.write_text("LANG=en_US.UTF-8\nLC_ALL=C\n")
        systemd.systemd_locale_conf_fn = str(locale_fn)
        assert systemd._read_system_locale(keyname="LC_ALL") == "C"

    def test_missing_key_returns_none(self, systemd, tmp_path):
        locale_fn = tmp_path / "locale.conf"
        locale_fn.write_text("LC_TIME=en_GB.UTF-8\n")
        systemd.systemd_locale_conf_fn = str(locale_fn)
        assert systemd._read_system_locale() is None

    def test_missing_file_returns_none(self, systemd, tmp_path):
        systemd.systemd_locale_conf_fn = str(tmp_path / "nonexistent")
        assert systemd._read_system_locale() is None

    @pytest.mark.parametrize("use_systemd", [True, False])
    def test_empty_path_raises(self, use_systemd, distro):
        distro.systemd_locale_conf_fn = ""
        distro.locale_conf_fn = ""
        with mock.patch.object(
            distro, "uses_systemd", return_value=use_systemd
        ):
            with pytest.raises(ValueError, match="Invalid path"):
                distro._read_system_locale()


class TestGetLocale:
    def test_returns_system_locale(self, distro):
        with mock.patch.object(
            distro, "_read_system_locale", return_value="de_DE.UTF-8"
        ) as m_read:
            assert distro.get_locale() == "de_DE.UTF-8"
            # cached on subsequent calls
            assert distro.get_locale() == "de_DE.UTF-8"
        m_read.assert_called_once_with()
        assert distro.system_locale == "de_DE.UTF-8"

    def test_falls_back_to_default_locale(self, distro):
        with mock.patch.object(
            distro, "_read_system_locale", return_value=None
        ) as m_read:
            assert distro.get_locale() == "en_US.UTF-8"
            assert distro.get_locale() == "en_US.UTF-8"
        # Nothing cached, so the system locale is re-read every time
        assert m_read.call_count == 2

    def test_preset_system_locale_skips_read(self, distro):
        distro.system_locale = "C.UTF-8"
        with mock.patch.object(distro, "_read_system_locale") as m_read:
            assert distro.get_locale() == "C.UTF-8"
        m_read.assert_not_called()


class TestWriteHostname:
    def test_systemd_previous_hostname_written_to_file(
        self, systemd, tmp_path
    ):
        prev_fn = str(tmp_path / "previous-hostname")
        with mock.patch(M_PATH + "subp.subp") as m_subp:
            systemd._write_hostname("myhost", prev_fn)
        m_subp.assert_not_called()
        assert util.load_text_file(prev_fn).strip() == "myhost"

    @pytest.mark.parametrize(
        "cfg, expected_cmd",
        [
            pytest.param(
                {}, ["hostnamectl", "set-hostname", "myhost"], id="default"
            ),
            pytest.param(
                {"create_hostname_file": True},
                ["hostnamectl", "set-hostname", "myhost"],
                id="create_hostname_file_true",
            ),
            pytest.param(
                {"create_hostname_file": False},
                ["hostnamectl", "set-hostname", "--transient", "myhost"],
                id="create_hostname_file_false",
            ),
        ],
    )
    def test_systemd_uses_hostnamectl(
        self, cfg, expected_cmd, systemd, caplog
    ):
        systemd._cfg.pop("create_hostname_file", None)
        systemd._cfg.update(cfg)
        with mock.patch(M_PATH + "subp.subp") as m_subp:
            systemd._write_hostname("myhost", "/etc/hostname")
        m_subp.assert_called_once_with(expected_cmd)
        transient_msg = "create_hostname_file is False; hostname set"
        if cfg.get("create_hostname_file") is False:
            assert transient_msg in caplog.text
        else:
            assert transient_msg not in caplog.text

    def test_systemd_hostname_coerced_to_str(self, systemd):
        with mock.patch(M_PATH + "subp.subp") as m_subp:
            systemd._write_hostname(12345, "/etc/hostname")
        m_subp.assert_called_once_with(
            ["hostnamectl", "set-hostname", "12345"]
        )

    def test_sysvinit_writes_sysconfig(self, sysvinit, tmp_path):
        net_fn = tmp_path / "network"
        net_fn.write_text("NETWORKING=yes\n")
        with mock.patch(M_PATH + "subp.subp") as m_subp:
            sysvinit._write_hostname("myhost.example.com", str(net_fn))
        m_subp.assert_not_called()
        contents = _read_sysconfig(str(net_fn))
        assert contents["HOSTNAME"] == "myhost.example.com"
        assert contents["NETWORKING"] == "yes"

    def test_sysvinit_previous_hostname_uses_sysconfig(
        self, sysvinit, tmp_path
    ):
        """Without systemd, previous-hostname is not special-cased."""
        prev_fn = str(tmp_path / "previous-hostname")
        sysvinit._write_hostname("myhost", prev_fn)
        assert _read_sysconfig(prev_fn)["HOSTNAME"] == "myhost"


class TestReadHostname:
    def test_systemd_previous_hostname_read_from_file(self, systemd, tmp_path):
        prev_fn = tmp_path / "previous-hostname"
        prev_fn.write_text("  oldhost\n")
        with mock.patch(M_PATH + "subp.subp") as m_subp:
            assert systemd._read_hostname(str(prev_fn)) == "oldhost"
        m_subp.assert_not_called()

    def test_systemd_previous_hostname_roundtrip(self, systemd, tmp_path):
        prev_fn = str(tmp_path / "previous-hostname")
        systemd._write_hostname("roundtrip", prev_fn)
        assert systemd._read_hostname(prev_fn) == "roundtrip"

    @pytest.mark.parametrize(
        "out, default, expected",
        [
            ("myhost\n", None, "myhost"),
            ("myhost\n", "fallback", "myhost"),
            ("", None, None),
            ("  \n", "fallback", "fallback"),
        ],
    )
    def test_systemd_uses_hostname_command(
        self, out, default, expected, systemd
    ):
        with mock.patch(
            M_PATH + "subp.subp", return_value=(out, "")
        ) as m_subp:
            assert (
                systemd._read_hostname("/etc/hostname", default=default)
                == expected
            )
        m_subp.assert_called_once_with(["hostname"])

    def test_sysvinit_reads_sysconfig(self, sysvinit, tmp_path):
        net_fn = tmp_path / "network"
        net_fn.write_text("NETWORKING=yes\nHOSTNAME=myhost\n")
        assert sysvinit._read_hostname(str(net_fn)) == "myhost"

    @pytest.mark.parametrize("default", [None, "fallback"])
    def test_sysvinit_missing_hostname_key(self, default, sysvinit, tmp_path):
        net_fn = tmp_path / "network"
        net_fn.write_text("NETWORKING=yes\n")
        ret = sysvinit._read_hostname(str(net_fn), default=default)
        assert ret == default

    def test_sysvinit_missing_file_returns_default(self, sysvinit, tmp_path):
        missing = str(tmp_path / "nonexistent")
        assert sysvinit._read_hostname(missing, default="dflt") == "dflt"


class TestReadSystemHostname:
    def test_systemd(self, systemd):
        with mock.patch.object(
            systemd, "_read_hostname", return_value="myhost"
        ) as m_read:
            assert systemd._read_system_hostname() == (
                "/etc/hostname",
                "myhost",
            )
        m_read.assert_called_once_with("/etc/hostname")

    def test_sysvinit(self, sysvinit):
        with mock.patch.object(
            sysvinit, "_read_hostname", return_value="myhost"
        ) as m_read:
            assert sysvinit._read_system_hostname() == (
                "/etc/sysconfig/network",
                "myhost",
            )
        m_read.assert_called_once_with("/etc/sysconfig/network")


class TestSetTimezone:
    TZ_FILE = "/usr/share/zoneinfo/America/New_York"

    @mock.patch(M_PATH + "util.copy")
    @mock.patch(M_PATH + "util.sym_link")
    @mock.patch(M_PATH + "util.del_file")
    def test_systemd_symlinks_localtime(
        self, m_del, m_link, m_copy, systemd, tmp_path
    ):
        systemd.clock_conf_fn = str(tmp_path / "clock")
        with mock.patch.object(
            systemd, "_find_tz_file", return_value=self.TZ_FILE
        ) as m_find:
            systemd.set_timezone("America/New_York")
        m_find.assert_called_once_with("America/New_York")
        m_del.assert_called_once_with("/etc/localtime")
        m_link.assert_called_once_with(self.TZ_FILE, "/etc/localtime")
        m_copy.assert_not_called()
        # sysconfig clock is not touched under systemd
        assert not (tmp_path / "clock").exists()

    @mock.patch(M_PATH + "util.copy")
    @mock.patch(M_PATH + "util.sym_link")
    @mock.patch(M_PATH + "util.del_file")
    def test_sysvinit_updates_clock_and_copies(
        self, m_del, m_link, m_copy, sysvinit, tmp_path
    ):
        clock_fn = tmp_path / "clock"
        clock_fn.write_text("UTC=true\n")
        sysvinit.clock_conf_fn = str(clock_fn)
        with mock.patch.object(
            sysvinit, "_find_tz_file", return_value=self.TZ_FILE
        ):
            sysvinit.set_timezone("America/New_York")
        m_del.assert_not_called()
        m_link.assert_not_called()
        m_copy.assert_called_once_with(self.TZ_FILE, "/etc/localtime")
        contents = _read_sysconfig(str(clock_fn))
        assert contents["ZONE"] == "America/New_York"
        assert contents["UTC"] == "true"


class TestGenerateFallbackConfig:
    FALLBACK_CFG = {
        "version": 2,
        "ethernets": {
            "eth0": {
                "dhcp4": True,
                "set-name": "eth0",
                "match": {"macaddress": "00:11:22:33:44:55"},
            }
        },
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
            "cloudinit.net.generate_fallback_config",
            return_value=self.FALLBACK_CFG,
        ) as m_gen:
            assert distro.generate_fallback_config() == self.FALLBACK_CFG
        m_gen.assert_called_once_with()
        assert self.skiplog not in caplog.text

    def test_fallback_skipped_when_disabled(self, distro, caplog):
        distro._cfg["disable_fallback_netcfg"] = True
        with mock.patch("cloudinit.net.generate_fallback_config") as m_gen:
            assert distro.generate_fallback_config() is None
        m_gen.assert_not_called()
        assert self.skiplog in caplog.text

    def test_fallback_none_from_net_is_passed_through(self, distro):
        """If no fallback NIC is found, net returns None; so do we."""
        distro._cfg["disable_fallback_netcfg"] = False
        with mock.patch(
            "cloudinit.net.generate_fallback_config", return_value=None
        ) as m_gen:
            assert distro.generate_fallback_config() is None
        m_gen.assert_called_once_with()

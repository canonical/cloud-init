# This file is part of cloud-init. See LICENSE file for license information.
import pytest

from cloudinit.distros.parsers import hostname

BASE_HOSTNAME = """
# My super-duper-hostname

blahblah

"""
BASE_HOSTNAME = BASE_HOSTNAME.strip()


class TestHostnameHelper:
    def test_parse_same(self):
        hn = hostname.HostnameConf(BASE_HOSTNAME)
        assert str(hn).strip() == BASE_HOSTNAME
        assert hn.hostname == "blahblah"

    def test_no_adjust_hostname(self):
        hn = hostname.HostnameConf(BASE_HOSTNAME)
        prev_name = hn.hostname
        hn.set_hostname("")
        assert hn.hostname == prev_name

    def test_adjust_hostname(self):
        hn = hostname.HostnameConf(BASE_HOSTNAME)
        prev_name = hn.hostname
        assert prev_name == "blahblah"
        hn.set_hostname("bbbbd")
        assert hn.hostname == "bbbbd"
        expected_out = """
# My super-duper-hostname

bbbbd
"""
        assert str(hn).strip() == expected_out.strip()

    @pytest.mark.parametrize("separator", [" ", "  ", "\t"])
    def test_adjust_hostname_keeps_inline_comment_separated(self, separator):
        # /etc/conf.d/hostname on Gentoo OpenRC is sourced by the shell, so
        # a comment glued to the hostname value would be parsed as part of it.
        hn = hostname.HostnameConf(f"blahblah{separator}# keep this comment")
        hn.set_hostname("bbbbd")
        assert str(hn) == f"bbbbd{separator}# keep this comment\n"

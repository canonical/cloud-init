# This file is part of cloud-init. See LICENSE file for license information.

import json
import os
import re

import pytest
import responses

from cloudinit import util
from cloudinit.config import cc_chef
from cloudinit.config.schema import (
    SchemaValidationError,
    get_schema,
    validate_cloudconfig_schema,
)
from tests.helpers import cloud_init_project_dir
from tests.unittests.helpers import (
    SCHEMA_EMPTY_ERROR,
    mock,
    skipUnlessJsonSchema,
)
from tests.unittests.util import MockDistro, get_cloud

try:
    client_path = cloud_init_project_dir("templates/chef_client.rb.tmpl")
    with open(client_path) as stream:
        CLIENT_TEMPL = stream.read()
except FileNotFoundError:
    CLIENT_TEMPL = ""


class TestInstallChefOmnibus:

    @responses.activate
    @mock.patch("cloudinit.config.cc_chef.OMNIBUS_URL", cc_chef.OMNIBUS_URL)
    def test_install_chef_from_omnibus_runs_chef_url_content(self):
        """install_chef_from_omnibus calls subp_blob_in_tempfile."""
        response = b'#!/bin/bash\necho "Hi Mom"'
        responses.add(
            responses.GET, cc_chef.OMNIBUS_URL, body=response, status=200
        )
        ret = cc_chef.subp.SubpResult("", "")
        distro = mock.Mock()

        with mock.patch(
            "cloudinit.config.cc_chef.subp_blob_in_tempfile", return_value=ret
        ) as m_subp_blob:
            cc_chef.install_chef_from_omnibus(
                distro=distro, license_key="my-license-key"
            )
        # admittedly whitebox, but assuming subp_blob_in_tempfile works
        # this should be fine.
        assert [
            mock.call(
                blob=response,
                args=[],
                basename="chef-omnibus-install",
                capture=True,
                distro=distro,
                update_env={"CHEF_LICENSE_KEY": "my-license-key"},
            )
        ] == m_subp_blob.call_args_list

    @mock.patch("cloudinit.config.cc_chef.url_helper.readurl")
    @mock.patch("cloudinit.config.cc_chef.subp_blob_in_tempfile")
    def test_install_chef_from_omnibus_retries_url(
        self, m_subp_blob, m_rdurl, tmpdir
    ):
        """install_chef_from_omnibus retries OMNIBUS_URL upon failure."""

        class FakeURLResponse:
            contents = f'#!/bin/bash\necho "Hi Mom" > {tmpdir}/chef.out'

        m_rdurl.return_value = FakeURLResponse()
        m_subp_blob.return_value = cc_chef.subp.SubpResult("", "")

        distro = mock.Mock()
        cc_chef.install_chef_from_omnibus(distro=distro, license_key="key")
        expected_kwargs = {
            "retries": cc_chef.OMNIBUS_URL_RETRIES,
            "url": cc_chef.OMNIBUS_URL,
        }
        assert expected_kwargs == m_rdurl.call_args_list[0][1]
        cc_chef.install_chef_from_omnibus(
            retries=10, distro=distro, license_key="key"
        )
        expected_kwargs = {"retries": 10, "url": cc_chef.OMNIBUS_URL}
        cc_chef.install_chef_from_omnibus(
            retries=10, distro=distro, omnibus_version="2.0", license_key="key"
        )
        assert expected_kwargs == m_rdurl.call_args_list[1][1]
        expected_subp_kwargs = {
            "args": ["-v", "2.0"],
            "basename": "chef-omnibus-install",
            "blob": m_rdurl.return_value.contents,
            "capture": True,
            "distro": distro,
            "update_env": {"CHEF_LICENSE_KEY": "key"},
        }
        assert expected_subp_kwargs == m_subp_blob.call_args_list[2][1]

    @responses.activate
    @mock.patch("cloudinit.config.cc_chef.OMNIBUS_URL", cc_chef.OMNIBUS_URL)
    @mock.patch("cloudinit.config.cc_chef.subp_blob_in_tempfile")
    def test_install_chef_from_omnibus_has_omnibus_version(
        self, m_subp_blob, tmpdir
    ):
        """install_chef_from_omnibus provides version arg to OMNIBUS_URL."""
        chef_outfile = tmpdir / "chef.out"
        response = '#!/bin/bash\necho "Hi Mom" > {0}'.format(chef_outfile)
        responses.add(responses.GET, cc_chef.OMNIBUS_URL, body=response)
        m_subp_blob.return_value = cc_chef.subp.SubpResult("", "")
        distro = mock.Mock()
        cc_chef.install_chef_from_omnibus(
            distro=distro, omnibus_version="2.0", license_key="key"
        )

        called_kwargs = m_subp_blob.call_args_list[0][1]
        expected_kwargs = {
            "args": ["-v", "2.0"],
            "basename": "chef-omnibus-install",
            "blob": response.encode("utf-8"),
            "capture": True,
            "distro": distro,
            "update_env": {"CHEF_LICENSE_KEY": "key"},
        }
        assert expected_kwargs == called_kwargs

    @mock.patch("cloudinit.config.cc_chef.url_helper.readurl")
    @mock.patch("cloudinit.config.cc_chef.subp_blob_in_tempfile")
    def test_install_chef_from_omnibus_passes_license_key_in_env(
        self, m_subp_blob, m_rdurl
    ):
        """The license key reaches the install script only via its env."""
        m_rdurl.return_value.contents = b"#!/bin/bash"
        m_subp_blob.return_value = cc_chef.subp.SubpResult("", "")
        distro = mock.Mock()
        cc_chef.install_chef_from_omnibus(
            distro=distro, license_key="my-license-key"
        )

        # The key must not end up in the logged url or command arguments.
        assert {
            "retries": cc_chef.OMNIBUS_URL_RETRIES,
            "url": cc_chef.OMNIBUS_URL,
        } == m_rdurl.call_args_list[0][1]
        assert {
            "args": [],
            "basename": "chef-omnibus-install",
            "blob": b"#!/bin/bash",
            "capture": True,
            "distro": distro,
            "update_env": {"CHEF_LICENSE_KEY": "my-license-key"},
        } == m_subp_blob.call_args_list[0][1]

    @mock.patch("cloudinit.config.cc_chef.url_helper.readurl")
    @mock.patch("cloudinit.config.cc_chef.subp_blob_in_tempfile")
    def test_install_chef_from_omnibus_redacts_license_key_in_output(
        self, m_subp_blob, m_rdurl, capsys
    ):
        """The installer's output is written out with the key redacted."""
        m_rdurl.return_value.contents = b"#!/bin/bash"
        m_subp_blob.return_value = cc_chef.subp.SubpResult(
            "Getting information for chef with license my-license-key\n",
            "warning: license my-license-key expires soon\n",
        )
        cc_chef.install_chef_from_omnibus(
            distro=mock.Mock(), license_key="my-license-key"
        )
        out, err = capsys.readouterr()
        assert "Getting information for chef with license REDACTED\n" == out
        assert "warning: license REDACTED expires soon\n" == err

    @mock.patch("cloudinit.config.cc_chef.url_helper.readurl")
    @mock.patch("cloudinit.config.cc_chef.subp_blob_in_tempfile")
    def test_install_chef_from_omnibus_redacts_license_key_on_failure(
        self, m_subp_blob, m_rdurl
    ):
        """A failing installer's error doesn't contain the key."""
        m_rdurl.return_value.contents = b"#!/bin/bash"
        m_subp_blob.side_effect = cc_chef.subp.ProcessExecutionError(
            cmd=["/tmp/chef-omnibus-install"],
            exit_code=1,
            stdout="license: my-license-key\n  invalid\n",
            stderr="403 for license my-license-key\n",
        )
        with pytest.raises(cc_chef.subp.ProcessExecutionError) as e:
            cc_chef.install_chef_from_omnibus(
                distro=mock.Mock(), license_key="my-license-key"
            )
        assert "my-license-key" not in str(e.value)
        assert "REDACTED" in e.value.stdout
        assert "REDACTED" in e.value.stderr
        assert 1 == e.value.exit_code

    @mock.patch("cloudinit.config.cc_chef.url_helper.readurl")
    def test_install_chef_from_omnibus_requires_a_license(self, m_rdurl):
        """Without a license key or license_id, nothing is downloaded."""
        with pytest.raises(ValueError, match="requires a license"):
            cc_chef.install_chef_from_omnibus(distro=mock.Mock())
        with pytest.raises(ValueError, match="requires a license"):
            cc_chef.install_chef_from_omnibus(
                distro=mock.Mock(), url=cc_chef.OMNIBUS_URL + "?license_id="
            )
        assert not m_rdurl.called

    @mock.patch("cloudinit.config.cc_chef.url_helper.readurl")
    @mock.patch("cloudinit.config.cc_chef.subp_blob_in_tempfile")
    def test_install_chef_from_omnibus_accepts_license_id_in_url(
        self, m_subp_blob, m_rdurl, capsys
    ):
        """A license_id in omnibus_url is enough, and is redacted."""
        url = cc_chef.OMNIBUS_URL + "?license_id=free-my-id"
        m_rdurl.return_value.contents = b"#!/bin/bash"
        m_subp_blob.return_value = cc_chef.subp.SubpResult(
            "Getting information for chef with license_id free-my-id\n",
            "warning: free-my-id expires soon\n",
        )
        distro = mock.Mock()
        cc_chef.install_chef_from_omnibus(distro=distro, url=url)

        assert url == m_rdurl.call_args_list[0][1]["url"]
        assert {
            "args": [],
            "basename": "chef-omnibus-install",
            "blob": b"#!/bin/bash",
            "capture": True,
            "distro": distro,
        } == m_subp_blob.call_args_list[0][1]
        out, err = capsys.readouterr()
        assert "Getting information for chef with license_id REDACTED\n" == out
        assert "warning: REDACTED expires soon\n" == err

    @mock.patch("cloudinit.config.cc_chef.install_chef_from_omnibus")
    def test_install_chef_passes_chef_license_key(self, m_install_omnibus):
        """install_chef forwards chef_license_key for omnibus installs."""
        cloud = mock.Mock()
        cc_chef.install_chef(
            cloud,
            {"install_type": "omnibus", "chef_license_key": "my-license-key"},
        )
        assert "my-license-key" == (
            m_install_omnibus.call_args_list[0][1]["license_key"]
        )


@pytest.mark.usefixtures("fake_filesystem")
class TestChef:

    def test_no_config(self):
        """No chef directories are created on when no chef config provided"""
        cfg = {}
        cc_chef.handle("chef", cfg, get_cloud(), [])
        for d in cc_chef.CHEF_DIRS:
            assert not os.path.isdir(d)

    @pytest.mark.skipif(
        not CLIENT_TEMPL,
        reason="templates/chef_client.rb.tmpl is not available",
    )
    def test_basic_config(self):
        """
        test basic config looks correct

        # This should create a file of the format...
        # Created by cloud-init v. 0.7.6 on Sat, 11 Oct 2014 23:57:21 +0000
        chef_license           "accept"
        log_level              :info
        ssl_verify_mode        :verify_none
        log_location           "/var/log/chef/client.log"
        validation_client_name "bob"
        validation_key         "/etc/chef/validation.pem"
        client_key             "/etc/chef/client.pem"
        chef_server_url        "localhost"
        environment            "_default"
        node_name              "iid-datasource-none"
        json_attribs           "/etc/chef/firstboot.json"
        file_cache_path        "/var/chef/cache"
        file_backup_path       "/var/chef/backup"
        pid_file               "/var/run/chef/client.pid"
        Chef::Log::Formatter.show_time = true
        encrypted_data_bag_secret  "/etc/chef/encrypted_data_bag_secret"
        """
        util.write_file(
            "/etc/cloud/templates/chef_client.rb.tmpl", CLIENT_TEMPL
        )
        cfg = {
            "chef": {
                "chef_license": "accept",
                "server_url": "localhost",
                "validation_name": "bob",
                "validation_key": "/etc/chef/vkey.pem",
                "validation_cert": "this is my cert",
                "encrypted_data_bag_secret": (
                    "/etc/chef/encrypted_data_bag_secret"
                ),
            },
        }
        cc_chef.handle("chef", cfg, get_cloud(), [])
        for d in cc_chef.CHEF_DIRS:
            assert os.path.isdir(d)
        c = util.load_text_file(cc_chef.CHEF_RB_PATH)

        # the content of these keys is not expected to be rendered to tmpl
        unrendered_keys = ("validation_cert",)
        for k, v in cfg["chef"].items():
            if k in unrendered_keys:
                continue
            assert v in c
        for k, v in cc_chef.CHEF_RB_TPL_DEFAULTS.items():
            if k in unrendered_keys:
                continue
            # the value from the cfg overrides that in the default
            val = cfg["chef"].get(k, v)
            if isinstance(val, str):
                assert val in c
        c = util.load_text_file(cc_chef.CHEF_FB_PATH)
        assert {} == json.loads(c)

    def test_firstboot_json(self):
        cfg = {
            "chef": {
                "server_url": "localhost",
                "validation_name": "bob",
                "run_list": ["a", "b", "c"],
                "initial_attributes": {
                    "c": "d",
                },
            },
        }
        cc_chef.handle("chef", cfg, get_cloud(), [])
        c = util.load_text_file(cc_chef.CHEF_FB_PATH)
        assert {
            "run_list": ["a", "b", "c"],
            "c": "d",
        } == json.loads(c)

    @pytest.mark.parametrize(
        "file_content, shutil_moves, expected_msg_count",
        (
            pytest.param({}, [], {}, id="no_migration_when_dirs_empty"),
            pytest.param(
                {"/var/cache/chef/cache.1": "cache1"},
                [mock.call("/var/cache/chef/cache.1", "/var/chef/cache")],
                {"Moving /var/cache/chef/cache.1 to /var/chef/cache": 1},
                id="migration_when_old_cache_dir_present",
            ),
            pytest.param(
                {"/var/backups/chef/backup.1": "backup1"},
                [mock.call("/var/backups/chef/backup.1", "/var/chef/backup")],
                {"Moving /var/backups/chef/backup.1 to /var/chef/backup": 1},
                id="migration_when_old_backups_dir_present",
            ),
            pytest.param(
                {
                    "/var/backups/chef/backup.1": "backup1",
                    "/var/chef/backup/backup.1": "backup1",
                },
                [],
                {
                    "Ignoring migration of /var/backups/chef/backup.1."
                    " File already exists in /var/chef/backup": 1
                },
                id="migration_skips_when_migrated_file_present",
            ),
        ),
    )
    def test_migrate_chef_config_dirs(
        self, file_content, shutil_moves, expected_msg_count, caplog
    ):
        """When present, old backup and cache dirs migrated to defaults"""
        cfg = {
            "chef": {
                "server_url": "localhost",
                "validation_name": "bob",
                "run_list": ["a", "b", "c"],
                "initial_attributes": {
                    "c": "d",
                },
            },
        }
        for file_path in file_content:
            util.ensure_dir(os.path.dirname(file_path))
            util.write_file(file_path, file_content[file_path])
        util.write_file(
            "/etc/cloud/templates/chef_client.rb.tmpl", CLIENT_TEMPL
        )
        with mock.patch("cloudinit.config.cc_chef.shutil.move") as m_shutil:
            cc_chef.handle("chef", cfg, get_cloud(), [])
        assert m_shutil.call_args_list == shutil_moves
        if len(file_content) == 0:
            # no files to migrate, so we don't expect any messages
            assert "Moving" not in caplog.text
        for expected_msg, count in expected_msg_count.items():
            assert caplog.text.count(expected_msg) == count

    @pytest.mark.skipif(
        not CLIENT_TEMPL,
        reason="templates/chef_client.rb.tmpl is not available",
    )
    def test_template_deletes(self):

        util.write_file(
            "/etc/cloud/templates/chef_client.rb.tmpl", CLIENT_TEMPL
        )
        cfg = {
            "chef": {
                "server_url": "localhost",
                "validation_name": "bob",
                "json_attribs": None,
                "show_time": None,
            },
        }
        cc_chef.handle("chef", cfg, get_cloud(), [])
        c = util.load_text_file(cc_chef.CHEF_RB_PATH)
        assert "json_attribs" not in c
        assert "Formatter.show_time" not in c

    @pytest.mark.skipif(
        not CLIENT_TEMPL,
        reason="templates/chef_client.rb.tmpl is not available",
    )
    def test_validation_cert_and_validation_key(self):
        # test validation_cert content is written to validation_key path
        util.write_file(
            "/etc/cloud/templates/chef_client.rb.tmpl", CLIENT_TEMPL
        )
        v_path = "/etc/chef/vkey.pem"
        v_cert = "this is my cert"
        cfg = {
            "chef": {
                "server_url": "localhost",
                "validation_name": "bob",
                "validation_key": v_path,
                "validation_cert": v_cert,
            },
        }
        cc_chef.handle("chef", cfg, get_cloud(), [])
        content = util.load_text_file(cc_chef.CHEF_RB_PATH)
        assert v_path in content
        util.load_text_file(v_path)
        assert v_cert == util.load_text_file(v_path)

    @pytest.mark.skipif(
        not CLIENT_TEMPL,
        reason="templates/chef_client.rb.tmpl is not available",
    )
    def test_validation_cert_with_system(self):
        # test validation_cert content is not written over system file

        v_path = "/etc/chef/vkey.pem"
        v_cert = "system"
        expected_cert = "this is the system file certificate"
        cfg = {
            "chef": {
                "server_url": "localhost",
                "validation_name": "bob",
                "validation_key": v_path,
                "validation_cert": v_cert,
            },
        }
        util.write_file(
            "/etc/cloud/templates/chef_client.rb.tmpl", CLIENT_TEMPL
        )
        util.write_file(v_path, expected_cert)
        cc_chef.handle("chef", cfg, get_cloud(), [])
        content = util.load_text_file(cc_chef.CHEF_RB_PATH)
        assert v_path in content
        util.load_text_file(v_path)
        assert expected_cert == util.load_text_file(v_path)


@skipUnlessJsonSchema()
class TestBootCMDSchema:
    """Directly test schema rather than through handle."""

    @pytest.mark.parametrize(
        "config, error_msg",
        (
            # Valid schemas tested by meta.examples in test_schema
            # Invalid schemas
            (
                {"chef": 1},
                "chef: 1 is not of type 'object'",
            ),
            (
                {"chef": {}},
                re.escape(" chef: {} ") + SCHEMA_EMPTY_ERROR,
            ),
            (
                {"chef": {"boguskey": True}},
                re.escape(
                    "chef: Additional properties are not allowed"
                    " ('boguskey' was unexpected)"
                ),
            ),
            (
                {"chef": {"directories": 1}},
                "chef.directories: 1 is not of type 'array'",
            ),
            (
                {"chef": {"directories": []}},
                re.escape("chef.directories: [] ") + SCHEMA_EMPTY_ERROR,
            ),
            (
                {"chef": {"directories": [1]}},
                "chef.directories.0: 1 is not of type 'string'",
            ),
            (
                {"chef": {"directories": ["a", "a"]}},
                re.escape(
                    "chef.directories: ['a', 'a'] has non-unique elements"
                ),
            ),
            (
                {"chef": {"validation_cert": 1}},
                "chef.validation_cert: 1 is not of type 'string'",
            ),
            (
                {"chef": {"validation_key": 1}},
                "chef.validation_key: 1 is not of type 'string'",
            ),
            (
                {"chef": {"firstboot_path": 1}},
                "chef.firstboot_path: 1 is not of type 'string'",
            ),
            (
                {"chef": {"client_key": 1}},
                "chef.client_key: 1 is not of type 'string'",
            ),
            (
                {"chef": {"encrypted_data_bag_secret": 1}},
                "chef.encrypted_data_bag_secret: 1 is not of type 'string'",
            ),
            (
                {"chef": {"environment": 1}},
                "chef.environment: 1 is not of type 'string'",
            ),
            (
                {"chef": {"file_backup_path": 1}},
                "chef.file_backup_path: 1 is not of type 'string'",
            ),
            (
                {"chef": {"file_cache_path": 1}},
                "chef.file_cache_path: 1 is not of type 'string'",
            ),
            (
                {"chef": {"json_attribs": 1}},
                "chef.json_attribs: 1 is not of type 'string'",
            ),
            (
                {"chef": {"log_level": 1}},
                "chef.log_level: 1 is not of type 'string'",
            ),
            (
                {"chef": {"log_location": 1}},
                "chef.log_location: 1 is not of type 'string'",
            ),
            (
                {"chef": {"node_name": 1}},
                "chef.node_name: 1 is not of type 'string'",
            ),
            (
                {"chef": {"chef_license_key": 1}},
                "chef.chef_license_key: 1 is not of type 'string'",
            ),
            (
                {"chef": {"chef_license_key": ""}},
                "chef.chef_license_key: '' does not match",
            ),
            (
                {"chef": {"chef_license_key": "my license key"}},
                "chef.chef_license_key: 'my license key' does not match",
            ),
            (
                {"chef": {"omnibus_url": 1}},
                "chef.omnibus_url: 1 is not of type 'string'",
            ),
            (
                {"chef": {"omnibus_url_retries": "one"}},
                "chef.omnibus_url_retries: 'one' is not of type 'integer'",
            ),
            (
                {"chef": {"omnibus_version": 1}},
                "chef.omnibus_version: 1 is not of type 'string'",
            ),
            (
                {"chef": {"omnibus_version": 1}},
                "chef.omnibus_version: 1 is not of type 'string'",
            ),
            (
                {"chef": {"pid_file": 1}},
                "chef.pid_file: 1 is not of type 'string'",
            ),
            (
                {"chef": {"server_url": 1}},
                "chef.server_url: 1 is not of type 'string'",
            ),
            (
                {"chef": {"show_time": 1}},
                "chef.show_time: 1 is not of type 'boolean'",
            ),
            (
                {"chef": {"ssl_verify_mode": 1}},
                "chef.ssl_verify_mode: 1 is not of type 'string'",
            ),
            (
                {"chef": {"validation_name": 1}},
                "chef.validation_name: 1 is not of type 'string'",
            ),
            (
                {"chef": {"force_install": 1}},
                "chef.force_install: 1 is not of type 'boolean'",
            ),
            (
                {"chef": {"initial_attributes": 1}},
                "chef.initial_attributes: 1 is not of type 'object'",
            ),
            (
                {"chef": {"install_type": 1}},
                re.escape(
                    "chef.install_type: 1 is not one of ['gems', 'omnibus']"
                ),
            ),
            (
                {"chef": {"install_type": "bogusenum"}},
                re.escape(
                    "chef.install_type: 'bogusenum' is not one of"
                    " ['gems', 'omnibus'], chef.install_type: 'bogusenum'"
                    " is not one of ['packages']"
                ),
            ),
            (
                {"chef": {"install_type": "packages"}},
                re.escape(
                    "chef.install_type:  Deprecated in version 26.3."
                    " Use of ``packages`` for this value is deprecated."
                    " Use ``omnibus`` instead."
                ),
            ),
            (
                {"chef": {"run_list": 1}},
                "chef.run_list: 1 is not of type 'array'",
            ),
            (
                {"chef": {"chef_license": 1}},
                "chef.chef_license: 1 is not of type 'string'",
            ),
        ),
    )
    @skipUnlessJsonSchema()
    def test_schema_validation(self, config, error_msg):
        """Assert expected schema validation and error messages."""
        # New-style schema $defs exist in config/cloud-init-schema*.json
        schema = get_schema()
        with pytest.raises(SchemaValidationError, match=error_msg):
            validate_cloudconfig_schema(config, schema, strict=True)

    @skipUnlessJsonSchema()
    def test_schema_does_not_require_chef_license_key(self):
        """Configs without chef_license_key, such as omnibus installs with a
        license_id in omnibus_url, stay valid."""
        validate_cloudconfig_schema(
            {
                "chef": {
                    "install_type": "omnibus",
                    "omnibus_url": "https://example.com/install.sh"
                    "?license_id=free-my-id",
                }
            },
            get_schema(),
            strict=True,
        )


class TestInstallChef:
    @pytest.mark.usefixtures("clear_deprecation_log")
    def test_install_type_packages_is_deprecated(self, mocker, caplog):
        cloud = get_cloud()
        m_install = mocker.patch.object(cloud.distro, "install_packages")

        cc_chef.install_chef(cloud, {})

        assert m_install.call_args == mock.call(["chef"])
        assert (
            "Chef 'install_type' value 'packages' is deprecated in 26.3 and"
            " scheduled to be removed in 27.3. Use 'omnibus' instead."
        ) in caplog.text

    @pytest.mark.usefixtures("clear_deprecation_log")
    def test_install_type_omnibus_is_not_deprecated(self, mocker, caplog):
        m_omnibus = mocker.patch(
            "cloudinit.config.cc_chef.install_chef_from_omnibus"
        )

        cc_chef.install_chef(get_cloud(), {"install_type": "omnibus"})

        assert m_omnibus.call_count == 1
        assert "deprecated" not in caplog.text


class TestHelpers:
    def test_subp_blob_in_tempfile(self, mocker, tmpdir):
        mocker.patch(
            "tests.unittests.util.MockDistro.get_tmp_exec_path",
            return_value=tmpdir,
        )
        mocker.patch("cloudinit.temp_utils.mkdtemp", return_value=tmpdir)
        write_file = mocker.patch("cloudinit.util.write_file")
        m_subp = mocker.patch("cloudinit.config.cc_chef.subp.subp")
        distro = MockDistro()

        cc_chef.subp_blob_in_tempfile("hi", distro, args=[])
        assert m_subp.call_args == mock.call(args=[f"{tmpdir}/subp_blob"])
        assert write_file.call_args[0][1] == "hi"

    def test_subp_blob_in_tempfile_args(self, mocker, tmpdir):
        mocker.patch(
            "tests.unittests.util.MockDistro.get_tmp_exec_path",
            return_value=tmpdir,
        )
        mocker.patch("cloudinit.temp_utils.mkdtemp", return_value=tmpdir)
        write_file = mocker.patch("cloudinit.util.write_file")
        m_subp = mocker.patch("cloudinit.config.cc_chef.subp.subp")
        distro = MockDistro()

        cc_chef.subp_blob_in_tempfile("hi", distro, args=["aaa"])
        assert m_subp.call_args == mock.call(
            args=[f"{tmpdir}/subp_blob", "aaa"]
        )
        assert write_file.call_args[0][1] == "hi"

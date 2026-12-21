# This file is part of cloud-init. See LICENSE file for license information.

import logging
import shutil
from pathlib import Path
from textwrap import dedent, wrap
from unittest import mock

import pytest

from cloudinit import subp
from cloudinit.sources.azure import certs


@pytest.fixture
def data_file_path():
    """Return a helper that resolves Azure test data file paths."""

    def _path(name):
        return Path("tests", "data", "azure", name)

    return _path


@pytest.fixture
def cert_data(data_file_path):
    """Load the test certificate data, skipping if unavailable."""
    cert_file = data_file_path("pubkey_extract_cert")
    if not cert_file.exists():
        pytest.skip("Test data file not found")
    return cert_file.read_text()


# --- Shared test data ---

_VALID_RSA_KEY = (
    "ssh-rsa AAAAB3NzaC1yc2EAAAADAQABAAABAQDHU9IDclbKVYVbYuv0+zViX"
    "+wTwlKspslmy/uf3hkWLh7pyzyrq70S7qtSW2EGixUPxZS/R8pOLHoinlKF9ILgj"
    "0gVTCJsSwnWpXRg3rhZwIVoYMHN50BHS1SqVD0lsWNMXmo76LoJcjmWvwIznvj5C"
    "/gnhU+K7+c3m7AlCyU2wjwpBAEYj7PQs6l/wTqpEiaqC5NytNBd7qp+lYYysVrpa"
    "1PFL0Nj4MMZARIfjkiJtL9qDhy9YZeJRQ6q/Fhz0kjvkZnfxixfKF4yWzOfhBrAt"
    "pF6oOnuYKk3hxjh9KjTTX4/U8zdLojalX09iyHyEjwJKGlGEpzh1aY7t5btUyvp"
)

_VALID_ED25519_KEY = (
    "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOMqqnkVzrm0SdG6U"
    "Orhxd+wTwlKspslmy/uf user@host"
)

_VALID_ECDSA_KEY = (
    "ecdsa-sha2-nistp256 AAAAE2VjZHNhLXNoYTItbmlzdHAyNTYAAAAI"
    "bmlzdHAyNTYAAABBBEmKSENjQEezOmxkZMy7opKgwFB9nkt5YRrYMjNuG5N87u"
    "RFNngSmOjp2S185mF user@host"
)

_INVALID_X509_CERT = (
    "-----BEGIN CERTIFICATE-----\nINVALID\n-----END CERTIFICATE-----"
)

_X509_CERT = dedent("""\
    -----BEGIN CERTIFICATE-----
    MIIB+TCCAeOgAwIBAgIBATANBgkqhkiG9w0BAQUFADAWMRQwEgYDVQQDDAtSb290
    -----END CERTIFICATE-----
    """)

# Some Azure-generated keys contained a CRLF after every 64 characters and
# at the end (LP: #1910835).
_AZURE_KEY = _VALID_RSA_KEY + " generated-by-azure"
_AZURE_CRLF_KEY = (
    "\r\n".join(_AZURE_KEY[i : i + 64] for i in range(0, len(_AZURE_KEY), 64))
    + "\r\n"
)

_CRLF_LOG = (
    "cloudinit.sources.azure.certs",
    logging.DEBUG,
    "SSH key contains embedded CRLF sequence(s) which are being removed.",
)

# _VALID_RSA_KEY as written by ``ssh-keygen -e``.
_RFC4716_RSA_KEY = "\n".join(
    [
        "---- BEGIN SSH2 PUBLIC KEY ----",
        'Comment: "2048-bit RSA, converted by user@host from OpenSSH"',
        *wrap(_VALID_RSA_KEY.split()[1], 70),
        "---- END SSH2 PUBLIC KEY ----",
        "",
    ]
)


class TestValidateOpensshPublicKey:
    """Test validate_openssh_public_key() function."""

    @pytest.mark.parametrize(
        "key",
        [
            pytest.param(_VALID_RSA_KEY, id="rsa-without-comment"),
            pytest.param(_VALID_ED25519_KEY, id="ed25519"),
            pytest.param(_VALID_ECDSA_KEY, id="ecdsa"),
            # The parser treats CRLF as whitespace, so it does not reject
            # embedded CRLF. normalize_ssh_public_key() removes it instead.
            pytest.param(
                "ssh-rsa AAAAB3NzaC1yc2EAAAA\r\nBBBB user@host",
                id="embedded-crlf-not-detected",
            ),
        ],
    )
    def test_valid(self, key):
        certs.validate_openssh_public_key(key)

    @pytest.mark.parametrize(
        "value",
        [
            pytest.param(_X509_CERT, id="x509-certificate"),
            pytest.param("", id="empty-string"),
            pytest.param("this is not a key", id="random-string"),
            pytest.param("ssh-rsa", id="missing-key-data"),
            pytest.param(
                "not-a-key-type AAAAB3NzaC1yc2EAAAADAQABAAABAQ",
                id="malformed-key-type",
            ),
        ],
    )
    def test_invalid(self, value):
        with pytest.raises(ValueError, match="not in a supported format"):
            certs.validate_openssh_public_key(value)


class TestIsX509Certificate:
    """Test is_x509_certificate() function."""

    @pytest.mark.parametrize(
        "value",
        [
            pytest.param(_VALID_RSA_KEY, id="openssh-key"),
            pytest.param("", id="empty-string"),
            pytest.param("this is not a certificate", id="random-string"),
            pytest.param(
                "-----BEGIN CERTIFICATE-----", id="only-begin-marker"
            ),
            pytest.param("-----END CERTIFICATE-----", id="only-end-marker"),
        ],
    )
    def test_invalid(self, value):
        """Non-certificate inputs should return False."""
        assert certs.is_x509_certificate(value) is False

    @mock.patch("cloudinit.sources.azure.certs.subp.subp")
    def test_invalid_certificate_content(self, m_subp):
        """Certificate with invalid content should return False."""
        m_subp.side_effect = subp.ProcessExecutionError(
            "unable to load certificate"
        )

        assert certs.is_x509_certificate(_INVALID_X509_CERT) is False
        m_subp.assert_called_once()

    @pytest.mark.skipif(
        shutil.which("openssl") is None, reason="openssl not available"
    )
    @pytest.mark.allow_subp_for("openssl")
    def test_valid_certificate_integration(self, cert_data):
        """Integration test: Actually validate certificate with openssl."""
        assert certs.is_x509_certificate(cert_data) is True

    @pytest.mark.skipif(
        shutil.which("openssl") is None, reason="openssl not available"
    )
    @pytest.mark.allow_subp_for("openssl")
    def test_certificate_with_extra_whitespace_integration(self, cert_data):
        """Integration test: Certificate with extra whitespace validates."""
        assert certs.is_x509_certificate("\n\n" + cert_data + "\n\n") is True

    @pytest.mark.skipif(
        shutil.which("openssl") is None, reason="openssl not available"
    )
    @pytest.mark.allow_subp_for("openssl")
    def test_invalid_certificate_integration(self):
        """Integration test: Reject invalid certificate with real openssl."""
        assert certs.is_x509_certificate(_INVALID_X509_CERT) is False


class TestExtractX509Certificates:
    """Test extract_x509_certificates() function."""

    @pytest.mark.parametrize(
        "data",
        [
            pytest.param("", id="empty-string"),
            pytest.param(None, id="none"),
            pytest.param(
                "this is just some random text\nwith no certificate",
                id="no-cert-markers",
            ),
        ],
    )
    def test_returns_empty_list(self, data):
        """Data with no certificates should return empty list."""
        assert certs.extract_x509_certificates(data) == []

    @mock.patch("cloudinit.sources.azure.certs.is_x509_certificate")
    def test_extracts_all_valid_certificates(self, m_is_x509):
        """Should extract and return all valid certificates."""
        cert1 = dedent("""\
            -----BEGIN CERTIFICATE-----
            CERT1DATA
            -----END CERTIFICATE-----
            """)
        cert2 = dedent("""\
            -----BEGIN CERTIFICATE-----
            CERT2DATA
            -----END CERTIFICATE-----
            """)
        bundle = cert1 + "\n" + cert2

        m_is_x509.return_value = True

        result = certs.extract_x509_certificates(bundle)

        assert result == [cert1.strip(), cert2.strip()]

    @mock.patch("cloudinit.sources.azure.certs.is_x509_certificate")
    def test_skips_private_keys(self, m_is_x509):
        """Should skip private keys and extract certificate."""
        private_key = dedent("""\
            -----BEGIN PRIVATE KEY-----
            PRIVATEKEYDATA
            -----END PRIVATE KEY-----
            """)
        certificate = dedent("""\
            -----BEGIN CERTIFICATE-----
            CERTDATA
            -----END CERTIFICATE-----
            """)
        bundle = private_key + "\n" + certificate

        m_is_x509.return_value = True

        result = certs.extract_x509_certificates(bundle)

        assert result == [certificate.strip()]

    @mock.patch("cloudinit.sources.azure.certs.is_x509_certificate")
    def test_skips_invalid_certs(self, m_is_x509):
        """Should skip invalid cert and return only valid ones."""
        invalid_cert = dedent("""\
            -----BEGIN CERTIFICATE-----
            INVALID
            -----END CERTIFICATE-----
            """)
        valid_cert = dedent("""\
            -----BEGIN CERTIFICATE-----
            VALID
            -----END CERTIFICATE-----
            """)
        bundle = invalid_cert + "\n" + valid_cert

        m_is_x509.side_effect = [False, True]

        result = certs.extract_x509_certificates(bundle)

        assert result == [valid_cert.strip()]

    @pytest.mark.skipif(
        shutil.which("openssl") is None, reason="openssl not available"
    )
    @pytest.mark.allow_subp_for("openssl")
    def test_extraction_from_mixed_bundle_integration(self, cert_data):
        """Integration test: Extract cert from bundle with private key."""
        private_key = dedent("""\
            -----BEGIN PRIVATE KEY-----
            MIIEvQIBADANBgkqhkiG9w0BAQEFAASCBKcwggSjAgEAAoIBAQDExample
            -----END PRIVATE KEY-----
            """)
        bundle = private_key + "\n" + cert_data

        result = certs.extract_x509_certificates(bundle)

        assert result == [cert_data.strip()]


class TestConvertX509ToOpenssh:
    """Test convert_x509_to_openssh() function."""

    @mock.patch("cloudinit.sources.azure.certs.subp.subp")
    def test_conversion_with_mocked_commands(self, m_subp):
        """Test basic conversion flow with mocked subp calls."""
        cert = dedent("""\
            -----BEGIN CERTIFICATE-----
            MIIB+TCCAeOgAwIBAgIBATANBgkqhkiG9w0BAQUFADAWMRQwEgYDVQQDDAtSb290
            -----END CERTIFICATE-----
            """)
        pubkey = (
            "-----BEGIN PUBLIC KEY-----\nMIIB...\n-----END PUBLIC KEY-----"
        )
        expected_ssh_key = "ssh-rsa AAAAB3NzaC1yc2EAAAADAQABAAABAQ..."

        m_subp.side_effect = [
            (pubkey, ""),
            (expected_ssh_key, ""),
        ]

        result = certs.convert_x509_to_openssh(cert)

        assert result == expected_ssh_key
        assert m_subp.call_count == 2

        openssl_call = m_subp.call_args_list[0]
        assert openssl_call[0][0] == ["openssl", "x509", "-noout", "-pubkey"]
        assert openssl_call[1]["data"] == cert

        keygen_call = m_subp.call_args_list[1]
        assert keygen_call[0][0] == [
            "ssh-keygen",
            "-i",
            "-m",
            "PKCS8",
            "-f",
            "/dev/stdin",
        ]
        assert keygen_call[1]["data"] == pubkey

    @mock.patch("cloudinit.sources.azure.certs.subp.subp")
    def test_openssl_failure_raises_exception(self, m_subp):
        """Test that openssl failure raises ProcessExecutionError."""
        cert = (
            "-----BEGIN CERTIFICATE-----\nINVALID\n-----END CERTIFICATE-----"
        )

        m_subp.side_effect = subp.ProcessExecutionError("openssl failed")

        with pytest.raises(subp.ProcessExecutionError) as exc_info:
            certs.convert_x509_to_openssh(cert)

        assert "openssl failed" in str(exc_info.value)

    @mock.patch("cloudinit.sources.azure.certs.subp.subp")
    def test_ssh_keygen_failure_raises_exception(self, m_subp):
        """Test that ssh-keygen failure raises ProcessExecutionError."""
        cert = "-----BEGIN CERTIFICATE-----\nVALID\n-----END CERTIFICATE-----"
        pubkey = (
            "-----BEGIN PUBLIC KEY-----\nMIIB...\n-----END PUBLIC KEY-----"
        )

        m_subp.side_effect = [
            (pubkey, ""),
            subp.ProcessExecutionError("ssh-keygen failed"),
        ]

        with pytest.raises(subp.ProcessExecutionError) as exc_info:
            certs.convert_x509_to_openssh(cert)

        assert "ssh-keygen failed" in str(exc_info.value)

    @pytest.mark.skipif(
        shutil.which("openssl") is None or shutil.which("ssh-keygen") is None,
        reason="openssl or ssh-keygen not available",
    )
    @pytest.mark.allow_subp_for("openssl", "ssh-keygen")
    def test_conversion_integration(self, cert_data, data_file_path):
        """Integration test: Convert certificate with real commands."""
        key_file = data_file_path("pubkey_extract_ssh_key")

        if not key_file.exists():
            pytest.skip("Test data files not found")

        expected_key = key_file.read_text().strip()

        result = certs.convert_x509_to_openssh(cert_data)
        assert result.strip() == expected_key


class TestNormalizeSshPublicKey:
    """Test normalize_ssh_public_key() function."""

    @pytest.mark.parametrize(
        "key, expected, logs_crlf",
        [
            pytest.param(
                _VALID_RSA_KEY, _VALID_RSA_KEY, False, id="unchanged"
            ),
            pytest.param(
                f"  {_VALID_RSA_KEY}\n",
                _VALID_RSA_KEY,
                False,
                id="surrounding-whitespace-stripped",
            ),
            pytest.param(
                f"{_VALID_RSA_KEY}\r\n",
                _VALID_RSA_KEY,
                False,
                id="trailing-crlf-stripped-without-log",
            ),
            pytest.param(
                _AZURE_CRLF_KEY,
                _AZURE_KEY,
                True,
                id="embedded-crlf-removed-with-debug-log",
            ),
        ],
    )
    def test_openssh_key(self, key, expected, logs_crlf, caplog):
        """OpenSSH keys are trimmed and any embedded CRLF is removed.

        Removing embedded CRLF is logged at DEBUG, not WARNING, so that a
        working key doesn't make cloud-init report a degraded status.
        """
        caplog.set_level(logging.DEBUG)

        assert certs.normalize_ssh_public_key(key) == expected
        assert (_CRLF_LOG in caplog.record_tuples) is logs_crlf
        assert not [r for r in caplog.records if r.levelno >= logging.WARNING]

    def test_certificate_marker_in_openssh_comment(self):
        key = f"{_VALID_RSA_KEY} -----BEGIN CERTIFICATE-----"
        assert certs.normalize_ssh_public_key(key) == key

    @pytest.mark.parametrize(
        "key, reason",
        [
            pytest.param("", "empty SSH key content provided", id="empty"),
            pytest.param(
                "not-a-supported-key",
                "SSH key type is missing",
                id="unsupported",
            ),
            pytest.param(
                "ssh-rsa", "SSH key type is missing", id="missing-key-data"
            ),
            pytest.param(
                _VALID_RSA_KEY.split()[1],
                "SSH key type is missing",
                id="base64-without-key-type",
            ),
        ],
    )
    def test_unsupported_key_raises_value_error(self, key, reason):
        with pytest.raises(ValueError) as exc:
            certs.normalize_ssh_public_key(key)

        assert str(exc.value) == f"Key is not in a supported format: {reason}"

    @mock.patch.object(certs.ssh_util.AuthKeyLineParser, "parse")
    def test_parser_type_error_raises_value_error(self, m_parse):
        m_parse.side_effect = TypeError("Cannot parse key")

        with pytest.raises(
            ValueError, match="SSH key could not be parsed"
        ) as exc_info:
            certs.normalize_ssh_public_key(_VALID_RSA_KEY)

        assert isinstance(exc_info.value.__cause__, TypeError)

    @pytest.fixture
    def m_convert(self, mocker):
        """Simulate a recognized certificate without running OpenSSL."""
        mocker.patch.object(certs, "is_x509_certificate", return_value=True)
        return mocker.patch.object(
            certs, "convert_x509_to_openssh", autospec=True
        )

    @pytest.mark.parametrize(
        "cert",
        [
            pytest.param(_X509_CERT, id="lf"),
            pytest.param(_X509_CERT.replace("\n", "\r\n"), id="crlf"),
            pytest.param(
                "\r\n" + _X509_CERT.replace("\n", "\r\n") + "  ",
                id="crlf-with-surrounding-whitespace",
            ),
        ],
    )
    def test_x509_certificate_is_converted_unmodified(
        self, cert, caplog, m_convert
    ):
        """The certificate is passed to the conversion exactly as received."""
        caplog.set_level(logging.DEBUG)
        m_convert.return_value = "ssh-rsa converted-from-x509\n"

        result = certs.normalize_ssh_public_key(cert)

        assert result == "ssh-rsa converted-from-x509"
        m_convert.assert_called_once_with(cert)
        assert "CRLF" not in caplog.text

    @pytest.mark.parametrize(
        "width, line_ending",
        [
            pytest.param(None, "", id="one-line"),
            pytest.param(64, "\n", id="wrapped-lf"),
            pytest.param(76, "\r\n", id="wrapped-crlf"),
        ],
    )
    def test_base64_der_certificate_is_converted_as_pem(
        self, width, line_ending, cert_data, m_convert
    ):
        """A certificate without PEM header lines gets them back first."""
        der = "".join(cert_data.splitlines()[1:-1])
        key = line_ending.join(wrap(der, width) if width else [der])
        m_convert.return_value = "ssh-rsa converted-from-x509\n"

        result = certs.normalize_ssh_public_key(f" {key}{line_ending} ")

        assert result == "ssh-rsa converted-from-x509"
        m_convert.assert_called_once_with(cert_data)

    def test_x509_conversion_failure_raises_value_error(self, m_convert):
        """A recognized certificate may still fail conversion."""
        m_convert.side_effect = subp.ProcessExecutionError("conversion failed")
        with pytest.raises(
            ValueError, match="Failed to convert x509 certificate"
        ) as exc_info:
            certs.normalize_ssh_public_key(_X509_CERT)

        assert isinstance(exc_info.value.__cause__, subp.ProcessExecutionError)

    @pytest.mark.skipif(
        shutil.which("ssh-keygen") is None, reason="ssh-keygen not available"
    )
    @pytest.mark.allow_subp_for("ssh-keygen")
    @pytest.mark.parametrize(
        "key",
        [
            pytest.param(_RFC4716_RSA_KEY, id="ssh-keygen-export"),
            pytest.param(_RFC4716_RSA_KEY.replace("\n", "\r\n"), id="crlf"),
            # ssh-keygen ignores a last line without a newline, so this
            # only works because one is added.
            pytest.param(
                _RFC4716_RSA_KEY.replace(
                    "\n---- END SSH2 PUBLIC KEY ----\n", ""
                ),
                id="missing-end-line",
            ),
            # Must be checked as RFC 4716 before looking for a certificate.
            pytest.param(
                _RFC4716_RSA_KEY.replace(
                    "2048-bit RSA, converted by user@host from OpenSSH",
                    "-----BEGIN CERTIFICATE-----",
                ),
                id="certificate-marker-in-comment",
            ),
        ],
    )
    def test_rfc4716_key_is_converted(self, key):
        """RFC 4716 (SSH2) keys are converted without their headers."""
        assert certs.normalize_ssh_public_key(key) == _VALID_RSA_KEY

    @pytest.mark.skipif(
        shutil.which("ssh-keygen") is None, reason="ssh-keygen not available"
    )
    @pytest.mark.allow_subp_for("ssh-keygen")
    def test_invalid_rfc4716_key_raises_value_error(self):
        """An RFC 4716 key that ssh-keygen can't convert raises a
        ValueError."""
        with pytest.raises(ValueError, match="Failed to convert RFC 4716 key"):
            certs.normalize_ssh_public_key(
                _RFC4716_RSA_KEY.replace("AAAA", "AA!A", 1)
            )

    @pytest.mark.skipif(
        shutil.which("openssl") is None or shutil.which("ssh-keygen") is None,
        reason="openssl or ssh-keygen not available",
    )
    @pytest.mark.allow_subp_for("openssl", "ssh-keygen")
    @pytest.mark.parametrize("line_ending", ["\n", "\r\n"], ids=["lf", "crlf"])
    def test_x509_certificate_integration(
        self, cert_data, data_file_path, line_ending, caplog
    ):
        """Integration test: LF and CRLF certificates are converted."""
        key_file = data_file_path("pubkey_extract_ssh_key")
        if not key_file.exists():
            pytest.skip("Test data files not found")
        caplog.set_level(logging.DEBUG)
        cert = cert_data.replace("\n", line_ending)

        result = certs.normalize_ssh_public_key(cert)

        assert result == key_file.read_text().strip()
        assert "CRLF" not in caplog.text

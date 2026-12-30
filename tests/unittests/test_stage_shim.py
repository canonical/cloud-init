"""Tests for tools/cloud-init-stage-shim."""

import os
import shutil
import socket
import subprocess
import threading
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import pytest

from tests.helpers import cloud_init_project_dir

SHIM = cloud_init_project_dir("tools/cloud-init-stage-shim")


def _write_executable(path: Path, content: str) -> None:
    path.write_text(content, encoding="utf-8")
    path.chmod(0o755)


def _setup_fake_env(
    tmp_path: Path,
    main_state: str = "active",
    cloud_init_rc: int = 0,
    include_nc: bool = True,
    include_socat: bool = False,
) -> Tuple[Dict[str, str], Path, Path]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    systemctl_log = tmp_path / "systemctl.log"
    cloud_init_log = tmp_path / "cloud-init.log"

    _write_executable(
        bin_dir / "systemctl",
        f"""#!/bin/sh
echo "$*" >> "{systemctl_log}"
if [ "$1" = "is-active" ]; then
    echo "{main_state}"
    [ "{main_state}" = "active" ]
    exit $?
fi
exit 0
""",
    )
    cloud_init_bin = bin_dir / "cloud-init"
    _write_executable(
        cloud_init_bin,
        f"""#!/bin/sh
echo "$*" >> "{cloud_init_log}"
exit {cloud_init_rc}
""",
    )
    if include_nc:
        nc_path = shutil.which("nc")
        if nc_path:
            os.symlink(nc_path, bin_dir / "nc")
    if include_socat:
        socat_path = shutil.which("socat")
        if socat_path:
            os.symlink(socat_path, bin_dir / "socat")
    for tool in ("printf", "sh"):
        tool_path = shutil.which(tool)
        if tool_path:
            os.symlink(tool_path, bin_dir / tool)

    run_dir = tmp_path / "run"
    (run_dir / "share").mkdir(parents=True)
    env = {
        "PATH": str(bin_dir),
        "CLOUD_INIT_RUN_DIR": str(run_dir),
        "CLOUD_INIT_BIN": str(cloud_init_bin),
    }
    return env, systemctl_log, cloud_init_log


def _serve_once(
    sock_path: Path, reply: Optional[bytes], received: List[bytes]
) -> threading.Thread:
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(str(sock_path))
    server.listen(1)

    def _run() -> None:
        try:
            conn, _ = server.accept()
            with conn:
                received.append(conn.recv(64))
                if reply is not None:
                    conn.sendall(reply)
        finally:
            server.close()

    thread = threading.Thread(target=_run, daemon=True)
    thread.start()
    return thread


@pytest.mark.allow_subp_for("/bin/sh", SHIM)
class TestStageShim:
    @pytest.mark.parametrize(
        "stage,expected_args",
        [
            ("local", "init --local"),
            ("network", "init"),
            ("config", "modules --mode=config"),
            ("final", "modules --mode=final"),
        ],
    )
    def test_fallback_when_main_inactive(
        self, tmp_path: Path, stage: str, expected_args: str
    ) -> None:
        env, systemctl_log, cloud_init_log = _setup_fake_env(
            tmp_path, main_state="inactive", include_nc=False
        )
        res = subprocess.run(
            [SHIM, stage], env=env, capture_output=True, text=True, check=False
        )
        assert res.returncode == 0
        systemctl_calls = systemctl_log.read_text(encoding="utf-8")
        assert "stop cloud-init-main.service" in systemctl_calls
        actual_args = cloud_init_log.read_text(encoding="utf-8").strip()
        assert actual_args == expected_args

    def test_fallback_propagates_exit_code(self, tmp_path: Path) -> None:
        env, _, _ = _setup_fake_env(
            tmp_path, main_state="failed", cloud_init_rc=2, include_nc=False
        )
        res = subprocess.run(
            [SHIM, "local"],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert res.returncode == 2

    def test_invalid_usage(self, tmp_path: Path) -> None:
        env, _, _ = _setup_fake_env(tmp_path, include_nc=False)
        for args in ([], ["bogus"], ["local", "extra"]):
            res = subprocess.run(
                [SHIM, *args],
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            assert res.returncode == 2

    @pytest.mark.skipif(shutil.which("nc") is None, reason="nc not installed")
    @pytest.mark.parametrize(
        "reply,expected_rc",
        [
            (b"echo 'done'; exit 0;", 0),
            (b"echo 'err'; exit 2;", 2),
            (None, 1),
        ],
    )
    def test_socket_reply(
        self,
        tmp_path: Path,
        reply: Optional[bytes],
        expected_rc: int,
    ) -> None:
        env, _, cloud_init_log = _setup_fake_env(tmp_path, main_state="active")
        sock_path = Path(env["CLOUD_INIT_RUN_DIR"]) / "share" / "local.sock"
        received: List[bytes] = []
        thread = _serve_once(sock_path, reply, received)

        res = subprocess.run(
            [SHIM, "local"],
            env=env,
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        thread.join(timeout=5)
        assert received == [b"start"]
        assert res.returncode == expected_rc
        assert not cloud_init_log.exists()

    @pytest.mark.skipif(shutil.which("nc") is None, reason="nc not installed")
    def test_missing_socket_fails(self, tmp_path: Path) -> None:
        env, _, cloud_init_log = _setup_fake_env(tmp_path, main_state="active")
        res = subprocess.run(
            [SHIM, "local"],
            env=env,
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        assert res.returncode == 1
        assert not cloud_init_log.exists()

    @pytest.mark.skipif(
        shutil.which("socat") is None, reason="socat not installed"
    )
    @pytest.mark.parametrize(
        "reply,expected_rc",
        [
            (b"echo 'done'; exit 0;", 0),
            (b"echo 'err'; exit 2;", 2),
            (None, 1),
        ],
    )
    def test_socat_fallback(
        self,
        tmp_path: Path,
        reply: Optional[bytes],
        expected_rc: int,
    ) -> None:
        env, _, cloud_init_log = _setup_fake_env(
            tmp_path, main_state="active", include_nc=False, include_socat=True
        )
        sock_path = Path(env["CLOUD_INIT_RUN_DIR"]) / "share" / "local.sock"
        received: List[bytes] = []
        thread = _serve_once(sock_path, reply, received)

        res = subprocess.run(
            [SHIM, "local"],
            env=env,
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        thread.join(timeout=5)
        assert received == [b"start"]
        assert res.returncode == expected_rc
        assert not cloud_init_log.exists()

    def test_no_socket_client_fails(self, tmp_path: Path) -> None:
        env, _, cloud_init_log = _setup_fake_env(
            tmp_path, main_state="active", include_nc=False
        )
        res = subprocess.run(
            [SHIM, "local"],
            env=env,
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        assert res.returncode == 127
        assert not cloud_init_log.exists()

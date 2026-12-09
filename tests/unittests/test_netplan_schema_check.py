# This file is part of cloud-init. See LICENSE file for license information.

import importlib.util
import json
from pathlib import Path

import pytest
import yaml

TOOL_PATH = Path(__file__).parents[2] / "tools" / "netplan_schema_check.py"


@pytest.fixture
def netplan_schema_check():
    spec = importlib.util.spec_from_file_location(
        "netplan_schema_check", TOOL_PATH
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_examples_in_subdirectories_are_validated(
    netplan_schema_check, tmp_path, capsys
):
    """Every example found by os.walk is opened from its own directory."""
    schema_file = tmp_path / "schema.json"
    schema_file.write_text(json.dumps({"type": "object"}))
    examples_dir = tmp_path / "examples"
    (examples_dir / "nested").mkdir(parents=True)
    (examples_dir / "top.yaml").write_text("network: {}\n")
    (examples_dir / "nested" / "inner.yaml").write_text("network: {}\n")

    netplan_schema_check.validate_netplan_against_networkv2(
        str(schema_file), str(examples_dir)
    )

    assert yaml.safe_load(capsys.readouterr().out) == {}

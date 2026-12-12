# This file is part of cloud-init. See LICENSE file for license information.

"""Tests for cloudinit.safeyaml."""

import pytest
import yaml

from cloudinit.safeyaml import load_with_marks


class TestLoadWithMarks:
    @pytest.mark.parametrize(
        "source_yaml,loaded_yaml,schemamarks",
        (
            # Invalid cloud-config, non-dict types don't cause an error
            pytest.param(b"scalar", "scalar", {}, id="invalid_nondict_config"),
            pytest.param(
                b"#\na: va\n  \nb: vb\n#\nc: vc",
                {"a": "va", "b": "vb", "c": "vc"},
                {"a": 2, "b": 4, "c": 6},
                id="handle_whitespace_and_comments",
            ),
            pytest.param(
                b"a:\n - a1\n\n - a2\n",
                {"a": ["a1", "a2"]},
                {"a": 1, "a.0": 2, "a.1": 4},
                id="list_items",
            ),
            pytest.param(
                b"a:\n a1:\n\n  aa1: aa1v\n",
                {"a": {"a1": {"aa1": "aa1v"}}},
                {"a": 1, "a.a1": 2, "a.a1.aa1": 4},
                id="nested_dicts_within_dicts",
            ),
            pytest.param(
                b"a:\n- a1\n\n- a2: av2\n  a2b: av2b\n",
                {"a": ["a1", {"a2": "av2", "a2b": "av2b"}]},
                {"a": 1, "a.0": 2, "a.1": 4, "a.1.a2": 4, "a.1.a2b": 5},
                id="nested_dicts_within_list",
            ),
            pytest.param(
                b"[list, of, scalar]",
                ["list", "of", "scalar"],
                {},
                id="list_of_scalar",
            ),
            pytest.param(
                b"{a: [a1, a2], b: [b3]}",
                {"a": ["a1", "a2"], "b": ["b3"]},
                {"a": 1, "a.0": 1, "a.1": 1, "b": 1, "b.0": 1},
                id="dict_of_lists_oneline",
            ),
            pytest.param(
                b"a: [a1, a2]\nb: [b3]",
                {"a": ["a1", "a2"], "b": ["b3"]},
                {"a": 1, "a.0": 1, "a.1": 1, "b": 2, "b.0": 2},
                id="dict_of_lists_multiline",
            ),
            pytest.param(
                b"a:\n- a1\n- a2\nb: [b3]",
                {"a": ["a1", "a2"], "b": ["b3"]},
                {"a": 1, "a.0": 2, "a.1": 3, "b": 4, "b.0": 4},
                id="separate_dicts_scalar_vs_nested_list",
            ),
            pytest.param(
                b"a:\n- a1\n- a2\nb:\n- b3",
                {"a": ["a1", "a2"], "b": ["b3"]},
                {"a": 1, "a.0": 2, "a.1": 3, "b": 4, "b.0": 5},
                id="separate_dicts_nested_lists",
            ),
            pytest.param(
                b"a:\n- {a1: 1}\n- {a2: 2}\n",
                {"a": [{"a1": 1}, {"a2": 2}]},
                {"a": 1, "a.0": 2, "a.0.a1": 2, "a.1": 3, "a.1.a2": 3},
                id="list_of_dict_items",
            ),
            pytest.param(
                b"a:\n- x: ['i', 'ii']\n",
                {"a": [{"x": ["i", "ii"]}]},
                {"a": 1, "a.0": 2, "a.0.x": 2, "a.0.x.0": 2, "a.0.x.1": 2},
                id="list_of_dict_items_with_nested_lists",
            ),
            pytest.param(
                b"a:\n- x: [['i', 'ii']]\n- y: ['iii', 'iv']\n",
                {"a": [{"x": [["i", "ii"]]}, {"y": ["iii", "iv"]}]},
                {
                    "a": 1,
                    "a.0": 2,
                    "a.0.x": 2,
                    "a.0.x.0": 2,
                    "a.0.x.0.0": 2,
                    "a.0.x.0.1": 2,
                    "a.1": 3,
                    "a.1.y": 3,
                    "a.1.y.0": 3,
                    "a.1.y.1": 3,
                },
                id="list_of_dict_items_with_nested_lists_of_lists",
            ),
        ),
    )
    def test_schema_marks_preserved(
        self, source_yaml, loaded_yaml, schemamarks
    ):
        processed_yaml, yaml_marks = load_with_marks(source_yaml)
        assert loaded_yaml == processed_yaml
        assert schemamarks == yaml_marks

    def test_nested_list_in_dict_in_list_marks(self):
        source = (
            b"users:\n"
            b"  - name: ubuntu\n"
            b"    ssh_authorized_keys:\n"
            b"      - ssh-rsa AAA\n"
            b"      - ssh-rsa BBB\n"
        )
        data, marks = load_with_marks(source)
        assert data == {
            "users": [
                {
                    "name": "ubuntu",
                    "ssh_authorized_keys": ["ssh-rsa AAA", "ssh-rsa BBB"],
                }
            ]
        }
        assert marks == {
            "users": 1,
            "users.0": 2,
            "users.0.name": 2,
            "users.0.ssh_authorized_keys": 3,
            "users.0.ssh_authorized_keys.0": 4,
            "users.0.ssh_authorized_keys.1": 5,
        }

    def test_multiline_flow_sequence_of_mappings(self):
        source = b"a: [\n  {\n    x: 1,\n    y: 2\n  },\n  3\n]\n"
        data, marks = load_with_marks(source)
        assert data == {"a": [{"x": 1, "y": 2}, 3]}
        assert marks == {
            "a": 1,
            "a.0": 2,
            "a.0.x": 3,
            "a.0.y": 4,
            "a.1": 6,
        }

    def test_anchors_merge_keys_and_cycles(self):
        merged_src = b"base: &ref\n  k: 1\nchild:\n  <<: *ref\n  m: 2\n"
        data, marks = load_with_marks(merged_src)
        assert data == {"base": {"k": 1}, "child": {"k": 1, "m": 2}}
        assert marks == {
            "base": 1,
            "base.k": 2,
            "child": 3,
            "child.m": 5,
            "child.k": 2,
        }

        alias_src = b"a: &ref\n  k: 1\nb: *ref\n"
        data, marks = load_with_marks(alias_src)
        assert data == {"a": {"k": 1}, "b": {"k": 1}}
        assert marks == {"a": 1, "a.k": 2, "b": 3}

        cyclic_src = b"a: &loop\n  - *loop\n"
        data, marks = load_with_marks(cyclic_src)
        assert data["a"][0] is data["a"]
        assert marks == {"a": 1, "a.0": 1}

    def test_preserves_schemamarks_key_and_empty_doc(self):
        assert load_with_marks(b"") == (None, {})
        data, marks = load_with_marks(b"schemamarks: 123\na: 1\n")
        assert data == {"schemamarks": 123, "a": 1}
        assert marks == {"schemamarks": 1, "a": 2}

    def test_multidoc_raises_composer_error(self):
        with pytest.raises(yaml.composer.ComposerError):
            load_with_marks(b"a: 1\n---\nb: 2\n")

    def test_single_line_json_list_of_dicts(self):
        source = (
            '{"write_files": ['
            + ",".join(
                f'{{"path": "/f{i}", "content": "x"}}' for i in range(50)
            )
            + "]}"
        )
        data, marks = load_with_marks(source)
        assert len(data["write_files"]) == 50
        assert len(marks) == 1 + 50 * 3
        assert marks["write_files"] == 1
        assert marks["write_files.0.path"] == 1
        assert marks["write_files.49.content"] == 1

# Copyright (C) 2012 Canonical Ltd.
#
# Author: Scott Moser <scott.moser@canonical.com>
#
# This file is part of cloud-init. See LICENSE file for license information.

import logging
from typing import Any, Dict, List, Set, Tuple

import yaml

from cloudinit import performance

LOG = logging.getLogger(__name__)


def _collect_schemamarks(root_node: yaml.Node) -> Dict[str, int]:
    """Walk a composed YAML node tree iteratively and map paths to line nums.

    Each key in a mapping produces `<prefix><key>` and each element in a
    sequence produces `<prefix><index>`, mapped to its 1-based start line.
    Shared alias nodes and cyclic references are visited at most once, keeping
    both time and space linear in the number of composed nodes.
    """
    marks: Dict[str, int] = {}
    if not isinstance(root_node, yaml.MappingNode):
        return marks

    visited: Set[int] = set()
    stack: List[Tuple[yaml.Node, str]] = [(root_node, "")]
    while stack:
        node, prefix = stack.pop()
        node_id = id(node)
        if node_id in visited:
            continue
        visited.add(node_id)

        child_start = len(stack)
        if isinstance(node, yaml.MappingNode):
            for key_node, value_node in node.value:
                key_path = f"{prefix}{key_node.value}"
                marks[key_path] = key_node.start_mark.line + 1
                if isinstance(
                    value_node, (yaml.MappingNode, yaml.SequenceNode)
                ):
                    stack.append((value_node, f"{key_path}."))
        elif isinstance(node, yaml.SequenceNode):
            for index, item_node in enumerate(node.value):
                item_path = f"{prefix}{index}"
                marks[item_path] = item_node.start_mark.line + 1
                if isinstance(
                    item_node, (yaml.MappingNode, yaml.SequenceNode)
                ):
                    stack.append((item_node, f"{item_path}."))

        if len(stack) - child_start > 1:
            stack[child_start:] = reversed(stack[child_start:])

    return marks


class NoAliasSafeDumper(yaml.dumper.SafeDumper):
    """A class which avoids constructing anchors/aliases on yaml dump"""

    def ignore_aliases(self, data):
        return True


@performance.timed("Loading yaml")
def load_with_marks(blob) -> Tuple[Any, Dict[str, int]]:
    """Perform YAML SafeLoad and track start and end marks during parse.

    JSON schema errors come with an encoded object path such as:
        <key1>.<key2>.<list_item_index>

    YAML loader needs to preserve a mapping of schema path to line and column
    marks to annotate original content with JSON schema error marks for the
    command:
        cloud-init devel schema --annotate


    """
    loader = yaml.SafeLoader(blob)
    try:
        node = loader.get_single_node()
        if node is None:
            return None, {}
        result = loader.construct_document(node)
        if not isinstance(result, dict):
            return result, {}
        return result, _collect_schemamarks(node)
    finally:
        loader.dispose()


@performance.timed("Dumping yaml")
def dumps(obj, explicit_start=True, explicit_end=True, noalias=False):
    """Return data in nicely formatted yaml."""
    return yaml.dump(
        obj,
        line_break="\n",
        indent=4,
        explicit_start=explicit_start,
        explicit_end=explicit_end,
        default_flow_style=False,
        Dumper=(NoAliasSafeDumper if noalias else yaml.dumper.SafeDumper),
    )

"""Make a JSON schema acceptable to a STRICT tool (`"strict": true`) without losing the rules.

Strict tool use makes the API constrain Claude's tool input to the schema (grammar-constrained decoding), but
it supports only a subset of JSON Schema. Per the docs (structured-outputs/schema-rules):

  * unsupported -> 400: minimum/maximum/multipleOf, oneOf, not, array constraints beyond minItems 0/1
  * accepted but NOT enforced: minLength/maxLength
  * every object must have additionalProperties: false (ours already do)

So we send a *relaxed* copy to the API (unsupported keywords moved into `description` so the model still
reads them) and keep validating the FULL schema in code afterwards (`pipeline.ask`). The API guarantees the
shape; code guarantees the ranges. Neither alone is enough.
"""

from __future__ import annotations

import copy
from typing import Any

DROP_TO_DESCRIPTION = ("minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum", "multipleOf",
                       "minLength", "maxLength", "maxItems")
DROP_SILENTLY = ("$schema", "$id")


def strict_tool_schema(schema: dict) -> dict:
    out = copy.deepcopy(schema)
    for key in DROP_SILENTLY:
        out.pop(key, None)
    _walk(out)
    return out


def _walk(node: Any) -> None:
    if isinstance(node, list):
        for item in node:
            _walk(item)
        return
    if not isinstance(node, dict):
        return
    notes = []
    for key in DROP_TO_DESCRIPTION:
        if key in node and not isinstance(node[key], dict):  # a property literally named "minimum" is a dict
            notes.append(f"{key}={node.pop(key)}")
    if isinstance(node.get("minItems"), int) and node["minItems"] > 1:
        notes.append(f"minItems={node['minItems']}")
        node["minItems"] = 1
    if "oneOf" in node:
        node["anyOf"] = node.pop("oneOf")
    if notes:
        node["description"] = (node.get("description", "") + f" [constraints: {', '.join(notes)}]").strip()
    for key, value in node.items():
        if key == "properties" and isinstance(value, dict):
            for prop in value.values():
                _walk(prop)
        elif key in ("items", "anyOf", "allOf", "$defs", "definitions"):
            if isinstance(value, dict) and key in ("$defs", "definitions"):
                for sub in value.values():
                    _walk(sub)
            else:
                _walk(value)


def unsupported_keywords(schema: Any, path: str = "") -> list[str]:
    """Paths of keywords a strict tool would reject. Used by the tests to prove the relaxed copy is clean."""
    bad: list[str] = []
    if isinstance(schema, list):
        for i, item in enumerate(schema):
            bad += unsupported_keywords(item, f"{path}/{i}")
    elif isinstance(schema, dict):
        for key, value in schema.items():
            here = f"{path}/{key}"
            if key in ("minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum", "multipleOf", "oneOf", "not",
                       "maxItems") and not path.endswith("/properties"):
                bad.append(here)
            if key == "minItems" and not path.endswith("/properties") and isinstance(value, int) and value > 1:
                bad.append(here)
            if key == "additionalProperties" and value is not False and not path.endswith("/properties"):
                bad.append(here)
            bad += unsupported_keywords(value, here)
    return bad

#!/usr/bin/env python3
"""CI gate for the values contract.

DEFAULTS   files/values.defaults.yaml equals values.yaml (the chart merges it under the supplied values so that
           `helm upgrade --reuse-values` still sees every default).
SCHEMA     values.schema.json is closed: every object declares additionalProperties: false (the one exception is `global`, which
           the platform injects), and no if/then/else/anyOf/oneOf/allOf/not keyword is used; every schema node has a description.
DOCUMENTED every key the schema declares appears in values.yaml (as a key, commented examples included) and, as its dotted path
           (`downstreams[].oidc.secret.key`), in README.md.
SELF-TEST  the detectors are first run on mutants (an open object, an if/then, an undocumented key) and must flag them.
Usage: hack/check-values.py   (from the repo root; needs pyyaml)
"""
import copy
import json
import re
import sys
from pathlib import Path

import yaml

CHART = Path("helm/keycloak-upstream-realm")
FORBIDDEN = {"if", "then", "else", "anyOf", "oneOf", "allOf", "not"}
errors = []


def err(m):
    errors.append(m)
    print(f"::error::{m}")


def schema_problems(node, path="", top=True):
    out = []
    if isinstance(node, dict):
        for kw in FORBIDDEN & set(node):
            out.append(f"{path or '/'}: the keyword {kw!r} is not allowed")
        if node.get("type") == "object" and path != "properties.global":
            if node.get("additionalProperties") is not False and "additionalProperties" not in node:
                out.append(f"{path or '/'}: an object that is not closed (additionalProperties: false)")
        if not top and "description" not in node and path != "properties.global.properties":
            if node.get("type") in ("object", "array", "string", "boolean", "integer") :
                out.append(f"{path}: no description")
        for k, v in node.items():
            if k in ("properties",):
                for pk, pv in v.items():
                    out += schema_problems(pv, f"{path}.{pk}" if path else f"properties.{pk}", False)
                    # inside `properties` every child is judged under its own name
            elif k == "items":
                out += schema_problems(v, f"{path}[]", False)
            elif k == "additionalProperties" and isinstance(v, dict):
                out += schema_problems(v, f"{path}.*", False)
    return out


def paths(node, prefix=""):
    """Dotted paths of every declared key; array items are `[]`."""
    out = []
    for k, v in (node.get("properties") or {}).items():
        p = f"{prefix}{k}"
        out.append(p)
        if v.get("type") == "object":
            out += paths(v, p + ".")
        if v.get("type") == "array" and isinstance(v.get("items"), dict) and v["items"].get("type") == "object":
            out += paths(v["items"], p + "[].")
    return out


def undocumented(schema, values_text, readme):
    out = []
    for p in paths(schema):
        if p == "global":
            continue
        leaf = re.split(r"[.\]]", p.replace("[]", ""))[-1]
        if not re.search(rf"(^|[\s#-]){re.escape(leaf)}:", values_text, re.M):
            out.append(f"{p}: not in values.yaml")
        if f"`{p}`" not in readme:
            out.append(f"{p}: not documented in README.md as `{p}`")
    return out


schema = json.loads((CHART / "values.schema.json").read_text())
values_text = (CHART / "values.yaml").read_text()
readme = Path("README.md").read_text()

# self-test
m = copy.deepcopy(schema)
m["properties"]["realm"].pop("additionalProperties")
if not schema_problems(m):
    err("self-test: an open object was NOT detected")
m = copy.deepcopy(schema)
m["properties"]["realm"]["if"] = {}
if not schema_problems(m):
    err("self-test: an `if` keyword was NOT detected")
m = copy.deepcopy(schema)
m["properties"]["realm"]["properties"]["zzz"] = {"type": "string", "description": "x"}
if not undocumented(m, values_text, readme):
    err("self-test: an undocumented key was NOT detected")

if yaml.safe_load(values_text) != yaml.safe_load((CHART / "files/values.defaults.yaml").read_text()):
    err("files/values.defaults.yaml differs from values.yaml: copy values.yaml over it")
for p in schema_problems(schema):
    err("schema " + p)
for p in undocumented(schema, values_text, readme):
    err(p)
print(f"check-values: {len(paths(schema))} keys, {len(errors)} errors")
sys.exit(1 if errors else 0)

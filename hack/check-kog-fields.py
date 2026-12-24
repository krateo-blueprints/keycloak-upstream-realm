#!/usr/bin/env python3
"""CI gate: every field this chart renders on a KOG resource is declared by the keycloak-config-kog release the chart's
`krateo.io/requires-keycloak-config-kog` names AND by the release CI tests with, so the KOG's generated CRD never prunes it.

A KOG kind's spec is the properties of the request body its create verb takes (the OpenAPI asset in the chart: assets/<kind>.yaml)
plus the path parameter `realm` and `configurationRef`. The chart renders five kinds, so the gate checks the top-level spec keys of
each rendered KeycloakRealm, KeycloakGroup, KeycloakUser, KeycloakClient and KeycloakUserGroupMembership, and the keys of each protocol mapper entry; that the
five RestDefinitions exist; and that the user RestDefinition declares the `exact` configuration field the user Configuration sets.
It also requires the minimum named in Chart.yaml to be one of the releases checked.

SELF-TEST: a rendered resource with a field the KOG does not declare must be flagged.
Usage: hack/check-kog-fields.py   (from the repo root; needs helm with network access to ghcr.io, and pyyaml)
"""
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml

import lib

TESTED = ["0.26.0", "0.27.0"]
ASSET = {"KeycloakRealm": "realm", "KeycloakGroup": "group", "KeycloakUser": "user", "KeycloakClient": "client", "KeycloakUserGroupMembership": "usergroupmembership"}
errors = []


def err(m):
    errors.append(m)
    print(f"::error::{m}")


chart = yaml.safe_load(lib.CHART.joinpath("Chart.yaml").read_text().replace("CHART_VERSION", "0.0.0"))
minimum = re.sub(r"^[^0-9]*", "", chart["annotations"]["krateo.io/requires-keycloak-config-kog"])
versions = [minimum] + [v for v in TESTED if v != minimum]
oasgen_min = re.sub(r"^[^0-9]*", "", chart["annotations"]["krateo.io/requires-oasgen-provider"])
docs = lib.render()
# The mail fields of the realm are rendered only when set, so the gate also renders them (token login too: it uses the most fields).
SMTP = {"enabled": True, "host": "smtp.example.invalid", "from": "idp@example.invalid", "fromDisplayName": "Example", "replyTo": "help@example.invalid",
        "authType": "token", "token": {"url": "https://t.example.invalid/token", "clientId": "c", "scope": "s"}}
docs += [d for d in lib.render(["--set-json", "realm.resetPasswordAllowed=true", "--set-json", "realm.smtp=" + json.dumps(SMTP)]) if d["kind"] == "KeycloakRealm"]


def body_props(asset):
    """Top-level spec keys the KOG declares for one kind, and the properties of each protocol mapper entry."""
    schemas = asset["components"]["schemas"]
    post = next(v.get("post") or v["put"] for p, v in asset["paths"].items() if "post" in v or "put" in v)
    ref = post["requestBody"]["content"]["application/json"]["schema"]["$ref"].rsplit("/", 1)[1]
    props = set(schemas[ref]["properties"]) | {"realm", "configurationRef"}
    entry = set(schemas["ClientProtocolMapperEntry"]["properties"]) if "ClientProtocolMapperEntry" in schemas else set()
    nested = {}
    for key in ("smtpServer", "smtpCredentialsRef"):
        node = (schemas[ref]["properties"] or {}).get(key)
        if node and "$ref" in node:
            node = schemas[node["$ref"].rsplit("/", 1)[1]]
        if node and "properties" in node:
            nested[key] = set(node["properties"])
    return props, entry, nested


def problems(docs, kogdir):
    out = []
    declared = {}
    for kind, name in ASSET.items():
        declared[kind] = body_props(yaml.safe_load((kogdir / "assets" / f"{name}.yaml").read_text()))
        if not (kogdir / "templates" / f"rd-{name}.yaml").exists():
            out.append(f"no RestDefinition template for {kind}")
    rd_user = (kogdir / "templates" / "rd-user.yaml").read_text()
    if not re.search(r"configurationFields:\s*\n\s*- fromOpenAPI:\s*\n\s*name: exact", rd_user):
        out.append("the user RestDefinition declares no `exact` configuration field, which KeycloakUserConfiguration sets")
    for d in docs:
        if d["kind"] not in ASSET:
            continue
        props, entry, nested = declared[d["kind"]]
        for k in d["spec"]:
            if k not in props:
                out.append(f"{d['kind']}/{d['metadata']['name']}: spec.{k} is not declared by the KOG and would be pruned")
        for key, allowed in nested.items():
            for k in d["spec"].get(key, {}):
                if k not in allowed:
                    out.append(f"{d['kind']}/{d['metadata']['name']}: spec.{key}.{k} is not declared by the KOG")
        for m in d["spec"].get("protocolMappers", []):
            for k in m:
                if k not in entry:
                    out.append(f"{d['kind']}/{d['metadata']['name']}: protocolMappers[{m['name']}].{k} is not declared by the KOG")
    return out


with tempfile.TemporaryDirectory(prefix="kog-") as tmp:
    for v in versions:
        dst = Path(tmp) / v
        dst.mkdir()
        p = subprocess.run(["helm", "pull", "oci://ghcr.io/krateo-blueprints/charts/keycloak-config-kog", "--version", v, "--untar", "--untardir", str(dst)],
                           capture_output=True, text=True)
        if p.returncode != 0:
            err(f"cannot pull keycloak-config-kog {v}: {p.stderr.strip()[:200]}")
            continue
        kogdir = dst / "keycloak-config-kog"
        kreq = yaml.safe_load((kogdir / "Chart.yaml").read_text())["annotations"].get("krateo.io/requires-oasgen-provider", "")
        print(f"keycloak-config-kog {v} requires oasgen-provider {kreq}")
        if v == minimum and re.sub(r"^[^0-9]*", "", kreq.split(",")[0]) != oasgen_min:
            err(f"Chart.yaml requires oasgen-provider >= {oasgen_min}, but keycloak-config-kog {v} itself requires {kreq}")
        # self-test: a field the KOG does not declare, and one it does
        mut = [dict(d, spec=dict(d["spec"], notDeclaredByTheKog="x")) if d["kind"] == "KeycloakGroup" else d for d in docs]
        if not problems(mut, kogdir):
            err(f"self-test ({v}): an undeclared field was NOT flagged")
        mut = [dict(d, spec=dict(d["spec"], smtpServer=dict(d["spec"]["smtpServer"], notDeclaredByTheKog="x"))) if d["kind"] == "KeycloakRealm" and "smtpServer" in d["spec"] else d for d in docs]
        if not problems(mut, kogdir):
            err(f"self-test ({v}): an undeclared smtpServer field was NOT flagged")
        for e in problems(docs, kogdir):
            err(f"keycloak-config-kog {v}: {e}")
print(f"check-kog-fields: {len(versions)} KOG releases ({', '.join(versions)}), {len(errors)} errors")
sys.exit(1 if errors else 0)

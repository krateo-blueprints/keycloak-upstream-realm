#!/usr/bin/env python3
"""CI gate for the lifecycle of what the chart renders.

CONFIGURATIONS the Configurations carry helm.sh/resource-policy: keep (the resources' finalizers delete their Keycloak objects
               through them: removed in the same pass as the resources, every delete would fail forever); configuration.create=false
               renders none; configuration.name is what every resource's configurationRef names.
DELETION       the default is orphan on every KOG resource except the group memberships, which are delete under either value
               (they grant access: removing one from values revokes it); deletionPolicy=delete is delete on every one.
SECRETS        the generated-secret objects keep; no KOG resource carries helm.sh/resource-policy (users are not kept: removing one
               from values must be able to remove it, under deletionPolicy delete).
SELF-TEST      stripping `keep` from a Configuration, and a resource with the wrong policy, are each flagged.
Usage: hack/check-policy.py   (from the repo root; needs helm and pyyaml)
"""
import json
import sys

import lib

errors = []


def err(m):
    errors.append(m)
    print(f"::error::{m}")


def problems(docs, policy="orphan", created=True):
    out = []
    confs = [d for d in docs if d["kind"].endswith("Configuration")]
    if created and len(confs) != 5:
        out.append(f"{len(confs)} Configurations rendered, want 5 (realm, group, user, client, membership)")
    if not created and confs:
        out.append("configuration.create=false still renders Configurations")
    for c in confs:
        if c["metadata"].get("annotations", {}).get("helm.sh/resource-policy") != "keep":
            out.append(f"{c['kind']}/{c['metadata']['name']} lacks helm.sh/resource-policy: keep")
    for d in docs:
        if d["kind"].startswith("Keycloak") and not d["kind"].endswith("Configuration"):
            a = d["metadata"].get("annotations", {})
            want = "delete" if d["kind"] == "KeycloakUserGroupMembership" else policy
            if a.get("krateo.io/deletion-policy") != want:
                out.append(f"{d['kind']}/{d['metadata']['name']}: deletion policy {a.get('krateo.io/deletion-policy')!r}, want {want!r}")
            if "helm.sh/resource-policy" in a:
                out.append(f"{d['kind']}/{d['metadata']['name']}: carries helm.sh/resource-policy")
    return out


docs = lib.render()
mut = json.loads(json.dumps(docs))
next(d for d in mut if d["kind"] == "KeycloakGroupConfiguration")["metadata"]["annotations"].pop("helm.sh/resource-policy")
if not problems(mut):
    err("self-test: a Configuration without keep was NOT flagged")
mut = json.loads(json.dumps(docs))
next(d for d in mut if d["kind"] == "KeycloakRealm")["metadata"]["annotations"]["krateo.io/deletion-policy"] = "delete"
if not problems(mut):
    err("self-test: a wrong deletion policy was NOT flagged")
mut = json.loads(json.dumps(docs))
next(d for d in mut if d["kind"] == "KeycloakUserGroupMembership")["metadata"]["annotations"]["krateo.io/deletion-policy"] = "orphan"
if not problems(mut):
    err("self-test: an orphan membership was NOT flagged")
for pol in ("orphan", "delete"):
    ms = [d for d in lib.render(["--set", "deletionPolicy=" + pol]) if d["kind"] == "KeycloakUserGroupMembership"]
    if not ms or any(m["metadata"]["annotations"]["krateo.io/deletion-policy"] != "delete" for m in ms):
        err(f"memberships under deletionPolicy={pol}: not all delete ({len(ms)} rendered)")
for e in problems(docs):
    err(e)
for e in problems(lib.render(["--set", "deletionPolicy=delete"]), "delete"):
    err("deletionPolicy=delete: " + e)
for e in problems(lib.render(["--set", "configuration.create=false"]), created=False):
    err("configuration.create=false: " + e)
d = lib.render(["--set", "configuration.create=false", "--set", "configuration.name=shared"])
if {x["spec"]["configurationRef"]["name"] for x in d if x["kind"].startswith("Keycloak")} != {"shared"}:
    err("configuration.name does not reach every configurationRef")
if lib.refused(["--set", "deletionPolicy=maybe"]) is False:
    err("schema: deletionPolicy=maybe was not refused")
for kind in ("ExternalSecret", "Password"):
    for o in (x for x in docs if x["kind"] == kind):
        if o["metadata"].get("annotations", {}).get("helm.sh/resource-policy") != "keep":
            err(f"{kind}/{o['metadata']['name']} lacks keep")
print(f"check-policy: {len(errors)} errors")
sys.exit(1 if errors else 0)

#!/usr/bin/env python3
"""CI gate: the ordinary refusals of the chart that hack/check-render.py does not provoke, each with the sentence a person reads.

WHAT. Each case renders examples/values.yaml with one wrong input and requires the render to FAIL with a sentence that names the key and, where
the sentence has one, the entry number. The schema refuses some of these first, so every case skips it to reach the template's own check.
Control: the example renders unchanged.
Usage: hack/check-refusals.py   (from the repo root; needs helm and pyyaml)"""
import sys

import lib

S = "--set-json"
errors = []

rc, _, err = lib.render_raw()
if rc != 0:
    errors.append(f"control: the example must render: {err.strip()[:300]}")

SMTP = {"enabled": True, "host": "smtp.example.invalid", "from": "a@example.invalid", "auth": "true"}


def smtp(**kw):
    import json
    return [S, "realm.smtp=" + json.dumps({**SMTP, **kw})]


CASES = [
    ("a secret-looking key in the second user", "users, entry number 2: a key that looks like a password or a secret value",
     [S, 'users=[{"username":"a"},{"username":"b","password":"x"}]']),
    ("a secret-looking key in realm.attributes", "realm.attributes: a key that looks like a password or a secret value",
     [S, 'realm.attributes={"apiToken":"x"}']),
    ("smtp auth without userKey", "realm.smtp.credentialsSecret.userKey is required when realm.smtp.auth is",
     smtp(credentialsSecret={"name": "smtp-credentials", "userKey": ""})),
    ("smtp token login without clientSecretKey", "realm.smtp.credentialsSecret.clientSecretKey is required when realm.smtp.authType is token",
     smtp(authType="token", token={"url": "https://t.example.invalid", "clientId": "c", "scope": "s"}, credentialsSecret={"name": "smtp-credentials", "userKey": "u", "clientSecretKey": ""})),
    ("smtp basic login without passwordKey", "realm.smtp.credentialsSecret.passwordKey is required when realm.smtp.authType is basic",
     smtp(authType="basic", credentialsSecret={"name": "smtp-credentials", "userKey": "u", "passwordKey": ""})),
    ("a realm name that renders no object name", "realm.name renders no object name", ["--set", "realm.name=---"]),
    ("a realm name too long for an object name", "realm.name renders an object name that is not a valid Kubernetes name",
     ["--set", "realm.name=" + "r" * 70]),
    ("a second group whose name is too long", "groups, entry number 2: the name renders an object name that is not a valid Kubernetes name",
     [S, 'groups=[{"name":"team-a"},{"name":"' + "g" * 70 + '"}]']),
    ("two downstreams with one name", "downstreams, entry number 2: the name is declared twice",
     [S, 'downstreams=[{"name":"a","baseUrl":"https://a.example.invalid","realm":"x","oidc":{"clientId":"c1","redirectUris":["https://a.example.invalid/cb"],"secret":{"name":"s1"}}},'
         '{"name":"a","baseUrl":"https://a.example.invalid","realm":"x","oidc":{"clientId":"c2","redirectUris":["https://a.example.invalid/cb"],"secret":{"name":"s2"}}}]']),
]
for what, want, args in CASES:
    rc, _, err = lib.render_raw(args, skip_schema=True)
    if rc == 0:
        errors.append(f"{what}: rendered, expected a refusal")
    elif want not in err:
        errors.append(f"{what}: refused, but the message lacks {want!r}: {err.strip()[:300]}")

if errors:
    print("\n".join("::error::" + e for e in errors))
    sys.exit(1)
print(f"check-refusals: {len(CASES)} refusals name their key (and their entry number)")

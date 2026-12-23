#!/usr/bin/env python3
"""CI gate for what the chart renders, on examples/values.yaml (two downstreams: OIDC+SAML, OIDC only).

MEMBERSHIP each (user, group) is one KeycloakUserGroupMembership, never KeycloakUser.spec.groups.
KINDS      the rendered kinds are exactly the set the chart documents, and with the defaults (no downstream) only the realm,
           its Configurations and nothing that needs External Secrets Operator.
NAMES      every object name is a valid DNS-1123 label of at most 63 characters, unique per kind.
REFERENCES every reference resolves inside the render: configurationRef -> a Configuration of the kind, clientSecretRef -> a Secret
           an ExternalSecret writes (or, with generate: false, the named existing Secret), every ExternalSecret -> its Password
           generator, every user group -> a rendered KeycloakGroup, every CR's realm -> the realm.
NO SECRETS no rendered object carries a credential: no KeycloakUser.credentials, no Secret object, no secret value.
PROTOCOL   the OIDC client is confidential with the four mappers (groups, email, given_name, family_name); the SAML client mirrors the
           attributes the KOG demo proved (server signature, POST binding, authnstatement, RSA_SHA256) and its four mappers.
REFUSALS   each input the chart must refuse fails the render naming its key; each is paired with the valid sibling that renders
           (the negative control), and the detector first proves it can fail (self-test).
Usage: hack/check-render.py   (from the repo root; needs helm and pyyaml)
"""
import json
import re
import sys

import yaml

import lib

errors = []


def err(msg):
    errors.append(msg)
    print(f"::error::{msg}")


KIND_ORDER = {
    "KeycloakRealm", "KeycloakGroup", "KeycloakUser", "KeycloakClient",
    "KeycloakRealmConfiguration", "KeycloakGroupConfiguration", "KeycloakUserConfiguration", "KeycloakClientConfiguration",
    "Password", "ExternalSecret", "KeycloakUserGroupMembership", "KeycloakUserGroupMembershipConfiguration",
}
DNS = re.compile(r"^[a-z0-9]([-a-z0-9]*[a-z0-9])?$")


def by_kind(docs):
    out = {}
    for d in docs:
        out.setdefault(d["kind"], []).append(d)
    return out


def problems(docs):
    """Every defect of one render, as strings."""
    out = []
    k = by_kind(docs)
    extra = set(k) - KIND_ORDER
    if extra:
        out.append(f"undocumented kinds rendered: {sorted(extra)}")
    seen = {}
    for d in docs:
        n = d["metadata"]["name"]
        if len(n) > 63 or not DNS.match(n):
            out.append(f"{d['kind']}/{n}: not a valid object name")
        if (d["kind"], n) in seen:
            out.append(f"{d['kind']}/{n}: rendered twice")
        seen[(d["kind"], n)] = True
        if d["kind"] == "Secret":
            out.append("a Secret object is rendered: values would be in the render")
    realm = k.get("KeycloakRealm", [])
    if len(realm) != 1:
        return out + [f"{len(realm)} KeycloakRealm rendered, want exactly 1"]
    rname = realm[0]["spec"]["realm"]
    confs = {(d["kind"], d["metadata"]["name"]) for d in docs if d["kind"].endswith("Configuration")}
    es = {d["spec"]["target"]["name"]: d for d in k.get("ExternalSecret", [])}
    gens = {d["metadata"]["name"] for d in k.get("Password", [])}
    for d in docs:
        if not d["kind"].startswith("Keycloak") or d["kind"].endswith("Configuration"):
            continue
        s = d["spec"]
        if s.get("realm") != rname:
            out.append(f"{d['kind']}/{d['metadata']['name']}: realm {s.get('realm')!r}, want {rname!r}")
        ref = s.get("configurationRef", {})
        if (d["kind"] + "Configuration", ref.get("name")) not in confs:
            out.append(f"{d['kind']}/{d['metadata']['name']}: configurationRef {ref} resolves to no rendered Configuration")
        if d["metadata"].get("annotations", {}).get("krateo.io/deletion-policy") not in ("orphan", "delete"):
            out.append(f"{d['kind']}/{d['metadata']['name']}: no krateo.io/deletion-policy")
    for e in es.values():
        g = e["spec"]["dataFrom"][0]["sourceRef"]["generatorRef"]["name"]
        if g not in gens:
            out.append(f"ExternalSecret/{e['metadata']['name']}: generator {g} is not rendered")
        if e["spec"]["refreshInterval"] not in ("0",) and not re.match(r"^[1-9][0-9]*[smh]$", e["spec"]["refreshInterval"]):
            out.append(f"ExternalSecret/{e['metadata']['name']}: bad refreshInterval")
    groups = {g["spec"]["name"] for g in k.get("KeycloakGroup", [])}
    usernames = {u["spec"]["username"] for u in k.get("KeycloakUser", [])}
    for u in k.get("KeycloakUser", []):
        if "credentials" in u["spec"]:
            out.append(f"KeycloakUser/{u['metadata']['name']}: renders credentials")
        if "groups" in u["spec"]:
            out.append(f"KeycloakUser/{u['metadata']['name']}: renders spec.groups (create-only, races the group): use KeycloakUserGroupMembership")
    pairs = set()
    for m in k.get("KeycloakUserGroupMembership", []):
        s = m["spec"]
        n = m["metadata"]["name"]
        if s["username"] not in usernames:
            out.append(f"KeycloakUserGroupMembership/{n}: user {s['username']} is not a rendered KeycloakUser")
        if not s["group"].startswith("/") or s["group"][1:] not in groups:
            out.append(f"KeycloakUserGroupMembership/{n}: group {s['group']} is not a rendered KeycloakGroup")
        if (s["username"], s["group"]) in pairs:
            out.append(f"KeycloakUserGroupMembership/{n}: membership repeated")
        pairs.add((s["username"], s["group"]))
    ids = set()
    for c in k.get("KeycloakClient", []):
        s = c["spec"]
        n = c["metadata"]["name"]
        if s["clientId"] in ids:
            out.append(f"KeycloakClient/{n}: clientId {s['clientId']} repeated")
        ids.add(s["clientId"])
        names = [m["name"] for m in s["protocolMappers"]]
        if s["protocol"] == "openid-connect":
            if s.get("publicClient") is not False or s.get("clientAuthenticatorType") != "client-secret":
                out.append(f"KeycloakClient/{n}: the OIDC broker client must be confidential")
            if names != ["groups", "email", "given-name", "family-name"]:
                out.append(f"KeycloakClient/{n}: OIDC mappers {names}")
            ref = s.get("clientSecretRef")
            if not ref:
                out.append(f"KeycloakClient/{n}: no clientSecretRef")
            elif ref["name"] in es:
                if ref["key"] not in es[ref["name"]]["spec"]["target"]["template"]["data"]:
                    out.append(f"KeycloakClient/{n}: clientSecretRef.key {ref['key']!r} is not a key its ExternalSecret writes")
                if es[ref["name"]]["spec"]["target"].get("creationPolicy") != "Owner":
                    out.append(f"KeycloakClient/{n}: the generated Secret is not owned by its ExternalSecret")
                for o in (es[ref["name"]], next((g for g in k["Password"] if g["metadata"]["name"] == es[ref["name"]]["spec"]["dataFrom"][0]["sourceRef"]["generatorRef"]["name"]), None)):
                    if o is None or o["metadata"].get("annotations", {}).get("helm.sh/resource-policy") != "keep":
                        out.append(f"KeycloakClient/{n}: the generated secret's objects must carry helm.sh/resource-policy: keep")
        else:
            a = s["attributes"]
            want = {"saml.server.signature": "true", "saml.force.post.binding": "true", "saml.authnstatement": "true", "saml.signature.algorithm": "RSA_SHA256"}
            for key, val in want.items():
                if a.get(key) != val:
                    out.append(f"KeycloakClient/{n}: SAML attribute {key} is {a.get(key)!r}, want {val!r}")
            if a.get("saml_assertion_consumer_url_post") not in s["redirectUris"]:
                out.append(f"KeycloakClient/{n}: the ACS URL is not among the redirect URIs")
            if names != ["groups", "email", "firstName", "lastName"]:
                out.append(f"KeycloakClient/{n}: SAML mappers {names}")
    return out


# --- the example, and the self-test of the detector
docs = lib.render()
kinds = by_kind(docs)
for e in problems(docs):
    err(e)
want = {"KeycloakRealm": 1, "KeycloakGroup": 2, "KeycloakUser": 2, "KeycloakUserGroupMembership": 2, "KeycloakUserGroupMembershipConfiguration": 1, "KeycloakClient": 3, "ExternalSecret": 2, "Password": 2,
        "KeycloakRealmConfiguration": 1, "KeycloakGroupConfiguration": 1, "KeycloakUserConfiguration": 1, "KeycloakClientConfiguration": 1}
if {k: len(v) for k, v in kinds.items()} != want:
    err(f"the example renders {({k: len(v) for k, v in kinds.items()})}, want {want}")
mut = json.loads(json.dumps(docs))
next(d for d in mut if d["kind"] == "KeycloakClient" and d["spec"]["protocol"] == "openid-connect")["spec"]["clientSecretRef"]["key"] = "nope"
if not problems(mut):
    err("self-test: a clientSecretRef.key no ExternalSecret writes was NOT detected")
mut = json.loads(json.dumps(docs))
next(d for d in mut if d["kind"] == "KeycloakUserGroupMembership")["spec"]["group"] = "/undeclared"
if not problems(mut):
    err("self-test: a membership of a group that is not rendered was NOT detected")
mut = json.loads(json.dumps(docs))
next(d for d in mut if d["kind"] == "KeycloakUser")["spec"]["groups"] = ["/team-a"]
if not problems(mut):
    err("self-test: KeycloakUser.spec.groups was NOT detected")
mut = json.loads(json.dumps(docs))
next(d for d in mut if d["kind"] == "KeycloakUser")["spec"]["credentials"] = [{"type": "password"}]
if not problems(mut):
    err("self-test: a rendered credential was NOT detected")

# the same Secret name and key on both sides of the pairing: the downstream realm chart's identityProviders[].clientSecretRef reads
# exactly spec.clientSecretRef of each OIDC client (documented in the README)
oidc = [d for d in kinds["KeycloakClient"] if d["spec"]["protocol"] == "openid-connect"]
if sorted((d["spec"]["clientSecretRef"]["name"], d["spec"]["clientSecretRef"]["key"]) for d in oidc) != [("portal-oidc-broker", "clientSecret"), ("tools-oidc-broker", "clientSecret")]:
    err("the OIDC clients' secret references are not <name, key> as the example sets / defaults them")

# --- the defaults render the realm only
d0 = lib.render(values=())
if {d["kind"] for d in d0} != {"KeycloakRealm", "KeycloakRealmConfiguration", "KeycloakGroupConfiguration", "KeycloakUserConfiguration", "KeycloakClientConfiguration"}:
    err(f"the defaults render {sorted({d['kind'] for d in d0})}: only the realm and the Configurations are expected")
for e in problems(d0):
    err("defaults: " + e)

# --- generate: false renders the reference only
d1 = lib.render(["--set-json", 'downstreams[0].oidc.secret={"name":"existing","generate":false,"key":"k"}'])
if any(d["kind"] in ("ExternalSecret", "Password") and d["metadata"]["name"].startswith("idp-portal") for d in d1):
    err("generate: false still renders an ExternalSecret or Password for the downstream")
c = next(d for d in d1 if d["kind"] == "KeycloakClient" and d["metadata"]["name"] == "idp-portal-oidc")
if c["spec"]["clientSecretRef"] != {"name": "existing", "key": "k"}:
    err(f"generate: false: clientSecretRef is {c['spec']['clientSecretRef']}")
for e in problems(d1):
    if "idp-portal" not in e and "existing" not in e:
        err("generate false: " + e)

# --- the rotation opt-in
d2 = lib.render(["--set", "downstreams[0].oidc.secret.refreshInterval=8760h", "--set", "downstreams[0].oidc.secret.length=32"])
e = next(d for d in d2 if d["kind"] == "ExternalSecret" and d["metadata"]["name"] == "idp-portal-oidc-secret")
p = next(d for d in d2 if d["kind"] == "Password" and d["metadata"]["name"] == "idp-portal-oidc-secret")
if e["spec"]["refreshInterval"] != "8760h" or p["spec"]["length"] != 32:
    err("refreshInterval / length not rendered")
if next(d for d in docs if d["kind"] == "ExternalSecret")["spec"]["refreshInterval"] != "0":
    err("the default refreshInterval is not \"0\" (generate once)")

# --- explicit endpoints, SLO and nameIdFormat
d3 = lib.render(["--set-json", 'downstreams[0].saml={"entityId":"urn:example:sp","acsUrl":"https://x.example.invalid/acs","sloUrl":"https://x.example.invalid/slo","nameIdFormat":"email","groupsAttribute":"teams"}',
                 "--set", "groupsFullPath=true"])
s = next(d for d in d3 if d["kind"] == "KeycloakClient" and d["spec"]["protocol"] == "saml")["spec"]
a = s["attributes"]
if s["clientId"] != "urn:example:sp" or a["saml_assertion_consumer_url_post"] != "https://x.example.invalid/acs" or a["saml_single_logout_service_url_post"] != "https://x.example.invalid/slo" \
        or a["saml_name_id_format"] != "email" or s["protocolMappers"][0]["config"]["attribute.name"] != "teams" or s["protocolMappers"][0]["config"]["full.path"] != "true":
    err(f"explicit SAML values not rendered: {s['clientId']} {a}")
if "saml_single_logout_service_url_post" in next(d for d in docs if d["kind"] == "KeycloakClient" and d["spec"]["protocol"] == "saml")["spec"]["attributes"]:
    err("the SLO URL is rendered although not set")

# --- mail and the first password: nothing by default, and the fields the KOG's KeycloakRealm takes when set
SM = {"enabled": True, "host": "smtp.example.invalid", "port": "2525", "from": "idp@example.invalid", "fromDisplayName": "Example IdP", "replyTo": "help@example.invalid",
      "credentialsSecret": {"name": "idp-smtp", "passwordKey": "pw", "userKey": "usr"}}
realm0 = next(d for d in d0 if d["kind"] == "KeycloakRealm")["spec"]
if {"smtpServer", "smtpCredentialsRef", "resetPasswordAllowed"} & set(realm0):
    err(f"the defaults render mail or resetPasswordAllowed: {sorted({'smtpServer', 'smtpCredentialsRef', 'resetPasswordAllowed'} & set(realm0))}")
rm = next(d for d in lib.render(["--set-json", "realm.resetPasswordAllowed=true", "--set-json", "realm.smtp=" + json.dumps(SM)]) if d["kind"] == "KeycloakRealm")["spec"]
if rm.get("resetPasswordAllowed") is not True:
    err(f"control: resetPasswordAllowed true is not rendered: {rm.get('resetPasswordAllowed')!r}")
if rm.get("smtpServer") != {"host": "smtp.example.invalid", "port": "2525", "from": "idp@example.invalid", "fromDisplayName": "Example IdP", "replyTo": "help@example.invalid",
                            "auth": "true", "starttls": "true", "ssl": "false", "authType": "basic"}:
    err(f"smtpServer is {rm.get('smtpServer')}")
if rm.get("smtpCredentialsRef") != {"name": "idp-smtp", "userKey": "usr", "passwordKey": "pw"}:
    err(f"smtpCredentialsRef is {rm.get('smtpCredentialsRef')} (the keys passwordKey and userKey are names of keys, not credentials, and must be accepted)")
if next(d for d in lib.render(["--set-json", "realm.resetPasswordAllowed=false"]) if d["kind"] == "KeycloakRealm")["spec"].get("resetPasswordAllowed") is not False:
    err("control: resetPasswordAllowed false is not rendered as a declaration")
rm = next(d for d in lib.render(["--set-json", "realm.smtp=" + json.dumps(dict(SM, auth="false", starttls="false"))]) if d["kind"] == "KeycloakRealm")["spec"]
if "smtpCredentialsRef" in rm or "authType" in rm["smtpServer"]:
    err("smtp auth false renders credentials or an authType")
tok = dict(SM, authType="token", token={"url": "https://t.example.invalid/token", "clientId": "c", "scope": "s"}, credentialsSecret={"name": "idp-smtp", "userKey": "usr", "clientSecretKey": "cs"})
rm = next(d for d in lib.render(["--set-json", "realm.smtp=" + json.dumps(tok)]) if d["kind"] == "KeycloakRealm")["spec"]
if rm["smtpServer"].get("authTokenScope") != "s" or rm["smtpCredentialsRef"] != {"name": "idp-smtp", "userKey": "usr", "clientSecretKey": "cs"}:
    err(f"token login renders {rm['smtpServer']} {rm['smtpCredentialsRef']}")

# --- refusals: (what, args, error text it must contain). The valid sibling of each is the example render above.
S = "--set-json"
R = [
    ("a user group that is not declared", [S, 'users[0].groups=["/team-z"]'], "not a group declared"),
    ("a username declared twice (case-insensitive)", [S, 'users=[{"username":"Ada"},{"username":"ada"}]'], "declared twice"),
    ("a group listed twice for a user", [S, 'users[0].groups=["/team-a","/team-a"]'], "listed twice"),
    ("a group declared twice", [S, 'groups=[{"name":"team-a"},{"name":"team-a"}]'], "declared twice"),
    ("two groups with one object name", [S, 'groups=[{"name":"A b"},{"name":"a-b"}]'], "already renders"),
    ("a user name longer than 63", [S, 'users=[{"username":"' + "a" * 70 + '"}]'], "not a valid Kubernetes name"),
    ("a realm name that makes names longer than 63", [S, 'realm={"name":"' + "r" * 45 + '"}'], "not a valid Kubernetes name"),
    ("two users with one object name", [S, 'users=[{"username":"a.b"},{"username":"a-b"}]'], "same object name"),
    ("a downstream declared twice", [S, 'downstreams=[{"name":"x","baseUrl":"https://a.example.invalid","realm":"x","oidc":{}},{"name":"x","baseUrl":"https://a.example.invalid","realm":"x","oidc":{}}]'], "declared twice"),
    ("a downstream with no client", [S, 'downstreams=[{"name":"x","baseUrl":"https://a.example.invalid","realm":"x"}]'], "renders no client"),
    ("a downstream whose clients are all disabled", [S, 'downstreams=[{"name":"x","baseUrl":"https://a.example.invalid","realm":"x","oidc":{"enabled":false}}]'], "renders no client"),
    ("an OIDC client with no way to derive its redirect URI", [S, 'downstreams=[{"name":"x","oidc":{}}]'], "oidc.redirectUris"),
    ("a SAML client with no way to derive its entity id", [S, 'downstreams=[{"name":"x","saml":{"acsUrl":"https://a.example.invalid/acs"}}]'], "saml.entityId"),
    ("a SAML client with no way to derive its ACS URL", [S, 'downstreams=[{"name":"x","saml":{"entityId":"urn:x"}}]'], "saml.acsUrl"),
    ("an existing Secret (generate: false) without a name", [S, 'downstreams[0].oidc.secret={"generate":false}'], "secret.name is required"),
    ("one generated Secret name for two clients", [S, 'downstreams[1].oidc.secret={"name":"portal-oidc-broker"}'], "generated for two clients"),
    ("one client id for two clients", [S, 'downstreams[1].oidc.clientId="portal"'], "already used"),
    ("one alias for the oidc and saml blocks", [S, 'downstreams[0].saml={"alias":"idp-oidc"}'], "same alias"),
    ("a password key in a user (detector, schema skipped)", [S, 'users[0].password="x"'], "looks like a password"),
    ("a credentials key in a user (detector, schema skipped)", [S, 'users[0].credentials=[{"type":"password"}]'], "looks like a password"),
    ("a secret-looking realm attribute", [S, 'realm.attributes={"adminPassword":"x"}'], "looks like a password"),
    ("a nested token key in a realm attribute (detector, schema skipped)", [S, 'realm.attributes={"a":{"apiToken":"x"}}'], "looks like a password"),
    ("a reset link nobody would receive (resetPasswordAllowed without smtp)", [S, 'realm.smtp.enabled=false'], "realm.smtp.enabled is false"),
    ("smtp enabled without host and from", [S, 'realm.smtp={"enabled":true}'], "realm.smtp.host and realm.smtp.from"),
    ("smtp enabled without from", [S, 'realm.smtp={"enabled":true,"host":"smtp.example.invalid"}'], "realm.smtp.host and realm.smtp.from"),
    ("smtp token login without url", [S, 'realm.smtp={"enabled":true,"host":"h","from":"a@example.invalid","authType":"token","token":{"clientId":"c","scope":"s"}}'], "realm.smtp.token.url"),
    ("smtp token login without scope", [S, 'realm.smtp={"enabled":true,"host":"h","from":"a@example.invalid","authType":"token","token":{"url":"https://t.example.invalid","clientId":"c"}}'], "realm.smtp.token.url"),
    ("smtp token login with auth false", [S, 'realm.smtp={"enabled":true,"host":"h","from":"a@example.invalid","auth":"false","authType":"token","token":{"url":"https://t.example.invalid","clientId":"c","scope":"s"}}'], "needs realm.smtp.auth"),
    ("smtp auth true with an empty Secret name (detector, schema skipped)", [S, 'realm.smtp={"enabled":true,"host":"h","from":"a@example.invalid","credentialsSecret":{"name":""}}'], "credentialsSecret.name is required"),
]
for what, args, want_msg in R:
    skip = "detector" in what or "empty Secret name" in what
    if not lib.refused(args, want=want_msg, skip_schema=skip):
        rc, _, e_ = lib.render_raw(args, skip_schema=skip)
        err(f"refusal: {what}: the render {'did not fail' if rc == 0 else 'failed with another message: ' + e_.strip()[:200]} (wanted {want_msg!r})")
# the schema alone refuses the same keys without the skip, and unknown keys anywhere
for what, args in [("a password key in a user", [S, 'users[0].password="x"']), ("an unknown top-level key", [S, 'bogus=1']),
                   ("an unknown key in a downstream", [S, 'downstreams[0].bogus=1']), ("a user group that is not a path", [S, 'users[0].groups=["team-a"]']),
                   ("a baseUrl with a trailing slash", [S, 'downstreams[0].baseUrl="https://a.example.invalid/"']), ("a bad nameIdFormat", [S, 'downstreams[0].saml.nameIdFormat="x"']),
                   ("a credential value in realm.smtp", [S, 'realm.smtp.password="x"']), ("a non-numeric smtp port", [S, 'realm.smtp.port="abc"']),
                   ("an unknown smtp authType", [S, 'realm.smtp.authType="x"']), ("an empty smtp Secret name", [S, 'realm.smtp.credentialsSecret.name=""'])]:
    if not lib.refused(args):
        err(f"schema: {what} was not refused")
# controls: the refused shapes become valid when corrected
for what, args in [("a declared user group", [S, 'users[0].groups=["/team-b"]']), ("a distinct secret name", [S, 'downstreams[1].oidc.secret={"name":"other"}']),
                   ("a distinct alias", [S, 'downstreams[0].saml={"alias":"idp-saml-2"}']), ("a non-secret realm attribute", [S, 'realm.attributes={"frontendUrl":"https://idp.example.invalid"}']),
                   ("an existing Secret with a name", [S, 'downstreams[0].oidc.secret={"generate":false,"name":"x"}'])]:
    rc, _, e_ = lib.render_raw(args)
    if rc != 0:
        err(f"control: {what} should render: {e_.strip()[:200]}")

print(f"check-render: {len(R)} refusals, {len(errors)} errors")
sys.exit(1 if errors else 0)

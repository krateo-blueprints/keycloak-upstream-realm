# keycloak-upstream-realm

A Helm chart that declares, with **keycloak-config-kog (KOG) custom resources only**, a Keycloak realm that acts as an
**upstream identity provider** for one or more named **downstream realms** (in the same Keycloak or in another one):

- the realm, its groups, and its users, **without any credential** (an administrator sets the passwords);
- per downstream, one **OIDC confidential broker client** and/or one **SAML broker client**, with protocol mappers that carry
  the user's email, first name, last name and group membership.

The chart is general-purpose: nothing about any customer, cluster or person is built in, every name comes from values. It is the
upstream side of the pairing whose downstream side is the `identityProviders[]` of the
[krateo-keycloak-realm](https://github.com/krateo-blueprints/krateo-keycloak-realm) chart (0.19.0 and later), but it works with
any realm that brokers from an OIDC or SAML identity provider.

## What it renders

| Kind | One per | Needs |
| --- | --- | --- |
| `KeycloakRealm` | the release | KOG |
| `KeycloakGroup` | `groups[]` entry | KOG |
| `KeycloakUser` | `users[]` entry | KOG |
| `KeycloakUserGroupMembership` | each (user, group) of `users[].groups` | KOG >= 0.23.0, Snowplow and authn |
| `KeycloakClient` | enabled `downstreams[].oidc` and `downstreams[].saml` block | KOG |
| `KeycloakRealmConfiguration`, `KeycloakGroupConfiguration`, `KeycloakUserConfiguration`, `KeycloakClientConfiguration` (and `KeycloakUserGroupMembershipConfiguration` when a user has groups) | the release (when `configuration.create`) | KOG |
| `Password` (generator) and `ExternalSecret` | OIDC client with `secret.generate` | External Secrets Operator |

## Requirements

- keycloak-config-kog >= 0.23.0 (it requires oasgen-provider >= 1.11.0; the membership kind is delegated, so Snowplow >= 1.12.66 and
  authn must be wired into the KOG as its docs describe), installed and authenticated against the target Keycloak,
  in the namespace this chart is installed into. These are the chart's `krateo.io/requires-*` annotations; CI renders the chart
  against the KOG's own schemas of 0.23.0 and of the release it is tested with (0.26.0), and refuses a field the KOG would prune.
- External Secrets Operator, only for a generated OIDC client secret (keycloak-config-kog needs it anyway to keep its admin token
  fresh).

```sh
helm install idp oci://ghcr.io/krateo-blueprints/charts/keycloak-upstream-realm --version <version> -n <namespace> -f values.yaml
```

## A minimal values file

```yaml
realm:
  name: idp
groups:
  - name: team-a
  - name: team-b
users:
  - username: ada
    email: ada@example.invalid
    firstName: Ada
    lastName: Example
    groups:
      - /team-a
downstreams:
  - name: portal
    baseUrl: https://keycloak.example.invalid   # the downstream Keycloak
    realm: portal                               # the downstream realm
    oidc: {}                                    # an OIDC broker client with a generated secret
    saml: {}                                    # and a SAML broker client
```

[examples/values.yaml](examples/values.yaml) is a fuller one (two downstreams, explicit endpoints).

## The downstream side

The downstream realm declares one identity provider per protocol. This is a copyable `identityProviders[]` for the
[krateo-keycloak-realm](https://github.com/krateo-blueprints/krateo-keycloak-realm) chart, built from the same values as the upstream
example above (`downstreams[]` with `baseUrl: https://keycloak.example.invalid`, `realm: portal`, `oidc: {}`, `saml: {}`, and
`realm.name: idp` served at `https://idp.example.invalid`). The upstream realm must be reachable by the downstream Keycloak at that URL.

```yaml
identityProviders:
  - alias: idp-oidc                  # = downstreams[].oidc.alias (default <realm.name>-oidc)
    providerId: oidc
    trustEmail: true
    syncMode: FORCE
    clientSecretRef:
      name: portal-oidc-broker       # = downstreams[].oidc.secret.name (default <downstream name>-oidc-broker), same namespace
      key: clientSecret              # = downstreams[].oidc.secret.key
    oidc:
      clientId: portal               # = downstreams[].oidc.clientId (default the downstream's name)
      clientAuthMethod: client_secret_post
      issuer: https://idp.example.invalid/realms/idp
      authorizationUrl: https://idp.example.invalid/realms/idp/protocol/openid-connect/auth
      tokenUrl: https://idp.example.invalid/realms/idp/protocol/openid-connect/token
      jwksUrl: https://idp.example.invalid/realms/idp/protocol/openid-connect/certs
      useJwksUrl: true
      validateSignature: true
      defaultScope: openid email profile
    mappers:
      - name: ancestor-tenants     # ONE mapper for the parent group: a regex over every upstream group that grants access
        type: oidc-advanced-group-idp-mapper
        syncMode: FORCE
        group: tenants
        regex: true
        claims:
          - key: groups              # = downstreams[].oidc.groupsClaim
            value: "^(team-a|team-b)$"
      - name: team-a-to-group        # one mapper per team for its subgroup
        type: oidc-advanced-group-idp-mapper
        syncMode: FORCE
        group: /tenants/test
        claims:
          - key: groups
            value: team-a            # the upstream group (a full path when groupsFullPath is true)
  - alias: idp-saml                  # = downstreams[].saml.alias (default <realm.name>-saml)
    providerId: saml
    trustEmail: true
    syncMode: FORCE
    saml:
      entityId: https://keycloak.example.invalid/realms/portal   # = downstreams[].saml.entityId (default <baseUrl>/realms/<realm>)
      idpEntityId: https://idp.example.invalid/realms/idp
      singleSignOnServiceUrl: https://idp.example.invalid/realms/idp/protocol/saml
      validateSignature: true        # with the descriptor URL below, no certificate is pinned
      postBindingAuthnRequest: true
      postBindingResponse: true
      principalType: SUBJECT
    config:                          # Keycloak reads the upstream realm's signing keys from its descriptor at the first sign-in
      useMetadataDescriptorUrl: "true"
      metadataDescriptorUrl: https://idp.example.invalid/realms/idp/protocol/saml/descriptor
    mappers:
      - name: ancestor-tenants     # ONE mapper for the parent group: a regex over every upstream group that grants access
        type: saml-advanced-group-idp-mapper
        syncMode: FORCE
        group: tenants
        regex: true
        attributes:
          - key: groups              # = downstreams[].saml.groupsAttribute
            value: "^(team-a|team-b)$"
      - name: team-a-to-group        # one mapper per team for its subgroup
        type: saml-advanced-group-idp-mapper
        syncMode: FORCE
        group: /tenants/test
        attributes:
          - key: groups
            value: team-a
      - name: import-email           # first and last name: the same with attribute and user.attribute firstName / lastName
        type: saml-user-attribute-idp-mapper
        syncMode: INHERIT
        config:
          attribute.name: email
          user.attribute: email
```

### Parent and subgroup membership: one regex mapper for the parent

Consumers that match group strings exactly (Kubernetes RBAC `Group` subjects, a portal's allow and deny lists) need a federated
user to be an explicit member of both the parent (`/tenants`) and the team's subgroup (`/tenants/test`): the claim is then
`["/tenants","/tenants/test"]`. A user whose upstream groups map to nothing is in neither, so the claim is `[]` and a portal that
requires `/tenants` refuses them (fail closed). The parent is granted by a single mapper per provider whose `regex: true` value
lists every granting upstream group, rather than one `/tenants` mapper per team. With `syncMode: FORCE` each mapper naming a group
also removes the user from it when its own claim does not match, so the mapper set must give one verdict per group; Keycloak 26
guards against two mappers fighting (a mapper that has already joined the group in this sign-in stops later ones from leaving it),
but that guard is order-dependent bookkeeping, and one regex states the rule where a reader can see it. The regex matches the
whole value (`String.matches`; the `^...$` anchors are for the reader) and any one value of a multi-valued claim or attribute
is enough, so `team-a-ext` does not match `^(team-a|team-b)$`. Removing a user from the upstream group removes them from both
groups at their next sign-in. CI proves all of this on both protocols.

Three things must agree between the two charts: the client id (OIDC) or entity id (SAML), the broker endpoint
(`<baseUrl>/realms/<realm>/broker/<alias>/endpoint`, which this chart derives from `baseUrl`, `realm` and the alias), and, for
OIDC, the Secret name and key. `validateSignature: true` with `metadataDescriptorUrl` keeps the signature check on without pinning
a certificate; a descriptor URL of another realm makes the sign-in fail (CI proves it).

## The OIDC client secret: generated in the cluster, never seen

With `downstreams[].oidc.secret.generate` (the default) the chart renders an External Secrets Operator `Password` generator and an
`ExternalSecret` that writes **one** Secret (`downstreams[].oidc.secret.name`, key `downstreams[].oidc.secret.key`) in the release
namespace. This chart's `KeycloakClient` reads it (`clientSecretRef`) and the downstream realm chart's
`identityProviders[].clientSecretRef` reads the same Secret, so the two sides share a value nobody ever sees: it is in no values
file, no rendered object and no log.

- **Generated once.** `refreshInterval` is `"0"`: External Secrets Operator creates the Secret on first sync and never refreshes
  it. The generator and the ExternalSecret carry `helm.sh/resource-policy: keep`, so an uninstall does not drop them either.
  If the Secret itself is deleted, External Secrets Operator generates a *new* value; the two sides then differ until Keycloak is
  updated, so do not delete it.
- **Rotation is opt-in.** Set `downstreams[].oidc.secret.refreshInterval` to a duration (for example `8760h`) and External Secrets
  Operator regenerates the value on that interval. Be aware that the KOG pushes a client secret to Keycloak when it creates or
  updates the client, and an unchanged client spec does not trigger an update, so Keycloak and the Secret can diverge until the
  client is next updated. Rotate only with a procedure that also forces that update, and make the downstream's identity provider
  read the Secret again.
- **An existing Secret instead.** `downstreams[].oidc.secret.generate: false` renders no generator and no ExternalSecret, only the
  reference; `downstreams[].oidc.secret.name` is then required and the Secret must exist in the release namespace before the
  client is reconciled.

## Users and passwords

`users[]` renders `KeycloakUser` resources with username, email, first and last name, `enabled` and `groups`; **never a credential**.
The render fails on any key whose name looks like a password or a secret value (`password`, `secret`, `credential`, `token`, ...)
under `users` or `realm.attributes`, and the schema refuses unknown keys. Each user sets the first password through the realm's own
"Forgot password?" page (see [First password](#first-password)); an administrator can also set one in the admin console. `enabled` is a create-only field of the KOG's `KeycloakUser`. Group
membership is not a field of the user: each (user, group) is one `KeycloakUserGroupMembership`, which waits until both exist (a group
created after the user is joined once it appears), re-joins a membership removed by hand, and on delete removes only that membership.

Groups are top-level only (this chart renders no subgroups); a user's `groups` are full paths of declared groups, `/team-a`.

## First password

A user declared in `users[]` never has a credential in this chart. The user sets the first password without anybody else seeing it or
typing it, and without the admin console: the user opens the realm's own sign-in page, chooses "Forgot password?", enters the user
name or the email address (either is enough), and receives one mail whose link leads to a page for a new password. Needs
`realm.resetPasswordAllowed: true` and `realm.smtp` (a mail server the realm may send through), nothing else:

```yaml
realm:
  resetPasswordAllowed: true
  smtp:
    enabled: true
    host: smtp.example.invalid
    port: "587"
    from: idp@example.invalid
    credentialsSecret:
      name: idp-smtp           # an existing Secret in the release namespace with the keys username and password
```

- Every user of a realm needs a different email address: Keycloak finds the user by the address and refuses a duplicate. Addresses that differ after a plus sign (`person+a@example.invalid`, `person+b@example.invalid`) are different addresses to Keycloak: each user gets exactly their own mail and the accounts stay separate.
- The link in the mail points at the realm's own host: `realm.attributes.frontendUrl` when set, otherwise the address Keycloak is
  reached on. Set `frontendUrl` when the people who read the mail reach the realm under another name than the cluster's.
- A user name that does not exist gets the same page and no mail, so the page does not tell whether a user exists.
- The SMTP credentials are never values: `realm.smtp.credentialsSecret` names an existing Secret and its keys. With `auth: "false"`
  (a relay that takes no credentials) no Secret is read.
- The render fails when `resetPasswordAllowed` is `true` and `smtp.enabled` is not, when `smtp.enabled` lacks `host` or `from`, when
  `authType: token` lacks `token.url`, `token.clientId` or `token.scope`, and when `auth` is `"true"` and the Secret has no name.

## SAML client

The entity id (the client id) is the downstream's SP entity id (default `<baseUrl>/realms/<realm>`), the redirect and assertion
consumer URL is the downstream broker endpoint, and the attributes are the ones the KOG demo proved against Keycloak: signed
assertion envelope (`saml.server.signature`), POST binding, an AuthnStatement with a SessionIndex, `RSA_SHA256`, NameID
`username` (forced). The single logout URL is optional.

## Deleting

`deletionPolicy: orphan` (default) leaves the Keycloak objects in place when a resource is removed, so a mistaken uninstall cannot
delete the realm and its users; it also means that removing a user from `users[]` does not remove it from Keycloak. Set
`deletionPolicy: delete` to remove a user, a downstream or the whole realm by removing it from values or uninstalling. The four
Configurations are kept on uninstall (the resources' finalizers authenticate through them).

Memberships are the exception: they grant access, so a `KeycloakUserGroupMembership` always deletes, whatever `deletionPolicy` says. Removing a
group from a user's `groups` revokes it in Keycloak (the user and the group stay); this fails closed. This changed after 0.1.0: in 0.1.0 a membership
followed `deletionPolicy`, so under the default `orphan` a group removed from values stayed in Keycloak. The e2e proves the new rule on the default policy.

## Values

Every key. Defaults are in [values.yaml](helm/keycloak-upstream-realm/values.yaml); the schema is closed, so an unknown key is
refused.

| Key | Default | Meaning |
| --- | --- | --- |
| `global` | | Injected by Krateo's chart-inspector. |
| `resourceGroup` | `keycloak.ogen.krateo.io` | The API group the KOG generates its kinds in. |
| `deletionPolicy` | `orphan` | `orphan` or `delete`: what deleting a resource does in Keycloak (group memberships always delete). |
| `groupsFullPath` | `false` | Group claims and attributes carry the bare name (`false`) or the full path (`true`). |
| `configuration` | | How the KOG controllers authenticate. |
| `configuration.create` | `true` | Render the four Configurations; `false` uses existing ones under the same name. |
| `configuration.name` | `keycloak-admin` | Name of each `<Kind>Configuration`. |
| `configuration.tokenSecret` | | The KOG-managed bearer-token Secret. |
| `configuration.tokenSecret.name` | `keycloak-admin-token` | Its name, in the release namespace. |
| `configuration.tokenSecret.key` | `token` | The key holding the token. |
| `realm` | | The upstream realm. |
| `realm.name` | `upstream` | The realm's name; immutable; the prefix of every object name. |
| `realm.displayName` | `""` | Display name. |
| `realm.enabled` | `true` | Whether the realm is enabled. |
| `realm.attributes` | `{}` | Realm attributes (string to string), e.g. `frontendUrl`; never a secret. |
| `realm.resetPasswordAllowed` | `null` | `null` renders nothing (Keycloak keeps its value); `true` offers "Forgot password?" on the sign-in page and needs `realm.smtp.enabled`; `false` turns it off. |
| `realm.smtp` | | Outgoing mail; same keys and meaning as krateo-keycloak-realm's `realm.smtp`. |
| `realm.smtp.enabled` | `false` | Render the realm's mail server. |
| `realm.smtp.host` | `""` | SMTP host; required when enabled. |
| `realm.smtp.port` | `"587"` | SMTP port, as a string. |
| `realm.smtp.from` | `""` | Sender address; required when enabled. |
| `realm.smtp.fromDisplayName` | `""` | Sender display name. |
| `realm.smtp.replyTo` | `""` | Reply-to address. |
| `realm.smtp.auth` | `"true"` | `"true"` authenticates with the credentials Secret, `"false"` does not. |
| `realm.smtp.starttls` | `"true"` | `"true"` uses STARTTLS. |
| `realm.smtp.ssl` | `"false"` | `"true"` uses SSL/TLS from the start. |
| `realm.smtp.authType` | `basic` | `basic` (SMTP AUTH with a password) or `token` (XOAUTH2, Keycloak >= 26.2). |
| `realm.smtp.token` | | The OAuth2 client-credentials token of `authType: token`. |
| `realm.smtp.token.url` | `""` | The provider's token endpoint. |
| `realm.smtp.token.clientId` | `""` | The OAuth2 client id. |
| `realm.smtp.token.scope` | `""` | The OAuth2 scope; the provider defines it. |
| `realm.smtp.credentialsSecret` | | The existing Secret that holds the SMTP credentials; never values. |
| `realm.smtp.credentialsSecret.name` | `keycloak-smtp` | The Secret's name, in the release namespace. |
| `realm.smtp.credentialsSecret.userKey` | `username` | Key of the SMTP user. |
| `realm.smtp.credentialsSecret.passwordKey` | `password` | Key of the SMTP password (`basic`). |
| `realm.smtp.credentialsSecret.clientSecretKey` | `clientSecret` | Key of the OAuth2 client secret (`token`). |
| `groups` | `[]` | Top-level groups. |
| `groups[].name` | | Required; must not start with `/`. |
| `users` | `[]` | Users, never with a credential. |
| `users[].username` | | Required; unique, case-insensitive. |
| `users[].name` | | Optional object name; default `<realm>-<username>` folded to a valid name. |
| `users[].email` | | Email address. |
| `users[].firstName` | | First name. |
| `users[].lastName` | | Last name. |
| `users[].emailVerified` | | Whether the email is verified. |
| `users[].enabled` | `true` | Enabled when created (create-only). |
| `users[].groups` | | Full paths of declared groups; one membership object each. |
| `downstreams` | `[]` | The downstream realms. |
| `downstreams[].name` | | Required; lowercase DNS label, unique. |
| `downstreams[].baseUrl` | | The downstream Keycloak's base URL, no trailing slash; derives default endpoints. |
| `downstreams[].realm` | | The downstream realm's name; derives default endpoints. |
| `downstreams[].oidc` | | An OIDC confidential broker client (present = rendered). |
| `downstreams[].oidc.enabled` | `true` | `false` renders none. |
| `downstreams[].oidc.alias` | `<realm.name>-oidc` | The downstream identity provider's alias. |
| `downstreams[].oidc.clientId` | the downstream's name | The OIDC client id. |
| `downstreams[].oidc.redirectUris` | derived | Exact redirect URIs; default the downstream broker endpoint. |
| `downstreams[].oidc.backchannelLogoutUrl` | `""` | Optional back-channel logout endpoint of the downstream. |
| `downstreams[].oidc.groupsClaim` | `groups` | Token claim holding the groups. |
| `downstreams[].oidc.secret` | | The client secret. |
| `downstreams[].oidc.secret.name` | `<downstream>-oidc-broker` | The Secret's name; required when not generated. |
| `downstreams[].oidc.secret.key` | `clientSecret` | The key in the Secret. |
| `downstreams[].oidc.secret.generate` | `true` | Generate it in the cluster once, or reference an existing Secret. |
| `downstreams[].oidc.secret.length` | `48` | Generated length. |
| `downstreams[].oidc.secret.refreshInterval` | `"0"` | `"0"` generates once; a duration opts into rotation. |
| `downstreams[].saml` | | A SAML broker client (present = rendered). |
| `downstreams[].saml.enabled` | `true` | `false` renders none. |
| `downstreams[].saml.alias` | `<realm.name>-saml` | The downstream identity provider's alias. |
| `downstreams[].saml.entityId` | derived | The downstream SP entity id (client id); default `<baseUrl>/realms/<realm>`. |
| `downstreams[].saml.acsUrl` | derived | The downstream broker endpoint; default `<baseUrl>/realms/<realm>/broker/<alias>/endpoint`. |
| `downstreams[].saml.sloUrl` | `""` | Optional single logout service URL (POST). |
| `downstreams[].saml.nameIdFormat` | `username` | `username`, `email`, `persistent` or `transient`. |
| `downstreams[].saml.groupsAttribute` | `groups` | Assertion attribute holding the groups. |

## Refused at render

A user group that is not a declared group, a duplicate username, group or downstream, two objects with one name, a name that is not a
valid Kubernetes name (more than 63 characters, never truncated), a downstream with no client, an endpoint that cannot be derived
(`baseUrl` or `realm` missing and no explicit value), an existing Secret without a name, one generated Secret name for two clients,
one client id for two clients, one alias for the `oidc` and `saml` blocks of a downstream, and any key that looks like a password
or a secret value (the keys of `realm.smtp.credentialsSecret`, which name keys of a Secret, are not values and are accepted), a
`realm.smtp` that is enabled without host or sender, a token mail login without its URL, client id or scope, an authenticated mail login
without a Secret name, and `realm.resetPasswordAllowed: true` without `realm.smtp.enabled`.

## CI

`lint` runs the render gates (`hack/check-*.py`, each with a self-test and negative controls). `e2e-brokered-signin` installs this
chart and krateo-keycloak-realm on a kind cluster against Keycloak 26.6.3 and 26.8.3 with the published KOG, signs users in through
both protocols, and asserts the group mapping and the controls (see `hack/e2e/brokered-signin.sh`).

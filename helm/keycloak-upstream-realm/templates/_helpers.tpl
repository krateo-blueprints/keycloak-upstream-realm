{{- /*
The effective values: this chart's defaults (files/values.defaults.yaml, a copy of values.yaml that CI keeps equal) with the
supplied values merged over them. `helm upgrade --reuse-values` upgrades with the PREVIOUS release's values and does not apply the
new chart's defaults, so a key added since would be missing and fail with a nil pointer. Every template and helper reads values
through this. Explicit empty values (false, "", []) still win.
*/ -}}
{{- define "ur.values" -}}
{{- $defaults := .Files.Get "files/values.defaults.yaml" | fromYaml | default dict -}}
{{- toYaml (mergeOverwrite (deepCopy $defaults) (deepCopy .Values)) -}}
{{- end -}}

{{- define "ur.labels" -}}
app.kubernetes.io/name: keycloak-upstream-realm
app.kubernetes.io/instance: {{ .Release.Name }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
helm.sh/chart: {{ .Chart.Name }}-{{ .Chart.Version | replace "+" "_" }}
{{- end -}}

{{- define "ur.deletionPolicy" -}}
{{- $v := include "ur.values" . | fromYaml -}}
krateo.io/deletion-policy: {{ $v.deletionPolicy | quote }}
{{- end -}}

{{- /* A membership GRANTS access (the downstream mappers turn it into group membership), so removing it from values must revoke it
whatever deletionPolicy says: it always deletes, which fails closed. Only the memberships the chart declared are removed. */ -}}
{{- define "ur.membershipDeletionPolicy" -}}
krateo.io/deletion-policy: delete
{{- end -}}

{{- define "ur.configurationRef" -}}
{{- $v := include "ur.values" . | fromYaml -}}
configurationRef:
  name: {{ $v.configuration.name | quote }}
  namespace: {{ .Release.Namespace }}
{{- end -}}

{{- /* A Kubernetes object-name fragment from any text: lowercased, every run of characters outside [a-z0-9-] folded to "-",
leading and trailing "-" removed. */ -}}
{{- define "ur.slug" -}}
{{- regexReplaceAll "[^a-z0-9-]+" (lower (toString .)) "-" | trimAll "-" -}}
{{- end -}}

{{- /* An object name must be a DNS-1123 label of at most 63 characters. Never truncated: a truncation could make two names
equal, so a name that is too long fails the render. Renders "invalid" when the name is not valid and nothing otherwise; the caller
fails with its own sentence, which names the key and the entry. Args: name. */ -}}
{{- define "ur.invalidName" -}}
{{- if or (gt (len .name) 63) (not (regexMatch "^[a-z0-9]([-a-z0-9]*[a-z0-9])?$" .name)) -}}invalid{{- end -}}
{{- end -}}

{{- /* The object name of the membership of (user, group): a readable prefix (realm-user-group, folded, at most 54 characters), "-" and the
first 8 hex digits of sha256 over the RAW realm, username and group. Always hashed: the prefix alone cannot tell user "a-b" in group "c" from
user "a" in group "b-c". Valid DNS-1123 label of at most 63 characters. Input: dict realm, username, group. */ -}}
{{- define "ur.membershipName" -}}
{{- $hash := printf "%s\x00%s\x00%s" .realm .username .group | sha256sum | trunc 8 -}}
{{- $slug := regexReplaceAll "[^a-z0-9-]+" (printf "%s-%s-%s" .realm .username .group | lower) "-" -}}
{{- $prefix := regexReplaceAll "-+$" ($slug | trimPrefix "-" | trunc 54) "" -}}
{{- if $prefix -}}{{ $prefix }}-{{ $hash }}{{- else -}}{{ $hash }}{{- end -}}
{{- end -}}

{{- /* A key that looks like a password or a secret value, anywhere in a tree, fails the render. The upstream
realm's users carry no credential: an administrator sets passwords in Keycloak. Renders something when there is such a key and nothing
otherwise; the caller fails with its own sentence (the key is not named: it may itself be a secret). Args: value. */ -}}
{{- define "ur.hasSecretKey" -}}
{{- if kindIs "map" .value -}}
{{- range $k, $x := .value -}}
{{- if regexMatch "(?i)pass|pwd|secret|credential|token|api[-_.]?key|private[-_.]?key" (toString $k) -}}found{{- end -}}
{{- include "ur.hasSecretKey" (dict "value" $x) -}}
{{- end -}}
{{- else if kindIs "slice" .value -}}
{{- range $i, $x := .value -}}
{{- include "ur.hasSecretKey" (dict "value" $x) -}}
{{- end -}}
{{- end -}}
{{- end -}}

{{- /* <baseUrl>/realms/<realm>/broker/<alias>/endpoint, the downstream realm's broker endpoint. The caller checks that baseUrl and realm are set. Args: d (the downstream), alias. */ -}}
{{- define "ur.brokerEndpoint" -}}
{{- printf "%s/realms/%s/broker/%s/endpoint" .d.baseUrl .d.realm .alias -}}
{{- end -}}

{{- /* Every broker client this chart renders, resolved, as a JSON list: the one place the defaults live, read by clients.yaml
and by the checks. Each item: protocol (oidc|saml), obj (the KeycloakClient object name), downstream, clientId, redirectUris, and
for oidc secretName, secretKey, generate, length, refreshInterval, backchannelLogoutUrl, groupsClaim, for saml acsUrl, sloUrl,
nameIdFormat, groupsAttribute. */ -}}
{{- define "ur.clients" -}}
{{- $v := include "ur.values" . | fromYaml -}}
{{- $realmSlug := include "ur.slug" $v.realm.name -}}
{{- $out := list -}}
{{- $di := 0 -}}
{{- range $d := $v.downstreams -}}
{{- $di = add1 $di -}}
{{- $d = mergeOverwrite (dict "baseUrl" "" "realm" "") $d -}}
{{- if and (hasKey $d "oidc") (ne (toString (get $d.oidc "enabled")) "false") -}}
{{- $o := $d.oidc -}}
{{- $alias := $o.alias | default (printf "%s-oidc" (include "ur.slug" $v.realm.name)) -}}
{{- $sec := $o.secret | default dict -}}
{{- $gen := true -}}{{- if hasKey $sec "generate" -}}{{- $gen = $sec.generate -}}{{- end -}}
{{- if and (not $gen) (not $sec.name) -}}
{{- fail (printf "downstreams, entry number %d: oidc.secret.name is required when secret.generate is false: it names the existing Secret that holds the client secret" $di) -}}
{{- end -}}
{{- $redirects := $o.redirectUris -}}
{{- if not $redirects -}}
{{- if or (not $d.baseUrl) (not $d.realm) -}}
{{- fail (printf "downstreams, entry number %d: oidc.redirectUris is not given, and baseUrl and realm, which derive it, are not both set: set them, or set oidc.redirectUris explicitly" $di) -}}
{{- end -}}
{{- $redirects = list (include "ur.brokerEndpoint" (dict "d" $d "alias" $alias)) -}}
{{- end -}}
{{- $out = append $out (dict "protocol" "oidc" "obj" (printf "%s-%s-oidc" $realmSlug $d.name) "downstream" $d.name "alias" $alias
  "clientId" ($o.clientId | default $d.name) "redirectUris" $redirects
  "secretName" ($sec.name | default (printf "%s-oidc-broker" $d.name)) "secretKey" ($sec.key | default "clientSecret")
  "generate" $gen "length" ($sec.length | default 48) "refreshInterval" (toString ($sec.refreshInterval | default "0"))
  "backchannelLogoutUrl" ($o.backchannelLogoutUrl | default "") "groupsClaim" ($o.groupsClaim | default "groups")) -}}
{{- end -}}
{{- if and (hasKey $d "saml") (ne (toString (get $d.saml "enabled")) "false") -}}
{{- $s := $d.saml -}}
{{- $alias := $s.alias | default (printf "%s-saml" (include "ur.slug" $v.realm.name)) -}}
{{- if and (not $s.entityId) (or (not $d.baseUrl) (not $d.realm)) -}}
{{- fail (printf "downstreams, entry number %d: saml.entityId is not given, and baseUrl and realm, which derive it, are not both set: set them, or set saml.entityId explicitly" $di) -}}
{{- end -}}
{{- $acs := $s.acsUrl -}}
{{- if not $acs -}}
{{- if or (not $d.baseUrl) (not $d.realm) -}}
{{- fail (printf "downstreams, entry number %d: saml.acsUrl is not given, and baseUrl and realm, which derive it, are not both set: set them, or set saml.acsUrl explicitly" $di) -}}
{{- end -}}
{{- $acs = include "ur.brokerEndpoint" (dict "d" $d "alias" $alias) -}}
{{- end -}}
{{- $out = append $out (dict "protocol" "saml" "obj" (printf "%s-%s-saml" $realmSlug $d.name) "downstream" $d.name "alias" $alias
  "clientId" ($s.entityId | default (printf "%s/realms/%s" $d.baseUrl $d.realm)) "redirectUris" (list $acs) "acsUrl" $acs
  "sloUrl" ($s.sloUrl | default "") "nameIdFormat" ($s.nameIdFormat | default "username") "groupsAttribute" ($s.groupsAttribute | default "groups")) -}}
{{- end -}}
{{- end -}}
{{- toJson $out -}}
{{- end -}}

{{- /* The checks. Every one fails the render, naming the key: a skipped reference would leave a user without its group or a
downstream without its client and nothing would say so. */ -}}
{{- define "ur.check" -}}
{{- $v := include "ur.values" . | fromYaml -}}
{{- $us := 0 -}}
{{- range $v.users -}}
{{- $us = add1 $us -}}
{{- if include "ur.hasSecretKey" (dict "value" .) -}}
{{- fail (printf "users, entry number %d: a key that looks like a password or a secret value is refused (its name is left out, it may be a secret). This chart never carries a credential: an administrator sets each user's password in Keycloak" $us) -}}
{{- end -}}
{{- end -}}
{{- if include "ur.hasSecretKey" (dict "value" $v.users) -}}
{{- fail "users: a key that looks like a password or a secret value is refused (its name is left out, it may be a secret). This chart never carries a credential: an administrator sets each user's password in Keycloak" -}}
{{- end -}}
{{- if include "ur.hasSecretKey" (dict "value" ($v.realm.attributes | default dict)) -}}
{{- fail "realm.attributes: a key that looks like a password or a secret value is refused (its name is left out, it may be a secret). This chart never carries a credential: an administrator sets each user's password in Keycloak" -}}
{{- end -}}
{{- /* mail: nobody could receive a reset link without it, and a half-set mail block would only fail later in Keycloak */ -}}
{{- $sm := $v.realm.smtp -}}
{{- if $sm.enabled -}}
{{- if or (not $sm.host) (not $sm.from) -}}
{{- fail "realm.smtp.host and realm.smtp.from are required when realm.smtp.enabled" -}}
{{- end -}}
{{- if and (eq ($sm.auth | toString) "true") (not $sm.credentialsSecret.name) -}}
{{- fail "realm.smtp.credentialsSecret.name is required when realm.smtp.auth is \"true\": it names the existing Secret, in the release namespace, that holds the SMTP credentials (or set realm.smtp.auth to \"false\")" -}}
{{- end -}}
{{- if and (eq ($sm.auth | toString) "true") (not $sm.credentialsSecret.userKey) -}}
{{- fail "realm.smtp.credentialsSecret.userKey is required when realm.smtp.auth is \"true\"" -}}
{{- end -}}
{{- if eq $sm.authType "token" -}}
{{- if or (not $sm.token.url) (not $sm.token.clientId) (not $sm.token.scope) -}}
{{- fail "realm.smtp.token.url, .clientId and .scope are required when realm.smtp.authType is token (the scope is the provider's: there is no default)" -}}
{{- end -}}
{{- if ne ($sm.auth | toString) "true" -}}
{{- fail "realm.smtp.authType token needs realm.smtp.auth \"true\"" -}}
{{- end -}}
{{- if not $sm.credentialsSecret.clientSecretKey -}}
{{- fail "realm.smtp.credentialsSecret.clientSecretKey is required when realm.smtp.authType is token" -}}
{{- end -}}
{{- else if and (eq ($sm.auth | toString) "true") (not $sm.credentialsSecret.passwordKey) -}}
{{- fail "realm.smtp.credentialsSecret.passwordKey is required when realm.smtp.authType is basic and realm.smtp.auth is \"true\"" -}}
{{- end -}}
{{- end -}}
{{- if and (kindIs "bool" $v.realm.resetPasswordAllowed) $v.realm.resetPasswordAllowed (not $sm.enabled) -}}
{{- fail "realm.resetPasswordAllowed is true but realm.smtp.enabled is false: nobody would receive the reset link. Set realm.smtp (host, from, ...) and enabled: true, or leave resetPasswordAllowed unset" -}}
{{- end -}}
{{- $realmSlug := include "ur.slug" $v.realm.name -}}
{{- if not $realmSlug -}}
{{- fail "realm.name renders no object name" -}}
{{- end -}}
{{- if include "ur.invalidName" (dict "name" $realmSlug) -}}
{{- fail "realm.name renders an object name that is not a valid Kubernetes name (a lowercase DNS label of 1 to 63 characters). Shorten it" -}}
{{- end -}}
{{- /* groups */ -}}
{{- $declared := dict -}}
{{- $objs := dict -}}
{{- $gi := 0 -}}
{{- range $v.groups -}}
{{- $gi = add1 $gi -}}
{{- if hasKey $declared .name -}}
{{- fail (printf "groups, entry number %d: the name is declared twice" $gi) -}}
{{- end -}}
{{- $_ := set $declared .name true -}}
{{- $o := printf "%s-%s" $realmSlug (include "ur.slug" .name) -}}
{{- if include "ur.invalidName" (dict "name" $o) -}}
{{- fail (printf "groups, entry number %d: the name renders an object name that is not a valid Kubernetes name (a lowercase DNS label of 1 to 63 characters). Shorten it" $gi) -}}
{{- end -}}
{{- if hasKey $objs $o -}}
{{- fail (printf "groups, entry number %d: the name renders an object name that another group already renders" $gi) -}}
{{- end -}}
{{- $_ := set $objs $o true -}}
{{- end -}}
{{- /* users */ -}}
{{- $names := dict -}}
{{- $uobjs := dict -}}
{{- $ui := 0 -}}
{{- range $v.users -}}
{{- $ui = add1 $ui -}}
{{- $k := lower .username -}}
{{- if hasKey $names $k -}}
{{- fail (printf "users, entry number %d: the username is declared twice (Keycloak usernames are case-insensitive)" $ui) -}}
{{- end -}}
{{- $_ := set $names $k true -}}
{{- $o := .name | default (printf "%s-%s" $realmSlug (include "ur.slug" .username)) -}}
{{- if include "ur.invalidName" (dict "name" $o) -}}
{{- fail (printf "users, entry number %d: the username renders an object name that is not a valid Kubernetes name (a lowercase DNS label of 1 to 63 characters). Shorten it, or set `name`" $ui) -}}
{{- end -}}
{{- if hasKey $uobjs $o -}}
{{- fail (printf "users, entry number %d: it renders the same object name as an earlier entry (set a distinct `name`)" $ui) -}}
{{- end -}}
{{- $_ := set $uobjs $o true -}}
{{- $u := . -}}
{{- $seenG := dict -}}
{{- $gj := 0 -}}
{{- range .groups -}}
{{- $gj = add1 $gj -}}
{{- if hasKey $seenG . -}}
{{- fail (printf "users, entry number %d: groups, entry number %d is listed twice" $ui $gj) -}}
{{- end -}}
{{- $_ := set $seenG . true -}}
{{- if not (hasKey $declared (trimPrefix "/" .)) -}}
{{- fail (printf "users, entry number %d: groups, entry number %d is not a group declared in groups[]. A membership of an undeclared group is never applied" $ui $gj) -}}
{{- end -}}
{{- end -}}
{{- end -}}
{{- /* downstreams and their clients */ -}}
{{- $dnames := dict -}}
{{- $di := 0 -}}
{{- range $v.downstreams -}}
{{- $di = add1 $di -}}
{{- if hasKey $dnames .name -}}
{{- fail (printf "downstreams, entry number %d: the name is declared twice" $di) -}}
{{- end -}}
{{- $_ := set $dnames .name true -}}
{{- end -}}
{{- $clients := include "ur.clients" . | fromJsonArray -}}
{{- $dj := 0 -}}
{{- range $d := $v.downstreams -}}
{{- $dj = add1 $dj -}}
{{- $n := 0 -}}
{{- range $clients -}}{{- if eq .downstream $d.name -}}{{- $n = add $n 1 -}}{{- end -}}{{- end -}}
{{- if eq $n 0 -}}
{{- fail (printf "downstreams, entry number %d: it renders no client: give it an oidc and/or a saml block (and none disabled)" $dj) -}}
{{- end -}}
{{- end -}}
{{- $ids := dict -}}
{{- $cobjs := dict -}}
{{- $secrets := dict -}}
{{- $dk := 0 -}}
{{- range $d := $v.downstreams -}}
{{- $dk = add1 $dk -}}
{{- range $clients -}}
{{- if eq .downstream $d.name -}}
{{- if include "ur.invalidName" (dict "name" (printf "%s-secret" .obj)) -}}
{{- fail (printf "downstreams, entry number %d, %s: it renders an object name that is not a valid Kubernetes name (a lowercase DNS label of 1 to 63 characters). Shorten the downstream name" $dk (ternary "oidc" "saml" (eq .protocol "oidc"))) -}}
{{- end -}}
{{- if hasKey $ids .clientId -}}
{{- fail (printf "downstreams, entry number %d, %s: its clientId is already used by another client of this realm (client ids are unique per realm)" $dk (ternary "oidc" "saml" (eq .protocol "oidc"))) -}}
{{- end -}}
{{- $_ := set $ids .clientId true -}}
{{- if hasKey $cobjs .obj -}}
{{- fail (printf "downstreams, entry number %d, %s: it renders an object name that another client already renders" $dk (ternary "oidc" "saml" (eq .protocol "oidc"))) -}}
{{- end -}}
{{- $_ := set $cobjs .obj true -}}
{{- if and (eq .protocol "oidc") .generate -}}
{{- if hasKey $secrets .secretName -}}
{{- fail (printf "downstreams, entry number %d, oidc: its oidc.secret.name is generated for two clients: two ExternalSecrets would write one Secret. Give each its own name, or set generate: false on one" $dk) -}}
{{- end -}}
{{- $_ := set $secrets .secretName true -}}
{{- end -}}
{{- end -}}
{{- end -}}
{{- end -}}
{{- $aliases := dict -}}
{{- $da := 0 -}}
{{- range $d := $v.downstreams -}}
{{- $da = add1 $da -}}
{{- range $clients -}}
{{- if eq .downstream $d.name -}}
{{- $k := printf "%s/%s" .downstream .alias -}}
{{- if hasKey $aliases $k -}}
{{- fail (printf "downstreams, entry number %d, saml: its oidc and saml blocks use the same alias: a downstream realm has one identity provider per alias, so the two would collide on one broker endpoint. Give them different aliases" $da) -}}
{{- end -}}
{{- $_ := set $aliases $k true -}}
{{- end -}}
{{- end -}}
{{- end -}}
{{- end -}}

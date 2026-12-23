#!/usr/bin/env python3
"""Reads one HTML page from a file, finds its first <form>, and tells the brokered-login driver what to do with it.

    form.py PAGE.html BODY_OUT

Prints one JSON line: {"kind": "login" | "autosubmit" | "other", "action": URL, "error": TEXT}.
  login       a form with a username and a password input: BODY_OUT receives the urlencoded form with the credentials from the
              environment variables BROKER_USER and BROKER_PASS filled in (secrets are never on a command line);
  autosubmit  a form that carries SAMLResponse, SAMLRequest or code: BODY_OUT receives every hidden input, urlencoded
              (the page a browser would submit by script);
  totp-setup  the page that sets up a code app, otp the page that asks for its code: BODY_OUT receives the form with the code computed from the
              secret in the file named by TOTP_FILE (totp-setup writes that file first); the code and the secret are never printed;
  password    a form that asks for a password alone (a person signing in again);
  other       anything else (an error page, a first-broker-login form, ...): "error" is the visible text of the page's alert.
"""
import hashlib
import hmac
import html.parser
import json
import os
import struct
import sys
import time
import urllib.parse


class Page(html.parser.HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.action = None
        self.fields = []  # [(name, value, type)]
        self.in_form = False
        self.done = False
        self.alert_depth = 0
        self.alert = []
        self.providers = {}

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "a" and (a.get("id") or "").startswith("social-"):
            self.providers[a["id"][len("social-"):]] = a.get("href") or ""
        if tag == "form" and self.action is None:
            self.action = a.get("action", "")
            self.in_form = True
        elif tag == "input" and self.in_form and not self.done and a.get("name"):
            self.fields.append((a["name"], a.get("value") or "", (a.get("type") or "text").lower()))
        cls = (a.get("class") or "") + " " + (a.get("id") or "")
        if "alert" in cls or "kc-feedback-text" in cls or "input-error" in cls or "pf-m-error" in cls:
            self.alert_depth = 1

    def handle_endtag(self, tag):
        if tag == "form" and self.in_form:
            self.in_form = False
            self.done = True
        if self.alert_depth and tag in ("div", "span", "p"):
            self.alert_depth = 0

    def handle_data(self, data):
        if self.alert_depth and data.strip():
            self.alert.append(data.strip())


def totp(secret):
    mac = hmac.new(secret.encode(), struct.pack(">Q", int(time.time() // 30)), hashlib.sha1).digest()
    o = mac[-1] & 15
    return "%06d" % ((struct.unpack(">I", mac[o:o + 4])[0] & 0x7FFFFFFF) % 1000000)


def with_code(field):
    """The form's fields with the code in FIELD; the app gets a name, nothing else visible is filled in."""
    code = totp(open(os.environ["TOTP_FILE"]).read())
    return urllib.parse.urlencode([(n, code if n == field else "app" if n == "userLabel" else v) for n, v, t in p.fields if t == "hidden" or n in (field, "userLabel")])


p = Page()
p.feed(open(sys.argv[1], encoding="utf-8", errors="replace").read())
names = {n for n, _, _ in p.fields}
out = {"kind": "other", "action": p.action or "", "error": " ".join(p.alert)[:200], "providers": p.providers}
if {"username", "password"} <= names:
    out["kind"] = "login"
    body = []
    for n, v, t in p.fields:
        if n == "username":
            v = os.environ["BROKER_USER"]
        elif n == "password":
            v = os.environ["BROKER_PASS"]
        elif t not in ("hidden",):
            continue
        body.append((n, v))
    open(sys.argv[2], "w").write(urllib.parse.urlencode(body))
elif names & {"SAMLResponse", "SAMLRequest", "code"}:
    out["kind"] = "autosubmit"
    open(sys.argv[2], "w").write(urllib.parse.urlencode([(n, v) for n, v, t in p.fields if t == "hidden"]))
elif {"totp", "totpSecret"} <= names:
    out["kind"] = "totp-setup"
    open(os.environ["TOTP_FILE"], "w").write(dict((n, v) for n, v, _ in p.fields)["totpSecret"])
    open(sys.argv[2], "w").write(with_code("totp"))
elif "otp" in names:
    out["kind"] = "otp"
    open(sys.argv[2], "w").write(with_code("otp"))
elif "password" in names:
    out["kind"] = "password"
print(json.dumps(out))

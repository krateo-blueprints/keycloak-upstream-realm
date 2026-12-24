#!/usr/bin/env python3
"""Helper of the first-password check in brokered-signin.sh: reads pages of the realm's own sign-in and reset pages, never prints a
credential or a link.

    reset.py forgot PAGE                       the href of the "Forgot password?" link of a sign-in page ("" when there is none)
    reset.py form PAGE BODY_OUT name=value ... the first form of PAGE as a urlencoded body in BODY_OUT: every hidden input plus the given
                                               fields; `name=@FILE` reads the value from FILE (a password never sits on a command line).
                                               Prints {"ok": bool, "action": URL, "missing": [names not in the form], "error": TEXT}
    reset.py text PAGE                         the visible text of a page, whitespace folded (what a person reads)
    reset.py link MESSAGE_JSON OUT REALM       the mail's action link (from a Mailpit message) into OUT (mode 600); prints
                                               {"found": bool, "host": HOST, "path_ok": bool}: path_ok = it is an action link of REALM
"""
import html.parser
import json
import os
import re
import sys
import urllib.parse


class Page(html.parser.HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.action = None
        self.fields = []
        self.in_form = False
        self.done = False
        self.hrefs = []
        self.skip = 0
        self.text = []
        self.alert_depth = 0
        self.alert = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag in ("script", "style"):
            self.skip += 1
        if tag == "a" and a.get("href"):
            self.hrefs.append(a["href"])
        if tag == "form" and self.action is None:
            self.action = a.get("action", "")
            self.in_form = True
        elif tag == "input" and self.in_form and not self.done and a.get("name"):
            self.fields.append((a["name"], a.get("value") or "", (a.get("type") or "text").lower()))
        cls = (a.get("class") or "") + " " + (a.get("id") or "")
        if "alert" in cls or "kc-feedback-text" in cls or "input-error" in cls or "pf-m-error" in cls:
            self.alert_depth = 1

    def handle_endtag(self, tag):
        if tag in ("script", "style") and self.skip:
            self.skip -= 1
        if tag == "form" and self.in_form:
            self.in_form = False
            self.done = True
        if self.alert_depth and tag in ("div", "span", "p"):
            self.alert_depth = 0

    def handle_data(self, data):
        if self.skip or not data.strip():
            return
        self.text.append(data.strip())
        if self.alert_depth:
            self.alert.append(data.strip())


def page(path):
    p = Page()
    p.feed(open(path, encoding="utf-8", errors="replace").read())
    return p


cmd = sys.argv[1]
if cmd == "forgot":
    print(next((h for h in page(sys.argv[2]).hrefs if "reset-credentials" in h), ""))
elif cmd == "text":
    print(re.sub(r"\s+", " ", " ".join(page(sys.argv[2]).text)).strip())
elif cmd == "form":
    p = page(sys.argv[2])
    given = {}
    for kv in sys.argv[4:]:
        k, v = kv.split("=", 1)
        given[k] = open(v[1:]).read() if v.startswith("@") else v
    names = {n for n, _, _ in p.fields}
    missing = sorted(set(given) - names)
    body = [(n, v) for n, v, t in p.fields if t == "hidden" and n not in given] + sorted(given.items())
    open(sys.argv[3], "w").write(urllib.parse.urlencode(body))
    print(json.dumps({"ok": p.action is not None and not missing, "action": p.action or "", "missing": missing, "error": " ".join(p.alert)[:200]}))
elif cmd == "link":
    msg = json.load(open(sys.argv[2]))
    text = (msg.get("Text") or "") + "\n" + (msg.get("HTML") or "")
    m = re.search(r"https?://[^\s\"'<>]*login-actions/action-token[^\s\"'<>]*", text)
    out = {"found": bool(m), "host": "", "path_ok": False}
    if m:
        url = m.group(0).replace("&amp;", "&")
        u = urllib.parse.urlparse(url)
        out["host"] = u.netloc
        out["path_ok"] = u.path.startswith(f"/realms/{sys.argv[4]}/login-actions/action-token")
        fd = os.open(sys.argv[3], os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(url)
    print(json.dumps(out))

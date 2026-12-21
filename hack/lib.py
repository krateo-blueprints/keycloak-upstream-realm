"""Shared by the render gates: render the chart from a stamped copy (Chart.yaml carries the CHART_VERSION placeholder)."""
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml

CHART = Path("helm/keycloak-upstream-realm")
EXAMPLE = "examples/values.yaml"


def render_raw(args=(), values=(EXAMPLE,), skip_schema=False):
    """helm template of a stamped copy. Returns (returncode, stdout, stderr)."""
    work = Path(tempfile.mkdtemp(prefix="ur-"))
    try:
        dst = work / "c"
        shutil.copytree(CHART, dst)
        cy = dst / "Chart.yaml"
        cy.write_text(cy.read_text().replace("CHART_VERSION", "0.0.0-ci"))
        cmd = ["helm", "template", "r", str(dst), "--namespace", "ns"]
        for v in values:
            cmd += ["-f", str(v)]
        if skip_schema:
            cmd.append("--skip-schema-validation")
        p = subprocess.run(cmd + list(args), capture_output=True, text=True)
        return p.returncode, p.stdout, p.stderr
    finally:
        shutil.rmtree(work, ignore_errors=True)


def render(args=(), values=(EXAMPLE,)):
    rc, out, err = render_raw(args, values)
    if rc != 0:
        sys.exit(f"::error::render failed: {err.strip()[:600]}")
    return [d for d in yaml.safe_load_all(out) if d]


def refused(args=(), values=(EXAMPLE,), want=None, skip_schema=False):
    """True when the render fails (and, when `want` is given, the error mentions it)."""
    rc, _, err = render_raw(args, values, skip_schema)
    return rc != 0 and (want is None or want in err)

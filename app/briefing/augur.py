"""Optional Augur forecaster status block (port of augur.gs).

Never breaks the briefing: any failure yields a short warning line or nothing at all.
"""
from __future__ import annotations

import logging
from typing import Optional

import httpx

from app.utils import esc

log = logging.getLogger(__name__)

OK_COLOR = "#2e7d32"
BAD_COLOR = "#b3261e"


def fetch_augur_status(url: str, http: Optional[httpx.Client] = None) -> Optional[dict]:
    if not url:
        return None
    client = http or httpx.Client(timeout=15, follow_redirects=True)
    try:
        resp = client.get(url)
        if resp.status_code != 200:
            log.warning("Augur status: HTTP %s", resp.status_code)
            return None
        data = resp.json()
        return data if isinstance(data, dict) else None
    except (httpx.HTTPError, ValueError) as exc:
        log.warning("Augur status fetch failed: %s", type(exc).__name__)
        return None
    finally:
        if http is None:
            client.close()


def build_augur_section(url: str, colors: dict, headline, divider: str, http: Optional[httpx.Client] = None) -> str:
    """Return the HTML block, or '' when Augur is not configured."""
    if not url:
        return ""
    status = fetch_augur_status(url, http)
    if status is None:
        return (divider + '<div style="padding:0 4px">' + headline("Augur - Forecaster")
                + f'<div style="color:{BAD_COLOR};font-size:13px;margin-top:8px">'
                  "Status endpoint unreachable - check the box.</div></div>")

    fc = status.get("forecast") or {}
    host = status.get("host") or {}
    env = str(status["env"]).upper() if status.get("env") else ""
    ok = bool(status.get("ok"))
    alerts = status.get("alerts") or []
    pill_color = OK_COLOR if ok else BAD_COLOR
    pill_text = "HEALTHY" if ok else f"{len(alerts)} ALERT{'S' if len(alerts) != 1 else ''}"
    pill = (f'<span style="display:inline-block;background:{pill_color};color:#fff;font-size:11px;font-weight:700;'
            f'letter-spacing:0.5px;padding:2px 8px;border-radius:3px">{esc(pill_text)}</span>')
    env_tag = f'<span style="color:{colors["textMuted"]};font-size:11px;margin-left:8px">{esc(env)}</span>' if env else ""
    alerts_html = ""
    if not ok and alerts:
        alerts_html = (f'<div style="color:{BAD_COLOR};font-size:13px;margin-top:8px;line-height:1.6">'
                       + "<br>".join("&#9888; " + esc(a) for a in alerts) + "</div>")

    if fc.get("available"):
        parts = [f"{fc.get('resources_active', 0)}/{fc.get('resources_total', 0)} resources active",
                 f"{fc.get('beating', 0)} beating · {fc.get('behind', 0)} behind · {fc.get('pending', 0)} pending"]
        if fc.get("unscored_warn"):
            parts.append(f"{esc(fc['unscored_warn'])} unscored ⚠")
        if fc.get("last_submission"):
            parts.append("last submit " + esc(fc["last_submission"]))
    else:
        parts = ["scorecard unavailable"]
    forecast_html = f'<div style="color:{colors["text"]};font-size:13px;margin-top:8px;line-height:1.6">' + "<br>".join(parts) + "</div>"

    bad = [f"{k} ({v})" for k, v in (status.get("services") or {}).items() if v not in ("active", "unknown")]
    services_html = (f'<span style="color:{OK_COLOR}">all services active</span>' if not bad
                     else f'<span style="color:{BAD_COLOR}">{esc(", ".join(bad))}</span>')
    host_bits = []
    if host.get("disk_used_pct") is not None:
        host_bits.append(f"disk {esc(host['disk_used_pct'])}%")
    if host.get("mem_used_pct") is not None:
        host_bits.append(f"mem {esc(host['mem_used_pct'])}%")
    infra = (f'<div style="color:{colors["textMuted"]};font-size:12px;margin-top:6px">{services_html}'
             + (" &nbsp;&middot;&nbsp; " + " · ".join(host_bits) if host_bits else "") + "</div>")
    return (divider + '<div style="padding:0 4px">' + headline("Augur - Forecaster")
            + f'<div style="margin-top:8px">{pill}{env_tag}</div>' + alerts_html + forecast_html + infra + "</div>")

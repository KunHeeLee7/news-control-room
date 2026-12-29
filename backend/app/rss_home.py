"""Same-origin, opt-in local home markup. No syndication API or article page requests."""

import sqlite3
from html import escape

from fastapi import Request
from fastapi.responses import HTMLResponse, Response

from .db import stamp

_HEADERS = {
    "Cache-Control": "private, no-store",
    "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'; base-uri 'none'",
    "Cross-Origin-Resource-Policy": "same-origin",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
}


def _attributes(**fields):
    return " ".join(
        f'data-{name.replace("_", "-")}="{escape(str(value))}"'
        for name, value in fields.items()
        if value is not None
    )


def _link(report, rows):
    item = report.item
    details = _attributes(
        key=item.source_key,
        received=item.received_at,
        saved=rows.get(report, {}).get("saved_at"),
        revision=report.revision,
        author="ai" if report.ai_authored else "unknown",
    )
    label = "AI 작성" if report.ai_authored else "작성 방식 미확인"
    return (
        f'<a {details} href="{escape(item.url)}" target="_blank" rel="noopener noreferrer">'
        f"<b>{escape(item.publisher)}</b> · {label} · "
        f'<time datetime="{escape(item.published_at)}">{escape(item.published_at)}</time>'
        f'<span lang="en">{escape(item.title)}</span></a>'
    )


def render_home(now, edition, states, rows):
    """Render escaped, credited links. A single article contains all accounts of one event."""
    meta = _attributes(
        checked=stamp(now),
        **{
            key: count
            for key, count in edition.counts().items()
            if key in {"articles", "overlap", "candidates"}
        },
    )
    parts = [f'<section aria-label="언론 보도" {meta}><ul>']
    for state in states:
        if state["kind"] != "news":
            continue
        fields = _attributes(**{k: v for k, v in state.items() if k not in {"publisher", "kind"}})
        parts.append(f"<li {fields}>{escape(state['publisher'])}</li>")
    parts.append("</ul>")
    for event in edition.events:
        parts.append("<article>" + "".join(_link(r, rows) for r in event) + "</article>")
    parts.append("</section>")
    return "".join(parts)


def attach_home(app, service):
    @app.get("/rss/home", include_in_schema=False)
    def home(request: Request):
        if (
            request.url.hostname not in {"127.0.0.1", "localhost"}
            or request.client is None
            or request.client.host not in {"127.0.0.1", "::1"}
            or request.headers.get("sec-fetch-site") != "same-origin"
            or request.headers.get("sec-fetch-dest") != "empty"
            or request.headers.get("accept") != "text/html"
        ):
            return Response(status_code=403, headers=_HEADERS)
        try:
            return HTMLResponse(render_home(*service.home()), headers=_HEADERS)
        except (OSError, sqlite3.Error, ValueError):
            return Response(status_code=503, headers=_HEADERS)

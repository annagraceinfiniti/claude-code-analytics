"""Analysis endpoints for LLM-powered session analysis."""

import asyncio
from html import escape as html_escape

from fastapi.responses import HTMLResponse
import ipaddress
import socket
from datetime import datetime
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from claude_code_analytics.api.dependencies import get_analysis_service
from claude_code_analytics.models import AnalysisType
from claude_code_analytics.services.analysis_service import AnalysisService
from claude_code_analytics.services.llm_providers import (
    OpenAICompatibleProvider,
)

router = APIRouter(prefix="/analysis", tags=["analysis"])

# Well-known local LLM provider ports allowed on loopback addresses
_ALLOWED_LOCAL_PORTS = {11434, 1234, 8001}


def validate_base_url(url: str) -> str:
    """Validate that a base_url does not target internal/private networks.

    Allows public http/https URLs and localhost on known local-provider ports
    (Ollama 11434, LM Studio 1234, vLLM 8001).

    Raises HTTPException(422) for disallowed URLs.
    """
    parsed = urlparse(url)

    if parsed.scheme not in ("http", "https"):
        raise HTTPException(
            status_code=422,
            detail=f"Invalid URL scheme '{parsed.scheme}'. Only http and https are allowed.",
        )

    hostname = parsed.hostname
    if not hostname:
        raise HTTPException(status_code=422, detail="URL must include a hostname.")

    try:
        addr_infos = socket.getaddrinfo(hostname, parsed.port, proto=socket.IPPROTO_TCP)
    except socket.gaierror:
        raise HTTPException(status_code=422, detail=f"Cannot resolve hostname '{hostname}'.")

    port = parsed.port or (443 if parsed.scheme == "https" else 80)

    for _family, _type, _proto, _canonname, sockaddr in addr_infos:
        ip = ipaddress.ip_address(sockaddr[0])

        if ip.is_loopback:
            if port in _ALLOWED_LOCAL_PORTS:
                continue
            raise HTTPException(
                status_code=422,
                detail=(
                    "Loopback addresses are only allowed on ports "
                    f"{sorted(_ALLOWED_LOCAL_PORTS)}."
                ),
            )

        if ip.is_private or ip.is_reserved or ip.is_link_local:
            raise HTTPException(
                status_code=422,
                detail="URLs pointing to private/internal network addresses are not allowed.",
            )

    return url


class AnalysisRequest(BaseModel):
    """Request body for running an analysis."""

    session_id: str
    analysis_type: AnalysisType
    custom_prompt: str | None = None
    model: str | None = None
    start_time: datetime | None = None
    end_time: datetime | None = None
    message_index: int | None = None
    context_window: int = 20
    base_url: str | None = None
    api_key: str | None = None


class PublishRequest(BaseModel):
    """Request body for publishing analysis to a Gist."""

    analysis_content: str
    session_content: str | None = None
    description: str = "Claude Code Analysis"
    is_public: bool = False


@router.get("/history")
def analysis_history(limit: int = 50):
    """Every analysis that has been run, newest first."""
    from claude_code_analytics.services import analysis_store
    return {"count": analysis_store.count(), "items": analysis_store.history(limit)}


@router.get("/history/{analysis_id}")
def analysis_one(analysis_id: str):
    """One full analysis result."""
    from claude_code_analytics.services import analysis_store
    rec = analysis_store.get(analysis_id)
    if rec is None:
        raise HTTPException(status_code=404, detail="No analysis with that id")
    return rec


ASK_PROMPT = """Someone is stuck on a problem with their AI agents. Their own
history has probably met this before. Answer from that history, not from general
knowledge.

THEIR PROBLEM:
{question}

RELEVANT MOMENTS FOUND IN THEIR OWN PAST SESSIONS:
{evidence}

Write:

## Has this happened before
Yes or no, plainly. If yes, when, and what it looked like. Quote the evidence.
If the search turned up nothing genuinely relevant, say so in one line and stop
rather than inventing a connection.

## What actually fixed it
The specific thing that resolved it before, quoted. If it was never resolved,
say that: an unresolved recurrence is the most useful thing to know.

## What to do now
Two or three concrete steps, most likely first. Each one actionable today.

## What to check first
The single cheapest check that would confirm the diagnosis before doing any work.

Rules: ground everything in the evidence provided. No generic troubleshooting
advice. If the evidence is thin, a short honest answer beats a confident guess.
"""


@router.post("/ask")
async def ask_history(payload: dict, svc: AnalysisService = Depends(get_analysis_service)):
    """Answer a problem using the person's own past sessions as evidence."""
    from claude_code_analytics.api.dependencies import get_db_service

    question = (payload or {}).get("question", "").strip()
    if not question:
        raise HTTPException(status_code=400, detail="Ask a question first.")

    db = get_db_service()
    terms = [w for w in question.split() if len(w) > 3][:6]
    hits: list[str] = []
    seen: set[str] = set()
    for term in terms:
        try:
            rows = db.search_messages(term, limit=8)
        except Exception:
            rows = []
        for r in rows:
            content = (getattr(r, "content", None)
                       or (r.get("matched_content") if isinstance(r, dict) else None)
                       or (r.get("content") if isinstance(r, dict) else None) or "")
            text = " ".join(str(content).split())[:600]
            if text and text not in seen:
                seen.add(text)
                hits.append(f"- {text}")
            if len(hits) >= 40:
                break
        if len(hits) >= 40:
            break

    if not hits:
        return {"answer": "Nothing in your history matches that closely enough to "
                          "answer from. Try naming the error message, the tool, or "
                          "the agent involved.", "evidence_count": 0}

    prompt = ASK_PROMPT.format(question=question, evidence="\n".join(hits))
    loop = asyncio.get_event_loop()
    resp = await loop.run_in_executor(None, lambda: svc.provider.generate(prompt))
    text = getattr(resp, "content", None) or getattr(resp, "text", None) or str(resp)
    return {"answer": text, "evidence_count": len(hits)}


@router.get("/daily.json")
def daily_json(day: str | None = None):
    """The cached digest for a day, plus the chart data."""
    from claude_code_analytics.services import daily_digest
    import datetime as _dt
    day = day or _dt.date.today().isoformat()
    return {"digest": daily_digest.cached(day), "history": daily_digest.history(14)}


@router.post("/daily/generate")
async def daily_generate(payload: dict | None = None,
                         svc: AnalysisService = Depends(get_analysis_service)):
    """Build today's digest. Explicit, so it never runs a model behind your back."""
    from claude_code_analytics.services import daily_digest
    import datetime as _dt
    day = (payload or {}).get("day") or _dt.date.today().isoformat()
    model = (payload or {}).get("model")
    loop = asyncio.get_event_loop()
    rec = await loop.run_in_executor(None, lambda: daily_digest.generate(day, svc.provider, model))
    return rec


@router.get("/insights", response_class=HTMLResponse)
def insights_page():
    """A plain page listing saved insights, newest first.

    Served from the API rather than the React app on purpose: adding it to the
    built frontend would mean rebuilding the whole UI, and a broken dashboard is
    a worse outcome than a separate page that always works.
    """
    from claude_code_analytics.services import analysis_store
    items = analysis_store.history(200)
    rows = []
    for it in items:
        rows.append(
            '<article><h2>{t}</h2>'
            '<p class="meta">{when} &middot; {model} &middot; '
            '{inp} in / {out} out &middot; session {sid}</p>'
            '<p class="prev">{prev}</p>'
            '<p><a href="/api/analysis/history/{id}">full result</a></p></article>'.format(
                t=html_escape(str(it.get("analysis_type") or "analysis")),
                when=html_escape(str(it.get("created_at") or "")[:19].replace("T", " ")),
                model=html_escape(str(it.get("model_name") or "?")),
                inp=it.get("input_tokens") or 0, out=it.get("output_tokens") or 0,
                sid=html_escape(str(it.get("session_id") or "")[:8]),
                prev=html_escape(it.get("preview") or ""),
                id=html_escape(str(it.get("id") or ""))))
    body = "".join(rows) or (
        '<p class="empty">No insights yet. Go to <a href="/">Analysis</a>, pick a '
        'session, choose a type, set the model to <code>glm-4.6</code>, and run one. '
        'It will appear here and stay.</p>')
    return HTMLResponse(
        '<!doctype html><meta charset="utf-8"><title>Insights</title>'
        '<style>'
        ':root{color-scheme:dark}'
        'body{background:#0a1a20;color:#e6f7f9;font:16px/1.55 system-ui,sans-serif;'
        'margin:0;padding:40px 24px}'
        '.wrap{max-width:820px;margin:0 auto}'
        'h1{font-size:32px;margin:0 0 4px;color:#1ae8d6}'
        '.sub{color:#7fb8c2;margin:0 0 32px}'
        'article{background:#0f2630;border:1px solid #174250;border-radius:14px;'
        'padding:18px 20px;margin:0 0 16px}'
        'h2{font-size:18px;margin:0 0 6px;color:#22d3ee;text-transform:capitalize}'
        '.meta{color:#7fb8c2;font-size:13px;margin:0 0 10px}'
        '.prev{margin:0 0 10px}'
        'a{color:#1ae8d6}'
        '.empty{color:#7fb8c2}'
        '</style>'
        '<div class="wrap"><h1>Insights</h1>'
        '<p class="sub">%d saved. Newest first. Nothing here is ever deleted.</p>'
        '%s</div>' % (len(items), body))


@router.post("/run")
async def run_analysis(
    req: AnalysisRequest,
    svc: AnalysisService = Depends(get_analysis_service),
):
    """Run an LLM analysis on a session (blocking)."""
    # Create a one-off provider if the client sent a custom base_url
    override_provider = None
    if req.base_url:
        validate_base_url(req.base_url)
        override_provider = OpenAICompatibleProvider(
            base_url=req.base_url,
            api_key=req.api_key,
            default_model=req.model or "default",
        )

    loop = asyncio.get_event_loop()
    try:
        result = await loop.run_in_executor(
            None,
            lambda: svc.analyze_session(
                session_id=req.session_id,
                analysis_type=req.analysis_type,
                custom_prompt=req.custom_prompt,
                model=req.model,
                start_time=req.start_time,
                end_time=req.end_time,
                message_index=req.message_index,
                context_window=req.context_window,
                provider=override_provider,
            ),
        )
        payload = result.model_dump()
        # Keep it. Before this, every result was returned once and lost.
        from claude_code_analytics.services import analysis_store
        saved_id = analysis_store.save(payload)
        if saved_id:
            payload["id"] = saved_id
        return payload
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e


@router.get("/provider-info")
def get_provider_info(svc: AnalysisService = Depends(get_analysis_service)):
    """Return info about the server's default LLM provider and available presets."""
    provider = svc.provider
    provider_type = type(provider).__name__

    # Determine base_url and default_model from the active provider
    base_url = getattr(provider, "base_url", None)
    default_model = getattr(provider, "default_model", None)

    # Quick-select models. The built-in list is OpenRouter's catalogue, so when
    # OPENAI_BASE_URL points somewhere else those entries are models the host has
    # never heard of and every one of them fails. Offer the host's own models.
    if base_url and "z.ai" in base_url:
        quick_select = [
            {"label": "GLM 4.6 (recommended)", "value": "glm-4.6"},
            {"label": "GLM 4.5 Air (fastest)", "value": "glm-4.5-air"},
            {"label": "GLM 4.5", "value": "glm-4.5"},
            {"label": "GLM 4.7", "value": "glm-4.7"},
            {"label": "GLM 5", "value": "glm-5"},
            {"label": "GLM 5 Turbo", "value": "glm-5-turbo"},
        ]
    else:
        quick_select = [
            {"label": label, "value": model_id}
            for label, model_id in OpenAICompatibleProvider.QUICK_SELECT_MODELS
        ]

    # Provider presets
    presets = [
        {
            "name": "OpenRouter",
            "base_url": "https://openrouter.ai/api/v1",
            "requires_key": True,
            "default_model": "deepseek/deepseek-v3.2",
        },
        {
            "name": "Ollama",
            "base_url": "http://localhost:11434/v1",
            "requires_key": False,
            "default_model": "llama3.2",
        },
        {
            "name": "LM Studio",
            "base_url": "http://localhost:1234/v1",
            "requires_key": False,
            "default_model": "default",
        },
        {
            "name": "vLLM",
            "base_url": "http://localhost:8001/v1",
            "requires_key": False,
            "default_model": "default",
        },
        {
            "name": "Custom",
            "base_url": "",
            "requires_key": False,
            "default_model": "",
        },
    ]

    return {
        "provider_type": provider_type,
        "base_url": base_url,
        "default_model": default_model,
        "quick_select_models": quick_select,
        "presets": presets,
    }


class ModelsRequest(BaseModel):
    base_url: str
    api_key: str | None = None


@router.post("/models")
async def list_provider_models(req: ModelsRequest):
    """Fetch available models from an OpenAI-compatible provider (proxy to avoid CORS)."""
    validate_base_url(req.base_url)
    loop = asyncio.get_event_loop()
    try:
        raw_models = await loop.run_in_executor(
            None,
            lambda: OpenAICompatibleProvider.fetch_all_models(
                base_url=req.base_url, api_key=req.api_key
            ),
        )
        # Return just id + owned_by for each model
        return [{"id": m.get("id", ""), "owned_by": m.get("owned_by", "")} for m in raw_models]
    except Exception as e:
        raise HTTPException(status_code=502, detail=str(e)) from e


@router.get("/types")
def list_analysis_types(svc: AnalysisService = Depends(get_analysis_service)):
    """Get available analysis types."""
    types = svc.get_available_analysis_types()
    return {k: v.model_dump() for k, v in types.items()}


@router.post("/publish")
async def publish_analysis(req: PublishRequest, request: Request):
    """Publish analysis result to a GitHub Gist.

    Security note: This endpoint uses the server's GITHUB_TOKEN to create Gists.
    This is intentional for localhost use — the tool is designed to run locally.
    Access is restricted to localhost (127.0.0.1 / ::1) as an additional safeguard.
    """
    from claude_code_analytics import config
    from claude_code_analytics.services.gist_publisher import GistPublisher

    # Restrict to localhost callers only
    client_host = request.client.host if request.client else None
    if client_host not in ("127.0.0.1", "::1"):
        raise HTTPException(
            status_code=403,
            detail="Publishing is only allowed from localhost",
        )

    if not config.GITHUB_TOKEN:
        raise HTTPException(status_code=400, detail="GITHUB_TOKEN not configured")

    publisher = GistPublisher(github_token=config.GITHUB_TOKEN)
    loop = asyncio.get_event_loop()

    success, url_or_error, findings = await loop.run_in_executor(
        None,
        lambda: publisher.publish(
            analysis_content=req.analysis_content,
            session_content=req.session_content,
            description=req.description,
            is_public=req.is_public,
        ),
    )

    if not success:
        raise HTTPException(status_code=500, detail=url_or_error)

    return {
        "url": url_or_error,
        "findings": [f.model_dump() if hasattr(f, "model_dump") else str(f) for f in findings],
    }

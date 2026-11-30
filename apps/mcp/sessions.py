"""MCP middleware that groups a chat's tool calls into one tracing session."""

from backend.observability.tracing import session


async def chat_session(ctx, call_next):
    """Group tool calls by client-supplied Codex thread metadata, never transport ID."""
    if ctx.method != "tools/call":
        return await call_next(ctx)
    thread_id = (ctx.meta or {}).get("threadId")
    session_id = None
    if (
        isinstance(thread_id, str)
        and thread_id.strip()
        and thread_id.isascii()
        and len(thread_id) <= 193
    ):
        session_id = f"codex:{thread_id}"
    with session(session_id):
        return await call_next(ctx)

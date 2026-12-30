"""Digest rendering (Phase 6 spec 6.1/6.3).

Plain text, severity-ordered, honest about quiet days: if nothing notable
fired the whole digest is one line. Telegram messages cap at 4096 characters,
so chunking happens on section boundaries and ends with a pointer to the UI
rather than truncating mid-finding.
"""

from __future__ import annotations

from atlas.digest.build import AccountDigest, Digest

TELEGRAM_LIMIT = 4096


def render_digest(digest: Digest, *, ui_url: str = "") -> str:
    header = (
        f"ATLAS digest — {digest.generated_at:%Y-%m-%d %H:%M} UTC "
        f"(since {digest.since:%Y-%m-%d %H:%M})"
    )
    collected = sum(1 for a in digest.accounts if a.collection_status is not None)
    if not digest.notable:
        # the one-liner is a feature: padding trains people to stop reading
        return f"{header}\n{collected} account(s) collected, nothing notable."

    sections: list[str] = [header]
    if digest.lede:
        sections.append(digest.lede)
    for account in digest.accounts:
        if account.notable or account.collection_status is None:
            sections.append(_render_account(account))
    quiet = [a.alias for a in digest.accounts if a.collection_status and not a.notable]
    if quiet:
        sections.append(f"quiet: {', '.join(quiet)} — collected, nothing notable")
    if ui_url:
        sections.append(f"full detail: {ui_url}")
    return "\n\n".join(sections)


def _render_account(account: AccountDigest) -> str:
    if account.collection_status is None:
        return f"[{account.alias}] never collected"
    when = f"{account.collected_at:%Y-%m-%d %H:%M}" if account.collected_at else "?"
    lines = [f"[{account.alias}] collected {when} ({account.collection_status})"]
    for warning in account.warnings:
        lines.append(f"  warning: {warning}")
    # fixed severity ordering (spec 6.1)
    for line in account.open_admin:
        lines.append(f"  !! OPEN ADMIN: {line}")
    for line in account.newly_exposed:
        lines.append(f"  ! newly exposed: {line}")
    for line in account.no_longer_exposed:
        lines.append(f"  closed: {line}")
    for line in account.security_changes:
        lines.append(f"  security: {line}")
    for line in account.blackholed_routes:
        lines.append(f"  BLACKHOLE route: {line}")
    if account.structural_note:
        lines.append(f"  structural: {account.structural_note}")
    for line in account.new_recommendations:
        lines.append(f"  advisor: {line}")
    for line in account.enablement_entries:
        lines.append(f"  enablement: {line}")
    if account.tag_coverage_note:
        lines.append(f"  tags: {account.tag_coverage_note}")
    return "\n".join(lines)


def chunk_message(text: str, limit: int = TELEGRAM_LIMIT) -> list[str]:
    """Split on section boundaries (blank lines), never mid-finding."""
    if len(text) <= limit:
        return [text]
    chunks: list[str] = []
    current = ""
    for section in text.split("\n\n"):
        candidate = f"{current}\n\n{section}" if current else section
        if len(candidate) <= limit:
            current = candidate
            continue
        if current:
            chunks.append(current)
            current = ""
        if len(section) <= limit:
            current = section
        else:  # a single oversized section: fall back to line boundaries
            chunks.extend(_split_lines(section, limit))
    if current:
        chunks.append(current)
    return chunks


def _split_lines(section: str, limit: int) -> list[str]:
    parts: list[str] = []
    current = ""
    for line in section.split("\n"):
        if len(line) > limit:
            line = line[: limit - 1] + "…"
        candidate = f"{current}\n{line}" if current else line
        if len(candidate) <= limit:
            current = candidate
        else:
            parts.append(current)
            current = line
    if current:
        parts.append(current)
    return parts

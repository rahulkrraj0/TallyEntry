import asyncio
import logging
import smtplib
from email.message import EmailMessage

from app.core.config import get_settings

logger = logging.getLogger("tallyentry.auth")


def _send_smtp(to: str, subject: str, body: str) -> None:
    s = get_settings()
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = s.smtp_from, to, subject
    msg.set_content(body)
    with smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=15) as smtp:
        if s.smtp_starttls:
            smtp.starttls()
        if s.smtp_user:
            smtp.login(s.smtp_user, s.smtp_password)
        smtp.send_message(msg)


async def send_email(to: str, subject: str, body: str, *, link: str) -> None:
    """Send an email. Never raises: callers answer the same whether or not delivery works.

    Without TALLYENTRY_SMTP_HOST the link is only logged (development).
    """
    if not get_settings().smtp_host:
        logger.warning("SMTP not configured; '%s' link for %s: %s", subject, to, link)
        return
    try:
        await asyncio.to_thread(_send_smtp, to, subject, body)
    except Exception:
        logger.exception("failed to send email %r", subject)


def _link(path: str, token: str) -> str:
    return f"{get_settings().frontend_url.rstrip('/')}{path}?token={token}"


async def send_password_reset_email(to: str, token: str) -> None:
    s = get_settings()
    link = _link("/reset-password", token)
    await send_email(
        to,
        "Reset your TallyEntry password",
        "We received a request to reset your TallyEntry password.\n\n"
        f"Reset it here (valid for {s.reset_token_ttl_minutes} minutes):\n{link}\n\n"
        "If you did not ask for this, you can ignore this email.",
        link=link,
    )


async def send_verification_email(to: str, token: str) -> None:
    s = get_settings()
    link = _link("/verify-email", token)
    await send_email(
        to,
        "Verify your TallyEntry email address",
        f"Confirm your email address to finish setting up TallyEntry (valid for {s.verify_token_ttl_hours} hours):\n{link}\n\n"
        "If you did not create an account, you can ignore this email.",
        link=link,
    )


async def send_invite_email(to: str, token: str, *, organization: str, inviter: str, role: str) -> None:
    s = get_settings()
    link = _link("/accept-invite", token)
    await send_email(
        to,
        f"{inviter} invited you to {organization} on TallyEntry",
        f"{inviter} invited you to join {organization} on TallyEntry as {role}.\n\n"
        f"Accept the invitation (valid for {s.invite_ttl_days} days):\n{link}\n\n"
        "If you were not expecting this, you can ignore this email.",
        link=link,
    )

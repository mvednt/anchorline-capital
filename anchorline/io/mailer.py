"""Mail in and out, over SMTP and IMAP.

A deliberate change of approach. The first plan here was the Gmail API over
OAuth, which is the right answer for a Workspace account. But the pilot's
mailbox is a consumer gmail.com address, and for those an app password works
over plain SMTP and IMAP -- which matters for a system that must run unattended
for the length of the pilot:

  * An OAuth client whose consent screen is still in "Testing" has its refresh
    token expire after seven days. That is shorter than the pilot. It would die
    mid-window, at night, with nobody awake, and the failure would look like
    "no report arrived" rather than "your token expired".
  * An app password does not expire, needs no Google Cloud project, and covers
    both directions with one credential.

The trade is that an app password is a bearer credential with full mailbox
access, so it lives in .env beside everything else and never in the repository.

Nothing in this module interprets mail. It moves bytes; deciding what an
inbound message means, and whether it may change the mandate, happens upstream
where the rules live.
"""

from __future__ import annotations

import email
import email.utils
import imaplib
import logging
import smtplib
import ssl
from dataclasses import dataclass
from datetime import datetime, timezone
from email.message import EmailMessage
from email.header import decode_header, make_header
from typing import Iterable

from anchorline.config import get_settings

log = logging.getLogger(__name__)

SMTP_HOST = "smtp.gmail.com"
SMTP_PORT = 465          # implicit TLS
IMAP_HOST = "imap.gmail.com"
IMAP_PORT = 993


def tls_context() -> ssl.SSLContext:
    """A verifying TLS context that does not depend on how Python was built.

    ssl.create_default_context() loads whatever CA store the interpreter was
    compiled to look at. On a python.org macOS build that store is empty until
    somebody runs Install Certificates.command, so every stdlib TLS connection
    fails with CERTIFICATE_VERIFY_FAILED -- while requests and httpx keep
    working, because they carry certifi. The result is a mail path that breaks
    on one machine and not another, for a reason that looks nothing like its
    cause: the error names a certificate, so it reads as a rejected credential.

    Verification stays on. We only make the trust store explicit.
    """
    try:
        import certifi
    except ImportError:
        return ssl.create_default_context()
    return ssl.create_default_context(cafile=certifi.where())


class MailError(RuntimeError):
    pass


@dataclass(frozen=True)
class InboundEmail:
    uid: str
    message_id: str
    from_address: str
    from_name: str
    subject: str
    body: str
    received_at: datetime

    @property
    def sender_domain(self) -> str:
        return self.from_address.rpartition("@")[2].lower()


def _decode(value: str | None) -> str:
    if not value:
        return ""
    try:
        return str(make_header(decode_header(value)))
    except Exception:
        return value


def _plain_text(message: email.message.Message) -> str:
    """The readable body, preferring text/plain and ignoring attachments."""
    if not message.is_multipart():
        payload = message.get_payload(decode=True) or b""
        return payload.decode(message.get_content_charset() or "utf-8", "replace")

    fallback = ""
    for part in message.walk():
        if part.get_content_maintype() == "multipart":
            continue
        if "attachment" in (part.get("Content-Disposition") or ""):
            continue
        charset = part.get_content_charset() or "utf-8"
        text = (part.get_payload(decode=True) or b"").decode(charset, "replace")
        if part.get_content_type() == "text/plain":
            return text
        if part.get_content_type() == "text/html" and not fallback:
            fallback = text
    return fallback


class Mailer:
    def __init__(
        self,
        address: str | None = None,
        app_password: str | None = None,
        *,
        timeout: float = 30.0,
    ) -> None:
        s = get_settings()
        self.address = address if address is not None else s.gmail_address
        self.app_password = (
            app_password if app_password is not None else s.gmail_app_password
        )
        self.timeout = timeout

        if not self.address:
            raise MailError("GMAIL_ADDRESS is not set.")
        if not self.app_password:
            raise MailError(
                "GMAIL_APP_PASSWORD is not set. Generate one at "
                "https://myaccount.google.com/apppasswords (two-step "
                "verification must be on first) and put it in .env."
            )

    # -- out ---------------------------------------------------------------

    def send(
        self,
        *,
        to: str | Iterable[str],
        subject: str,
        text: str,
        html: str | None = None,
        sender_name: str = "Anchorline Capital Pilot",
    ) -> str:
        recipients = [to] if isinstance(to, str) else list(to)
        if not recipients:
            raise MailError("No recipient given.")

        message = EmailMessage()
        message["From"] = email.utils.formataddr((sender_name, self.address))
        message["To"] = ", ".join(recipients)
        message["Subject"] = subject
        message["Date"] = email.utils.formatdate(localtime=True)
        message["Message-ID"] = email.utils.make_msgid(domain="anchorline.local")
        message.set_content(text)
        if html:
            message.add_alternative(html, subtype="html")

        try:
            context = tls_context()
            with smtplib.SMTP_SSL(
                SMTP_HOST, SMTP_PORT, timeout=self.timeout, context=context
            ) as server:
                server.login(self.address, self.app_password)
                server.send_message(message)
        except smtplib.SMTPAuthenticationError as e:
            raise MailError(
                "Gmail rejected the app password. Check GMAIL_ADDRESS and "
                f"GMAIL_APP_PASSWORD (spaces are fine, Gmail strips them): {e}"
            ) from e
        except (smtplib.SMTPException, OSError) as e:
            raise MailError(f"Could not send: {e}") from e

        log.info("sent %r to %s", subject, ", ".join(recipients))
        return message["Message-ID"]

    # -- in ----------------------------------------------------------------

    def fetch_unread(self, *, limit: int = 50, mark_read: bool = False) -> list[InboundEmail]:
        """Unread messages in the inbox, oldest first.

        Oldest first on purpose: if two mandate changes arrive between cycles,
        they have to be applied in the order they were sent, or the earlier one
        wins and nobody can see why.
        """
        try:
            with imaplib.IMAP4_SSL(IMAP_HOST, IMAP_PORT, timeout=self.timeout,
                          ssl_context=tls_context()) as imap:
                imap.login(self.address, self.app_password)
                imap.select("INBOX")

                status, data = imap.search(None, "UNSEEN")
                if status != "OK":
                    raise MailError(f"IMAP search failed: {status}")

                uids = (data[0] or b"").split()[:limit]
                out: list[InboundEmail] = []
                for uid in uids:
                    # BODY.PEEK leaves the message unread; marking it read is a
                    # separate, deliberate step once it has been handled.
                    status, payload = imap.fetch(uid, "(BODY.PEEK[])")
                    if status != "OK" or not payload or not payload[0]:
                        continue
                    out.append(self._parse(uid.decode(), payload[0][1]))

                if mark_read and uids:
                    imap.store(b",".join(uids), "+FLAGS", "\\Seen")
                return out

        except imaplib.IMAP4.error as e:
            raise MailError(
                "Gmail rejected the IMAP login. An app password is required, and "
                f"IMAP must be enabled in Gmail settings: {e}"
            ) from e
        except OSError as e:
            raise MailError(f"Could not reach Gmail over IMAP: {e}") from e

    def mark_read(self, uids: Iterable[str]) -> None:
        uids = list(uids)
        if not uids:
            return
        with imaplib.IMAP4_SSL(IMAP_HOST, IMAP_PORT, timeout=self.timeout,
                          ssl_context=tls_context()) as imap:
            imap.login(self.address, self.app_password)
            imap.select("INBOX")
            imap.store(",".join(uids).encode(), "+FLAGS", "\\Seen")

    @staticmethod
    def _parse(uid: str, raw: bytes) -> InboundEmail:
        message = email.message_from_bytes(raw)
        name, address = email.utils.parseaddr(message.get("From", ""))

        received_at = datetime.now(timezone.utc)
        if message.get("Date"):
            try:
                parsed = email.utils.parsedate_to_datetime(message["Date"])
                if parsed:
                    received_at = (
                        parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
                    )
            except (TypeError, ValueError):
                pass

        return InboundEmail(
            uid=uid,
            message_id=message.get("Message-ID", "") or "",
            from_address=address.lower(),
            from_name=_decode(name),
            subject=_decode(message.get("Subject")),
            body=_plain_text(message).strip(),
            received_at=received_at,
        )

    def check(self) -> str:
        """Prove both directions work, without sending anything to anyone."""
        context = tls_context()
        with smtplib.SMTP_SSL(SMTP_HOST, SMTP_PORT, timeout=self.timeout, context=context) as s:
            s.login(self.address, self.app_password)
        with imaplib.IMAP4_SSL(IMAP_HOST, IMAP_PORT, timeout=self.timeout,
                          ssl_context=tls_context()) as i:
            i.login(self.address, self.app_password)
            i.select("INBOX")
            status, data = i.search(None, "ALL")
            count = len((data[0] or b"").split()) if status == "OK" else 0
        return f"SMTP and IMAP both authenticated as {self.address}; {count} messages in INBOX"

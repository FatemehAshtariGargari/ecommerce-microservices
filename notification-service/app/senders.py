"""Delivery channels. Each sender raises an exception on failure; the processor handles retries."""
import logging
import smtplib
from email.message import EmailMessage
from typing import Protocol

from . import config

log = logging.getLogger(__name__)


class Sender(Protocol):
    channel: str

    def send(self, to: str, subject: str, body: str) -> None: ...


class EmailSender:
    channel = "email"

    def send(self, to: str, subject: str, body: str) -> None:
        if not config.SMTP_HOST:
            log.info("[console e-mail] to=%s subject=%s", to, subject)
            return
        msg = EmailMessage()
        msg["From"], msg["To"], msg["Subject"] = config.SMTP_FROM, to, subject
        msg.set_content(body)
        with smtplib.SMTP(config.SMTP_HOST, config.SMTP_PORT, timeout=5) as smtp:
            smtp.send_message(msg)


class SmsSender:
    """Simulated SMS gateway: a real deployment would call Twilio/another provider here."""

    channel = "sms"

    def send(self, to: str, subject: str, body: str) -> None:
        log.info("[simulated SMS] to=%s text=%s", to, subject)

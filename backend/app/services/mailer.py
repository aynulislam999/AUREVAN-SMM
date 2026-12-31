"""Email through Resend (HTTPS) or SMTP. Returns False when neither is configured."""
import logging
import smtplib
from email.message import EmailMessage

import httpx2

log = logging.getLogger("aurevan.mail")
outbox = None  # tests set a list here


def configured(cfg):
    return outbox is not None or bool(cfg.mail_from and (cfg.resend_key or cfg.smtp_host))


def send(cfg, to, subject, body):
    if outbox is not None:
        outbox.append((to, subject, body))
        return True
    if not configured(cfg):
        return False
    try:
        if cfg.resend_key:
            httpx2.post("https://api.resend.com/emails", timeout=20,
                        headers={"Authorization": f"Bearer {cfg.resend_key}"},
                        json={"from": cfg.mail_from, "to": [to], "subject": subject, "text": body}).raise_for_status()
        else:
            m = EmailMessage()
            m["From"], m["To"], m["Subject"] = cfg.mail_from, to, subject
            m.set_content(body)
            with smtplib.SMTP(cfg.smtp_host, cfg.smtp_port, timeout=20) as s:
                s.starttls()
                if cfg.smtp_user:
                    s.login(cfg.smtp_user, cfg.smtp_password)
                s.send_message(m)
        return True
    except Exception as exc:
        log.error("mail failed: %s", type(exc).__name__)
        return False

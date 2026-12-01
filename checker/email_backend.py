"""Email backend that reads the sender address + passcode from the admin-panel settings at send time.

* address + passcode set (admin panel or EMAIL_HOST_USER/EMAIL_HOST_PASSWORD in .env) -> real SMTP.
* nothing set -> falls back to printing the mail in the server log, with a clear warning.
* connects over IPv4 first (a missing IPv6 route is a common cause of "Network is unreachable"),
  and if the configured port can't be reached, automatically tries the other Gmail port (587 <-> 465).
* a failed send never crashes the page; the reason is logged and shown on the admin dashboard.
"""
import errno
import logging
import smtplib
import socket
import threading

from django.conf import settings
from django.core.mail import EmailMessage
from django.core.mail.backends import console, smtp
from django.core.mail.backends.base import BaseEmailBackend

logger = logging.getLogger(__name__)

SSL_PORTS = {465}                  # these ports use implicit SSL, every other port uses STARTTLS
ALT_PORTS = {587: 465, 465: 587}   # tried automatically when the configured port can't be reached
CONNECT_TIMEOUT = 8


def current_config():
    """(user, password, host, port) from the DB settings, falling back to .env values."""
    user = pwd = host = ""
    port = None
    try:
        from .models import SystemSettings
        cfg = SystemSettings.load()
        user, pwd, host, port = cfg.email_host_user, cfg.email_host_password, cfg.email_host, cfg.email_port
    except Exception:  # noqa - e.g. DB not migrated yet
        pass
    user = (user or settings.EMAIL_HOST_USER or "").strip()
    pwd = (pwd or settings.EMAIL_HOST_PASSWORD or "").replace(" ", "")   # Google shows app passwords with spaces
    host = (host or settings.EMAIL_HOST or "smtp.gmail.com").strip()
    port = int(port or settings.EMAIL_PORT or 587)
    return user, pwd, host, port


def is_configured():
    user, pwd, _h, _p = current_config()
    return bool(user and pwd)


# ----------------------------------------------------------------- connecting
class ConnectFailed(OSError):
    """Could not open a TCP connection. `attempts` lists what was tried, for the admin to read."""

    def __init__(self, host, port, attempts):
        self.host, self.port, self.attempts = host, port, attempts
        super().__init__(f"Could not connect to {host}:{port} ({'; '.join(attempts)})")


def _connect(host, port, timeout=CONNECT_TIMEOUT):
    attempts = []
    for family, label in ((socket.AF_INET, "IPv4"), (socket.AF_INET6, "IPv6")):
        try:
            infos = socket.getaddrinfo(host, port, family, socket.SOCK_STREAM)
        except socket.gaierror as exc:
            attempts.append(f"{label}: no address found ({exc.strerror or exc})")
            continue
        for af, kind, proto, _canon, addr in infos[:2]:
            sock = socket.socket(af, kind, proto)
            sock.settimeout(timeout)
            try:
                sock.connect(addr)
                return sock
            except OSError as exc:
                sock.close()
                attempts.append(f"{label} {addr[0]}:{port} -> {exc.strerror or exc}")
    raise ConnectFailed(host, port, attempts)


class _SMTP(smtplib.SMTP):
    def _get_socket(self, host, port, timeout):
        return _connect(host, port, timeout)


class _SMTP_SSL(smtplib.SMTP_SSL):
    def _get_socket(self, host, port, timeout):
        return self.context.wrap_socket(_connect(host, port, timeout), server_hostname=self._host)


class _SMTPBackend(smtp.EmailBackend):
    @property
    def connection_class(self):
        return _SMTP_SSL if self.use_ssl else _SMTP


def _backend(user, pwd, host, port):
    ssl_ = port in SSL_PORTS
    return _SMTPBackend(host=host, port=port, username=user, password=pwd, use_ssl=ssl_, use_tls=not ssl_,
                        timeout=CONNECT_TIMEOUT, fail_silently=False)


def open_connection(user, pwd, host, port):
    """Returns (opened_backend, port_used). Tries the alternate port if the first can't be reached at all."""
    backend = _backend(user, pwd, host, port)
    try:
        backend.open()
        return backend, port
    except smtplib.SMTPException:
        raise                                     # reached the server (e.g. bad passcode): another port won't help
    except OSError as first:
        alt = ALT_PORTS.get(port)
        if alt is None:
            raise
        backend2 = _backend(user, pwd, host, alt)
        try:
            backend2.open()
            return backend2, alt
        except smtplib.SMTPException:
            raise
        except OSError as second:
            if isinstance(first, ConnectFailed) and isinstance(second, ConnectFailed):
                raise ConnectFailed(host, port, first.attempts + second.attempts) from None
            raise first


def _is_network_error(exc):
    if isinstance(exc, smtplib.SMTPException):
        return False
    return isinstance(exc, ConnectFailed) or (isinstance(exc, OSError) and (
        exc.errno in (errno.ENETUNREACH, errno.EHOSTUNREACH, errno.ETIMEDOUT, errno.ECONNREFUSED, errno.ECONNRESET)
        or isinstance(exc, (socket.timeout, TimeoutError, socket.gaierror))))


def internet_check():
    """True if this machine can open an outgoing connection to the internet at all (not mail-specific)."""
    for host, port in (("1.1.1.1", 443), ("8.8.8.8", 53)):
        try:
            socket.create_connection((host, port), 4).close()
            return True
        except OSError:
            continue
    return False


def friendly_error(exc, host, port):
    if isinstance(exc, smtplib.SMTPAuthenticationError):
        return ("The mail server rejected the login. For Gmail you must use a 16-character App Password "
                "(Google Account > Security > 2-Step Verification > App passwords), not your normal password.")
    if isinstance(exc, smtplib.SMTPRecipientsRefused):
        return "The mail server refused the recipient address."
    if isinstance(exc, smtplib.SMTPSenderRefused):
        return "The mail server refused the sender address. Use the same email address you log in with."
    if _is_network_error(exc):
        detail = "; ".join(exc.attempts) if isinstance(exc, ConnectFailed) else str(exc)
        return (f"Could not connect to the mail server {host} (tried port {port} and the alternate port). "
                "This computer or hosting account cannot make outgoing mail connections: the internet may be down, "
                "or a firewall, VPN, ISP or hosting provider is blocking SMTP. "
                "Try another network (for example a phone hotspot). On shared hosting use your host's own mail server "
                "(mail.yourdomain.com or localhost) with your mailbox password. "
                f"Details: {detail}")
    return f"{type(exc).__name__}: {exc}"


def _record(error=""):
    try:
        from .models import SystemSettings
        cfg = SystemSettings.load()
        if cfg.email_last_error != error[:600]:
            cfg.email_last_error = error[:600]
            cfg.save(update_fields=["email_last_error"])
    except Exception:  # noqa
        pass


# ----------------------------------------------------------------- the Django backend
def _deliver(email_messages, in_thread=False):
    """Really send the messages. Failures are logged and shown on the admin dashboard, never raised."""
    user, pwd, host, port = current_config()
    for m in email_messages:   # providers only accept the authenticated/verified account as sender
        m.from_email = f"{settings.EMAIL_FROM_NAME} <{user}>"
    backend = None
    try:
        backend, used = open_connection(user, pwd, host, port)
        sent = backend.send_messages(email_messages)
    except Exception as exc:  # noqa - never crash a signup / password-reset page over email trouble
        msg = friendly_error(exc, host, port)
        logger.error("Email sending failed: %s", msg)
        _record(msg)
        return 0
    finally:
        if backend is not None:
            backend.close()
        if in_thread:
            from django.db import connection
            connection.close()
    if used != port:   # the alternate port works from here: remember it so later mails are instant
        try:
            from .models import SystemSettings
            cfg = SystemSettings.load()
            cfg.email_port = used
            cfg.save(update_fields=["email_port"])
            logger.warning("Port %s could not be reached; switched the saved SMTP port to %s.", port, used)
        except Exception:  # noqa
            pass
    _record("")
    return sent


class DatabaseEmailBackend(BaseEmailBackend):
    def send_messages(self, email_messages):
        user, pwd, _host, _port = current_config()
        if not (user and pwd):
            logger.warning("EMAIL NOT CONFIGURED - printing instead of sending. "
                           "Set your email address and passcode in Admin Panel -> System Settings -> Email.")
            return console.EmailBackend(fail_silently=self.fail_silently).send_messages(email_messages)
        messages = list(email_messages)
        if settings.EMAIL_ASYNC:
            # Sent in the background: a blocked mail port takes ~16 s to give up and must not hold a page up.
            threading.Thread(target=_deliver, args=(messages, True), daemon=True).start()
            return len(messages)
        return _deliver(messages)


def send_test(to, user, pwd, host, port):
    pwd = (pwd or "").replace(" ", "")
    if not (user and pwd):
        return {"ok": False, "message": "Enter your email address and passcode first."}
    if not to:
        return {"ok": False, "message": "Enter an address to send the test to."}
    backend = None
    try:
        backend, used = open_connection(user, pwd, host, port)
        EmailMessage("PlagCheck Pro test email",
                     "Your email settings work. Signup and password-reset emails will now be delivered.",
                     f"{settings.EMAIL_FROM_NAME} <{user}>", [to], connection=backend).send()
    except Exception as exc:  # noqa
        msg = friendly_error(exc, host, port)
        if _is_network_error(exc):
            msg += (" INTERNET CHECK: this computer CAN reach the internet, so your network is blocking the mail "
                    "ports (587/465). This is common on college, office and some home networks and on VPNs. Try "
                    "another network such as a phone hotspot." if internet_check() else
                    " INTERNET CHECK: this computer has NO working internet connection right now. Fix the "
                    "connection first (Wi-Fi, VPN, firewall, or the Docker/VM network settings).")
        return {"ok": False, "message": msg}
    finally:
        if backend is not None:
            backend.close()
    note = "" if used == port else f" Port {port} was unreachable, so port {used} was used; set the port to {used} and save."
    return {"ok": True, "message": f"Test email sent to {to}. Check the inbox (and the spam folder).{note}"}

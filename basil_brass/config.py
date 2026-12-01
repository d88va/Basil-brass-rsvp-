from __future__ import annotations

import logging
import os
from dataclasses import dataclass

from .adapters.base import EmailAdapter
from .classifier import AnthropicClassifier, Classifier
from .clock import load_clock
from .db import Database
from .engine import Engine
from .mailer import Mailer
from .runner import Runner

log = logging.getLogger("basil_brass.config")


@dataclass
class Config:
    adapter: str = "mock"
    gmail_address: str = ""
    gmail_app_password: str = ""
    google_client_id: str = ""
    google_client_secret: str = ""
    google_refresh_token: str = ""
    resend_api_key: str = ""
    resend_from: str = ""
    gemini_api_key: str = ""
    gemini_model: str = "gemini-2.5-flash"
    classifier_model: str = "claude-haiku-5-5"
    db_path: str = "basil_brass.db"
    database_url: str = ""
    serverless: bool = False
    admin_password: str = ""
    public_access: bool = False
    enable_gmail_setup: bool = False
    max_guests_public: int = 30
    max_running_public: int = 2
    cron_secret: str = ""
    time_scale: float = 1.0
    tick_seconds: float = 10.0
    poll_seconds: float = 10.0


def load_config(env=None) -> Config:
    e = os.environ if env is None else env
    return Config(
        adapter=e.get("ADAPTER", "mock").strip().lower(),
        gmail_address=e.get("GMAIL_ADDRESS", ""),
        gmail_app_password=e.get("GMAIL_APP_PASSWORD", ""),
        google_client_id=e.get("GOOGLE_CLIENT_ID", ""),
        google_client_secret=e.get("GOOGLE_CLIENT_SECRET", ""),
        google_refresh_token=e.get("GOOGLE_REFRESH_TOKEN", ""),
        resend_api_key=e.get("RESEND_API_KEY", ""),
        resend_from=e.get("RESEND_FROM", ""),
        gemini_api_key=e.get("GEMINI_API_KEY", ""),
        gemini_model=e.get("GEMINI_MODEL", "gemini-2.5-flash"),
        classifier_model=e.get("CLASSIFIER_MODEL", "claude-haiku-5-5"),
        db_path=e.get("DB_PATH", "basil_brass.db"),
        database_url=e.get("DATABASE_URL", ""),
        serverless=bool(e.get("VERCEL")),
        admin_password=e.get("ADMIN_PASSWORD", ""),
        public_access=e.get("PUBLIC_ACCESS", "").strip().lower() in ("1", "true", "yes"),
        enable_gmail_setup=e.get("ENABLE_GMAIL_SETUP", "").strip().lower() in ("1", "true", "yes"),
        max_guests_public=int(e.get("MAX_GUESTS_PUBLIC", "30") or 30),
        max_running_public=int(e.get("MAX_RUNNING_PUBLIC", "2") or 2),
        cron_secret=e.get("CRON_SECRET", ""),
        time_scale=float(e.get("TIME_SCALE", "1") or 1),
        tick_seconds=float(e.get("TICK_SECONDS", "10") or 10),
        poll_seconds=float(e.get("POLL_SECONDS", "10") or 10),
    )


def build_adapter(cfg: Config) -> EmailAdapter:
    if cfg.adapter == "gmail":
        from .adapters.gmail import GmailAdapter
        if not (cfg.gmail_address and cfg.gmail_app_password):
            raise RuntimeError("ADAPTER=gmail needs GMAIL_ADDRESS and GMAIL_APP_PASSWORD in .env")
        return GmailAdapter(cfg.gmail_address, cfg.gmail_app_password)
    if cfg.adapter == "gmail_oauth":
        from .adapters.gmail_oauth import GmailOAuthAdapter
        if not all((cfg.gmail_address, cfg.google_client_id, cfg.google_client_secret, cfg.google_refresh_token)):
            raise RuntimeError("ADAPTER=gmail_oauth needs GMAIL_ADDRESS, GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET, "
                               "GOOGLE_REFRESH_TOKEN")
        return GmailOAuthAdapter(cfg.gmail_address, cfg.google_client_id, cfg.google_client_secret,
                                 cfg.google_refresh_token)
    if cfg.adapter == "resend":
        from .adapters.resend import ResendAdapter
        if not (cfg.resend_api_key and cfg.resend_from):
            raise RuntimeError("ADAPTER=resend needs RESEND_API_KEY and RESEND_FROM")
        return ResendAdapter(cfg.resend_api_key, cfg.resend_from)
    from .adapters.mock import MockAdapter
    return MockAdapter()


def build_classifier(cfg: Config, env=None) -> Classifier:
    e = os.environ if env is None else env
    if e.get("ANTHROPIC_API_KEY"):
        return AnthropicClassifier(model=cfg.classifier_model)
    if cfg.gemini_api_key:
        from .classifier import GeminiClassifier
        return GeminiClassifier(cfg.gemini_api_key, cfg.gemini_model)
    if cfg.adapter == "mock":
        from .fake_classifier import KeywordClassifier
        log.warning("No ANTHROPIC_API_KEY: using the offline keyword classifier (mock mode only)")
        return KeywordClassifier()
    raise RuntimeError("ANTHROPIC_API_KEY or GEMINI_API_KEY is required to classify guest replies")


def build_engine(cfg: Config) -> tuple[Engine, Runner]:
    if cfg.serverless and not cfg.database_url:
        raise RuntimeError("DATABASE_URL (Neon Postgres) is required on Vercel: the filesystem is read-only")
    db = Database(cfg.database_url or cfg.db_path)
    clock = load_clock(db, cfg.time_scale)
    adapter = build_adapter(cfg)
    mailer = Mailer(db, adapter, clock)
    n = mailer.recover()
    if n:
        log.warning("%s outbox row(s) were mid-send at last shutdown; marked 'unknown' and will NOT be resent", n)
    engine = Engine(db, adapter, mailer, clock, build_classifier(cfg))
    if cfg.public_access:
        engine.max_guests, engine.max_running_events = cfg.max_guests_public, cfg.max_running_public
    return engine, Runner(engine, cfg.time_scale, cfg.poll_seconds, cfg.tick_seconds)

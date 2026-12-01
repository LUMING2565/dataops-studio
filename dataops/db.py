"""SQLite storage: isolated in-memory public sessions or opt-in persistent local mode."""
import os
from pathlib import Path
import re
import secrets
import threading
import time

from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from .models import Base

# Public is the safe default, including on Streamlit Community Cloud.
# Set DATAOPS_MODE=local before launch to opt into persistent local SQLite.
MODE = os.getenv('DATAOPS_MODE', 'public').lower()
if MODE not in ('public', 'local'):
    raise ValueError('DATAOPS_MODE must be public or local')
DB_URL = os.getenv('DATAOPS_DATABASE_URL', f"sqlite:///{Path('dataops.db').resolve().as_posix()}")
SESSION_TTL_SECONDS = 2 * 60 * 60
MAX_PUBLIC_SESSIONS = 64
_TOKEN_PATTERN = re.compile(r'^[A-Za-z0-9_-]{43}$')
_lock = threading.RLock()
# Tokens and data remain in process memory only. No incoming token can create a chosen session.
_public_sessions = {}
_local_engine = None


def _make_engine(url, memory=False):
    kwargs = {'connect_args': {'check_same_thread': False}} if url.startswith('sqlite') else {}
    if memory:
        kwargs['poolclass'] = StaticPool
    engine = create_engine(url, **kwargs)
    if url.startswith('sqlite'):
        @event.listens_for(engine, 'connect')
        def _foreign_keys(connection, record):
            cursor = connection.cursor()
            cursor.execute('PRAGMA foreign_keys=ON')
            cursor.close()
    return engine


def _initialize(engine):
    Base.metadata.create_all(engine)
    from .services import ensure_error_types
    with sessionmaker(bind=engine, expire_on_commit=False)() as session:
        ensure_error_types(session)
        session.commit()


def _public_engine(incoming_token, now=None):
    """Resolve only a server-issued token, create a fresh token otherwise.

    Capacity is bounded; expired sessions are dropped on the next request. Tokens
    function as bearer credentials: anyone given the URL can access that session.
    """
    timestamp = time.monotonic() if now is None else now
    with _lock:
        expired = [token for token, (_, touched) in _public_sessions.items()
                   if timestamp - touched >= SESSION_TTL_SECONDS]
        for token in expired:
            old_engine, _ = _public_sessions.pop(token)
            old_engine.dispose()
        if (isinstance(incoming_token, str) and _TOKEN_PATTERN.fullmatch(incoming_token)
                and incoming_token in _public_sessions):
            engine, _ = _public_sessions[incoming_token]
            _public_sessions[incoming_token] = (engine, timestamp)
            return incoming_token, engine
        if len(_public_sessions) >= MAX_PUBLIC_SESSIONS:
            raise RuntimeError('演示会话已满，请稍后重试。')
        token = secrets.token_urlsafe(32)
        while token in _public_sessions:
            token = secrets.token_urlsafe(32)
        engine = _make_engine('sqlite://', memory=True)
        _initialize(engine)
        _public_sessions[token] = (engine, timestamp)
        return token, engine


def _current_engine():
    global _local_engine
    if MODE == 'local':
        with _lock:
            if _local_engine is None:
                _local_engine = _make_engine(DB_URL)
                _initialize(_local_engine)
            return _local_engine
    import streamlit as st
    token, engine = _public_engine(st.query_params.get('session'))
    if st.query_params.get('session') != token:
        st.query_params['session'] = token
    return engine


def init_db():
    _current_engine()


def get_session():
    return sessionmaker(bind=_current_engine(), expire_on_commit=False)()

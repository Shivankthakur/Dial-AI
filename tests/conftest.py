import importlib
import sys
import types
from pathlib import Path

import pytest


PROJECT_ROOT = Path(__file__).resolve().parents[1]


class _SessionState(dict):
    def __getattr__(self, name):
        try:
            return self[name]
        except KeyError as exc:
            raise AttributeError(name) from exc

    def __setattr__(self, name, value):
        self[name] = value


class _DummyContext:
    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


class FakeStreamlit(types.ModuleType):
    def __init__(self):
        super().__init__("streamlit")
        self.session_state = _SessionState()

    def cache_data(self, *args, **kwargs):
        def decorator(func):
            def wrapped(*func_args, **func_kwargs):
                return func(*func_args, **func_kwargs)

            wrapped.clear = lambda: None
            wrapped.__wrapped__ = func
            return wrapped

        return decorator

    def fragment(self, func=None, **kwargs):
        def decorator(inner):
            def wrapped(*args, **kwargs):
                return None

            wrapped.__wrapped__ = inner
            return wrapped

        if callable(func):
            return decorator(func)
        return decorator

    def columns(self, count):
        return tuple(_DummyContext() for _ in range(count))

    def spinner(self, *_args, **_kwargs):
        return _DummyContext()

    def expander(self, *_args, **_kwargs):
        return _DummyContext()

    def button(self, *_args, **_kwargs):
        return False

    def rerun(self):
        raise RuntimeError("rerun called")

    def __getattr__(self, _name):
        def noop(*_args, **_kwargs):
            return None

        return noop


@pytest.fixture
def dashboard_module(monkeypatch):
    fake_streamlit = FakeStreamlit()
    fake_streamlit_folium = types.ModuleType("streamlit_folium")
    fake_streamlit_folium.folium_static = lambda *_args, **_kwargs: None

    monkeypatch.syspath_prepend(str(PROJECT_ROOT))
    monkeypatch.chdir(PROJECT_ROOT)
    monkeypatch.setitem(sys.modules, "streamlit", fake_streamlit)
    monkeypatch.setitem(sys.modules, "streamlit_folium", fake_streamlit_folium)
    sys.modules.pop("dashboard", None)
    importlib.invalidate_caches()

    module = importlib.import_module("dashboard")
    yield module

    sys.modules.pop("dashboard", None)


@pytest.fixture
def sample_json_data():
    return {
        "fire": [
            {
                "case_number": 102,
                "location": "Austin, TX",
                "dispatch": "Engine 5",
                "situation": "Structure fire",
                "open_status": "open",
                "stack_rank": 2,
            }
        ],
        "medical": [
            {
                "case_number": "101",
                "location": "Dallas, TX",
                "dispatch": "Medic 2",
                "situation": "Cardiac arrest",
                "open_status": None,
                "stack_rank": "12",
            }
        ],
    }
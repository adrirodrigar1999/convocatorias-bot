import pytest

from bot.fuentes import web


@pytest.fixture(autouse=True)
def _sin_pausas(monkeypatch):
    """En los tests no hace falta esperar entre peticiones al mismo servidor."""
    monkeypatch.setattr(web, "PAUSA_DOMINIO", 0)

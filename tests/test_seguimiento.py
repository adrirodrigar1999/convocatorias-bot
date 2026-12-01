from datetime import date, datetime
from zoneinfo import ZoneInfo

from bot import main as M
from bot import seguimiento as S
from bot.fuentes import web
from bot.store import Store

HOY = date(2027, 1, 15)

SUMARIO = """<html><body><ul>
<li>LISTA PROVISIONAL DE PERSONAS ADMITIDAS Y EXCLUIDAS A LA CONVOCATORIA PARA LA PROVISIÓN EN PROPIEDAD,
 MEDIANTE CONCURSO-OPOSICIÓN LIBRE, DE UNA PLAZA DE TÉCNICO/A AUXILIAR INFORMÁTICA
 <a href="https://boletin.dguadalajara.es/boletin/pdf/pdf2027_100.pdf">PDF</a></li>
<li>BASES PARA UNA PLAZA DE TÉCNICO/A AUXILIAR DE INFORMÁTICA DEL AYUNTAMIENTO DE AZUQUECA
 <a href="https://boletin.dguadalajara.es/boletin/pdf/pdf2027_101.pdf">PDF</a></li>
<li>SUBVENCIONES PARA FIESTAS DE INTERÉS TURÍSTICO <a href="https://boletin.dguadalajara.es/boletin/pdf/pdf2027_102.pdf">PDF</a></li>
</ul></body></html>""".encode()

TABLON = """<html><body><table>
<tr><td>13-01-2027</td><td>Recursos Humanos</td><td>Tribunal y fecha primer ejercicio TAI</td>
<td><a href="https://www.dguadalajara.es/documents/tribunal-tai.pdf">Documento</a></td></tr>
<tr><td>12-01-2027</td><td>Recursos Humanos</td><td>Bolsa de Oficial Cerrajero</td>
<td><a href="https://www.dguadalajara.es/documents/cerrajero.pdf">Documento</a></td></tr>
</table></body></html>""".encode()


class R:
    def __init__(self, content):
        self.content, self.headers, self.status_code = content, {"content-type": "text/html"}, 200

    def raise_for_status(self):
        pass


PAGINAS = {"https://boletin.dguadalajara.es/": SUMARIO,
           "https://www.dguadalajara.es/web/guest/tablon-informativo": TABLON}


class Sesion:
    def get(self, url, headers=None, timeout=None, allow_redirects=True, verify=True):
        if url not in PAGINAS:
            raise RuntimeError(f"404 {url}")
        return R(PAGINAS[url])


def _proceso(**kw):
    datos = dict(id="tai", nombre="TAI Diputación", buscar=__import__("re").compile(r"auxiliar\W+(de\W+)?informatica|\btai\b"),
                 excluir=__import__("re").compile("ayuntamiento"), fuentes=["bop-guadalajara"],
                 urls=["https://www.dguadalajara.es/web/guest/tablon-informativo"])
    datos.update(kw)
    return S.Proceso(**datos)


def _preparar(monkeypatch, tmp_path):
    enviados = []
    monkeypatch.setattr(S.telegram, "enviar", lambda t, silencioso=False: enviados.append(t) or True)
    monkeypatch.setattr(S.requests, "Session", Sesion)
    monkeypatch.setattr(S, "cargar_fuentes", lambda: [
        web.Fuente("bop-guadalajara", "BOP Guadalajara", "boletin", "https://boletin.dguadalajara.es/")])
    return enviados, Store(str(tmp_path / "db.sqlite"))


def test_yaml_valido():
    procesos = S.cargar()
    assert procesos and all(p.fuentes or p.urls for p in procesos)
    assert S.coincide(procesos[0], "Lista provisional de admitidos, una plaza de TÉCNICO/A AUXILIAR INFORMÁTICA")


def test_avisa_admitidos_y_tablon_una_sola_vez(monkeypatch, tmp_path):
    enviados, store = _preparar(monkeypatch, tmp_path)
    assert S.revisar(store, HOY, procesos=[_proceso()]) == 2
    assert any("ADMITIDAS" in t for t in enviados)
    assert any("Tribunal y fecha primer ejercicio TAI" in t for t in enviados)
    assert not any("AZUQUECA" in t or "Cerrajero" in t or "SUBVENCIONES" in t for t in enviados)
    # la segunda pasada no repite
    assert S.revisar(store, HOY, procesos=[_proceso()]) == 0
    assert len(enviados) == 2


def test_proceso_caducado_no_se_mira(monkeypatch, tmp_path):
    enviados, store = _preparar(monkeypatch, tmp_path)
    assert S.revisar(store, HOY, procesos=[_proceso(hasta=date(2026, 12, 31))]) == 0
    assert enviados == []


def test_seguimiento_una_vez_al_dia(monkeypatch, tmp_path):
    llamadas = []
    monkeypatch.setattr(M.seguimiento, "revisar", lambda store, hoy, dry_run=False: llamadas.append(hoy) or 0)
    monkeypatch.setattr(M.config, "DB_PATH", str(tmp_path / "db.sqlite"))
    monkeypatch.setattr(M.config, "ULTIMO_SEGUIMIENTO_PATH", str(tmp_path / "seg.txt"))
    tz = ZoneInfo("Europe/Madrid")
    M.seguimiento_diario(datetime(2027, 1, 15, 7, 0, tzinfo=tz))    # antes de la hora: nada
    M.seguimiento_diario(datetime(2027, 1, 15, 10, 0, tzinfo=tz))
    M.seguimiento_diario(datetime(2027, 1, 15, 11, 0, tzinfo=tz))   # ya hecho hoy
    M.seguimiento_diario(datetime(2027, 1, 16, 10, 0, tzinfo=tz))
    assert llamadas == [date(2027, 1, 15), date(2027, 1, 16)]


# --- Código del proceso solo en el nombre del PDF (Ayto. de Las Rozas) ------------------------
LAS_ROZAS = """<html><body>
<h3>BO-03/2026 Bolsa de empleo temporal Ingeniero Técnico Informático</h3>
<ul>
<li><a href="https://www.lasrozas.es/sites/default/files/ANUNCIO%20LISTA%20PROVISIONAL%20BO-03-2026%2020261118%20firmado.pdf">Anuncio de listado provisional</a></li>
</ul>
<h3>BO-01/2026 Ingeniero Técnico Industrial</h3>
<ul>
<li><a href="https://www.lasrozas.es/sites/default/files/ANUNCIO%20LISTAS%20DEFINITIVAS%20ADMITIDOS%20Y%20EXCLUIDOS%20BO-01-2026.pdf">Anuncio de listas definitivas</a></li>
</ul>
</body></html>"""
URL_ROZAS = "https://www.lasrozas.es/el-ayuntamiento/Convocatorias-en-plazo"
DEFINITIVA = ('<li><a href="https://www.lasrozas.es/sites/default/files/ANUNCIO%20LISTAS%20DEFINITIVAS'
              '%20BO-03-2026%20firmado.pdf">Anuncio de listas definitivas</a></li>')


def _rozas():
    import re
    return S.Proceso(id="rozas", nombre="Bolsa ITI Las Rozas", fuentes=[], urls=[URL_ROZAS],
                     buscar=re.compile(r"\bbo-0?3[-/ ]2026\b"))


def test_codigo_en_el_nombre_del_pdf(monkeypatch, tmp_path):
    enviados, store = _preparar(monkeypatch, tmp_path)
    PAGINAS[URL_ROZAS] = LAS_ROZAS.encode()
    # primera vez: un único resumen con lo que ya hay (solo lo de BO-03)
    assert S.revisar(store, HOY, procesos=[_rozas()]) == 1
    assert "Empiezo a vigilar" in enviados[0] and "listado provisional" in enviados[0]
    assert "BO-01" not in enviados[0] and "definitivas" not in enviados[0]
    # sale la lista definitiva de BO-03: aviso
    PAGINAS[URL_ROZAS] = LAS_ROZAS.replace("</ul>", DEFINITIVA + "</ul>", 1).encode()
    assert S.revisar(store, HOY, procesos=[_rozas()]) == 1
    assert "Novedad en tu proceso" in enviados[-1] and "BO-03-2026" in enviados[-1]
    assert S.revisar(store, HOY, procesos=[_rozas()]) == 0


def test_pagina_dedicada_avisa_de_cualquier_enlace_nuevo(monkeypatch, tmp_path):
    import re
    enviados, store = _preparar(monkeypatch, tmp_path)
    url = "https://sede.ejemplo.es/proceso-tic"
    PAGINAS[url] = b'<ul><li><a href="/bases.pdf">Bases de la convocatoria</a></li></ul>'
    p = S.Proceso(id="tic", nombre="TIC", buscar=re.compile("(?!)"), paginas=[url])
    assert S.revisar(store, HOY, procesos=[p]) == 1 and "Empiezo a vigilar" in enviados[-1]
    PAGINAS[url] = (b'<ul><li><a href="/bases.pdf">Bases de la convocatoria</a></li>'
                    b'<li><a href="/admitidos.pdf">Lista provisional de admitidos y excluidos</a></li></ul>')
    assert S.revisar(store, HOY, procesos=[p]) == 1
    assert "Lista provisional de admitidos" in enviados[-1]


def test_boe(monkeypatch, tmp_path):
    import re
    enviados, store = _preparar(monkeypatch, tmp_path)
    monkeypatch.setattr(S, "_items_boe", lambda hoy: [
        web.Item("UNIVERSIDADES. Resolución de 10 de enero de 2027, de la Universidad de Zaragoza, por la que se "
                 "aprueba la relación de admitidos ... Escala de Técnicos Medios de Informática.", "https://boe.es/a"),
        web.Item("UNIVERSIDADES. Resolución de la Universidad de Zaragoza, Escala Administrativa.", "https://boe.es/b")])
    p = S.Proceso(id="unizar", nombre="Unizar", fuentes=["boe"],
                  buscar=re.compile(r"(?=.*universidad de zaragoza)(?=.*informatica)"))
    assert S.revisar(store, HOY, procesos=[p]) == 1 and "Técnicos Medios de Informática" in enviados[0]

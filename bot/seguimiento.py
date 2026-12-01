"""Seguimiento de procesos selectivos a los que te has presentado (seguimiento.yaml).

Una vez al día mira los boletines y tablones indicados y avisa de cualquier anuncio nuevo del proceso:
lista de admitidos, tribunal, fecha de examen, notas, bolsa... Todo lo que la búsqueda de convocatorias
descarta a propósito porque no abre plazo.
"""
import html
import logging
import urllib.parse
import os
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date

import requests
import yaml

from . import telegram
from .fuentes import boe, cargar_fuentes, web
from .modelo import Convocatoria

log = logging.getLogger(__name__)
RUTA = os.getenv("SEGUIMIENTO_PATH", os.path.join(os.path.dirname(__file__), "..", "seguimiento.yaml"))
NO_SEGUIR = r"(?!)"   # patrón que nunca casa: las URLs sueltas se leen tal cual, sin saltar a otras páginas


@dataclass
class Proceso:
    id: str
    nombre: str
    buscar: re.Pattern
    excluir: re.Pattern | None = None
    hasta: date | None = None
    fuentes: list = field(default_factory=list)
    urls: list = field(default_factory=list)
    paginas: list = field(default_factory=list)


def normalizar(s: str) -> str:
    s = unicodedata.normalize("NFKD", s.lower())
    return " ".join("".join(ch for ch in s if not unicodedata.combining(ch)).split())


def cargar(ruta: str = RUTA) -> list[Proceso]:
    if not os.path.exists(ruta):
        return []
    with open(ruta, encoding="utf-8") as fh:
        datos = yaml.safe_load(fh) or []
    procesos = []
    for d in datos:
        hasta = d.get("hasta")
        procesos.append(Proceso(
            id=d["id"], nombre=d["nombre"], buscar=re.compile(d["buscar"], re.I),
            excluir=re.compile(d["excluir"], re.I) if d.get("excluir") else None,
            hasta=date.fromisoformat(str(hasta)) if hasta else None,
            fuentes=list(d.get("fuentes") or []), urls=list(d.get("urls") or []),
            paginas=list(d.get("paginas") or []),
        ))
    return procesos


def coincide(p: Proceso, texto: str, url: str = "") -> bool:
    """El patrón se busca en el texto del anuncio y en el nombre del fichero enlazado: muchos
    ayuntamientos solo ponen el código del proceso en el PDF (p. ej. «...LISTA PROVISIONAL BO-03-2026.pdf»)."""
    ruta = urllib.parse.unquote(urllib.parse.urlsplit(url).path).replace("_", " ") if url else ""
    t = normalizar(f"{texto} {ruta}")
    return bool(p.buscar.search(t)) and not (p.excluir and p.excluir.search(t))


def _fuentes_de(p: Proceso, catalogo: dict) -> list[tuple[web.Fuente, bool]]:
    """(fuente, todo): con todo=True cada enlace nuevo es una novedad (página dedicada al proceso)."""
    fuentes = []
    for fid in p.fuentes:
        if fid == "boe":
            fuentes.append((web.Fuente(id="boe", nombre="BOE", tipo="boletin", url="boe"), False))
        elif fid in catalogo:
            fuentes.append((catalogo[fid], False))
        else:
            log.warning("Seguimiento %s: la fuente %s no está en fuentes.yaml", p.id, fid)
    for i, url in enumerate(p.urls):
        fuentes.append((web.Fuente(id=f"{p.id}-url{i}", nombre=url.split("/")[2], tipo="web", url=url,
                                   seguir=NO_SEGUIR, pdf=False), False))
    for i, url in enumerate(p.paginas):
        fuentes.append((web.Fuente(id=f"{p.id}-pag{i}", nombre=url.split("/")[2], tipo="web", url=url,
                                   seguir=NO_SEGUIR, pdf=False), True))
    return fuentes


_CACHE_BOE: dict = {}


def _items_boe(hoy: date) -> list[web.Item]:
    """Sumario II.B del BOE de hoy (solo títulos: basta para reconocer listas, tribunales, notas...)."""
    if hoy not in _CACHE_BOE:
        s = requests.Session()
        r = boe._get(s, boe.API_SUMARIO.format(fecha=hoy.strftime("%Y%m%d")))
        try:
            convs = [] if r.status_code == 404 else boe.parsear_sumario(r.content, hoy)
        except boe.SinBoletin:
            convs = []
        _CACHE_BOE[hoy] = [web.Item(f"{c.departamento}. {c.titulo}", c.url) for c in convs]
    return _CACHE_BOE[hoy]


def _obtener(f: web.Fuente, hoy: date) -> list[web.Item]:
    if f.id == "boe":
        return _items_boe(hoy)
    items, _ = web.obtener_crudo(f, requests.Session(), hoy)
    return items


def formatear(p: Proceso, f: web.Fuente, it: web.Item, hoy: date) -> str:
    return (f"📌 <b>Novedad en tu proceso</b>: {html.escape(p.nombre, quote=False)}\n\n"
            f"{html.escape(it.texto[:600], quote=False)}\n\n"
            f'🔗 <a href="{html.escape(it.url)}">Ver anuncio</a> ({html.escape(f.nombre, quote=False)}, '
            f"visto el {hoy:%d/%m/%Y})")


def formatear_inicio(p: Proceso, f: web.Fuente, items: list[web.Item]) -> str:
    lineas = [f"👀 <b>Empiezo a vigilar</b>: {html.escape(p.nombre, quote=False)}",
              f'En <a href="{html.escape(f.url)}">{html.escape(f.nombre, quote=False)}</a> ya hay '
              f"{len(items)} documento(s) publicados. A partir de ahora te aviso de los nuevos."]
    for it in items[:12]:
        lineas.append(f'• <a href="{html.escape(it.url)}">{html.escape(it.texto[:140], quote=False)}</a>')
    if len(items) > 12:
        lineas.append(f"… y {len(items) - 12} más")
    return "\n".join(lineas)


def revisar(store, hoy: date, dry_run: bool = False, procesos: list[Proceso] | None = None) -> int:
    """Devuelve cuántos avisos ha mandado (o mostrado, en dry_run)."""
    procesos = [p for p in (procesos if procesos is not None else cargar()) if not p.hasta or p.hasta >= hoy]
    if not procesos:
        return 0
    catalogo = {f.id: f for f in cargar_fuentes()}
    avisos = 0
    for p in procesos:
        ya_vigilado = bool(store and store.hay_seguimiento(p.id))
        for f, todo in _fuentes_de(p, catalogo):
            try:
                items = _obtener(f, hoy)
            except Exception as e:
                log.warning("Seguimiento %s: %s no responde (%s)", p.id, f.id, e)
                continue
            # Página propia del proceso (o tablón) que se mira por primera vez: lo que ya hay se resume
            # en un solo mensaje en vez de llegar como decenas de «novedades».
            primera = f.id != "boe" and f.tipo == "web" and (
                store.fuente_nueva(f.id) and (todo or not ya_vigilado) if store else False)
            vistos, nuevos = set(), []
            for it in items:
                texto = " ".join(it.texto.split())
                if it.nav or len(texto) < 15 or not (todo or coincide(p, texto, it.url)):
                    continue
                ident = f"seg:{p.id}:{web.Item(texto, it.url).clave}"
                if ident in vistos or (store and store.visto(ident)):
                    continue
                vistos.add(ident)
                it.texto = texto
                nuevos.append((ident, it))
            if primera:
                if nuevos and telegram.enviar(formatear_inicio(p, f, [it for _, it in nuevos]), silencioso=True):
                    avisos += 1
                for ident, it in nuevos:
                    store.guardar(Convocatoria(id=ident, fuente=f.nombre, fecha=hoy, departamento=p.nombre,
                                               titulo=it.texto, url=it.url), False, "seguimiento-inicial")
                store.fuente_ok(f.id)
                continue
            for ident, it in nuevos:
                mensaje = formatear(p, f, it, hoy)
                if dry_run:
                    print("\n" + "=" * 70 + "\n" + mensaje)
                    avisos += 1
                    continue
                if telegram.enviar(mensaje):
                    store.guardar(Convocatoria(id=ident, fuente=f.nombre, fecha=hoy, departamento=p.nombre,
                                               titulo=it.texto, url=it.url), True, "seguimiento")
                    avisos += 1
            if store and f.tipo == "web":
                store.fuente_ok(f.id)
    log.info("Seguimiento: %d avisos", avisos)
    return avisos

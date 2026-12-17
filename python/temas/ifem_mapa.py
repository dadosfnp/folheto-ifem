"""
Desenho dos mapas da página "Os Municípios no IFEM".

Quem gera os PNGs é `tools/gerar_mapas.py`; aqui fica o desenho e as
proporções que a legenda da página (desenhada em vetor por `ifem.py`) precisa
repetir: o raio das bolinhas por faixa de população e as cores dos quintis.
As duas pontas leem daqui, então mapa e legenda não têm como divergir.

O mapa é desenhado a partir dos dados, não de um print de tela:
  * território e divisas: a malha municipal do IBGE (um polígono por município);
  * uma bolinha por município, na cor do quintil de receita por habitante e no
    tamanho da faixa de população, como no mapa do site do IFEM.

Desenha em resolução 3x e reduz com filtro Lanczos: é o que deixa a borda das
bolinhas lisa (o ImageDraw do Pillow não suaviza).
"""
from __future__ import annotations

import math

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from core.tokens import FNP_QUINTIS

TERRA = (0xB7, 0xD9, 0x98)        # o verde do mapa do site do IFEM
DIVISA = (0xEE, 0xF4, 0xE6)       # divisa entre estados, clara sobre a terra
CONTORNO_BOLINHA = (255, 255, 255)

# Raio da bolinha por faixa de população, como fração da LARGURA do mapa.
# (limite superior de população, fração, rótulo da legenda)
FAIXAS_POP = (
    (200_000, 0.0100, "≤ 200 mil"),
    (500_000, 0.0145, "200–500 mil"),
    (float("inf"), 0.0205, "> 500 mil"),
)

SUPERAMOSTRAGEM = 3

# Tolerância (em graus) da simplificação da malha: TOLERANCIA de
# Subfinanciados/export_malha_inicio.py. Define o tamanho das frestas a tapar.
TOLERANCIA_MALHA = 0.06


def _fechar(mascara: Image.Image, passos: int) -> Image.Image:
    """Fechamento morfológico: dilata e erode `passos` pixels.

    Trabalha numa cópia com margem de `passos` pixels: sem ela, num estado
    pequeno (o fechamento cresce com o zoom) a dilatação batia na borda da
    imagem, a erosão não tinha como desfazer, e a silhueta ficava colada nela.
    """
    w, h = mascara.size
    m = Image.new("L", (w + 2 * passos, h + 2 * passos), 0)
    m.paste(mascara, (passos, passos))
    for _ in range(passos):
        m = m.filter(ImageFilter.MaxFilter(3))
    for _ in range(passos):
        m = m.filter(ImageFilter.MinFilter(3))
    return m.crop((passos, passos, passos + w, passos + h))


def quintil_rgb(q: int) -> tuple[int, int, int]:
    """Cor do quintil 1..5, a mesma paleta FNP_Q1..Q5 do resto do folheto."""
    cor = FNP_QUINTIS[q - 1]
    return tuple(int(round(v * 255)) for v in (cor.red, cor.green, cor.blue))


def raio_frac(populacao: float) -> float:
    return next(f for limite, f, _ in FAIXAS_POP if populacao <= limite)


def mercator(lon: float, lat: float) -> tuple[float, float]:
    """Web Mercator em graus, a projeção do mapa do site (Leaflet)."""
    return lon, math.degrees(math.log(math.tan(math.pi / 4 + math.radians(lat) / 2)))


def decodificar_malha(malha: dict) -> dict[str, list[tuple[float, float]]]:
    """malha_municipios.json -> {cod_ibge: [(lon, lat), ...]}.

    Formato do Subfinanciados: [x0, y0, dx1, dy1, ...] em 1/escala de grau,
    com diferenças a partir do segundo ponto.
    """
    esc = malha["escala"]
    out = {}
    for cod, arr in malha["m"].items():
        x, y = arr[0], arr[1]
        pts = [(x / esc, y / esc)]
        for i in range(2, len(arr) - 1, 2):
            x += arr[i]
            y += arr[i + 1]
            pts.append((x / esc, y / esc))
        out[str(cod)] = pts
    return out


def desenhar(poligonos: dict[str, list], pontos: list[tuple], largura_px: int,
             escala_raio: float = 1.0, divisas: dict[str, list[str]] | None = None
             ) -> Image.Image:
    """Desenha um mapa e devolve a imagem RGB (fundo branco).

    poligonos  {cod: [(lon, lat), ...]} do recorte (Brasil ou um estado)
    pontos     [(lon, lat, quintil, populacao)]
    escala_raio multiplica os raios de FAIXAS_POP (o quadro do estado é menor)
    divisas    {uf: [cod, ...]}: com ele, desenha a divisa entre estados
    """
    ss = SUPERAMOSTRAGEM
    proj = {c: [mercator(lo, la) for lo, la in pts] for c, pts in poligonos.items()}
    xs = [x for pts in proj.values() for x, _ in pts]
    ys = [y for pts in proj.values() for _, y in pts]
    minx, maxx, miny, maxy = min(xs), max(xs), min(ys), max(ys)

    r_max_frac = FAIXAS_POP[-1][1] * escala_raio
    margem = largura_px * (r_max_frac + 0.01)          # bolinha da borda cabe inteira
    s = (largura_px - 2 * margem) / (maxx - minx)       # px por grau, resolução final
    altura_px = int(round((maxy - miny) * s + 2 * margem))

    def tela(x, y, k=1.0):
        return ((x - minx) * s + margem) * k, ((maxy - y) * s + margem) * k

    W, H = largura_px * ss, altura_px * ss
    final = (largura_px, altura_px)

    # 1. Território, desenhado a 2x. A malha é simplificada por município, então
    # vizinhos deixam frestas de até ~2x a tolerância entre si; no quadro de um
    # estado, ampliado, elas viravam rachaduras brancas. Um fechamento
    # morfológico (dilata e erode o mesmo tanto) tapa as frestas sem engordar o
    # contorno do país.
    k = 2
    tam = (largura_px * k, altura_px * k)
    passos = max(1, math.ceil(TOLERANCIA_MALHA * s * k))
    terra = Image.new("L", tam, 0)
    dt = ImageDraw.Draw(terra)
    rotulos = Image.new("L", tam, 0) if divisas else None
    dr = ImageDraw.Draw(rotulos) if divisas else None
    uf_idx = ({cod: i for i, cods in enumerate(divisas.values(), 1) for cod in cods}
              if divisas else {})
    for cod, pts in proj.items():
        if len(pts) < 3:
            continue
        xy = [tela(x, y, k) for x, y in pts]
        dt.polygon(xy, fill=255)
        if dr is not None and cod in uf_idx:
            dr.polygon(xy, fill=uf_idx[cod])
    terra = _fechar(terra, passos)
    img = Image.composite(Image.new("RGB", final, TERRA), Image.new("RGB", final, "white"),
                          terra.resize(final, Image.LANCZOS))

    # 2. Divisas entre estados, a partir de um mapa de rótulos (um valor por
    # UF): a fresta entre dois municípios do MESMO estado não vira traço, só a
    # troca de rótulo. As frestas são preenchidas pelo rótulo vizinho antes, e
    # a costa (rótulo contra mar) fica sem traço.
    if divisas:
        rot = np.array(rotulos)
        for _ in range(passos):
            viz = np.array(Image.fromarray(rot).filter(ImageFilter.MaxFilter(3)))
            rot = np.where(rot == 0, viz, rot)
        borda = np.zeros(rot.shape, dtype=bool)
        borda[:, 1:] |= (rot[:, 1:] != rot[:, :-1]) & (rot[:, 1:] > 0) & (rot[:, :-1] > 0)
        borda[1:, :] |= (rot[1:, :] != rot[:-1, :]) & (rot[1:, :] > 0) & (rot[:-1, :] > 0)
        borda &= np.array(terra) > 0
        traco = Image.fromarray(borda.astype(np.uint8) * 255).filter(ImageFilter.MaxFilter(3))
        img = Image.composite(Image.new("RGB", final, DIVISA), img,
                              traco.resize(final, Image.LANCZOS))

    # 3. Bolinhas: as das faixas maiores por cima, como no mapa do site (a
    # capital não some sob os vizinhos). DENTRO da faixa, vale a ordem em que
    # os pontos chegam (o chamador manda por código IBGE, neutro em relação à
    # receita). Ordenar por população aqui seria um viés: as bolinhas têm o
    # mesmo tamanho na faixa, e os municípios médios, em geral de receita mais
    # baixa, cobririam os pequenos, em geral de receita alta. Foi o que pintou
    # de vermelho o RS, que tem 213 dos 497 municípios no 5º quintil.
    # Camada própria em 3x, reduzida com alfa pré-multiplicado para não
    # escurecer a borda.
    camada = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    dc = ImageDraw.Draw(camada)
    contorno = max(1, round(FAIXAS_POP[0][1] * escala_raio * W * 0.14))
    for lon, lat, q, pop in sorted(pontos, key=lambda p: raio_frac(p[3])):
        cx, cy = tela(*mercator(lon, lat), ss)
        r = raio_frac(pop) * escala_raio * W
        dc.ellipse([cx - r, cy - r, cx + r, cy + r], fill=quintil_rgb(q) + (255,),
                   outline=CONTORNO_BOLINHA + (255,), width=contorno)
    camada = camada.convert("RGBa").resize((largura_px, altura_px), Image.LANCZOS)
    img = img.convert("RGBA")
    img.alpha_composite(camada.convert("RGBA"))
    return img.convert("RGB")

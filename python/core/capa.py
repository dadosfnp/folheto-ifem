"""
Capa do folheto IFEM, em A5 retrato.

    ┌──────────────────┐
    │                  │
    │     mosaico      │  9×7 peças, quase de borda a borda
    │                  │
    │                  │
    │        Município  │  nome centrado sobre os rankings
    │        RANKING…  │
    │ IFEM    4.400ª   │  logo IFEM à esquerda, rankings à direita,
    │        RANKING…  │  números grandes na cor do quintil
    │          99ª     │
    │     logo FNP     │
    └──────────────────┘

Impressão: tudo o que dá para ser vetor é vetor. A arte de origem
(`indicadores_fnp_mapa_vivo.png`) tem só 1018 px, e desenhada inteira o contorno
das peças sai serrilhado no papel. Por isso `tools/gerar_capa_hd.py` mede a
geometria de cada peça (`capa_mosaico_hd.json`) e separa as fotos sem contorno
(`capa_mosaico_hd.jpg`, ~395 dpi). Aqui o recorte e o contorno de cada peça são
traçados em vetor e só a foto é raster. O logo FNP vem de um PNG de 2835 px
(`fnp_logo_positivo.png`) e o IFEM de um de 4459 px: os dois passam de 1000 dpi
no tamanho impresso.

Se os assets HD faltarem, a capa cai no recorte da arte antiga, que sai em
baixa resolução, e avisa em stderr.
"""
import json
import sys

from reportlab.lib import colors
from reportlab.pdfgen.canvas import FILL_NON_ZERO

from .tokens import (
    BLUE_DARK, MUTED, WHITE, ROOT_DIR,
    FONT_NUM_BOLD, FONT_TEXTO, FONT_TEXTO_SEMIBOLD,
)
from .fonts import F
from .paleta_ranking import cor_por_percentil
from .asset_cache import cached_image
from .components import draw_recorte


_DATA = ROOT_DIR / "data" / "ifem"
_MOSAICO_JPG = _DATA / "capa_mosaico_hd.jpg"
_MOSAICO_JSON = _DATA / "capa_mosaico_hd.json"
_FNP_LOGO = _DATA / "fnp_logo_positivo.png"
_FNP_LOGO_RATIO = 2835 / 1182         # w/h do PNG
_IFEM_MARCA = _DATA / "IFEM - MARCA-03.png"
_IFEM_MARCA_RATIO = 4459 / 1891       # w/h do PNG

# Fallback sem os assets HD: recortes da arte antiga, em pixels (origem no
# canto superior esquerdo). Medidos no PNG.
CAPA_PX = (1018, 1024)
CORTE_PX = (217, 140, 968, 724)       # colunas 3–11, linhas 2–8 do mosaico
LOGO_FNP_PX = (395, 945, 625, 1005)   # logo FNP do rodapé da arte

# Contorno das peças. A arte tem traço escuro com um filete claro por dentro;
# o vetor repete os dois.
COR_CONTORNO = colors.HexColor("#1A1A19")
TRACO_CONTORNO = 0.7                  # pt
TRACO_FILETE = 0.35                   # pt
RECUO_FILETE = 1.05                   # pt, da borda da peça ao eixo do filete

K_BEZIER = 0.5523                     # quarto de círculo em curva de Bézier

_MOSAICO_CACHE: dict = {}


def _br_int(v) -> str:
    return f"{int(v):,}".replace(",", ".")


def _avisar(msg: str) -> None:
    print(f"[aviso] {msg}", file=sys.stderr)


# ─── Mosaico ────────────────────────────────────────────────────────────────

def _mosaico_hd():
    """Geometria das peças (JSON) ou None se os assets HD faltarem."""
    if "meta" not in _MOSAICO_CACHE:
        meta = None
        if _MOSAICO_JPG.exists() and _MOSAICO_JSON.exists():
            meta = json.loads(_MOSAICO_JSON.read_text(encoding="utf-8"))
        else:
            _avisar("capa_mosaico_hd.jpg/.json não encontrados: capa em baixa "
                    "resolução. Rode python tools/gerar_capa_hd.py")
        _MOSAICO_CACHE["meta"] = meta
    return _MOSAICO_CACHE["meta"]


def _peca_path(path, x0, y0, x1, y1, r):
    """Acrescenta ao `path` um retângulo com um raio por canto.

    Coordenadas do PDF (y para cima). `r` vem na ordem do JSON: sup-esq,
    sup-dir, inf-dir, inf-esq. Cada canto é um quarto de círculo em Bézier: os
    pontos de controle ficam a K do caminho entre o início/fim do arco e o canto
    vivo, o que vale para qualquer canto com o mesmo cálculo."""
    tl, tr, br, bl = r

    def canto(px, py, kx, ky, qx, qy):
        # de (px,py) a (qx,qy), com (kx,ky) o canto vivo
        path.curveTo(px + K_BEZIER * (kx - px), py + K_BEZIER * (ky - py),
                     qx + K_BEZIER * (kx - qx), qy + K_BEZIER * (ky - qy),
                     qx, qy)

    path.moveTo(x0 + bl, y0)
    path.lineTo(x1 - br, y0)
    if br:
        canto(x1 - br, y0, x1, y0, x1, y0 + br)
    path.lineTo(x1, y1 - tr)
    if tr:
        canto(x1, y1 - tr, x1, y1, x1 - tr, y1)
    path.lineTo(x0 + tl, y1)
    if tl:
        canto(x0 + tl, y1, x0, y1, x0, y1 - tl)
    path.lineTo(x0, y0 + bl)
    if bl:
        canto(x0, y0 + bl, x0, y0, x0 + bl, y0)
    path.close()


def _pecas_em_pt(meta, x, y_topo, escala, recuo=0.0):
    """Peças do JSON (px, y para baixo) em pt do PDF, recuadas `recuo` pt."""
    for p in meta["pecas"]:
        x0 = x + p["x0"] * escala + recuo
        x1 = x + p["x1"] * escala - recuo
        y1 = y_topo - p["y0"] * escala - recuo
        y0 = y_topo - p["y1"] * escala + recuo
        if x1 - x0 <= 0 or y1 - y0 <= 0:
            continue
        r = [max(0.0, v * escala - recuo) for v in p["r"]]
        yield x0, y0, x1, y1, r


def _draw_mosaico(c, x, y_topo, w) -> float:
    """Desenha o mosaico com o topo em `y_topo` e largura `w`. Retorna a altura."""
    meta = _mosaico_hd()
    if meta is None:
        x0, y0, x1, y1 = CORTE_PX
        h = w * (y1 - y0) / (x1 - x0)
        art = _DATA / "indicadores_fnp_mapa_vivo.png"
        draw_recorte(c, art, CAPA_PX, CORTE_PX, x, y_topo - h, w)
        return h

    cw, ch = meta["tamanho_px"]
    escala = w / cw
    h = ch * escala

    c.saveState()
    # A última fileira continua abaixo do recorte: tudo fica preso nele.
    moldura = c.beginPath()
    moldura.rect(x, y_topo - h, w, h)
    c.clipPath(moldura, stroke=0, fill=0)

    # 1) Fotos, recortadas pela união das peças (um caminho só, uma imagem só).
    c.saveState()
    uniao = c.beginPath()
    for x0, y0, x1, y1, r in _pecas_em_pt(meta, x, y_topo, escala):
        _peca_path(uniao, x0, y0, x1, y1, r)
    c.clipPath(uniao, stroke=0, fill=0, fillMode=FILL_NON_ZERO)
    c.drawImage(str(_MOSAICO_JPG), x, y_topo - h, width=w, height=h)
    c.restoreState()

    # 2) Filete claro por dentro e traço escuro na borda, como na arte.
    c.setLineJoin(1)
    c.setStrokeColor(WHITE)
    c.setLineWidth(TRACO_FILETE)
    filete = c.beginPath()
    for x0, y0, x1, y1, r in _pecas_em_pt(meta, x, y_topo, escala, RECUO_FILETE):
        _peca_path(filete, x0, y0, x1, y1, r)
    c.drawPath(filete, stroke=1, fill=0)

    c.setStrokeColor(COR_CONTORNO)
    c.setLineWidth(TRACO_CONTORNO)
    contorno = c.beginPath()
    for x0, y0, x1, y1, r in _pecas_em_pt(meta, x, y_topo, escala, TRACO_CONTORNO / 2):
        _peca_path(contorno, x0, y0, x1, y1, r)
    c.drawPath(contorno, stroke=1, fill=0)
    c.restoreState()
    return h


# ─── Logos ──────────────────────────────────────────────────────────────────

def draw_logo_fnp(c, cx: float, y: float, w: float) -> float:
    """Logo FNP positivo centralizado em `cx`, base em `y`. Retorna a altura."""
    if _FNP_LOGO.exists():
        h = w / _FNP_LOGO_RATIO
        c.drawImage(cached_image(_FNP_LOGO), cx - w / 2, y, width=w, height=h,
                    mask="auto")
        return h
    _avisar("fnp_logo_positivo.png não encontrado: logo FNP em baixa resolução. "
            "Rode python tools/gerar_capa_hd.py")
    art = _DATA / "indicadores_fnp_mapa_vivo.png"
    return draw_recorte(c, art, CAPA_PX, LOGO_FNP_PX, cx - w / 2, y, w)


# ─── Capa ───────────────────────────────────────────────────────────────────

NOME_FS_MAX = 32          # nome do município, em uma linha
NOME_FS_MIN_1_LINHA = 26  # abaixo disto o nome quebra em duas linhas
NOME_FS_MAX_2_LINHAS = 30
NOME_FS_MIN = 16


def _quebra_nome(c, nome: str, largura: float) -> tuple[list[str], int]:
    """Linhas e corpo do nome do município para caber em `largura`.

    Uma linha enquanto couber a 26pt ou mais. Nomes compridos ("Vila Bela Da
    Santíssima Trindade" pede 379pt a 32pt, a coluna tem ~235pt) quebram em duas
    linhas no ponto que mais as equilibra, no maior corpo que couber."""
    fonte = F(FONT_NUM_BOLD)

    def larg(s, fs):
        return c.stringWidth(s, fonte, fs)

    for fs in range(NOME_FS_MAX, NOME_FS_MIN_1_LINHA - 1, -1):
        if larg(nome, fs) <= largura:
            return [nome], fs

    palavras = nome.split()
    if len(palavras) < 2:
        fs = NOME_FS_MIN_1_LINHA
        while fs > NOME_FS_MIN and larg(nome, fs) > largura:
            fs -= 1
        return [nome], fs

    linhas = min(([" ".join(palavras[:i]), " ".join(palavras[i:])]
                  for i in range(1, len(palavras))),
                 key=lambda ls: max(larg(l, NOME_FS_MAX) for l in ls))
    fs = NOME_FS_MAX_2_LINHAS
    while fs > NOME_FS_MIN and max(larg(l, fs) for l in linhas) > largura:
        fs -= 1
    return linhas, fs


def draw_capa_padrao(c, page_w: float, page_h: float, n_pagina: int,
                     tema_label: str,
                     municipio_nome: str,
                     uf: str,
                     ranking_pop: tuple = None,
                     ranking_rec_pc: tuple = None,
                     mapa_path=None,
                     seed: int = 13,
                     **_unused):
    c.setFillColor(WHITE)
    c.rect(0, 0, page_w, page_h, fill=1, stroke=0)

    margem = 6
    dir_x = page_w - margem - 4        # alinhamento direito do bloco de texto

    # 1) Mosaico no topo.
    mos_h = _draw_mosaico(c, margem, page_h - margem, page_w - 2 * margem)
    y_mos = page_h - margem - mos_h

    # 2) Logo FNP no pé.
    fnp_w = 92
    fnp_y = 18
    fnp_h = draw_logo_fnp(c, page_w / 2, fnp_y, fnp_w)

    if not (ranking_pop and ranking_rec_pc):
        return

    # Medidas do bloco de texto, para centralizá-lo entre o mosaico e o logo FNP.
    ifem_w = 150
    ifem_h = ifem_w / _IFEM_MARCA_RATIO
    col_x0 = margem + 4 + ifem_w + 14
    col_w = dir_x - col_x0
    col_cx = col_x0 + col_w / 2

    nome_linhas, nome_fs = _quebra_nome(c, municipio_nome, col_w)
    nome_entrelinha = nome_fs * 1.0

    rot_fs = 8
    num_fs = 40
    resto_fs = 10
    gap_nome = 30          # da base do nome ao primeiro rótulo
    gap_rot = 6            # do rótulo ao topo do número
    gap_item = 20          # da base do número ao próximo rótulo

    itens = (("RANKING POR RECEITA POR HABITANTE", ranking_rec_pc),
             ("RANKING POR POPULAÇÃO", ranking_pop))
    # Um tamanho de número para os dois, o maior que cabe na coluna.
    linhas = [(f"{_br_int(pos)}ª", f"de {_br_int(tot)} municípios") for _, (pos, tot) in itens]
    while num_fs > 24 and max(
            c.stringWidth(n, F(FONT_NUM_BOLD), num_fs) + 6 + c.stringWidth(r, F(FONT_TEXTO), resto_fs)
            for n, r in linhas) > col_w:
        num_fs -= 1

    altura_item = rot_fs * 0.7 + gap_rot + num_fs * 0.72
    altura_nome = nome_fs * 0.7 + (len(nome_linhas) - 1) * nome_entrelinha
    altura_bloco = altura_nome + gap_nome + 2 * altura_item + gap_item
    livre = y_mos - (fnp_y + fnp_h)
    topo = y_mos - (livre - altura_bloco) / 2

    # 3) Nome do município, centrado sobre a coluna dos rankings.
    c.setFillColor(BLUE_DARK)
    c.setFont(F(FONT_NUM_BOLD), nome_fs)
    nome_y = topo - nome_fs * 0.7
    for i, linha in enumerate(nome_linhas):
        if i:
            nome_y -= nome_entrelinha
        c.drawCentredString(col_cx, nome_y, linha)

    # 4) Rankings: coluna à direita, cada linha centrada nela. Número grande na
    #    cor do quintil; "de N municípios" ao lado, na linha de base do número.
    y = nome_y - gap_nome - rot_fs * 0.7
    topo_bloco = y + rot_fs * 0.7
    for (rotulo, (pos, tot)), (pos_str, resto) in zip(itens, linhas):
        c.setFillColor(MUTED)
        c.setFont(F(FONT_TEXTO_SEMIBOLD), rot_fs)
        c.drawCentredString(col_cx, y, rotulo)

        base = y - gap_rot - num_fs * 0.72
        w_pos = c.stringWidth(pos_str, F(FONT_NUM_BOLD), num_fs)
        w_resto = c.stringWidth(resto, F(FONT_TEXTO), resto_fs)
        lx = col_cx - (w_pos + 6 + w_resto) / 2
        c.setFillColor(cor_por_percentil(pos, tot))
        c.setFont(F(FONT_NUM_BOLD), num_fs)
        c.drawString(lx, base, pos_str)
        c.setFillColor(MUTED)
        c.setFont(F(FONT_TEXTO), resto_fs)
        c.drawString(lx + w_pos + 6, base, resto)
        y = base - gap_item - rot_fs * 0.7
        ultima_base = base

    # 5) Logo IFEM à esquerda, centrada na altura do bloco de rankings.
    if _IFEM_MARCA.exists():
        meio = (topo_bloco + ultima_base) / 2
        c.drawImage(cached_image(_IFEM_MARCA), margem + 4, meio - ifem_h / 2,
                    width=ifem_w, height=ifem_h,
                    preserveAspectRatio=True, mask="auto")

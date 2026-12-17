"""
Gera os assets da capa em resolução de impressão.

A arte da capa (`data/ifem/indicadores_fnp_mapa_vivo.png`) tem 1018×1024 px. Na
largura do A5 o mosaico sai a ~130-180 dpi: no papel, o contorno das peças fica
serrilhado e o logo FNP, borrado. Não existe versão maior da arte, então este
script separa o que dá para refazer em vetor do que não dá:

- GEOMETRIA: cada peça do mosaico é um retângulo com um raio por canto (quadrado,
  quarto de círculo, folha, círculo, meia peça). Os raios são medidos na arte e
  vão para `capa_mosaico_hd.json`; `core/capa.py` redesenha recorte e contorno
  em vetor, nítidos em qualquer resolução.
- FOTOS: a única parte raster. Saem do mesmo PNG, sem os contornos antigos (a
  faixa da borda é preenchida com os pixels vizinhos do interior, senão o
  contorno serrilhado vaza por baixo do vetor), ampliadas 3× com Lanczos para
  `capa_mosaico_hd.jpg`. Ampliar não cria detalhe: a foto continua com a nitidez
  da arte, só deixa de mostrar pixel no papel. Foto mais nítida, só com a arte
  original em resolução maior.
- LOGO FNP: vem do `FNP_negativo.png` do Subfinanciados (2835 px), com o
  letreiro branco recolorido para o azul da versão positiva:
  `fnp_logo_positivo.png`.

Os três saem em `data/ifem/` e são versionados: o logo depende de um arquivo de
outro repositório, e a capa não pode depender de rodar este script.

Uso:
    python tools/gerar_capa_hd.py              # gera os três
    python tools/gerar_capa_hd.py --conferir   # + output/_preview_capa/ com os
                                               #   contornos medidos sobre a arte
"""
import argparse
import json
import math
import os
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data" / "ifem"
ARTE = DATA / "indicadores_fnp_mapa_vivo.png"
OUT_JPG = DATA / "capa_mosaico_hd.jpg"
OUT_JSON = DATA / "capa_mosaico_hd.json"
OUT_FNP = DATA / "fnp_logo_positivo.png"

# Moldura cinza de 1 px em volta do mosaico (medida no PNG). A de baixo corta a
# última fileira de peças: elas continuam "para fora" da arte.
MOLDURA_PX = (50, 55, 967, 724)          # x0, y0, x1, y1 — as linhas em si

# Recorte usado na capa: colunas 3–11 e linhas 2–8 da grade 11×8 (passo de
# 83,3 px na horizontal e 84 px na vertical). É o recorte da capa de referência.
# Começa no meio da fresta entre peças e termina na moldura de baixo.
CORTE_PX = (217, 140, 968, 724)

ESCALA = 3                # ampliação das fotos: 751 px → 2253 px ≈ 395 dpi no A5
FAIXA_BORDA = 4.5         # px do contorno antigo (traço escuro + filete claro + folga)
RAIO_CANTO_VIVO = 2.0     # os cantos "retos" da arte têm um arredondado mínimo
LIMIAR_PECA = 230         # canal mínimo abaixo disto = pixel de peça (fundo = 255)
K_ARCO = 1 - 1 / math.sqrt(2)   # onde o arco cruza a diagonal do canto, em r


# --------------------------------------------------------------------------
# 1. Peças: componentes conexos da máscara "não branco"
# --------------------------------------------------------------------------

def _componentes(mask: np.ndarray) -> list[dict]:
    """Rotula componentes 4-conexos por corridas de pixels (sem scipy).

    Cada linha vira uma lista de corridas [ini, fim); corridas que se sobrepõem
    a uma da linha de cima são unidas. São ~15 mil corridas na arte inteira,
    então union-find em Python resolve em fração de segundo."""
    pai: list[int] = []

    def raiz(i):
        while pai[i] != i:
            pai[i] = pai[pai[i]]
            i = pai[i]
        return i

    corridas = []          # (y, ini, fim, id)
    anteriores = []
    for y in range(mask.shape[0]):
        d = np.diff(np.concatenate(([0], mask[y].astype(np.int8), [0])))
        ini, fim = np.flatnonzero(d == 1), np.flatnonzero(d == -1)
        atuais = []
        for s, e in zip(ini, fim):
            i = len(pai)
            pai.append(i)
            for ps, pe, pi in anteriores:
                if ps < e and s < pe:
                    a, b = raiz(i), raiz(pi)
                    if a != b:
                        pai[max(a, b)] = min(a, b)
            atuais.append((s, e, i))
            corridas.append((y, s, e, i))
        anteriores = atuais

    comps: dict[int, dict] = {}
    for y, s, e, i in corridas:
        r = raiz(i)
        c = comps.setdefault(r, {"x0": s, "x1": e - 1, "y0": y, "y1": y, "n": 0})
        c["x0"] = min(c["x0"], s)
        c["x1"] = max(c["x1"], e - 1)
        c["y1"] = y
        c["n"] += e - s
    return list(comps.values())


PASSO_PX = (83.33, 84.0)   # passo da grade: coluna, linha


def _divide(mask: np.ndarray, c: dict, forcar: bool = False) -> list[dict]:
    """Separa peças que ficaram grudadas num componente só.

    No canto inferior do mosaico há um grupo irregular (duas meias peças ao lado
    de duas inteiras) cujas junções são grossas demais para a erosão. Um
    componente maior que uma célula e meia é cortado na fresta interna, a linha
    ou coluna quase toda branca, e cada metade é examinada de novo. As frestas a
    menos de 15 px da borda são ignoradas: ali a ponta de um quarto de círculo
    também é quase toda branca."""
    w = c["x1"] - c["x0"] + 1
    h = c["y1"] - c["y0"] + 1
    if not forcar and w <= 1.4 * PASSO_PX[0] and h <= 1.4 * PASSO_PX[1]:
        return [c]
    sub = mask[c["y0"]:c["y1"] + 1, c["x0"]:c["x1"] + 1]
    for eixo in (0, 1):                   # 0: procura coluna de fresta; 1: linha
        frac = sub.mean(axis=eixo)
        n = len(frac)
        fresta = np.flatnonzero(frac < 0.2)
        fresta = fresta[(fresta >= 15) & (fresta < n - 15)]
        if not len(fresta):
            continue
        meio = fresta[np.argmin(np.abs(fresta - n / 2))]
        a, b = dict(c), dict(c)
        if eixo == 0:
            a["x1"], b["x0"] = c["x0"] + meio - 1, c["x0"] + meio + 1
        else:
            a["y1"], b["y0"] = c["y0"] + meio - 1, c["y0"] + meio + 1
        partes = []
        for p in (a, b):
            ys, xs = np.nonzero(mask[p["y0"]:p["y1"] + 1, p["x0"]:p["x1"] + 1])
            if len(xs) < 150:
                continue
            p = {"x0": p["x0"] + xs.min(), "x1": p["x0"] + xs.max(),
                 "y0": p["y0"] + ys.min(), "y1": p["y0"] + ys.max(), "n": len(xs)}
            partes += _divide(mask, _apara(mask, p), forcar=True)
        return partes
    if forcar:
        return [c]
    print(f"  [aviso] componente em ({c['x0']},{c['y0']}) de {w}x{h}px sem fresta "
          f"interna: ficou como uma peça só", file=sys.stderr)
    return [c]


def _apara(mask: np.ndarray, p: dict) -> dict:
    """Tira das bordas de uma parte as linhas e colunas quase vazias.

    O corte na fresta deixa na parte os restos da junção grossa, alguns pixels
    que esticam a caixa para dentro da fresta. A borda de verdade de uma peça
    retangular é uma linha cheia (o contorno), então a apara para nela."""
    p = dict(p)
    def frac(x0, x1, y0, y1):
        return mask[y0:y1 + 1, x0:x1 + 1].mean()
    while p["x1"] - p["x0"] > 10 and frac(p["x0"], p["x0"], p["y0"], p["y1"]) < 0.4:
        p["x0"] += 1
    while p["x1"] - p["x0"] > 10 and frac(p["x1"], p["x1"], p["y0"], p["y1"]) < 0.4:
        p["x1"] -= 1
    while p["y1"] - p["y0"] > 10 and frac(p["x0"], p["x1"], p["y0"], p["y0"]) < 0.4:
        p["y0"] += 1
    while p["y1"] - p["y0"] > 10 and frac(p["x0"], p["x1"], p["y1"], p["y1"]) < 0.4:
        p["y1"] -= 1
    return p


def _sem_ilhas(comps: list[dict]) -> list[dict]:
    """Descarta componentes contidos na caixa de outro: são pedaços do interior
    de uma peça que o filete claro separou do contorno."""
    def dentro(a, b):
        return (a is not b and a["x0"] >= b["x0"] and a["x1"] <= b["x1"]
                and a["y0"] >= b["y0"] and a["y1"] <= b["y1"])
    return [a for a in comps if not any(dentro(a, b) for b in comps)]


# --------------------------------------------------------------------------
# 2. Ajuste: retângulo + um raio por canto
# --------------------------------------------------------------------------

def _raio_medido(mask, cx, cy, sx, sy, cortado) -> float:
    """Anda na diagonal a partir do canto (cx, cy) até o primeiro pixel de peça.

    Um canto de raio r cruza a diagonal a r·(1−1/√2) do canto em cada eixo; daí
    sai r. Na fileira cortada pela moldura o canto fica fora da arte: os pixels
    além do corte são pulados, e se o primeiro visível já é peça o canto é vivo
    (um arredondado ainda mostraria fundo branco antes do arco)."""
    h, w = mask.shape
    primeiro_visivel = True
    for i in range(0, 60):
        x = cx + sx * i if sx > 0 else cx - 1 - i
        y = cy + sy * i if sy > 0 else cy - 1 - i
        if cortado(x, y):
            continue
        if not (0 <= x < w and 0 <= y < h):
            return i / K_ARCO
        if mask[y, x]:
            return RAIO_CANTO_VIVO if (primeiro_visivel and i > 0) else i / K_ARCO
        primeiro_visivel = False
    return 60 / K_ARCO


def _encaixa(r: float, lado: float) -> tuple[float, bool]:
    """Arredonda o raio medido para o da família de formas da arte: canto vivo,
    meio lado (círculo, meia-lua) ou lado inteiro (quarto de círculo, folha)."""
    candidatos = (RAIO_CANTO_VIVO, lado / 2, lado)
    melhor = min(candidatos, key=lambda c: abs(c * K_ARCO - r * K_ARCO))
    return melhor, abs(melhor * K_ARCO - r * K_ARCO) <= 3.0


def _normaliza(p: dict) -> None:
    """Em cada lado, a soma dos dois raios não passa do comprimento do lado. O
    raio grande define a forma (o arco do quarto de círculo); o pequeno cede."""
    w, h = p["x1"] - p["x0"], p["y1"] - p["y0"]
    r = p["r"]                       # tl, tr, br, bl
    for a, b, lado in ((0, 1, w), (3, 2, w), (0, 3, h), (1, 2, h)):
        if r[a] + r[b] > lado:
            if r[a] >= r[b]:
                r[b] = max(0.0, lado - r[a])
            else:
                r[a] = max(0.0, lado - r[b])


def medir_pecas(arte: np.ndarray) -> list[dict]:
    mx0, my0, mx1, my1 = MOLDURA_PX
    nao_branco = arte.min(axis=2) < LIMIAR_PECA
    # Só o miolo da moldura: a linha de 1 px tocaria as peças e as uniria. À
    # esquerda a borda suavizada da linha encosta na coluna 1 e faria todo canto
    # dela parecer vivo, por isso o miolo começa 3 px depois.
    miolo = np.zeros_like(nao_branco)
    miolo[my0 + 2:my1, mx0 + 3:mx1] = nao_branco[my0 + 2:my1, mx0 + 3:mx1]

    # Peças vizinhas às vezes se tocam por uma ponte de 1-2 px na junção dos
    # cantos. Uma erosão de 1 px desfaz a ponte; a caixa volta 1 px depois.
    erodida = miolo.copy()
    erodida[1:-1, 1:-1] = (miolo[1:-1, 1:-1] & miolo[:-2, 1:-1] & miolo[2:, 1:-1]
                           & miolo[1:-1, :-2] & miolo[1:-1, 2:])
    comps = [c for c in _componentes(erodida) if c["n"] >= 150]
    comps = _sem_ilhas(comps)
    comps = [p for c in comps for p in _divide(erodida, c)]
    for c in comps:
        c["x0"] -= 1
        c["y0"] -= 1
        c["x1"] = min(c["x1"] + 1, mx1 - 1)
        c["y1"] = min(c["y1"] + 1, my1 - 1)

    altura_tipica = float(np.median([c["y1"] - c["y0"] + 1 for c in comps
                                     if c["y1"] < my1 - 2 and c["y1"] - c["y0"] > 60]))
    largura_tipica = float(np.median([c["x1"] - c["x0"] + 1 for c in comps
                                      if c["x1"] < mx1 - 2 and c["x1"] - c["x0"] > 60]))

    pecas = []
    for c in sorted(comps, key=lambda c: (c["y0"] // 40, c["x0"])):
        corta_baixo = c["y1"] >= my1 - 2
        corta_dir = c["x1"] >= mx1 - 2
        p = {"x0": float(c["x0"]), "y0": float(c["y0"]),
             "x1": float(c["x1"] + 1), "y1": float(c["y1"] + 1)}
        # Peça cortada pela moldura: completa o tamanho com o das inteiras.
        if corta_baixo:
            p["y1"] = p["y0"] + altura_tipica
        if corta_dir:
            p["x1"] = p["x0"] + largura_tipica

        def cortado(x, y):
            return y >= my1 or x >= mx1

        x0, y0 = int(p["x0"]), int(p["y0"])
        x1, y1 = int(round(p["x1"])), int(round(p["y1"]))
        medidos = [
            _raio_medido(miolo, x0, y0, +1, +1, cortado),   # tl
            _raio_medido(miolo, x1, y0, -1, +1, cortado),   # tr
            _raio_medido(miolo, x1, y1, -1, -1, cortado),   # br
            _raio_medido(miolo, x0, y1, +1, -1, cortado),   # bl
        ]
        lado = min(p["x1"] - p["x0"], p["y1"] - p["y0"])
        p["r"] = []
        for rm in medidos:
            r, ok = _encaixa(rm, lado)
            if not ok:
                print(f"  [aviso] peça em ({x0},{y0}): raio medido {rm:.1f}px não "
                      f"encaixa em canto vivo, meio lado ou lado; usando {r:.1f}",
                      file=sys.stderr)
            p["r"].append(r)
        _normaliza(p)
        pecas.append(p)
    return pecas


# --------------------------------------------------------------------------
# 3. Fotos sem o contorno antigo
# --------------------------------------------------------------------------

def _distancia(p: dict, xs: np.ndarray, ys: np.ndarray) -> np.ndarray:
    """Distância com sinal até a borda da peça (negativa dentro). Exata nos
    lados; nos cantos, distância ao arco. É o que basta para máscara e faixa."""
    x0, y0, x1, y1 = p["x0"], p["y0"], p["x1"], p["y1"]
    d = np.maximum.reduce([x0 - xs, xs - x1, y0 - ys, ys - y1])
    tl, tr, br, bl = p["r"]
    for r, cx, cy, sx, sy in ((tl, x0 + tl, y0 + tl, -1, -1),
                              (tr, x1 - tr, y0 + tr, +1, -1),
                              (br, x1 - br, y1 - br, +1, +1),
                              (bl, x0 + bl, y1 - bl, -1, +1)):
        if r <= 0:
            continue
        no_canto = ((xs - cx) * sx > 0) & ((ys - cy) * sy > 0)
        dc = np.hypot(xs - cx, ys - cy) - r
        d = np.where(no_canto, np.maximum(d, dc), d)
    return d


def _mascara(pecas, w, h, escala=1.0, deslocamento=0.0) -> np.ndarray:
    """Menor distância com sinal até qualquer peça, numa grade w×h em que cada
    célula mede 1/escala px da arte."""
    ys, xs = np.mgrid[0:h, 0:w].astype(np.float32)
    xs = (xs + 0.5) / escala
    ys = (ys + 0.5) / escala
    d = np.full((h, w), np.inf, dtype=np.float32)
    for p in pecas:
        sel = ((xs >= p["x0"] - 8) & (xs <= p["x1"] + 8)
               & (ys >= p["y0"] - 8) & (ys <= p["y1"] + 8))
        d[sel] = np.minimum(d[sel], _distancia(p, xs[sel], ys[sel]))
    return d - deslocamento


def _espalha(img: np.ndarray, conhecido: np.ndarray, passos: int) -> np.ndarray:
    """Preenche os pixels desconhecidos com a média dos vizinhos conhecidos, um
    anel por passo. Estende a foto do interior por cima do contorno antigo."""
    img = img.copy()
    conhecido = conhecido.copy()
    h, w = conhecido.shape
    for _ in range(passos):
        soma = np.zeros_like(img)
        cont = np.zeros((h, w), dtype=np.float32)
        for dy, dx in ((-1, 0), (1, 0), (0, -1), (0, 1)):
            ys = slice(max(dy, 0), h + min(dy, 0))
            yd = slice(max(-dy, 0), h + min(-dy, 0))
            xs = slice(max(dx, 0), w + min(dx, 0))
            xd = slice(max(-dx, 0), w + min(-dx, 0))
            k = conhecido[ys, xs]
            soma[yd, xd] += img[ys, xs] * k[..., None]
            cont[yd, xd] += k
        novos = (~conhecido) & (cont > 0)
        img[novos] = soma[novos] / cont[novos][:, None]
        conhecido |= novos
    return img


def gerar_mosaico(conferir: bool) -> None:
    arte = np.asarray(Image.open(ARTE).convert("RGB"))
    pecas = medir_pecas(arte)
    print(f"  {len(pecas)} peças medidas")

    h, w = arte.shape[:2]
    dist = _mascara(pecas, w, h)
    interior = dist < -FAIXA_BORDA
    fotos = _espalha(arte.astype(np.float32), interior, passos=10)

    cx0, cy0, cx1, cy1 = CORTE_PX
    corte = Image.fromarray(np.clip(fotos[cy0:cy1, cx0:cx1], 0, 255).astype(np.uint8))
    grande = corte.resize((corte.width * ESCALA, corte.height * ESCALA), Image.LANCZOS)
    grande = grande.filter(ImageFilter.UnsharpMask(radius=2.4, percent=55, threshold=2))
    grande.save(OUT_JPG, quality=90, subsampling=0, optimize=True)
    print(f"[ok] {OUT_JPG.relative_to(ROOT)}  {grande.width}x{grande.height}  "
          f"{OUT_JPG.stat().st_size // 1024} KB")

    # Coordenadas relativas ao recorte; só as peças que aparecem nele.
    no_corte = []
    for p in pecas:
        if p["x1"] <= cx0 + 4 or p["x0"] >= cx1 - 4 or p["y1"] <= cy0 + 4 or p["y0"] >= cy1 - 4:
            continue
        no_corte.append({
            "x0": round(p["x0"] - cx0, 2), "y0": round(p["y0"] - cy0, 2),
            "x1": round(p["x1"] - cx0, 2), "y1": round(p["y1"] - cy0, 2),
            "r": [round(v, 2) for v in p["r"]],
        })
    meta = {
        "_leia": "Gerado por tools/gerar_capa_hd.py. Unidades: px da arte de "
                 "origem, origem no canto superior esquerdo do recorte. r = raio "
                 "dos cantos na ordem sup-esq, sup-dir, inf-dir, inf-esq.",
        "arte": ARTE.name,
        "corte_px": list(CORTE_PX),
        "tamanho_px": [cx1 - cx0, cy1 - cy0],
        "escala_jpg": ESCALA,
        "pecas": no_corte,
    }
    OUT_JSON.write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"[ok] {OUT_JSON.relative_to(ROOT)}  {len(no_corte)} peças no recorte")

    if conferir:
        _conferir(arte, pecas)


def _conferir(arte: np.ndarray, pecas: list[dict]) -> None:
    """Contorno medido em vermelho sobre a arte ampliada 3×: se o vermelho não
    cair em cima do traço escuro, a medição errou naquela peça."""
    e = 3
    h, w = arte.shape[:2]
    base = np.asarray(Image.fromarray(arte).resize((w * e, h * e), Image.NEAREST)).copy()
    d = _mascara(pecas, w * e, h * e, escala=e)
    base[np.abs(d) < 0.35] = (230, 0, 0)
    cx0, cy0, cx1, cy1 = CORTE_PX
    base[cy0 * e:cy1 * e, [cx0 * e, cx1 * e - 1]] = (0, 120, 255)
    base[[cy0 * e, cy1 * e - 1], cx0 * e:cx1 * e] = (0, 120, 255)
    out = ROOT / "output" / "_preview_capa" / "conferir_capa_hd.png"   # ignorado no git
    out.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(base).save(out)
    print(f"[conferir] {out.relative_to(ROOT)}")


# --------------------------------------------------------------------------
# 4. Logo FNP positivo
# --------------------------------------------------------------------------

def _subfinanciados() -> Path:
    env = {}
    p = ROOT / ".env"
    if p.exists():
        for linha in p.read_text(encoding="utf-8").splitlines():
            linha = linha.strip()
            if linha and not linha.startswith("#") and "=" in linha:
                k, v = linha.split("=", 1)
                env[k.strip()] = v.strip()
    raiz = os.getenv("SUBFINANCIADOS_DIR") or env.get("SUBFINANCIADOS_DIR")
    return Path(raiz) if raiz else ROOT.parent / "Subfinanciados"


# Azul do letreiro no logo FNP positivo do site (`logo-FNP.png` em
# Subfinanciados/base_statics/global/images, 187 px — pequeno demais para
# imprimir, mas a cor é a oficial). A arte da capa é um print comprimido e
# escurece o azul; não serve de referência de cor.
AZUL_FNP = (17, 56, 89)          # #113859


def gerar_logo_fnp() -> None:
    src = _subfinanciados() / "ifem" / "static" / "ifem" / "images" / "FNP_negativo.png"
    if not src.exists():
        print(f"  [aviso] {src} não encontrado: fnp_logo_positivo.png não foi "
              f"regerado (a capa usa a versão já versionada).", file=sys.stderr)
        return
    img = np.asarray(Image.open(src).convert("RGBA")).astype(np.float32)
    rgb, a = img[..., :3], img[..., 3:]
    # Letreiro = branco (sem saturação); as barras amarela e verde ficam como estão.
    sat = rgb.max(axis=2) - rgb.min(axis=2)
    branco = (sat < 40)[..., None]
    azul = np.array(AZUL_FNP, dtype=np.float32)
    out = np.where(branco, azul, rgb)
    Image.fromarray(np.concatenate([out, a], axis=2).astype(np.uint8), "RGBA").save(
        OUT_FNP, optimize=True)
    print(f"[ok] {OUT_FNP.relative_to(ROOT)}  azul {azul.astype(int).tolist()}  "
          f"{OUT_FNP.stat().st_size // 1024} KB")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    ap.add_argument("--conferir", action="store_true",
                    help="salva output/_preview_capa/conferir_capa_hd.png com os contornos medidos")
    args = ap.parse_args()
    gerar_mosaico(args.conferir)
    gerar_logo_fnp()

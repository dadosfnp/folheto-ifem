"""
Verifica que nenhuma arte decorativa do rodapé cobre conteúdo do folheto.

A decoração de rodapé (`arte0`, `arte1`, `arte2`, em `python/core/artes.py`) é a
última coisa desenhada em cada página. Em PDF, o que é desenhado depois cobre o que veio
antes: uma arte alta demais para o espaço livre apaga silenciosamente a última
linha de uma tabela — o PDF abre normalmente, nada quebra, e o defeito só
aparece quando alguém olha a página impressa.

Por isso a verificação é feita no PDF gerado, e não na conta interna do
gerador: mede o retângulo real da arte e o compara com o retângulo real de
cada texto e vetor da página.

A arte é vetor, dentro de um Form XObject com o nome dela. Para medi-la sem
confundi-la com o conteúdo, o PDF é aberto duas vezes: como está, e com os forms
das artes esvaziados na memória. O que some de uma para a outra é a arte; o que
fica é o conteúdo. PDFs antigos, com a arte em PNG, continuam reconhecidos.

Uso:
    python tools/verificar_arte.py output/*.pdf
    python tools/verificar_arte.py output            # varre a pasta

Saída: uma linha por PDF com colisão, e no fim quantas artes foram conferidas —
zero artes num lote do IFEM é sinal de que a detecção quebrou, não de que está
tudo certo, e por isso também é falha. Código de saída 1 se houver qualquer uma,
para poder entrar em CI ou num passo de release.
"""
import sys
from collections import Counter, defaultdict
from pathlib import Path

try:
    import fitz  # PyMuPDF
except ImportError:
    sys.exit("[erro] PyMuPDF não instalado: pip install pymupdf")


# Nome que o ReportLab dá ao form de cada arte (ver python/core/artes.py).
FORMS = {"FormXob.arte0": "arte0", "FormXob.arte1": "arte1", "FormXob.arte2": "arte2"}

# PDFs gerados antes de a arte virar vetor: ela era um PNG de assets/padroes e só
# dá para reconhecê-la pelas dimensões em pixels, já que o nome do arquivo não
# sobrevive à incorporação.
ARTES_PNG = {(437, 39): "arte0", (591, 108): "arte1", (592, 216): "arte2"}

# Faixas de moldura (header, footer, tarja de ressalva, logo FNP) medidas a
# partir das bordas. Elas são desenhadas fora da área útil e a arte encosta
# nelas por projeto, então não contam como colisão.
MOLDURA_TOPO = 40
MOLDURA_BASE = 40

# Ruído de renderização: interseções menores que isso são artefato de
# arredondamento do bbox, não sobreposição visível.
TOLERANCIA_PT = 0.5


def _retangulos_vetor(page) -> list:
    return [fitz.Rect(d["rect"]) for d in page.get_drawings()]


def _forms_de_arte(page) -> dict:
    """{xref: nome} das artes em vetor usadas na página."""
    return {x[0]: FORMS[x[1]] for x in page.get_xobjects() if x[1] in FORMS}


def _retangulo_da_arte(page, page_sem_arte):
    """Retângulo do que só existe na página com a arte, ou None."""
    def chave(r):
        return tuple(round(v, 2) for v in r)
    sobra = Counter(chave(r) for r in _retangulos_vetor(page))
    sobra.subtract(chave(r) for r in _retangulos_vetor(page_sem_arte))
    pecas = [fitz.Rect(k) for k, n in sobra.items() if n > 0]
    if not pecas:
        return None
    arte = pecas[0]
    for r in pecas[1:]:
        arte |= r
    return arte


def _alvos_da_pagina(page, W: float, H: float) -> list:
    """Retângulos de tudo que é conteúdo — texto e vetores — na área útil."""
    alvos = []
    for x0, y0, x1, y1, texto, *_ in page.get_text("blocks"):
        if not texto.strip():
            continue
        r = fitz.Rect(x0, y0, x1, y1)
        if r.y0 < MOLDURA_TOPO or r.y0 > H - MOLDURA_BASE:
            continue
        alvos.append(r)
    for r in _retangulos_vetor(page):
        if r.width >= W * 0.9 and r.height >= H * 0.9:
            continue                      # fundo branco da página
        if r.width <= 22 and r.height >= H * 0.9:
            continue                      # stripe lateral
        if r.y0 > H - MOLDURA_BASE:
            continue
        if r.height < 0.2 and r.width < 0.2:
            continue
        alvos.append(r)
    return alvos


def verificar(pdf: Path) -> tuple[dict, int]:
    """Retorna ({(pagina, nome_da_arte): maior_sobreposicao_em_pt}, n_artes)."""
    colisoes: dict = defaultdict(float)
    n_artes = 0
    with fitz.open(pdf) as doc, fitz.open(pdf) as sem_arte:
        # Esvazia antes de ler qualquer página: o form é um só para o PDF todo.
        for xref in {x for page in sem_arte for x in _forms_de_arte(page)}:
            sem_arte.update_stream(xref, b" ")

        W, H = doc[0].rect.width, doc[0].rect.height
        for pno, page in enumerate(doc, start=1):
            limpa = sem_arte[pno - 1]
            artes = []
            nomes = sorted(set(_forms_de_arte(page).values()))
            if nomes:
                arte = _retangulo_da_arte(page, limpa)
                if arte is None:
                    raise RuntimeError(f"p{pno}: {nomes} está no PDF mas não foi medida")
                artes.append(("+".join(nomes), arte))
            for info in page.get_images(full=True):
                nome = ARTES_PNG.get((info[2], info[3]))
                if nome:
                    artes.extend((nome, r) for r in page.get_image_rects(info[0]))
            if not artes:
                continue
            n_artes += len(artes)
            alvos = _alvos_da_pagina(limpa, W, H)
            for nome, arte in artes:
                for alvo in alvos:
                    inter = arte & alvo
                    if (inter.is_valid and inter.width > TOLERANCIA_PT
                            and inter.height > TOLERANCIA_PT):
                        chave = (pno, nome)
                        colisoes[chave] = max(colisoes[chave], inter.height)
    return colisoes, n_artes


def _expandir(args: list[str]) -> list[Path]:
    pdfs: list[Path] = []
    for a in args:
        p = Path(a)
        pdfs.extend(sorted(p.glob("*.pdf")) if p.is_dir() else [p])
    return pdfs


def main() -> int:
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    pdfs = _expandir(sys.argv[1:])
    if not pdfs:
        sys.exit("[erro] nenhum PDF encontrado nos caminhos informados")

    falhas = total_artes = 0
    for pdf in pdfs:
        try:
            colisoes, n_artes = verificar(pdf)
        except Exception as erro:                      # PDF corrompido, truncado…
            print(f"[erro] {pdf.name}: {erro}", file=sys.stderr)
            falhas += 1
            continue
        total_artes += n_artes
        if colisoes:
            falhas += 1
            detalhe = ", ".join(f"p{pno}/{arte}:{pt:.0f}pt"
                                for (pno, arte), pt in sorted(colisoes.items()))
            print(f"FALHA {pdf.name}: {detalhe}")

    print(f"--- {len(pdfs) - falhas}/{len(pdfs)} PDFs sem arte sobre o conteúdo "
          f"({total_artes} artes conferidas)")
    if not total_artes:
        print("[erro] nenhuma arte reconhecida: a verificação não conferiu nada",
              file=sys.stderr)
        return 1
    return 1 if falhas else 0


if __name__ == "__main__":
    raise SystemExit(main())

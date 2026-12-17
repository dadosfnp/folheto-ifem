"""
Artes decorativas do rodapé (`arte0`, `arte1`, `arte2`), em vetor.

São as três faixas do alfabeto modular que fecham o espaço vazio das páginas.
Vinham de PNGs pequenos (`assets/padroes/*.png`, 437 a 592 px de largura) e, na
largura do conteúdo do A5, imprimiam entre 107 e 170 dpi: traço fino borrado.
Aqui as mesmas peças, nas mesmas cores e posições, são desenhadas em vetor, que
não tem resolução. Os PNGs ficam como referência do desenho; o código não os usa.

A tabela é fixa de propósito: é a arte aprovada, não um sorteio. As medidas e as
cores foram tiradas dos PNGs.

Cada arte é um Form XObject com o nome dela (`FormXob.arte1` no PDF). É por esse
nome que `tools/verificar_arte.py` reconhece a decoração na página: ao mudar o
nome ou deixar de usar o form, mude o verificador junto.
"""
from .ultima import PALETA_VERSO, _draw_tile_fechado


# Cada peça são duas letras, forma + cor.
#   forma: canto onde fica o centro do setor (ne, nw, se, sw) ou "qd" (quadrado)
#   cor:   E azul-petróleo escuro · P azul-petróleo · C azul claro · D dourado
_CORES = dict(zip("EPCD", PALETA_VERSO))
_FORMAS = {"qd": "square", "ne": "qc_ne", "nw": "qc_nw", "se": "qc_se", "sw": "qc_sw"}

_ARTE2 = (
    "neP swP seD neE neC neE qdP nwE nwC seC neE",
    "neD nwE qdP neD nwE seP seE nwD seP nwC neE",
    "seP neC qdE neE qdC nwD seP nwE nwD seP seD",
    "neC swP nwP swE neP nwE seD qdP neC swE neE",
)

# nome: (largura, altura da caixa, linhas de peças de cima para baixo).
# A caixa é a do PNG original: é ela que define a proporção e, por isso, qual
# faixa cabe em cada página. Mudar a caixa muda a paginação da decoração.
ARTES = {
    "arte2": (592, 216, _ARTE2),                                # faixa alta
    "arte1": (591, 108, (                                       # faixa fina
        "swP neE nwE seD qdC nwE seP nwE swE seD swC",
        "qdC neE qdC qdP qdE swC swD seP seE qdC nwP",
    )),
    "arte0": (437, 39, _ARTE2[3:]),                             # ultra-fina
}

# Proporções medidas nos PNGs, em fração do lado da peça.
_PASSO = 53.81 / 50.78      # distância entre peças vizinhas
_TRACO = 1.31 / 50.78       # espessura do contorno


def ratio_arte(nome: str) -> float:
    """Largura / altura da arte."""
    w, h, _ = ARTES[nome]
    return w / h


def _definir_form(c, nome: str) -> None:
    w, h, linhas = ARTES[nome]
    pecas = [linha.split() for linha in linhas]
    n_lin, n_col = len(pecas), len(pecas[0])

    # Maior peça que cabe na caixa já contando a espessura do traço, que sai
    # metade para fora do contorno: sem isso o form cortaria a borda da faixa.
    vao_x = (n_col - 1) * _PASSO + 1
    vao_y = (n_lin - 1) * _PASSO + 1
    lado = min(w / (vao_x + _TRACO), h / (vao_y + _TRACO))
    x0 = (w - vao_x * lado) / 2
    y_topo = h - (h - vao_y * lado) / 2 - lado

    c.beginForm(nome, 0, 0, w, h)
    for lin, linha in enumerate(pecas):
        for col, peca in enumerate(linha):
            _draw_tile_fechado(c, _FORMAS[peca[:2]],
                               x0 + col * _PASSO * lado,
                               y_topo - lin * _PASSO * lado,
                               lado, _CORES[peca[2]], lw=_TRACO * lado)
    c.endForm()


def draw_arte_rodape(c, nome: str, x: float, y: float, w: float) -> float:
    """Desenha a arte com o canto inferior esquerdo em (x, y) e largura `w`.
    Retorna a altura ocupada."""
    if not c.hasForm(nome):
        _definir_form(c, nome)
    escala = w / ARTES[nome][0]
    c.saveState()
    c.transform(escala, 0, 0, escala, x, y)
    c.doForm(nome)
    c.restoreState()
    return w / ratio_arte(nome)

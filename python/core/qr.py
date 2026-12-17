"""
QR code em vetor.

O QR saía como PNG de 116 px esticado para 140pt: 60 dpi no papel, com a borda
dos módulos borrada. Aqui cada módulo é um retângulo do PDF, nítido em qualquer
resolução e com bordas exatas, o que também ajuda a câmera a ler.
"""
import qrcode
from reportlab.lib import colors


def draw_qr(c, url: str, x: float, y: float, lado: float,
            cor="#0E2447", borda: int = 2) -> None:
    """QR de `url` num quadrado de `lado` pt com o canto inferior esquerdo em
    (x, y). `borda` é a zona livre em módulos, dentro do quadrado (a página é
    branca, então ela não precisa de fundo próprio).

    Os módulos vizinhos de uma linha viram um retângulo só, e todos saem num
    único preenchimento: sem emenda visível entre linhas na tela."""
    qr = qrcode.QRCode(border=0, error_correction=qrcode.constants.ERROR_CORRECT_M)
    qr.add_data(url)
    qr.make(fit=True)
    matriz = qr.get_matrix()
    n = len(matriz)
    mod = lado / (n + 2 * borda)
    x0 = x + borda * mod
    topo = y + lado - borda * mod

    c.saveState()
    c.setFillColor(colors.HexColor(cor) if isinstance(cor, str) else cor)
    p = c.beginPath()
    for i, linha in enumerate(matriz):
        j = 0
        while j < n:
            if not linha[j]:
                j += 1
                continue
            k = j
            while k < n and linha[k]:
                k += 1
            p.rect(x0 + j * mod, topo - (i + 1) * mod, (k - j) * mod, mod)
            j = k
    c.drawPath(p, stroke=0, fill=1)
    c.restoreState()

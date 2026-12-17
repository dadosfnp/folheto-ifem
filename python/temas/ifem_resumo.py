"""
Textos do Resumo Fiscal: a página que abre o folheto, logo depois da capa.

Porta para Python a função `texto()` do script R de geração de textos fiscais
(quintil de receita + análise de transferências). A lógica de decisão, os
limiares e as frases são os do R. O que mudou, e por quê:

  * **Fonte dos números.** O R lê as planilhas do Subfinanciados; aqui tudo sai
    do JSON do município, que é derivado das MESMAS planilhas
    (`percentil_detalhamento_0/1` viram `supera_pct_nacional`). As médias
    nacionais que o R fixa à mão (R$ 4.537 da União, R$ 70 da Cosip) são lidas
    de `_medias_receitas.json`, que é de onde sai a coluna "Brasil" das tabelas
    do mesmo folheto: o texto e a tabela não podem divergir.
  * **Crescimento médio nacional.** O R calcula a variação da média entre 2000 e
    o ano corrente; aqui usamos a média que a página de Síntese Fiscal imprime
    (`sintese_fiscal_2000_2024`). Uma página não pode dizer "abaixo da média" com
    base num número diferente do que a outra mostra.
  * **Defeitos do rascunho corrigidos** (o R não roda inteiro):
      - ITC impresso com o percentil no lugar do valor em R$, e o percentual da
        receita formatado como moeda ("R$ 35%");
      - variáveis inexistentes (`corpo`, `intro`, `percentil_itc_25`) e
        `glue(texto, ...)` concatenando a própria função;
      - o ramo "transferências é a maior fonte" não devolvia nada;
      - frases coladas sem espaço ("brasileiras.Observa-se") e ponto duplo;
      - faixa de ITC com buracos em 50 e 60 (caíam no texto neutro);
      - 4º quintil descrito como "entre os 60% e 80% com maior receita",
        quando são os 20% a 40% com maior receita;
      - "acima da média nacional" da Cosip afirmado só pelo percentil: com
        percentil 61 o valor pode estar abaixo da média, que é puxada para cima
        pelos maiores. Agora a frase só sai quando o valor de fato supera;
      - frases sem oração principal ("Em relação às transferências..., que
        somam ... ." / ". Sendo R$ ...") ganharam a oração que faltava;
      - "arrecadatório de Custeio do Serviço de Iluminação Pública" virou o
        nome do tributo: Contribuição para o Custeio do Serviço...
  * **Acentuação e grafia** conforme o resto do folheto. Nenhum travessão.

**Destaques.** O trecho entre `**` sai em negrito azul na página (quintil,
valores por habitante e as comparações com os outros municípios). Fora do PDF
os asteriscos ficam visíveis, como em Markdown.

Funções puras, sem ReportLab: dá para testar os 5.440 municípios sem gerar PDF.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from core.tokens import ANO_BASE, ANO_REF

TRF = "transferencias_correntes"
ITC = "imposto_taxas_contribuicoes"
CON = "contribuicoes"
OUR = "outras_receita"
UNIAO = "tranferencias_uniao"          # sic: é o field do export
ESTADOS = "tranferencias_estados"
COSIP = "contribuicoes_iluminacao_publica"

# Ordem do `max.col(..., ties.method = "first")` do R: em empate, vence a primeira.
ORDEM_FONTES = (TRF, ITC, CON, OUR)

_ORDINAL = {1: "primeiro", 2: "segundo", 3: "terceiro", 4: "quarto", 5: "quinto"}

TITULO_POSICAO = "Posição no país"
TITULO_TRF = "Transferências correntes"
TITULO_PROPRIA = "Arrecadação própria"

# Espaço não separável entre "R$" e o número: o cifrão sozinho no fim da linha e
# o valor na seguinte se lê como dois dados. Quem diagrama quebra só no espaço
# comum (o simpleSplit do ReportLab trata este caractere como espaço qualquer).
NBSP = " "


@dataclass(frozen=True)
class Rubrica:
    pc: float                 # R$/hab; 0 quando o export omitiu (valor zero)
    pct: int | None           # percentil nacional (supera_pct_nacional)
    absoluto: float


@dataclass(frozen=True)
class Bloco:
    titulo: str
    texto: str                # com destaques entre **


# ─── Formatação (padrão BR: "." no milhar) ──────────────────────────────────

def _reais(v: float) -> str:
    return f"R${NBSP}" + f"{int(round(v)):,}".replace(",", ".")


def _pct(v: float) -> str:
    return f"{int(round(v)):,}".replace(",", ".") + "%"


def _numero(rotulo) -> int | None:
    """'2º quintil' -> 2. Mesmo regex do R (`^\\d+`)."""
    m = re.match(r"\s*(\d+)", str(rotulo or ""))
    return int(m.group(1)) if m else None


def sem_destaques(texto: str) -> str:
    """O texto como sai impresso, sem a marcação dos destaques."""
    return texto.replace("**", "")


# ─── Leitura do JSON ─────────────────────────────────────────────────────────

def _rubricas(d: dict) -> dict[str, Rubrica]:
    """Nível 1 e nível 2 num dicionário só, por field.

    O export omite rubrica de valor zero; quem pede uma ausente recebe
    Rubrica(0, None, 0), que é o que o dado diz: nada arrecadado.
    """
    det = d.get("estrutura_receita_detalhada") or {}
    itens = list(d.get("estrutura_receita_resumo") or []) + \
        list(det.get("nivel_2_categorias") or [])
    out = {}
    for r in itens:
        out[r["field"]] = Rubrica(pc=r.get("per_capita") or 0.0,
                                  pct=r.get("supera_pct_nacional"),
                                  absoluto=r.get("valor_absoluto") or 0.0)
    return out


def _media_nacional(d: dict, field: str) -> float | None:
    medias = d.get("_medias_receitas") or {}
    return ((medias.get("nacional") or {}).get("media") or {}).get(field)


def maior_fonte(rubricas: dict[str, Rubrica]) -> str:
    vazia = Rubrica(0.0, None, 0.0)
    return max(ORDEM_FONTES, key=lambda f: rubricas.get(f, vazia).absoluto)


# ─── 1. Posição no país (quintil de receita por habitante) ──────────────────

def texto_posicao(nome: str, uf: str, q25: int, p25: int, q00: int | None,
                  sintese: dict) -> str:
    comp = _pct(100 - p25)
    abre = (f"{nome} ({uf}) integra o **{_ORDINAL[q25]} quintil** de receita por "
            f"habitante, ")
    inferior = (f"com uma receita por habitante inferior à de **{comp} das cidades "
                f"brasileiras**.")

    if q25 == 1:
        t = (abre + "situando-se no grupo dos **20% dos municípios mais "
             "subfinanciados** do país, " + inferior)
    elif q25 == 2:
        t = (abre + "situando-se na faixa de baixa arrecadação per capita (entre os "
             "20% e 40% com menor receita por habitante no país), " + inferior)
    elif q25 == 3:
        t = (abre + "situando-se na faixa intermediária nacional (entre os 40% e 60% "
             "com maior arrecadação per capita)")
        if p25 > 50:
            t += "."
        elif p25 == 50:
            t += ", ocupando exatamente a **mediana nacional**."
        else:
            t += ", " + inferior
    elif q25 == 4:
        t = (abre + "situando-se na faixa de média-alta arrecadação nacional (entre "
             "os 20% e 40% com maior receita per capita).")
    else:
        t = (abre + "situando-se no grupo dos **20% dos municípios com maior "
             "arrecadação per capita** do país.")

    if q00 is not None and q25 < q00:
        t += (f" Observa-se que, entre {ANO_BASE} e {ANO_REF}, o município **caiu do "
              f"{q00}º quintil para o {q25}º**.")
        rec, rec_med = (sintese.get("delta_receita_per_capita_pct"),
                        sintese.get("media_nacional_delta_receita_per_capita_pct"))
        pop, pop_med = (sintese.get("delta_populacao_pct"),
                        sintese.get("media_nacional_delta_populacao_pct"))
        if None not in (rec, rec_med, pop, pop_med) and rec < rec_med:
            if pop > pop_med:
                t += (" No mesmo período, o município apresentou um crescimento "
                      "populacional acima da média nacional, enquanto a sua receita "
                      "não acompanhou esse ritmo, ficando abaixo da média do país.")
            elif pop < pop_med:
                t += (" O crescimento da receita do município não acompanhou o "
                      "ritmo nacional, ficando abaixo da média do país.")
    return t


# ─── 2. Transferências correntes ────────────────────────────────────────────

def texto_transferencias(nome: str, receita_pc: float, trf: Rubrica, uni: Rubrica,
                         est: Rubrica, media_uniao: float, principal: bool) -> str:
    """Os quatro ramos do R (correntes e União, cada um acima ou abaixo de 50),
    com a abertura mudando conforme as transferências sejam ou não a maior fonte."""
    v_trf = _reais(trf.pc)
    p_trf = _pct(trf.pc / receita_pc * 100)
    v_uni, v_est = _reais(uni.pc), _reais(est.pc)
    p_uni = _pct(uni.pc / receita_pc * 100)
    p_est = _pct(est.pc / receita_pc * 100)
    v_media = _reais(media_uniao)
    comp_corr = _pct(100 - trf.pct)
    comp_uni = _pct(100 - uni.pct)
    estados_bom = est.pct is not None and est.pct >= 60

    if principal:
        base = (f"Sua principal fonte de recursos provém das transferências correntes, "
                f"que somam **{v_trf} por habitante** e correspondem a {p_trf} do "
                f"orçamento total")
    else:
        base = (f"Em relação às transferências correntes, que somam **{v_trf} por "
                f"habitante** e correspondem a {p_trf} do orçamento total")

    if trf.pct < 50:
        if uni.pct < 50:
            gargalo = (f"o gargalo é ainda mais crítico nas Transferências da União, "
                       f"nas quais o município obtém apenas **{v_uni} por morador**, "
                       f"valor muito abaixo da média nacional de {v_media}, o que faz "
                       f"com que {nome} receba menos verbas federais por habitante do "
                       f"que **{comp_uni} das cidades** do país.")
            gargalo = (("Por mais que o município receba um bom aporte de "
                        "Transferências dos Estados, " + gargalo) if estados_bom
                       else gargalo[0].upper() + gargalo[1:])
            if principal:
                corpo = (". Contudo, mesmo sendo a principal fonte de recursos da "
                         f"cidade, esse volume per capita é inferior ao recebido por "
                         f"**{comp_corr} dos municípios** do país.")
            else:
                corpo = (", observa-se que esse volume per capita é inferior ao "
                         f"recebido por **{comp_corr} dos municípios** do país.")
            return f"{base}{corpo} {gargalo}"

        # União >= 50: desdobramento União x Estados, sem o enquadramento de gargalo.
        if principal:
            return (f"{base}, sendo **{v_uni} por habitante** ({p_uni}) em "
                    f"Transferências da União e **{v_est} por habitante** ({p_est}) "
                    f"em Transferências dos Estados.")
        return (f"{base}, observa-se que **{v_uni} por habitante** ({p_uni}) vêm de "
                f"Transferências da União e **{v_est} por habitante** ({p_est}), de "
                f"Transferências dos Estados.")

    # Correntes >= 50.
    if uni.pct < 50:
        e_estado = " e nas Transferências do Estado" if estados_bom else ""
        fecho = (f" Esse valor está muito abaixo da média nacional ({v_media}), "
                 f"fazendo com que {nome} receba menos repasses federais por "
                 f"habitante do que **{comp_uni} das cidades** do país.")
        if principal:
            return (f"{base}. Embora o município apresente um bom desempenho geral "
                    f"nesse indicador{e_estado}, observa-se que as Transferências da "
                    f"União atingem apenas **{v_uni} por morador**.{fecho}")
        return (f"{base}, observa-se que, embora o município apresente um bom "
                f"desempenho geral nesse indicador{e_estado}, as Transferências da "
                f"União atingem apenas **{v_uni} por morador**.{fecho}")

    if principal:
        return f"{base}."
    return (f"As transferências correntes somam **{v_trf} por habitante** e "
            f"correspondem a {p_trf} do orçamento total.")


# ─── 3. Arrecadação própria (impostos, taxas e Cosip) ───────────────────────

def texto_itc(receita_pc: float, itc: Rubrica, principal: bool) -> str:
    v = _reais(itc.pc)
    p = _pct(itc.pc / receita_pc * 100)
    if principal:
        t = (f"A principal fonte de recursos do município são os Impostos, Taxas e "
             f"Contribuições de Melhoria, com arrecadação de **{v} por habitante**, "
             f"representando {p} da receita total.")
    else:
        t = (f"Em relação aos Impostos, Taxas e Contribuições de Melhoria, o município "
             f"apresenta uma arrecadação de **{v} por habitante**, representando {p} "
             f"da receita total.")
    if itc.pct is None:
        return t
    if itc.pct > 60:
        t += (f" O município se destaca nesse quesito, com arrecadação superior à de "
              f"**{itc.pct}% dos municípios** do país.")
    elif itc.pct >= 50:
        t += (" Nesse quesito, o município situa-se na média nacional, com arrecadação "
              "alinhada à da maioria das cidades brasileiras, superando "
              f"**{itc.pct}% dos municípios** do país.")
    return t


def texto_cosip(cosip: Rubrica, media: float | None) -> str:
    """Frase da Cosip, ou '' na faixa neutra (percentil entre 40 e 60)."""
    # O R escreve "arrecadatório de Custeio do Serviço..."; o tributo é a
    # Contribuição PARA o Custeio, e é esse o nome que vai impresso.
    nome = "Contribuição para o Custeio do Serviço de Iluminação Pública (Cosip)"
    v = _reais(cosip.pc)
    v_media = _reais(media) if media is not None else None

    if cosip.pc <= 0:
        # O R não previa: o export omite a rubrica de quem não arrecadou nada.
        t = (f"Em relação às Contribuições, observa-se que o município tem um grande "
             f"potencial arrecadatório na {nome}: em {ANO_REF}, a cidade **não "
             f"registrou arrecadação** dessa contribuição")
        return t + (f", cuja média nacional é de {v_media} por habitante."
                    if v_media else ".")
    if cosip.pct is None:
        return ""
    if cosip.pct > 60:
        t = (f"Em relação às Contribuições, observa-se que o município apresenta um bom "
             f"desempenho na arrecadação da {nome}, registrando **{v} por habitante**, ")
        if media is not None and cosip.pc > media:
            return t + (f"valor acima da média nacional ({v_media}) e superior ao de "
                        f"{cosip.pct}% dos municípios que arrecadam a Cosip.")
        return t + f"valor superior ao de {cosip.pct}% dos municípios que arrecadam a Cosip."
    if cosip.pct < 40:
        t = (f"Em relação às Contribuições, observa-se que o município tem um grande "
             f"potencial arrecadatório na {nome}: atualmente, a cidade arrecada "
             f"**{v} por habitante**")
        return t + (f", valor abaixo da média nacional ({v_media})."
                    if v_media else ".")
    return ""


def _junta(*frases: str) -> str:
    return " ".join(f for f in frases if f)


# ─── Montagem ────────────────────────────────────────────────────────────────

def blocos_resumo_fiscal(d: dict, nome: str, uf: str) -> list[Bloco] | None:
    """Os blocos de texto da página, na ordem em que saem impressos.

    Devolve None quando falta o essencial (quintil, percentil, receita ou uma
    das rubricas de transferência). O chamador decide o que fazer; aqui não se
    inventa texto sobre dado ausente.
    """
    perc = d.get("percentil") or {}
    q25 = _numero(perc.get("quintil"))
    p25 = perc.get("percentil_numero")
    receita_pc = (d.get("receita_corrente") or {}).get("per_capita")
    h2000 = (d.get("posicao_historica") or {}).get("ano_2000") or {}
    q00 = _numero(h2000.get("quintil"))
    sintese = d.get("sintese_fiscal_2000_2024") or {}

    rub = _rubricas(d)
    vazia = Rubrica(0.0, None, 0.0)
    trf, itc = rub.get(TRF, vazia), rub.get(ITC, vazia)
    uni, est = rub.get(UNIAO, vazia), rub.get(ESTADOS, vazia)
    cosip = rub.get(COSIP, vazia)
    media_uniao = _media_nacional(d, UNIAO)
    media_cosip = _media_nacional(d, COSIP)

    if (q25 not in _ORDINAL or p25 is None or not receita_pc
            or trf.pct is None or uni.pct is None or media_uniao is None):
        return None

    posicao = Bloco(TITULO_POSICAO, texto_posicao(nome, uf, q25, p25, q00, sintese))
    fonte = maior_fonte(rub)

    if fonte == ITC:
        return [
            posicao,
            Bloco(TITULO_PROPRIA, _junta(texto_itc(receita_pc, itc, principal=True),
                                         texto_cosip(cosip, media_cosip))),
            Bloco(TITULO_TRF, texto_transferencias(nome, receita_pc, trf, uni, est,
                                                   media_uniao, principal=False)),
        ]

    # Transferências como maior fonte é o caso do R. Contribuições ou Outras
    # Receitas como maior fonte o R não trata: com os dados de 2025 são 5 dos
    # 5.440 municípios (Outras Receitas), nenhum no recorte publicado. Para eles
    # sai o texto de transferências sem a afirmação de que elas são a principal
    # fonte, que seria falsa.
    principal = fonte == TRF
    return [
        posicao,
        Bloco(TITULO_TRF, texto_transferencias(nome, receita_pc, trf, uni, est,
                                               media_uniao, principal=principal)),
        Bloco(TITULO_PROPRIA, _junta(texto_itc(receita_pc, itc, principal=False),
                                     texto_cosip(cosip, media_cosip))),
    ]

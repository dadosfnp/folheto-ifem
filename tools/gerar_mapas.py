"""
Gera os mapas da página "Os Municípios no IFEM" em alta resolução.

    data/ifem/mapa_IFEM.png        Brasil inteiro, uma bolinha por município
    data/ifem/regioes/<UF>.png     um por estado (o quadro no canto da página)

POR QUE EXISTE
Os PNGs anteriores eram print de tela do mapa do site (749 x 766 px). Na página
A5 o mapa ocupa uns 330pt de largura, o que dá ~160 dpi: borrado na impressão.
Aqui o mapa é desenhado a partir dos dados oficiais, na resolução que se quiser
(o padrão dá ~520 dpi no Brasil e mais de 600 dpi nos estados).

FONTES (só leitura)
  <SUBFINANCIADOS_DIR>/ifem/static/ifem/dados/malha_municipios.json
      malha municipal do IBGE, simplificada; a mesma da animação da landing
  <PLANILHAS_DIR>/populacao.xlsx                    coordx, coordy, população, UF
  <PLANILHAS_DIR>/receitas_correntes_<ANO_REF>.xlsx quintil de receita por hab.

Município sem receita declarada no ano não tem quintil e fica sem bolinha (o
território dele aparece normalmente).

USO
    python tools/gerar_mapas.py                 # Brasil + 27 estados
    python tools/gerar_mapas.py --uf RS,SP      # só esses estados (sem o Brasil)
    python tools/gerar_mapas.py --so-brasil
"""
import argparse
import json
import os
import re
import sys
from pathlib import Path

try:
    import pandas as pd
except ImportError:
    sys.exit("Falta 'pandas'. Rode: pip install -r requirements.txt")

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR / "python"))
from temas.ifem_mapa import decodificar_malha, desenhar  # noqa: E402

SAIDA_BRASIL = ROOT_DIR / "data" / "ifem" / "mapa_IFEM.png"
SAIDA_UF = ROOT_DIR / "data" / "ifem" / "regioes"
MALHA_REL = Path("ifem") / "static" / "ifem" / "dados" / "malha_municipios.json"

LARGURA_BRASIL = 2400   # px; o mapa sai com ~330pt na página
LARGURA_UF = 1000       # px; o quadro do estado tem ~100pt
# No quadro do estado a bolinha é maior, proporcionalmente: com a mesma fração
# da largura do Brasil ela viraria um ponto de 1pt no quadro de 100pt.
ESCALA_RAIO_UF = 1.6


def carrega_env() -> dict:
    """Lê o .env da raiz (mesmo formato dos outros scripts de tools/)."""
    env = {}
    p = ROOT_DIR / ".env"
    if p.exists():
        for linha in p.read_text(encoding="utf-8").splitlines():
            linha = linha.strip()
            if linha and not linha.startswith("#") and "=" in linha:
                k, v = linha.split("=", 1)
                env[k.strip()] = v.strip()
    return env


def main() -> int:
    ap = argparse.ArgumentParser(description="Gera os mapas do IFEM em alta resolução")
    ap.add_argument("--uf", help="só estes estados, separados por vírgula")
    ap.add_argument("--so-brasil", action="store_true", help="só o mapa do Brasil")
    args = ap.parse_args()

    env = carrega_env()
    planilhas = Path(os.getenv("PLANILHAS_DIR") or env.get("PLANILHAS_DIR", ""))
    subfin = Path(os.getenv("SUBFINANCIADOS_DIR") or env.get("SUBFINANCIADOS_DIR")
                  or ROOT_DIR.parent / "Subfinanciados")
    ano = int(os.getenv("ANO_REF") or env.get("ANO_REF", "2025"))

    malha_path = subfin / MALHA_REL
    for p in (malha_path, planilhas / "populacao.xlsx",
              planilhas / f"receitas_correntes_{ano}.xlsx"):
        if not p.exists():
            sys.exit(f"[erro] não encontrado: {p}\n"
                     f"        Confira PLANILHAS_DIR e SUBFINANCIADOS_DIR no .env.")

    print(f"Malha: {malha_path}")
    poligonos = decodificar_malha(json.loads(malha_path.read_text(encoding="utf-8")))

    pop = pd.read_excel(planilhas / "populacao.xlsx",
                        usecols=["cod_ibge", "uf", "coordx", "coordy", "populacao_25"])
    rec = pd.read_excel(planilhas / f"receitas_correntes_{ano}.xlsx",
                        usecols=["cod_ibge", "quintil"])
    base = pop.merge(rec, on="cod_ibge", how="left")
    base["cod_ibge"] = base["cod_ibge"].astype(str)
    base["q"] = base["quintil"].astype(str).str.extract(r"^(\d)", expand=False)

    uf_de = dict(zip(base["cod_ibge"], base["uf"]))
    cods_por_uf: dict[str, list[str]] = {}
    for cod in poligonos:
        cods_por_uf.setdefault(uf_de.get(cod, "?"), []).append(cod)

    # Por código IBGE: dentro de cada faixa de tamanho é a ordem de desenho, e
    # tem que ser neutra em relação à receita (ver `desenhar`).
    validos = (base.dropna(subset=["q", "coordx", "coordy", "populacao_25"])
               .sort_values("cod_ibge"))
    pontos_por_uf: dict[str, list] = {}
    for r in validos.itertuples():
        pontos_por_uf.setdefault(r.uf, []).append(
            (float(r.coordx), float(r.coordy), int(r.q), float(r.populacao_25)))
    print(f"Municípios: {len(poligonos):,} na malha, {len(validos):,} com quintil de {ano}")

    ufs = sorted(u for u in cods_por_uf if re.fullmatch(r"[A-Z]{2}", u))
    if args.uf:
        ufs = [u.strip().upper() for u in args.uf.split(",")]

    if not args.uf:
        todos = [p for pts in pontos_por_uf.values() for p in pts]
        img = desenhar(poligonos, todos, LARGURA_BRASIL,
                       divisas={u: cods_por_uf[u] for u in ufs})
        img.save(SAIDA_BRASIL, optimize=True)
        print(f"[OK] {SAIDA_BRASIL}  {img.size[0]}x{img.size[1]}")

    if args.so_brasil:
        return 0
    SAIDA_UF.mkdir(parents=True, exist_ok=True)
    for uf in ufs:
        polys = {c: poligonos[c] for c in cods_por_uf.get(uf, [])}
        if not polys:
            print(f"[aviso] {uf}: sem municípios na malha", file=sys.stderr)
            continue
        img = desenhar(polys, pontos_por_uf.get(uf, []), LARGURA_UF,
                       escala_raio=ESCALA_RAIO_UF)
        destino = SAIDA_UF / f"{uf}.png"
        img.save(destino, optimize=True)
        print(f"[OK] {destino}  {img.size[0]}x{img.size[1]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

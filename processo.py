"""Raio-X do processo: lê o número único do CNJ e busca os metadados na API pública DataJud.

Número único (Resolução CNJ 65/2008): NNNNNNN-DD.AAAA.J.TR.OOOO
    NNNNNNN  número sequencial do processo no ano, na unidade de origem
    DD       dígito verificador (módulo 97)
    AAAA     ano de ajuizamento
    J        segmento do Poder Judiciário
    TR       tribunal (ou região)
    OOOO     unidade de origem (vara, foro ou juizado)
"""
import os
import re
from datetime import datetime

import requests

URL_DATAJUD = "https://api-publica.datajud.cnj.jus.br/api_publica_{alias}/_search"
# Chave pública vigente publicada pelo CNJ em datajud-wiki.cnj.jus.br/api-publica/acesso
# (o CNJ pode trocá-la; para sobrescrever sem mudar o código, use DATAJUD_API_KEY).
CHAVE_PUBLICA = "TXpyMllLSUJIOW84aDU4bldtY2M6ZnQxaTN0WkxRcENaanQzWU9aRGw2dw=="

PADRAO_CNJ = re.compile(r"(?<!\d)(\d{7})-?(\d{2})\.?(\d{4})\.?(\d)\.?(\d{2})\.?(\d{4})(?!\d)")

SEGMENTOS = {
    "1": "Supremo Tribunal Federal", "2": "Conselho Nacional de Justiça", "3": "Superior Tribunal de Justiça",
    "4": "Justiça Federal", "5": "Justiça do Trabalho", "6": "Justiça Eleitoral",
    "7": "Justiça Militar da União", "8": "Justiça Estadual", "9": "Justiça Militar Estadual",
}
UFS = ["AC", "AL", "AP", "AM", "BA", "CE", "DF", "ES", "GO", "MA", "MT", "MS", "MG", "PA", "PB", "PR", "PE",
       "PI", "RJ", "RN", "RS", "RO", "RR", "SC", "SE", "SP", "TO"]
TRT = {1: "RJ", 2: "SP (capital)", 3: "MG", 4: "RS", 5: "BA", 6: "PE", 7: "CE", 8: "PA e AP", 9: "PR",
       10: "DF e TO", 11: "AM e RR", 12: "SC", 13: "PB", 14: "RO e AC", 15: "SP (Campinas)", 16: "MA",
       17: "ES", 18: "GO", 19: "AL", 20: "SE", 21: "RN", 22: "PI", 23: "MT", 24: "MS"}
TRF = {1: "DF, MG (até 2022) e Norte/Centro-Oeste", 2: "RJ e ES", 3: "SP e MS", 4: "RS, SC e PR",
       5: "PE, AL, CE, PB, RN e SE", 6: "MG"}
TJM = {13: "tjmmg", 21: "tjmrs", 26: "tjmsp"}


def encontrar(texto):
    """Devolve os números CNJ (só dígitos, 20 posições) encontrados no texto, sem repetição."""
    vistos = []
    for m in PADRAO_CNJ.finditer(texto or ""):
        numero = "".join(m.groups())
        if numero not in vistos:
            vistos.append(numero)
    return vistos


def formatar(numero):
    return f"{numero[:7]}-{numero[7:9]}.{numero[9:13]}.{numero[13]}.{numero[14:16]}.{numero[16:]}"


def digito_valido(numero):
    n, dd, ano, j, tr, origem = numero[:7], numero[7:9], numero[9:13], numero[13], numero[14:16], numero[16:]
    return int(n + ano + j + tr + origem + dd) % 97 == 1


def decodificar(numero):
    n, dd, ano, j, tr, origem = numero[:7], numero[7:9], numero[9:13], numero[13], numero[14:16], numero[16:]
    t = int(tr)
    segmento = SEGMENTOS.get(j, "Segmento desconhecido")
    tribunal, uf, alias = "Tribunal não identificado", "", None
    if j == "8" and 1 <= t <= 27:
        uf = UFS[t - 1]
        tribunal = "Tribunal de Justiça do Distrito Federal e Territórios" if uf == "DF" else f"Tribunal de Justiça ({uf})"
        alias = "tjdft" if uf == "DF" else f"tj{uf.lower()}"
    elif j == "5" and t in TRT:
        tribunal, uf, alias = f"Tribunal Regional do Trabalho da {t}ª Região", TRT[t], f"trt{t}"
    elif j == "5" and t == 0:
        tribunal, alias = "Tribunal Superior do Trabalho", "tst"
    elif j == "4" and t in TRF:
        tribunal, uf, alias = f"Tribunal Regional Federal da {t}ª Região", TRF[t], f"trf{t}"
    elif j == "6" and 1 <= t <= 27:
        uf = UFS[t - 1]
        tribunal, alias = f"Tribunal Regional Eleitoral ({uf})", f"tre-{uf.lower()}"
    elif j == "6" and t == 0:
        tribunal, alias = "Tribunal Superior Eleitoral", "tse"
    elif j == "3":
        tribunal, alias = "Superior Tribunal de Justiça", "stj"
    elif j == "7":
        tribunal, alias = "Superior Tribunal Militar", "stm"
    elif j == "9" and t in TJM:
        tribunal, uf, alias = f"Tribunal de Justiça Militar ({UFS[t - 1]})", UFS[t - 1], TJM[t]
    elif j == "1":
        tribunal = "Supremo Tribunal Federal"
    return {
        "numero": numero,
        "formatado": formatar(numero),
        "valido": digito_valido(numero),
        "partes": [
            ("Sequencial", n, "Número do processo no ano, na unidade de origem"),
            ("Dígito", dd, "Verificador (módulo 97)" + (" · confere" if digito_valido(numero) else " · NÃO confere")),
            ("Ano", ano, "Ano em que a ação foi ajuizada"),
            ("Segmento", j, segmento),
            ("Tribunal", tr, tribunal + (f" · {uf}" if uf and uf not in tribunal else "")),
            ("Origem", origem, "Unidade de origem (vara, foro ou juizado)" if origem != "0000"
             else "Processo originário do próprio tribunal"),
        ],
        "segmento": segmento,
        "tribunal": tribunal,
        "uf": uf,
        "ano": ano,
        "origem": origem,
        "alias": alias,
    }


def _data(texto):
    if not texto:
        return ""
    for formato in ("%Y-%m-%dT%H:%M:%S.%fZ", "%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%dT%H:%M:%S", "%Y%m%d%H%M%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(texto[:26].rstrip("Z") + ("Z" if formato.endswith("Z") else ""), formato).strftime("%d/%m/%Y")
        except ValueError:
            continue
    return texto[:10]


def consultar_datajud(numero, alias):
    """Metadados públicos do processo no DataJud (processos sigilosos não aparecem)."""
    if not alias:
        return {"erro": "Tribunal sem endpoint público no DataJud."}
    chave = os.getenv("DATAJUD_API_KEY", CHAVE_PUBLICA)
    try:
        resposta = requests.post(
            URL_DATAJUD.format(alias=alias),
            headers={"Authorization": f"APIKey {chave}", "Content-Type": "application/json"},
            json={"query": {"match": {"numeroProcesso": numero}}, "size": 3},
            timeout=25,
        )
    except Exception as erro:
        return {"erro": f"DataJud indisponível ({erro.__class__.__name__})."}
    if resposta.status_code in (401, 403):
        return {"erro": "O DataJud recusou a chave pública (o CNJ pode tê-la trocado). Configure DATAJUD_API_KEY."}
    if resposta.status_code >= 400:
        return {"erro": f"DataJud respondeu {resposta.status_code}."}
    hits = resposta.json().get("hits", {}).get("hits", [])
    if not hits:
        return {"erro": "Processo não encontrado na base pública (pode ser sigiloso, recente ou de outro tribunal)."}
    # o mesmo processo pode ter registros por grau (G1, G2...): usa o de movimentação mais recente
    fonte = max((h.get("_source", {}) for h in hits),
                key=lambda s: s.get("dataHoraUltimaAtualizacao") or "")
    movimentos = sorted(fonte.get("movimentos", []), key=lambda m: m.get("dataHora") or "", reverse=True)
    return {
        "classe": (fonte.get("classe") or {}).get("nome", ""),
        "assuntos": [a.get("nome", "") for a in fonte.get("assuntos", []) if isinstance(a, dict) and a.get("nome")],
        "orgao": (fonte.get("orgaoJulgador") or {}).get("nome", ""),
        "municipio_ibge": (fonte.get("orgaoJulgador") or {}).get("codigoMunicipioIBGE", ""),
        "grau": fonte.get("grau", ""),
        "sistema": (fonte.get("sistema") or {}).get("nome", ""),
        "formato": (fonte.get("formato") or {}).get("nome", ""),
        "ajuizamento": _data(fonte.get("dataAjuizamento", "")),
        "atualizado": _data(fonte.get("dataHoraUltimaAtualizacao", "")),
        "sigilo": fonte.get("nivelSigilo", 0),
        "graus_encontrados": sorted({h.get("_source", {}).get("grau", "") for h in hits} - {""}),
        "movimentos": [(_data(m.get("dataHora", "")), m.get("nome", "")) for m in movimentos[:8]],
        "total_movimentos": len(movimentos),
    }


def raio_x(texto):
    """Para cada número CNJ do texto: estrutura decodificada + dados do DataJud."""
    saida = []
    for numero in encontrar(texto)[:3]:
        info = decodificar(numero)
        info["datajud"] = consultar_datajud(numero, info["alias"]) if info["valido"] else {
            "erro": "Dígito verificador não confere: confira o número antes de consultar."}
        saida.append(info)
    return saida


def resumo_para_agentes(itens):
    linhas = []
    for p in itens:
        d = p["datajud"]
        linha = f"Processo {p['formatado']} · {p['segmento']} · {p['tribunal']} · ajuizado em {p['ano']}"
        if not d.get("erro"):
            linha += (f" · classe: {d['classe']} · órgão julgador: {d['orgao']} · grau: {d['grau']}"
                      f" · assuntos: {', '.join(d['assuntos'][:4])}"
                      + (f" · último movimento: {d['movimentos'][0][1]} em {d['movimentos'][0][0]}"
                         if d["movimentos"] else ""))
        linhas.append(linha)
    return "\n".join(linhas)

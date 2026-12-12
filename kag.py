"""KAG (Knowledge Augmented Generation) do Probitas.AI.

Em vez de só buscar trechos de texto parecidos com a pergunta (RAG), o modo KAG monta um
grafo de conhecimento com as leis oficiais do Planalto:

    Lei --contém--> Artigo --cita--> Artigo (da mesma lei ou de outra lei)

Cada artigo guarda o texto oficial vigente (o texto riscado/revogado é descartado) e o link
direto para ele. O Agente Consultor usa o grafo em três passos:
  1. explorar_lei      -> encontra os artigos de uma lei ligados ao tema;
  2. consultar_artigos -> lê o texto oficial dos artigos e as ligações (quem cita quem);
  3. conferência K2    -> antes de seguir, toda citação "art. N da Lei X" é conferida no grafo.
"""
import json
import re
import threading
import time
import unicodedata
from pathlib import Path

import requests
from bs4 import BeautifulSoup
from crewai.tools import BaseTool
from pydantic import BaseModel, Field

from ferramentas import CABECALHOS, decodificar, registrar_fonte
from guardrails import dominio_permitido, registrar

PASTA_CACHE = Path(__file__).parent / "conhecimento"
PLANALTO = "https://www.planalto.gov.br/ccivil_03/"

# Leis já conhecidas pelo grafo: id -> (nome, link oficial compilado, apelidos)
LEIS = {
    "CF": ("Constituição Federal de 1988", PLANALTO + "constituicao/constituicaocompilado.htm",
           ["constituicao federal", "constituicao da republica", "constituicao", "cf/88", "cf/1988", "crfb", "cf"]),
    "CLT": ("Consolidação das Leis do Trabalho (CLT)", PLANALTO + "decreto-lei/del5452compilado.htm",
            ["consolidacao das leis do trabalho", "decreto-lei 5.452", "decreto-lei no 5.452", "clt"]),
    "CC": ("Código Civil (Lei 10.406/2002)", PLANALTO + "leis/2002/l10406compilada.htm",
           ["codigo civil", "lei 10.406", "cc/2002", "cc"]),
    "CPC": ("Código de Processo Civil (Lei 13.105/2015)", PLANALTO + "_ato2015-2018/2015/lei/l13105.htm",
            ["codigo de processo civil", "lei 13.105", "cpc"]),
    "CDC": ("Código de Defesa do Consumidor (Lei 8.078/1990)", PLANALTO + "leis/l8078compilado.htm",
            ["codigo de defesa do consumidor", "lei 8.078", "cdc"]),
    "CP": ("Código Penal (Decreto-Lei 2.848/1940)", PLANALTO + "decreto-lei/del2848compilado.htm",
           ["codigo penal", "decreto-lei 2.848", "cp"]),
    "CPP": ("Código de Processo Penal (Decreto-Lei 3.689/1941)", PLANALTO + "decreto-lei/del3689compilado.htm",
            ["codigo de processo penal", "decreto-lei 3.689", "cpp"]),
    "INQUILINATO": ("Lei do Inquilinato (Lei 8.245/1991)", PLANALTO + "leis/l8245.htm",
                    ["lei do inquilinato", "inquilinato", "lei 8.245"]),
    "FGTS": ("Lei do FGTS (Lei 8.036/1990)", PLANALTO + "leis/l8036consol.htm", ["lei do fgts", "lei 8.036"]),
    "AVISO": ("Lei do Aviso Prévio (Lei 12.506/2011)", PLANALTO + "_ato2011-2014/2011/lei/l12506.htm",
              ["lei do aviso previo", "lei 12.506"]),
    "LGPD": ("Lei Geral de Proteção de Dados (Lei 13.709/2018)", PLANALTO + "_ato2015-2018/2018/lei/l13709.htm",
             ["lei geral de protecao de dados", "lgpd", "lei 13.709"]),
    "ECA": ("Estatuto da Criança e do Adolescente (Lei 8.069/1990)", PLANALTO + "leis/l8069compilado.htm",
            ["estatuto da crianca e do adolescente", "eca", "lei 8.069"]),
}

TRAVA = threading.Lock()  # agentes podem chamar ferramentas em paralelo
GRAFO = {}        # id da lei -> {"nome", "url", "artigos": {numero: {...}}}
CONSULTADOS = []  # artigos lidos nesta consulta (para a tela)

CABECALHO = re.compile(r"(?<![\w.])Art\.\s*(\d{1,2}\.\d{3}|\d{1,4})\s*[º°o]?\s*(-\s*[A-Z]{1,2}\b)?")
NOTAS = re.compile(r"\s*\((?:Reda[çc][ãa]o dada|Inclu[íi]d[oa]|Vide|Acrescid[oa]|Renumerad[oa]|Revogad[oa]|"
                   r"Vig[êe]ncia|Produ[çc][ãa]o de efeito|Regulamento|Express[ãa]o)[^()]{0,220}\)", re.I)
VERSAO_CACHE = "v2"
REFERENCIA = re.compile(r"\bart(?:igo)?s?\.?\s*(\d{1,2}\.\d{3}|\d{1,4})\s*[º°o]?(\s*-\s*[A-Z]{1,2}\b)?", re.I)


def limpar_consulta():
    CONSULTADOS.clear()


def sem_acento(texto):
    return unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode().lower()


def normalizar_numero(numero, sufixo=""):
    numero = numero.replace(".", "").lstrip("0") or "0"
    sufixo = (sufixo or "").replace("-", "").replace(" ", "").upper()
    return f"{numero}-{sufixo}" if sufixo else numero


def _alias_regex(alias):
    alias = re.escape(alias).replace(r"\ ", r"\s+")
    alias = alias.replace(r"lei\s+", r"lei\s+(?:n[ºo°.]*\s*)?")
    alias = re.sub(r"(\d)\\\.(\d)", r"\1\\.?\2", alias)
    return re.compile(r"(?<![\w])" + alias + r"(?![\w])")


APELIDOS = sorted(
    [(lei_id, a, _alias_regex(a)) for lei_id, (_, _, apelidos) in LEIS.items() for a in apelidos],
    key=lambda x: -len(x[1]),
)


def encontrar_lei(texto):
    """Devolve (id da lei, posição) da primeira lei mencionada no texto, ou (None, -1)."""
    alvo = sem_acento(texto).replace("nº", "n").replace("n.º", "n")
    melhor = (None, -1)
    for lei_id, _, padrao in APELIDOS:
        m = padrao.search(alvo)
        if m and (melhor[1] < 0 or m.start() < melhor[1]):
            melhor = (lei_id, m.start())
    return melhor


def identificar_lei(lei):
    """Aceita sigla, nome, número ou link do Planalto. Devolve o id no grafo ou None."""
    lei = (lei or "").strip()
    if lei.startswith("http"):
        if not dominio_permitido(lei):
            return None
        for lei_id, (_, url, _) in LEIS.items():
            if url.split("/")[-1] == lei.split("#")[0].split("/")[-1]:
                return lei_id
        lei_id = "URL:" + lei.split("#")[0].split("/")[-1].rsplit(".", 1)[0].upper()
        LEIS.setdefault(lei_id, (lei_id.replace("URL:", "Norma "), lei.split("#")[0], []))
        return lei_id
    if lei.upper() in LEIS:
        return lei.upper()
    return encontrar_lei(lei)[0]


# ---------------------------------------------------------------- construção do grafo
def _baixar(url):
    ultimo = None
    for _ in range(3):
        try:
            resposta = requests.get(url, timeout=40, headers=CABECALHOS)
            resposta.raise_for_status()
            return decodificar(resposta.content)
        except Exception as erro:
            ultimo = erro
            time.sleep(2)
    raise RuntimeError(f"não foi possível abrir {url} ({ultimo})")


def _ligacoes(texto, lei_id):
    cita = []
    for m in REFERENCIA.finditer(texto):
        numero = normalizar_numero(m.group(1), m.group(2))
        janela = texto[m.end(): m.end() + 70]
        proximo = REFERENCIA.search(janela)
        if proximo:
            janela = janela[: proximo.start()]
        outra, pos = encontrar_lei(janela)
        destino = outra if outra and re.search(r"\b(d[aoe]s?|na|no)\s*$", sem_acento(janela[:pos]) + " ") else lei_id
        if destino != lei_id or numero != "0":
            cita.append(f"{destino}:{numero}")
    for m in re.finditer(r"Lei\s+n[ºo°.]*\s*(\d{1,2}\.?\d{3})", texto):
        outra, _ = encontrar_lei("lei " + m.group(1))
        if outra and outra != lei_id:
            cita.append(f"{outra}:*")
    return list(dict.fromkeys(cita))


def montar_lei(lei_id):
    nome, url, _ = LEIS[lei_id]
    sopa = BeautifulSoup(_baixar(url), "html.parser")
    for tag in sopa(["script", "style", "strike", "s", "del"]):  # texto riscado = revogado
        tag.decompose()
    texto = " ".join(sopa.get_text(" ").split())
    texto = NOTAS.sub("", texto)  # tira "(Redação dada pela Lei...)", "(Incluído pela...)" etc.
    texto = re.sub(r"§\s*(\d+)\s+o\b", r"§ \1º", texto)
    cabecalhos = list(CABECALHO.finditer(texto))
    artigos = {}
    for i, m in enumerate(cabecalhos):
        numero = normalizar_numero(m.group(1), m.group(2))
        if numero in artigos:  # repetições (ex.: ADCT na Constituição) ficam de fora
            continue
        fim = cabecalhos[i + 1].start() if i + 1 < len(cabecalhos) else len(texto)
        corpo = texto[m.start(): fim].strip()[:4000]
        artigos[numero] = {
            "numero": numero,
            "texto": corpo,
            "url": f"{url}#art{numero.replace('-', '').lower()}",
            "cita": _ligacoes(corpo[m.end() - m.start():], lei_id),
        }
    return {"id": lei_id, "nome": nome, "url": url, "artigos": artigos, "montado_em": time.time()}


def carregar_lei(lei_id):
    with TRAVA:
        return _carregar_lei(lei_id)


def _carregar_lei(lei_id):
    if lei_id in GRAFO:
        return GRAFO[lei_id]
    arquivo = PASTA_CACHE / (re.sub(r"[^A-Za-z0-9]+", "-", lei_id) + f"-{VERSAO_CACHE}.json")
    if arquivo.exists() and time.time() - arquivo.stat().st_mtime < 7 * 86400:
        GRAFO[lei_id] = json.loads(arquivo.read_text(encoding="utf-8"))
        return GRAFO[lei_id]
    lei = montar_lei(lei_id)
    try:
        PASTA_CACHE.mkdir(exist_ok=True)
        arquivo.write_text(json.dumps(lei, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass
    GRAFO[lei_id] = lei
    registrar("K1", f"Grafo montado: {lei['nome']} com {len(lei['artigos'])} artigos lidos do texto oficial.")
    return lei


def citado_por(lei_id, numero):
    alvo = f"{lei_id}:{numero}"
    return [f"{l}:{n}" for l, lei in GRAFO.items() for n, a in lei["artigos"].items() if alvo in a["cita"]][:8]


def _resumo(artigo, tamanho=180):
    texto = artigo["texto"]
    return texto[:tamanho] + ("…" if len(texto) > tamanho else "")


def _rotulo(chave):
    lei_id, numero = chave.split(":", 1)
    sigla = lei_id.replace("URL:", "")
    return f"{sigla} (lei inteira)" if numero == "*" else f"{sigla} art. {numero}"


# ---------------------------------------------------------------- ferramentas do Consultor
LISTA_LEIS = ", ".join(LEIS)


class EntradaExplorar(BaseModel):
    lei: str = Field(..., description=f"Lei a explorar: sigla ({LISTA_LEIS}), nome, número ou link do Planalto.")
    tema: str = Field(..., description="Palavras-chave do assunto, ex.: 'prazo pagamento verbas rescisórias'.")


class ExplorarLei(BaseTool):
    name: str = "explorar_lei"
    description: str = (
        "Grafo de leis (KAG): encontra os artigos de uma lei que tratam do tema informado. "
        "Use antes de citar artigos, para descobrir os números certos."
    )
    args_schema: type[BaseModel] = EntradaExplorar

    def _run(self, lei: str, tema: str) -> str:
        lei_id = identificar_lei(lei)
        if not lei_id:
            return (f"Lei '{lei}' não está no grafo. Leis disponíveis: {LISTA_LEIS}. Para outra lei, "
                    "encontre o link oficial com busca_juridica e passe o link do Planalto aqui.")
        try:
            dados = carregar_lei(lei_id)
        except Exception as erro:
            registrar("K1", f"Não foi possível montar o grafo de {lei}: {erro}", "alerta")
            return f"Não foi possível abrir a lei agora ({erro}). Use busca_juridica e ler_pagina_oficial."
        termos = [t for t in re.findall(r"\w{4,}", sem_acento(tema))]
        pontos = []
        for numero, art in dados["artigos"].items():
            alvo = sem_acento(art["texto"])
            nota = sum(alvo.count(t[:7]) for t in termos) + 3 * sum(t[:7] in alvo[:250] for t in termos)
            if nota:
                pontos.append((nota, numero, art))
        pontos.sort(key=lambda x: -x[0])
        if not pontos:
            return f"Nenhum artigo da {dados['nome']} trata de '{tema}'. Tente outras palavras."
        linhas = [f"Artigos da {dados['nome']} ligados a '{tema}':"]
        for _, numero, art in pontos[:6]:
            linhas.append(f"- Art. {numero}: {_resumo(art)}\n  Link: {art['url']}")
        registrar("K1", f"Exploração no grafo: {dados['nome']} · tema '{tema}'.")
        return "\n".join(linhas)


class EntradaConsultar(BaseModel):
    lei: str = Field(..., description=f"Lei dos artigos: sigla ({LISTA_LEIS}), nome, número ou link do Planalto.")
    artigos: str = Field(..., description="Números dos artigos separados por vírgula, ex.: '477, 487, 488'.")


class ConsultarArtigos(BaseTool):
    name: str = "consultar_artigos"
    description: str = (
        "Grafo de leis (KAG): devolve o texto oficial vigente dos artigos, o link direto e as ligações "
        "(artigos que ele cita e que o citam). Use para conferir cada artigo antes de citá-lo."
    )
    args_schema: type[BaseModel] = EntradaConsultar

    def _run(self, lei: str, artigos: str) -> str:
        lei_id = identificar_lei(lei)
        if not lei_id:
            return f"Lei '{lei}' não está no grafo. Leis disponíveis: {LISTA_LEIS}."
        try:
            dados = carregar_lei(lei_id)
        except Exception as erro:
            registrar("K1", f"Não foi possível montar o grafo de {lei}: {erro}", "alerta")
            return f"Não foi possível abrir a lei agora ({erro})."
        blocos = []
        for bruto in re.findall(r"\d{1,2}\.\d{3}|\d{1,4}(?:\s*-\s*[A-Z]{1,2}\b)?", artigos)[:6]:
            partes = re.match(r"([\d.]+)\s*(-\s*[A-Z]{1,2})?", bruto)
            numero = normalizar_numero(partes.group(1), partes.group(2))
            art = dados["artigos"].get(numero)
            if not art:
                blocos.append(f"### Art. {numero} — NÃO EXISTE na {dados['nome']}. Não cite este artigo.")
                continue
            CONSULTADOS.append(f"{lei_id}:{numero}")
            registrar_fonte(f"{dados['nome']} · art. {numero}", art["url"])
            vizinhos = []
            for chave in art["cita"][:6]:
                outra, num = chave.split(":", 1)
                destino = GRAFO.get(outra, {}).get("artigos", {}).get(num)
                vizinhos.append(f"  - cita {_rotulo(chave)}" + (f": {_resumo(destino, 120)}" if destino else ""))
            for chave in citado_por(lei_id, numero)[:4]:
                vizinhos.append(f"  - é citado por {_rotulo(chave)}")
            blocos.append(
                f"### Art. {numero} da {dados['nome']}\nLink oficial: {art['url']}\n"
                f"Texto vigente: {art['texto'][:1800]}\n"
                + ("Ligações no grafo:\n" + "\n".join(vizinhos) if vizinhos else "Ligações no grafo: nenhuma.")
            )
        registrar("K1", f"Consulta ao grafo: {dados['nome']} · arts. {artigos}.")
        return "\n\n".join(blocos) or "Informe números de artigos, ex.: '477, 487'."


# ---------------------------------------------------------------- guardrail K2
def conferir_citacoes(texto):
    """K2: confere no grafo se cada 'art. N da Lei X' citado existe mesmo naquela lei."""
    texto = getattr(texto, "raw", texto)
    conferidas, erradas = 0, []
    vistos = set()
    for m in REFERENCIA.finditer(texto):
        janela = texto[m.end(): m.end() + 90]
        proximo = REFERENCIA.search(janela)
        if proximo:
            janela = janela[: proximo.start()]
        lei_id, pos = encontrar_lei(janela)
        if not lei_id or not re.search(r"\b(d[aoe]s?|na|no)\s*$", sem_acento(janela[:pos]) + " "):
            continue
        numero = normalizar_numero(m.group(1), m.group(2))
        if (lei_id, numero) in vistos:
            continue
        vistos.add((lei_id, numero))
        try:
            dados = carregar_lei(lei_id)
        except Exception:
            continue
        if numero in dados["artigos"]:
            conferidas += 1
        else:
            erradas.append(f"art. {numero} da {dados['nome']}")
    if erradas:
        registrar("K2", "Citação não encontrada no grafo: " + "; ".join(erradas) + ". O Consultor foi orientado a refazer.",
                  "alerta")
        return False, ("Estas citações não existem na lei indicada: " + "; ".join(erradas)
                       + ". Use consultar_artigos para achar o artigo certo e refaça a fundamentação.")
    registrar("K2", f"{conferidas} citação(ões) de artigos conferida(s) no grafo de leis." if conferidas
              else "Nenhuma citação de artigo com lei identificável para conferir.")
    return True, texto

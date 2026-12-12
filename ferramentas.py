"""Ferramentas dos agentes, já com o guardrail de retrieval aplicado:
só entram resultados e páginas de sites oficiais (.jus.br, .leg.br e planalto.gov.br).
"""
import time

import requests
from bs4 import BeautifulSoup
from crewai.tools import BaseTool
from pydantic import BaseModel, Field

from guardrails import dominio_permitido, filtro_busca, registrar

FONTES = []

CABECALHOS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126 Safari/537.36",
    "Accept-Language": "pt-BR,pt;q=0.9",
}


def decodificar(conteudo):
    """Escolhe a codificação que gera mais palavras em português corretas
    (páginas do Planalto declaram uma codificação e usam outra)."""
    melhor, pontos = None, -1
    for codificacao in ("utf-8", "cp1252", "latin-1"):
        try:
            texto = conteudo.decode(codificacao)
        except UnicodeDecodeError:
            continue
        nota = texto.count("ção") + texto.count("ão") + texto.count("é")
        if nota > pontos:
            melhor, pontos = texto, nota
    return melhor


def limpar_fontes():
    FONTES.clear()


def registrar_fonte(titulo, url):
    if url and url not in [f["url"] for f in FONTES]:
        FONTES.append({"titulo": titulo or url, "url": url})


class EntradaBusca(BaseModel):
    consulta: str = Field(..., description="Tema jurídico a pesquisar, em poucas palavras (ex.: 'aviso prévio CLT').")


class BuscaJuridica(BaseTool):
    name: str = "busca_juridica"
    description: str = (
        "Pesquisa leis e jurisprudência SOMENTE em sites oficiais: Planalto (leis, CLT, Constituição), "
        "tribunais e CNJ (.jus.br) e Congresso (.leg.br). Devolve título, link e resumo."
    )
    args_schema: type[BaseModel] = EntradaBusca
    max_resultados: int = 8

    def _run(self, consulta: str) -> str:
        from ddgs import DDGS

        itens = []
        for motor in ("bing", "yahoo", "auto"):
            try:
                itens = DDGS(timeout=15).text(
                    f"{consulta} {filtro_busca()}", region="br-pt", backend=motor, max_results=self.max_resultados
                ) or []
            except Exception:
                itens = []
            if itens:
                break

        aceitos, recusados = [], 0
        for i in itens:
            url = str(i.get("href", ""))
            if url.startswith("http") and dominio_permitido(url):
                aceitos.append(i)
            else:
                recusados += 1
        if recusados:
            registrar("R1", f"{recusados} resultado(s) de sites não oficiais descartado(s) na busca '{consulta}'.")
        if not aceitos:
            return "Nenhum resultado em fonte oficial. Tente outros termos (ex.: número do artigo ou nome da lei)."

        linhas = []
        for i in aceitos:
            registrar_fonte(i.get("title", ""), i["href"])
            linhas.append(f"- {i.get('title', '')}\n  Link: {i['href']}\n  Resumo: {i.get('body', '')}")
        return "\n".join(linhas)


class EntradaPagina(BaseModel):
    url: str = Field(..., description="Link completo de um site oficial (.jus.br, .leg.br ou planalto.gov.br).")
    procurar: str = Field(
        "", description="Opcional: termo para localizar no texto, como 'Art. 477'. Devolve os trechos ao redor."
    )


class LerPaginaOficial(BaseTool):
    name: str = "ler_pagina_oficial"
    description: str = (
        "Abre uma página de site oficial e devolve o texto. Em páginas longas (como a CLT), "
        "informe 'procurar' com o artigo desejado para receber só os trechos relevantes."
    )
    args_schema: type[BaseModel] = EntradaPagina
    limite_caracteres: int = 6000

    def _run(self, url: str, procurar: str = "") -> str:
        if not dominio_permitido(url):
            registrar("R2", f"Leitura recusada (site não oficial): {url}", "bloqueado")
            return "Acesso negado pelo guardrail: só é permitido ler sites oficiais (.jus.br, .leg.br, planalto.gov.br)."
        resposta, ultimo_erro = None, None
        for _ in range(3):  # sites oficiais às vezes derrubam a conexão: tenta até 3 vezes
            try:
                resposta = requests.get(url, timeout=25, headers=CABECALHOS)
                resposta.raise_for_status()
                break
            except Exception as erro:
                resposta, ultimo_erro = None, erro
                time.sleep(2)
        if resposta is None:
            return f"Não foi possível abrir a página ({ultimo_erro})."

        sopa = BeautifulSoup(decodificar(resposta.content), "html.parser")
        for tag in sopa(["script", "style", "nav", "footer", "header", "aside", "form"]):
            tag.decompose()
        texto = " ".join(sopa.get_text(" ").split())
        titulo = sopa.title.get_text(strip=True) if sopa.title else url
        registrar_fonte(titulo, url)

        if procurar:
            trechos, inicio, alvo = [], 0, procurar.lower()
            minusculo = texto.lower()
            while len(trechos) < 4:
                pos = minusculo.find(alvo, inicio)
                if pos < 0:
                    break
                trechos.append(texto[max(0, pos - 300): pos + 1500])
                inicio = pos + len(alvo)
            if trechos:
                return "\n...\n".join(trechos)[: self.limite_caracteres]
            return f"O termo '{procurar}' não foi encontrado. Início da página:\n{texto[:2000]}"
        return texto[: self.limite_caracteres] or "Página sem texto legível."

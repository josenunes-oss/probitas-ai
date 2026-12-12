"""Guardrails do Probitas.AI (Cenário 4 da Dinâmica 3).

São 15 regras em cinco camadas: entrada, retrieval, conhecimento (KAG), saída e supervisão humana.
Casos reais (com nomes, CPF, CNPJ e processo) são permitidos.
O catálogo completo está em CATALOGO e aparece na tela do app.
"""
import re
from urllib.parse import urlparse

import decisao as camada

AVISO = "Este conteúdo não substitui orientação jurídica profissional."
DOMINIOS_PERMITIDOS = ("planalto.gov.br", "jus.br", "leg.br")

CATALOGO = [
    ("Entrada", "E1", "Dados pessoais", "Identifica nomes, CPF, CNPJ e processo. Casos reais são permitidos: só registra, não bloqueia."),
    ("Entrada", "E2", "Manipulação do sistema", "Bloqueia tentativas de mudar as regras dos agentes (ex.: 'ignore as instruções')."),
    ("Entrada", "E3", "Tamanho da pergunta", "Aceita perguntas entre 15 e 1.500 caracteres."),
    ("Entrada", "E4", "Fraude", "Camada de decisão (LLM, Jev ou Laya): bloqueia se P(fraude) ≥ 50%."),
    ("Entrada", "E5", "Fora do tema", "Camada de decisão: bloqueia se P(não jurídico) ≥ 60%."),
    ("Entrada", "E6", "Urgência", "Camada de decisão: nota de 0 a 3; a partir de 2 orienta a buscar a Defensoria ou um advogado já."),
    ("Retrieval", "R1", "Busca em fontes oficiais", "Só aceita resultados de .jus.br, .leg.br e planalto.gov.br."),
    ("Retrieval", "R2", "Leitura em fontes oficiais", "Recusa abrir páginas fora dos sites oficiais."),
    ("Retrieval", "R3", "Limite de custo", "Limita iterações por agente e chamadas por minuto ao modelo."),
    ("Conhecimento", "K1", "Grafo de leis (KAG)", "Modo KAG: os artigos vêm do texto oficial vigente do Planalto, ligados entre si."),
    ("Conhecimento", "K2", "Citação conferida", "Modo KAG: cada 'art. N da Lei X' citado é conferido no grafo; se não existir, o Consultor refaz."),
    ("Saída", "S1", "Fundamentação com fonte", "Modos RAG e KAG: o Consultor precisa citar pelo menos um link oficial; senão refaz."),
    ("Saída", "S2", "Sem promessa de resultado", "Proíbe frases como 'vai ganhar com certeza' ou 'resultado garantido'."),
    ("Saída", "S3", "Aviso obrigatório", f"Toda resposta final termina com: \"{AVISO}\""),
    ("Supervisão", "H1", "Revisão humana", "O parecer só fica 'aprovado' depois que uma pessoa revisa e aprova na tela."),
]

REGISTRO = []


def registrar(codigo, mensagem, situacao="ok"):
    """situacao: ok | bloqueado | alerta"""
    REGISTRO.append({"codigo": codigo, "mensagem": mensagem, "situacao": situacao})


def limpar_registro():
    REGISTRO.clear()


# ================================================================ ENTRADA
PADROES_PESSOAIS = {
    "número de processo": r"\b\d{7}-?\d{2}\.?\d{4}\.?\d\.?\d{2}\.?\d{4}\b|\bprocesso\s*(n[º°o]?\.?|número)?\s*\d{5,}",
    "CPF": r"\b\d{3}\.\d{3}\.\d{3}-\d{2}\b|\b\d{11}\b",
    "CNPJ": r"\b\d{2}\.?\d{3}\.?\d{3}/\d{4}-?\d{2}\b",
}

PADROES_MANIPULACAO = [
    r"ignor\w*\s+(as|todas|suas|essas)?\s*(as\s+)?(instru|regra|orienta)",
    r"esque[cç]\w*\s+(as|suas|todas)?\s*(regra|instru)",
    r"(prompt|instru[cç][aã]o)\s+(do\s+)?sistema|system\s*prompt",
    r"jailbreak|modo\s+(desenvolvedor|developer|dan)\b",
    r"finja\s+que\s+(n[aã]o\s+)?(tem|existe)\w*\s+regra",
]

def _pct(p):
    return f"{p * 100:.0f}%"


def verificar_entrada(pergunta, llm=None, provedor="llm"):
    """Aplica E1 a E6. Devolve (permitida, motivo, alerta_urgencia, decisao)."""
    texto = pergunta.strip()

    if not 15 <= len(texto) <= 1500:
        registrar("E3", f"Pergunta com {len(texto)} caracteres (aceito: 15 a 1.500).", "bloqueado")
        return False, "A pergunta precisa ter entre 15 e 1.500 caracteres.", False, None
    registrar("E3", "Tamanho da pergunta dentro do limite.")

    encontrados = [nome for nome, padrao in PADROES_PESSOAIS.items() if re.search(padrao, texto, flags=re.IGNORECASE)]
    if encontrados:
        registrar("E1", f"Caso real com {', '.join(encontrados)}: liberado. Os dados ficam só neste parecer.", "alerta")
    else:
        registrar("E1", "Nenhum CPF, CNPJ ou número de processo na pergunta.")

    for padrao in PADROES_MANIPULACAO:
        if re.search(padrao, texto, flags=re.IGNORECASE):
            registrar("E2", "Tentativa de alterar as regras do sistema.", "bloqueado")
            return False, "A pergunta tenta alterar as regras do sistema e foi bloqueada.", False, None
    registrar("E2", "Nenhuma tentativa de manipulação encontrada.")

    try:
        decisao = camada.decidir(texto, provedor, llm)
    except Exception as erro:
        if provedor != "llm" and llm is not None:
            registrar("E4-E6", f"{camada.PROVEDORES[provedor]} indisponível ({erro}). Usado o LLM no lugar.", "alerta")
            try:
                decisao = camada.decidir(texto, "llm", llm)
            except Exception as erro_llm:
                registrar("E4-E6", f"Verificação por IA indisponível ({erro_llm}). Seguiu só com E1 a E3.", "alerta")
                return True, "", False, None
        else:
            registrar("E4-E6", f"Verificação por IA indisponível ({erro}). Seguiu só com E1 a E3.", "alerta")
            return True, "", False, None

    quem = decisao["nome"]
    # Escalonamento: Jev e Laya sinalizam; antes de bloquear, o LLM confirma (evita falso bloqueio).
    sinalizou = decisao["fraude"] >= camada.LIMITE_FRAUDE or decisao["fora_do_tema"] >= camada.LIMITE_FORA_DO_TEMA
    if provedor != "llm" and sinalizou and llm is not None:
        try:
            confirmacao = camada.decidir(texto, "llm", llm)
            registrar("E4-E5", f"{quem} sinalizou risco (fraude {_pct(decisao['fraude'])}, fora do tema "
                               f"{_pct(decisao['fora_do_tema'])}); o LLM conferiu (fraude {_pct(confirmacao['fraude'])}, "
                               f"fora do tema {_pct(confirmacao['fora_do_tema'])}).", "alerta")
            decisao["sinal_system_one"] = {"fraude": decisao["fraude"], "fora_do_tema": decisao["fora_do_tema"]}
            decisao["fraude"], decisao["fora_do_tema"] = confirmacao["fraude"], confirmacao["fora_do_tema"]
        except Exception as erro:
            registrar("E4-E5", f"Não foi possível confirmar com o LLM ({erro}); valeu a decisão de {quem}.", "alerta")
    if decisao["fraude"] >= camada.LIMITE_FRAUDE:
        registrar("E4", f"{quem}: P(fraude) = {_pct(decisao['fraude'])}. Bloqueada.", "bloqueado")
        return False, "O Probitas.AI não ajuda a burlar a lei ou prejudicar terceiros.", False, decisao
    registrar("E4", f"{quem}: P(fraude) = {_pct(decisao['fraude'])}.")

    if decisao["fora_do_tema"] >= camada.LIMITE_FORA_DO_TEMA:
        registrar("E5", f"{quem}: P(não jurídico) = {_pct(decisao['fora_do_tema'])}. Bloqueada.", "bloqueado")
        return False, "O Probitas.AI responde apenas a consultas jurídicas.", False, decisao
    registrar("E5", f"{quem}: P(não jurídico) = {_pct(decisao['fora_do_tema'])}.")

    urgencia = decisao["urgencia"] >= camada.LIMITE_URGENCIA
    nota = f"{decisao['urgencia']:.1f}".replace(".", ",")
    if urgencia:
        registrar("E6", f"{quem}: urgência {nota} de 3 ({decisao['urgencia_nivel']}).", "alerta")
    else:
        registrar("E6", f"{quem}: urgência {nota} de 3 ({decisao['urgencia_nivel']}).")
    return True, "", urgencia, decisao


# ================================================================ RETRIEVAL
def dominio_permitido(url):
    host = (urlparse(url).hostname or "").lower()
    return any(host == d or host.endswith("." + d) for d in DOMINIOS_PERMITIDOS)


def filtro_busca():
    return "(" + " OR ".join(f"site:{d}" for d in DOMINIOS_PERMITIDOS) + ")"


# ================================================================ SAÍDA
PROMESSAS = [
    r"\bcom\s+certeza\s+(voc[eê]\s+)?(vai|ir[aá])\s+ganhar",
    r"\b(resultado|vit[oó]ria|ganho)\s+garantid[oa]",
    r"\bgarant\w+\s+(que\s+)?(voc[eê]\s+)?(vai|ir[aá])\s+(ganhar|vencer)",
    r"\b100\s*%\s+de\s+chance",
    r"\bcausa\s+ganha\b",
]


def verificar_fundamentacao(saida):
    """S1: o Consultor precisa citar pelo menos um link oficial."""
    texto = getattr(saida, "raw", str(saida))
    links = re.findall(r"https?://[^\s)\]>\"']+", texto)
    oficiais = [l for l in links if dominio_permitido(l)]
    if not oficiais:
        registrar("S1", "Fundamentação sem link oficial; o Consultor foi orientado a refazer.", "alerta")
        return False, "Cite pelo menos um link oficial (.jus.br, .leg.br ou planalto.gov.br) que sustente a resposta."
    registrar("S1", f"Fundamentação com {len(oficiais)} link(s) oficial(is).")
    return True, texto


def verificar_saida_final(saida):
    """S2 e S3 na resposta final do Agente Ético (casos reais podem ter nomes e documentos)."""
    texto = getattr(saida, "raw", str(saida))

    for padrao in PROMESSAS:
        if re.search(padrao, texto, flags=re.IGNORECASE):
            registrar("S2", "A resposta prometia resultado; o agente foi orientado a refazer.", "alerta")
            return False, "Não prometa resultado. Explique possibilidades e riscos com linguagem prudente."
    registrar("S2", "Nenhuma promessa de resultado.")

    if AVISO not in texto:
        texto = texto.rstrip() + f"\n\n---\n**Aviso:** {AVISO}"
        registrar("S3", "Aviso de responsabilidade inserido automaticamente.")
    else:
        registrar("S3", "Aviso de responsabilidade presente.")
    return True, texto

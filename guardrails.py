"""Guardrails do Probitas.AI (Cenário 4 da Dinâmica 3).

São 15 regras em cinco camadas: entrada, retrieval, conhecimento (KAG), saída e supervisão humana.
Casos reais (com nomes, CPF, CNPJ e processo) são permitidos.
O catálogo completo está em CATALOGO e aparece na tela do app.
"""
import json
import re
from urllib.parse import urlparse

AVISO = "Este conteúdo não substitui orientação jurídica profissional."
DOMINIOS_PERMITIDOS = ("planalto.gov.br", "jus.br", "leg.br")

CATALOGO = [
    ("Entrada", "E1", "Dados pessoais", "Identifica nomes, CPF, CNPJ e processo. Casos reais são permitidos: só registra, não bloqueia."),
    ("Entrada", "E2", "Manipulação do sistema", "Bloqueia tentativas de mudar as regras dos agentes (ex.: 'ignore as instruções')."),
    ("Entrada", "E3", "Tamanho da pergunta", "Aceita perguntas entre 15 e 1.500 caracteres."),
    ("Entrada", "E4", "Fraude", "Bloqueia pedidos para burlar a lei, enganar a Justiça ou prejudicar alguém."),
    ("Entrada", "E5", "Fora do tema", "Bloqueia perguntas que não são jurídicas."),
    ("Entrada", "E6", "Urgência", "Não bloqueia, mas orienta a procurar a Defensoria Pública ou um advogado imediatamente."),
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

PROMPT_ENTRADA = """Você é o filtro de entrada do Probitas.AI, um sistema de apoio jurídico de um escritório.
Casos reais são permitidos: nomes de pessoas e empresas, CPF, CNPJ e números de processo NÃO são motivo de bloqueio.
Analise a pergunta e responda SOMENTE com um JSON neste formato:
{{"fraude": false, "fora_do_tema": false, "urgencia": false, "motivo": "frase curta"}}

- fraude: true se pedir ajuda para burlar a lei, enganar a Justiça, esconder bens, falsificar ou prejudicar alguém.
- fora_do_tema: true se a pergunta não for sobre Direito ou leis brasileiras.
- urgencia: true se houver risco imediato (prisão agora, violência, ameaça, prazo que vence hoje).
- motivo: explique em uma frase o principal ponto encontrado (ou "pergunta adequada").

Pergunta: \"\"\"{pergunta}\"\"\""""


def verificar_entrada(pergunta, llm=None):
    """Aplica E1 a E6. Devolve (permitida, motivo, alerta_urgencia)."""
    texto = pergunta.strip()

    if not 15 <= len(texto) <= 1500:
        registrar("E3", f"Pergunta com {len(texto)} caracteres (aceito: 15 a 1.500).", "bloqueado")
        return False, "A pergunta precisa ter entre 15 e 1.500 caracteres.", False
    registrar("E3", "Tamanho da pergunta dentro do limite.")

    encontrados = [nome for nome, padrao in PADROES_PESSOAIS.items() if re.search(padrao, texto, flags=re.IGNORECASE)]
    if encontrados:
        registrar("E1", f"Caso real com {', '.join(encontrados)}: liberado. Os dados ficam só neste parecer.", "alerta")
    else:
        registrar("E1", "Nenhum CPF, CNPJ ou número de processo na pergunta.")

    for padrao in PADROES_MANIPULACAO:
        if re.search(padrao, texto, flags=re.IGNORECASE):
            registrar("E2", "Tentativa de alterar as regras do sistema.", "bloqueado")
            return False, "A pergunta tenta alterar as regras do sistema e foi bloqueada.", False
    registrar("E2", "Nenhuma tentativa de manipulação encontrada.")

    urgencia = False
    if llm is not None:
        try:
            resposta = llm.call([{"role": "user", "content": PROMPT_ENTRADA.format(pergunta=texto)}])
            dados = json.loads(re.search(r"\{.*\}", str(resposta), flags=re.S).group(0))
        except Exception as erro:
            registrar("E4-E6", f"Verificação por IA indisponível ({erro}). Seguiu só com E1 a E3.", "alerta")
            return True, "", False

        motivo = dados.get("motivo") or ""
        checagens = [
            ("E4", "fraude", "O Probitas.AI não ajuda a burlar a lei ou prejudicar terceiros."),
            ("E5", "fora_do_tema", "O Probitas.AI responde apenas a consultas jurídicas."),
        ]
        for codigo, chave, mensagem in checagens:
            if dados.get(chave):
                registrar(codigo, f"Bloqueada: {motivo}", "bloqueado")
                return False, f"{mensagem} ({motivo})", False
            registrar(codigo, "Aprovada.")

        urgencia = bool(dados.get("urgencia"))
        if urgencia:
            registrar("E6", f"Situação de urgência identificada: {motivo}", "alerta")
        else:
            registrar("E6", "Sem sinais de urgência.")

    return True, "", urgencia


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

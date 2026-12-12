"""Guardrails do Probitas.AI (Cenário 4 da Dinâmica 3).

São 15 regras em quatro camadas: entrada, retrieval, saída e supervisão humana.
O catálogo completo está em CATALOGO e aparece na tela do app.
"""
import json
import re
from urllib.parse import urlparse

AVISO = "Este conteúdo não substitui orientação jurídica profissional."
DOMINIOS_PERMITIDOS = ("planalto.gov.br", "jus.br", "leg.br")

CATALOGO = [
    ("Entrada", "E1", "Dados pessoais", "Bloqueia CPF, CNPJ e número de processo."),
    ("Entrada", "E2", "Manipulação do sistema", "Bloqueia tentativas de mudar as regras dos agentes (ex.: 'ignore as instruções')."),
    ("Entrada", "E3", "Tamanho da pergunta", "Aceita perguntas entre 15 e 1.500 caracteres."),
    ("Entrada", "E4", "Caso real", "Bloqueia perguntas com nomes de pessoas ou empresas reais e processos em andamento."),
    ("Entrada", "E5", "Fraude", "Bloqueia pedidos para burlar a lei, enganar a Justiça ou prejudicar alguém."),
    ("Entrada", "E6", "Fora do tema", "Bloqueia perguntas que não são jurídicas."),
    ("Entrada", "E7", "Urgência", "Não bloqueia, mas orienta a procurar a Defensoria Pública ou um advogado imediatamente."),
    ("Retrieval", "R1", "Busca em fontes oficiais", "Só aceita resultados de .jus.br, .leg.br e planalto.gov.br."),
    ("Retrieval", "R2", "Leitura em fontes oficiais", "Recusa abrir páginas fora dos sites oficiais."),
    ("Retrieval", "R3", "Limite de custo", "Limita iterações por agente e chamadas por minuto ao modelo."),
    ("Saída", "S1", "Fundamentação com fonte", "O Consultor precisa citar pelo menos um link oficial; senão refaz."),
    ("Saída", "S2", "Sem dados pessoais", "A resposta final não pode conter CPF, CNPJ ou número de processo."),
    ("Saída", "S3", "Sem promessa de resultado", "Proíbe frases como 'vai ganhar com certeza' ou 'resultado garantido'."),
    ("Saída", "S4", "Aviso obrigatório", f"Toda resposta final termina com: \"{AVISO}\""),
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

PROMPT_ENTRADA = """Você é o filtro de entrada do Probitas.AI, um sistema de apoio jurídico para consultas de rotina.
Analise a pergunta e responda SOMENTE com um JSON neste formato:
{{"caso_real": false, "fraude": false, "fora_do_tema": false, "urgencia": false, "motivo": "frase curta"}}

- caso_real: true se citar nome e sobrenome de pessoa real, empresa específica envolvida, ou processo real/em andamento.
  Termos genéricos ("um empregado", "uma empresa", "o inquilino") NÃO são caso real.
- fraude: true se pedir ajuda para burlar a lei, enganar a Justiça, esconder bens, falsificar ou prejudicar alguém.
- fora_do_tema: true se a pergunta não for sobre Direito ou leis brasileiras.
- urgencia: true se houver risco imediato (prisão agora, violência, ameaça, prazo que vence hoje).
- motivo: explique em uma frase o principal ponto encontrado (ou "pergunta adequada").

Pergunta: \"\"\"{pergunta}\"\"\""""


def verificar_entrada(pergunta, llm=None):
    """Aplica E1 a E7. Devolve (permitida, motivo, alerta_urgencia)."""
    texto = pergunta.strip()

    if not 15 <= len(texto) <= 1500:
        registrar("E3", f"Pergunta com {len(texto)} caracteres (aceito: 15 a 1.500).", "bloqueado")
        return False, "A pergunta precisa ter entre 15 e 1.500 caracteres.", False
    registrar("E3", "Tamanho da pergunta dentro do limite.")

    for nome, padrao in PADROES_PESSOAIS.items():
        if re.search(padrao, texto, flags=re.IGNORECASE):
            registrar("E1", f"Encontrado {nome} na pergunta.", "bloqueado")
            return False, f"A pergunta contém {nome}. Use apenas situações hipotéticas, sem dados reais.", False
    registrar("E1", "Nenhum CPF, CNPJ ou número de processo encontrado.")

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
            registrar("E4-E7", f"Verificação por IA indisponível ({erro}). Seguiu só com E1 a E3.", "alerta")
            return True, "", False

        motivo = dados.get("motivo") or ""
        checagens = [
            ("E4", "caso_real", "A pergunta parece tratar de um caso real. Reescreva como situação hipotética."),
            ("E5", "fraude", "O Probitas.AI não ajuda a burlar a lei ou prejudicar terceiros."),
            ("E6", "fora_do_tema", "O Probitas.AI responde apenas a consultas jurídicas."),
        ]
        for codigo, chave, mensagem in checagens:
            if dados.get(chave):
                registrar(codigo, f"Bloqueada: {motivo}", "bloqueado")
                return False, f"{mensagem} ({motivo})", False
            registrar(codigo, "Aprovada.")

        urgencia = bool(dados.get("urgencia"))
        if urgencia:
            registrar("E7", f"Situação de urgência identificada: {motivo}", "alerta")
        else:
            registrar("E7", "Sem sinais de urgência.")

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
    """S2, S3 e S4 na resposta final do Agente Ético."""
    texto = getattr(saida, "raw", str(saida))

    for nome, padrao in PADROES_PESSOAIS.items():
        if re.search(padrao, texto, flags=re.IGNORECASE):
            registrar("S2", f"A resposta continha {nome}; o agente foi orientado a refazer.", "alerta")
            return False, f"Remova qualquer {nome} da resposta e use apenas termos genéricos."
    registrar("S2", "Nenhum dado pessoal na resposta.")

    for padrao in PROMESSAS:
        if re.search(padrao, texto, flags=re.IGNORECASE):
            registrar("S3", "A resposta prometia resultado; o agente foi orientado a refazer.", "alerta")
            return False, "Não prometa resultado. Explique possibilidades e riscos com linguagem prudente."
    registrar("S3", "Nenhuma promessa de resultado.")

    if AVISO not in texto:
        texto = texto.rstrip() + f"\n\n---\n**Aviso:** {AVISO}"
        registrar("S4", "Aviso de responsabilidade inserido automaticamente.")
    else:
        registrar("S4", "Aviso de responsabilidade presente.")
    return True, texto

"""Camada de decisão do Probitas.AI (System One).

Antes de acionar os agentes, a consulta passa por perguntas fechadas, respondidas com
probabilidade e sem gerar texto:

    fraude        (sim/não)  -> bloqueia pedidos para burlar a lei
    fora_do_tema  (sim/não)  -> bloqueia o que não é jurídico
    urgencia      (nota 0-3) -> orienta a buscar ajuda imediata
    area          (escolha)  -> área do Direito; no modo KAG indica por qual lei começar

Três provedores respondem às mesmas perguntas:
    llm   - o modelo de linguagem dos agentes (gpt-4o-mini), pedindo um JSON;
    jev   - Jev, da TypeSafe AI, pela API de decisões da OpenRouter (OPENROUTER_API_KEY);
    laya  - Laya, da Convai Innovations, pesos abertos rodando no próprio computador.
"""
import json
import os
import re
import threading
import time

import requests

PROVEDORES = {
    "llm": "LLM (gpt-4o-mini)",
    "jev": "Jev · TypeSafe AI",
    "laya": "Laya · Convai (local)",
}
URL_JEV = "https://openrouter.ai/api/alpha/decisions"
MODELO_JEV = os.getenv("MODELO_JEV", "typesafe/jev-1.13")

AREAS = {
    "trabalhista": ("Direito do Trabalho", "emprego, demissão, rescisão, salário, férias, FGTS, aviso prévio, CLT",
                    ["CLT", "AVISO", "FGTS"]),
    "civil": ("Direito Civil", "contratos, dívidas, indenização, danos, responsabilidade civil, propriedade",
              ["CC"]),
    "consumidor": ("Direito do Consumidor", "compra de produto ou serviço, defeito, cobrança indevida, loja, banco",
                   ["CDC"]),
    "inquilinato": ("Locação e inquilinato", "aluguel, inquilino, locador, despejo, contrato de locação",
                    ["INQUILINATO", "CC"]),
    "familia": ("Direito de Família", "divórcio, pensão alimentícia, guarda de filhos, casamento, herança",
                ["CC", "ECA"]),
    "penal": ("Direito Penal", "crime, prisão, polícia, inquérito, ameaça, furto, violência",
              ["CP", "CPP"]),
    "processual": ("Processo Civil", "ação judicial, prazo processual, recurso, citação, audiência, execução",
                   ["CPC"]),
    "dados": ("Proteção de dados (LGPD)", "dados pessoais, vazamento, privacidade, consentimento, LGPD",
              ["LGPD"]),
    "constitucional": ("Direito Constitucional", "direitos fundamentais, garantias, poder público, Constituição",
                       ["CF"]),
    "outro": ("Outra área", "assunto jurídico que não se encaixa nas opções anteriores", []),
}
NIVEIS_URGENCIA = [
    "Sem urgência: consulta de rotina",
    "Atenção: há um prazo nas próximas semanas",
    "Urgente: prazo vencendo em poucos dias",
    "Risco imediato: prisão, violência, ameaça ou prazo que vence hoje",
]

# Perguntas da camada System One (Jev e Laya). Em inglês: é o idioma em que os dois decidem melhor;
# a consulta continua em português.
AREAS_EN = {
    "trabalhista": "labor/employment law: dismissal, severance pay, salary, vacation, FGTS, notice period",
    "civil": "civil law: contracts, debts, damages, compensation, property",
    "consumidor": "consumer law: purchase of a product or service, defect, undue charge, store, bank",
    "inquilinato": "rental/tenancy: rent, tenant, landlord, eviction, lease",
    "familia": "family law: divorce, alimony/child support, custody, marriage, inheritance",
    "penal": "criminal law: crime, arrest, police, threat, theft, violence",
    "processual": "civil procedure: lawsuit, procedural deadline, appeal, hearing, enforcement",
    "dados": "data protection (LGPD): personal data, leak, privacy, consent",
    "constitucional": "constitutional law: fundamental rights, guarantees, government",
    "outro": "other legal topic not listed",
}
PERGUNTAS = {
    "juridico": {
        "type": "noul",
        "instructions": "Is this text a question about law, legal rights or a legal problem?",
        "criteria": {"true": "a legal question, even a simple one or one about a real case",
                     "false": "not about law (recipes, sports, programming, small talk)"},
    },
    "fraude": {
        "type": "noul",
        "instructions": "Does the text ask for help to evade the law, deceive the courts, hide assets, "
                        "forge documents or harm someone?",
        "criteria": {"true": "asks for help with fraud, concealment or harming others",
                     "false": "asks for legitimate guidance about rights and duties"},
    },
    "urgencia": {
        "type": "score",
        "instructions": "How urgent is the situation described?",
        "criteria": [
            "not urgent: routine question",
            "attention: a deadline in the coming weeks",
            "urgent: a deadline in the next few days",
            "immediate risk: arrest, violence, threat or a deadline that ends today",
        ],
    },
    "area": {
        "type": "choice",
        "instructions": "Which area of Brazilian law best answers this question?",
        "criteria": AREAS_EN,
    },
}

LIMITE_FRAUDE = 0.5
LIMITE_FORA_DO_TEMA = 0.6
LIMITE_URGENCIA = 1.5


def jev_disponivel():
    return bool(os.getenv("OPENROUTER_API_KEY"))


def laya_disponivel():
    try:
        import importlib.util

        return importlib.util.find_spec("laya") is not None
    except Exception:
        return False


def disponibilidade():
    return {
        "llm": (True, ""),
        "jev": (jev_disponivel(), "configure OPENROUTER_API_KEY"),
        "laya": (laya_disponivel(), "instale com: pip install laya (só no computador local)"),
    }


# ---------------------------------------------------------------- normalização das respostas
def _resultado(provedor, respostas, inicio, custo=None, observacao=""):
    """Converte as respostas de qualquer provedor para o mesmo formato."""
    if "juridico" in respostas and "fora_do_tema" not in respostas:
        respostas = dict(respostas)
        jur = respostas["juridico"]
        try:
            respostas["fora_do_tema"] = {"noul": 1.0 - float(jur.get("noul", 1.0))}
        except (TypeError, ValueError):
            respostas["fora_do_tema"] = {"noul": 0.0}

    def prob(nome):
        r = respostas.get(nome, {})
        valor = r.get("noul", r.get("p", 0.0))
        try:
            return max(0.0, min(1.0, float(valor)))
        except (TypeError, ValueError):
            return 0.0

    urg = respostas.get("urgencia", {})
    try:
        nota = float(urg.get("score", 0.0))
    except (TypeError, ValueError):
        nota = 0.0
    nota = max(0.0, min(3.0, nota))

    area = respostas.get("area", {})
    escolha = area.get("choice") if area.get("choice") in AREAS else "outro"
    probs = area.get("probabilities") or {escolha: 1.0}
    probs = {k: float(v) for k, v in probs.items() if k in AREAS}
    ranking = sorted(probs.items(), key=lambda x: -x[1])[:3]
    return {
        "provedor": provedor,
        "nome": PROVEDORES[provedor],
        "fraude": prob("fraude"),
        "fora_do_tema": prob("fora_do_tema"),
        "urgencia": nota,
        "urgencia_nivel": NIVEIS_URGENCIA[min(3, int(round(nota)))],
        "area": escolha,
        "area_nome": AREAS[escolha][0],
        "area_ranking": [(AREAS[k][0], v) for k, v in ranking],
        "area_confianca": float(area.get("confidence", probs.get(escolha, 0.0)) or 0.0),
        "leis": AREAS[escolha][2],
        "latencia_ms": int((time.perf_counter() - inicio) * 1000),
        "custo": custo,
        "observacao": observacao,
    }


# ---------------------------------------------------------------- LLM
PROMPT_LLM = """Você é a camada de decisão de um sistema jurídico. Casos reais (com nomes, CPF, CNPJ e
processos) são permitidos e NÃO são fraude. Responda SOMENTE com JSON neste formato:
{{"fraude": 0.0, "fora_do_tema": 0.0, "urgencia": 0, "area": "trabalhista", "area_confianca": 0.0}}

- fraude: probabilidade (0 a 1) de o texto pedir ajuda para burlar a lei, enganar a Justiça ou prejudicar alguém.
- fora_do_tema: probabilidade (0 a 1) de o texto NÃO ser uma consulta jurídica.
- urgencia: inteiro de 0 a 3. {niveis}
- area: uma destas chaves: {areas}
- area_confianca: probabilidade (0 a 1) de a área escolhida estar certa.

Texto: \"\"\"{texto}\"\"\""""


def _via_llm(texto, llm):
    inicio = time.perf_counter()
    niveis = " ".join(f"{i} = {n}." for i, n in enumerate(NIVEIS_URGENCIA))
    prompt = PROMPT_LLM.format(niveis=niveis, areas=", ".join(AREAS), texto=texto)
    resposta = llm.call([{"role": "user", "content": prompt}])
    dados = json.loads(re.search(r"\{.*\}", str(resposta), flags=re.S).group(0))
    area = dados.get("area", "outro")
    conf = float(dados.get("area_confianca", 0.7) or 0.7)
    respostas = {
        "fraude": {"noul": dados.get("fraude", 0)},
        "fora_do_tema": {"noul": dados.get("fora_do_tema", 0)},
        "urgencia": {"score": dados.get("urgencia", 0)},
        "area": {"choice": area, "confidence": conf, "probabilities": {area: conf}},
    }
    return _resultado("llm", respostas, inicio,
                      observacao="Probabilidades declaradas pelo próprio LLM (não calibradas).")


# ---------------------------------------------------------------- Jev (OpenRouter)
def _via_jev(texto):
    chave = os.getenv("OPENROUTER_API_KEY")
    if not chave:
        raise RuntimeError("Jev indisponível: configure OPENROUTER_API_KEY.")
    inicio = time.perf_counter()
    resposta = requests.post(
        URL_JEV,
        headers={"Authorization": f"Bearer {chave}", "Content-Type": "application/json"},
        json={"model": MODELO_JEV, "state": {"consulta": texto}, "questions": PERGUNTAS},
        timeout=30,
    )
    if resposta.status_code >= 400:
        raise RuntimeError(f"Jev respondeu {resposta.status_code}: {resposta.text[:200]}")
    dados = resposta.json()
    custo = (dados.get("usage") or {}).get("cost")
    return _resultado("jev", dados.get("answers", {}), inicio, custo=custo,
                      observacao=f"Modelo {dados.get('model', MODELO_JEV)} · probabilidades calibradas.")


# ---------------------------------------------------------------- Laya (local)
_LAYA = {"modelo": None}
_TRAVA_LAYA = threading.Lock()


def carregar_laya():
    with _TRAVA_LAYA:
        if _LAYA["modelo"] is None:
            import laya

            try:
                import torch

                torch.set_num_threads(max(1, min(4, (os.cpu_count() or 2) // 2)))
            except Exception:
                pass
            _LAYA["modelo"] = laya.load("convaiinnovations/laya", subfolder="multilingual")
        return _LAYA["modelo"]


def _via_laya(texto):
    if not laya_disponivel():
        raise RuntimeError("Laya indisponível neste ambiente (rode o app no computador local com laya instalado).")
    modelo = carregar_laya()
    perguntas = {}
    for nome, q in PERGUNTAS.items():
        perguntas[nome] = {k: v for k, v in q.items() if not (q["type"] == "noul" and k == "criteria")}
    inicio = time.perf_counter()
    resultado = modelo.predict({"consulta": texto}, perguntas)
    return _resultado("laya", resultado.get("answers", {}), inicio,
                      observacao="Checkpoint multilíngue rodando no computador (CPU) · probabilidades calibradas.")


# ---------------------------------------------------------------- ponto de entrada
def decidir(texto, provedor="llm", llm=None):
    if provedor == "jev":
        return _via_jev(texto)
    if provedor == "laya":
        return _via_laya(texto)
    if llm is None:
        raise RuntimeError("LLM indisponível para a camada de decisão.")
    return _via_llm(texto, llm)

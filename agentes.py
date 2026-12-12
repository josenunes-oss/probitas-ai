"""Equipe Probitas.AI: Agente Consultor, Agente Documentador e Agente Ético."""
from datetime import date

from crewai import LLM, Agent, Crew, Process, Task

import kag
from ferramentas import BuscaJuridica, LerPaginaOficial
from guardrails import AVISO, verificar_fundamentacao, verificar_saida_final

REGRAS_GERAIS = f"""
Regras do Probitas.AI:
- Casos reais são permitidos. Use nomes, CPF, CNPJ e números de processo informados só quando forem
  necessários ao parecer (princípio da necessidade da LGPD). Nunca invente dados das partes.
- Toda afirmação jurídica precisa de base legal (lei e artigo) e link de fonte oficial.
- Se não encontrar a base legal, diga "não localizado em fonte oficial" em vez de supor.
- Só use aspas para transcrever texto copiado literalmente da fonte; caso contrário, resuma sem aspas.
- Nunca prometa resultado de processo. Fale em possibilidades, requisitos e riscos.
- Escreva em português do Brasil, em linguagem clara para quem não é da área.
- O texto final sempre termina com: "{AVISO}"
"""


MODOS = {
    "llm": "LLM tradicional",
    "rag": "RAG · fontes oficiais",
    "kag": "KAG · grafo de leis",
}

INSTRUCOES_LLM = (
    "\nVocê trabalha no modo LLM tradicional: não tem ferramentas de pesquisa e responde só com o que sabe.\n"
    "- Não invente links. Cite lei e artigo de memória e marque cada um como '(não conferido em fonte oficial)'.\n"
    "- Se não tiver segurança sobre um artigo, diga isso claramente."
)

INSTRUCOES_KAG = (
    "\nVocê trabalha no modo KAG (grafo de conhecimento das leis). Siga esta ordem:\n"
    "a) Divida a consulta em sub-perguntas jurídicas e, para cada uma, indique a lei que a responde.\n"
    "b) Use explorar_lei para descobrir os artigos ligados ao tema em cada lei.\n"
    "c) Use consultar_artigos para ler o texto vigente e as ligações (artigos citados e que citam).\n"
    "   Siga as ligações quando elas completarem a resposta.\n"
    "d) Use busca_juridica e ler_pagina_oficial só para jurisprudência ou leis que não estão no grafo.\n"
    "e) Cite cada artigo como 'art. N da <lei>' com o link oficial que o grafo devolveu."
)


def guardrail_fundamentacao_kag(saida):
    """S1 (link oficial) e depois K2 (citações conferidas no grafo)."""
    ok, resultado = verificar_fundamentacao(saida)
    if not ok:
        return ok, resultado
    return kag.conferir_citacoes(resultado)


def montar_equipe(pergunta, modelo, temperatura=0.1, ao_concluir_tarefa=None, modo="rag", decisao=None,
                  contexto_processo=""):
    pergunta = pergunta.replace("{", "(").replace("}", ")")
    contexto_processo = (contexto_processo or "").replace("{", "(").replace("}", ")")
    hoje = date.today().strftime("%d/%m/%Y")
    llm = LLM(model=modelo, temperature=temperatura)
    usar_kag = modo == "kag"
    sem_pesquisa = modo == "llm"
    ferramentas_consultor = [] if sem_pesquisa else [BuscaJuridica(), LerPaginaOficial()]
    if usar_kag:
        ferramentas_consultor = [kag.ExplorarLei(), kag.ConsultarArtigos()] + ferramentas_consultor

    consultor = Agent(
        role="Agente Consultor Jurídico",
        goal="Interpretar a legislação e a jurisprudência brasileiras que se aplicam à consulta",
        backstory=(
            "Você é um consultor jurídico experiente. Pesquisa somente em fontes oficiais "
            "(Planalto, tribunais, CNJ e Congresso), confere o texto exato dos artigos e "
            f"aponta quando houver divergência ou mudança recente na lei. Data de hoje: {hoje}.\n{REGRAS_GERAIS}"
            + (INSTRUCOES_KAG if usar_kag else INSTRUCOES_LLM if sem_pesquisa else "")
        ),
        tools=ferramentas_consultor,
        llm=llm,
        allow_delegation=False,
        max_iter=14 if usar_kag else 3 if sem_pesquisa else 12,
        verbose=True,
    )

    documentador = Agent(
        role="Agente Documentador",
        goal="Transformar a fundamentação em uma minuta de parecer clara e bem estruturada",
        backstory=(
            "Você redige pareceres jurídicos objetivos. Usa apenas a fundamentação recebida do "
            f"Consultor, sem acrescentar leis ou fatos que não estejam nela.\n{REGRAS_GERAIS}"
        ),
        llm=llm,
        allow_delegation=False,
        max_iter=5,
        verbose=True,
    )

    etico = Agent(
        role="Agente Ético",
        goal="Validar a coerência legal e a adequação ética da minuta antes de entregá-la",
        backstory=(
            "Você é o revisor de conformidade do escritório. Compara a minuta com a fundamentação, "
            "corrige afirmações sem base legal, mantém só os dados pessoais necessários, retira promessas de "
            "resultado e garante linguagem prudente e acessível. Você tem autoridade para reescrever "
            f"trechos ou recusar a minuta.\n{REGRAS_GERAIS}"
        ),
        llm=llm,
        allow_delegation=False,
        max_iter=5,
        verbose=True,
    )

    fundamentacao = Task(
        description=(
            f"Consulta: {pergunta}\n\n"
            + (f"Dados públicos do processo (DataJud/CNJ):\n{contexto_processo}\n"
               "Use esses dados (órgão julgador, classe, fase) para contextualizar a análise.\n\n"
               if contexto_processo else "")
            + (f"Camada de decisão ({decisao['nome']}): área provável {decisao['area_nome']}"
               + (f"; comece pelas leis {', '.join(decisao['leis'])}" if decisao.get("leis") and usar_kag else "")
               + ". Confirme ou corrija essa indicação.\n\n" if decisao else "")
            + "1. Identifique a área do Direito e as leis aplicáveis.\n"
            + ("2. Use o grafo de leis (explorar_lei e consultar_artigos) para achar e conferir os artigos; "
               "siga as ligações entre eles.\n" if usar_kag else
               "2. Responda com base no seu conhecimento (sem pesquisa) e marque os artigos como não conferidos.\n"
               if sem_pesquisa else
               "2. Pesquise nas fontes oficiais e abra as páginas para conferir o texto dos artigos "
               "(na CLT ou em códigos longos, use o campo 'procurar' com o número do artigo).\n")
            + "3. Se houver, cite súmulas ou entendimentos de tribunais superiores.\n"
            "4. Liste cada base legal com o link oficial."
        ),
        expected_output=(
            "Fundamentação jurídica em tópicos: área do Direito, leis e artigos aplicáveis "
            "(com trecho resumido e link oficial), jurisprudência relevante e pontos de atenção."
        ),
        agent=consultor,
        guardrail=None if sem_pesquisa else guardrail_fundamentacao_kag if usar_kag else verificar_fundamentacao,
        guardrail_max_retries=2,
    )

    minuta = Task(
        description=(
            "Com base na fundamentação do Consultor, redija uma minuta de parecer com: "
            "1. Relatório (resumo da situação e das partes, quando informadas); 2. Fundamentação (leis e artigos, com links); "
            "3. Conclusão (o que a lei prevê e o que depende de análise do caso concreto); "
            "4. Próximos passos recomendados."
        ),
        expected_output="Minuta de parecer em Markdown com Relatório, Fundamentação, Conclusão e Próximos passos.",
        agent=documentador,
        context=[fundamentacao],
    )

    revisao = Task(
        description=(
            "Revise a minuta comparando-a com a fundamentação. Entregue:\n"
            "A) **Parecer final**: a minuta corrigida e pronta para leitura.\n"
            "B) **Checklist do Agente Ético**: para cada item, 'OK' ou o que foi corrigido — "
            "base legal com fonte oficial; dados pessoais só os necessários; ausência de promessa de resultado; "
            "linguagem acessível; limites da resposta deixados claros.\n"
            f"C) Termine com a frase exata: \"{AVISO}\""
        ),
        expected_output="Parecer final revisado, checklist do Agente Ético e o aviso de responsabilidade no final.",
        agent=etico,
        context=[fundamentacao, minuta],
        guardrail=verificar_saida_final,
        guardrail_max_retries=2,
    )

    return Crew(
        agents=[consultor, documentador, etico],
        tasks=[fundamentacao, minuta, revisao],
        process=Process.sequential,
        task_callback=ao_concluir_tarefa,
        max_rpm=20,
        tracing=False,
        verbose=True,
    ), llm

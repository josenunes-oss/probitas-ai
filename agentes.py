"""Equipe Probitas.AI: Agente Consultor, Agente Documentador e Agente Ético."""
from datetime import date

from crewai import LLM, Agent, Crew, Process, Task

from ferramentas import BuscaJuridica, LerPaginaOficial
from guardrails import AVISO, verificar_fundamentacao, verificar_saida_final

REGRAS_GERAIS = f"""
Regras do Probitas.AI:
- Trabalhe apenas com situações hipotéticas. Nunca use nomes reais, CPF, CNPJ ou números de processo.
- Toda afirmação jurídica precisa de base legal (lei e artigo) e link de fonte oficial.
- Se não encontrar a base legal, diga "não localizado em fonte oficial" em vez de supor.
- Só use aspas para transcrever texto copiado literalmente da fonte; caso contrário, resuma sem aspas.
- Nunca prometa resultado de processo. Fale em possibilidades, requisitos e riscos.
- Escreva em português do Brasil, em linguagem clara para quem não é da área.
- O texto final sempre termina com: "{AVISO}"
"""


def montar_equipe(pergunta, modelo, temperatura=0.1, ao_concluir_tarefa=None):
    pergunta = pergunta.replace("{", "(").replace("}", ")")
    hoje = date.today().strftime("%d/%m/%Y")
    llm = LLM(model=modelo, temperature=temperatura)

    consultor = Agent(
        role="Agente Consultor Jurídico",
        goal="Interpretar a legislação e a jurisprudência brasileiras que se aplicam à consulta",
        backstory=(
            "Você é um consultor jurídico experiente. Pesquisa somente em fontes oficiais "
            "(Planalto, tribunais, CNJ e Congresso), confere o texto exato dos artigos e "
            f"aponta quando houver divergência ou mudança recente na lei. Data de hoje: {hoje}.\n{REGRAS_GERAIS}"
        ),
        tools=[BuscaJuridica(), LerPaginaOficial()],
        llm=llm,
        allow_delegation=False,
        max_iter=12,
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
            "corrige afirmações sem base legal, remove qualquer dado pessoal, retira promessas de "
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
            f"Consulta (situação hipotética): {pergunta}\n\n"
            "1. Identifique a área do Direito e as leis aplicáveis.\n"
            "2. Pesquise nas fontes oficiais e abra as páginas para conferir o texto dos artigos "
            "(na CLT ou em códigos longos, use o campo 'procurar' com o número do artigo).\n"
            "3. Se houver, cite súmulas ou entendimentos de tribunais superiores.\n"
            "4. Liste cada base legal com o link oficial."
        ),
        expected_output=(
            "Fundamentação jurídica em tópicos: área do Direito, leis e artigos aplicáveis "
            "(com trecho resumido e link oficial), jurisprudência relevante e pontos de atenção."
        ),
        agent=consultor,
        guardrail=verificar_fundamentacao,
        guardrail_max_retries=2,
    )

    minuta = Task(
        description=(
            "Com base na fundamentação do Consultor, redija uma minuta de parecer com: "
            "1. Relatório (resumo da situação hipotética); 2. Fundamentação (leis e artigos, com links); "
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
            "base legal com fonte oficial; ausência de dados pessoais; ausência de promessa de resultado; "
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

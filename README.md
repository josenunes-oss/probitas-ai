# Probitas.AI

Sistema multiagente de apoio jurídico, desenvolvido na Dinâmica 3 (Mentes Colaborativas), Cenário 4 — Assistência Jurídica Automatizada, do MBA em BI e Big Data. Aceita casos reais, com nomes, CPF, CNPJ e número de processo.

*Probitas*, do latim: integridade, retidão.

## Como funciona

Três agentes (CrewAI) trabalham em sequência:

| Agente | Papel |
|---|---|
| Consultor | Interpreta leis e jurisprudência usando apenas fontes oficiais (.jus.br, .leg.br, planalto.gov.br) |
| Documentador | Redige a minuta do parecer com base na fundamentação |
| Ético | Revisa coerência legal, mantém só os dados pessoais necessários, retira promessas de resultado e preenche o checklist |

O parecer só é considerado aprovado depois da revisão humana na tela.

## Modos de pesquisa: LLM tradicional, RAG e KAG

Na tela de consulta há uma chave para escolher o modo (o padrão vem da variável `MODO_PESQUISA`: `llm`, `rag` ou `kag`):

- **LLM tradicional**: o modelo responde só com o que sabe, sem pesquisar. Serve de base de comparação; os artigos citados não são conferidos.
- **RAG**: o Consultor busca trechos nas fontes oficiais e lê as páginas.
- **KAG (Knowledge Augmented Generation)**: o Consultor usa um grafo de conhecimento das leis (`kag.py`). Cada lei do Planalto vira um conjunto de artigos com o texto vigente (o texto revogado é descartado) e as ligações entre eles (`Lei → Artigo → Artigo citado`). O Consultor divide a consulta em sub-perguntas, encontra os artigos com `explorar_lei`, lê o texto e as ligações com `consultar_artigos`, e cada citação "art. N da Lei X" é conferida no grafo antes de seguir (K2).

Leis já mapeadas: Constituição, CLT, Código Civil, CPC, CDC, Código Penal, CPP, Lei do Inquilinato, Lei do FGTS, Lei do Aviso Prévio, LGPD e ECA. Outras leis do Planalto entram no grafo pelo link oficial.

## Guardrails (15)

- **Entrada (E1 a E6):** dados pessoais (só registra), manipulação, tamanho, fraude, fora do tema, urgência
- **Busca (R1 a R3):** somente sites oficiais e limite de custo
- **Conhecimento (K1 e K2):** grafo de leis com texto oficial e citações conferidas (modo KAG)
- **Saída (S1 a S3):** fundamentação com fonte oficial, sem promessa de resultado, aviso obrigatório
- **Supervisão (H1):** revisão humana

## Executar localmente

```bash
pip install -r requirements.txt
streamlit run app.py
```

Crie um arquivo `.env` com `OPENAI_API_KEY=...`. Publicado na Streamlit Community Cloud, o app exige os secrets `OPENAI_API_KEY` e `SENHA_APP`.

> Este conteúdo não substitui orientação jurídica profissional.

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

## Camada de decisão: LLM, Jev e Laya

Antes dos agentes, a consulta passa por perguntas fechadas (fraude, fora do tema, urgência de 0 a 3 e área do Direito), respondidas com probabilidade e sem gerar texto (`decisao.py`). Três provedores podem responder:

- **LLM** (gpt-4o-mini): pede um JSON ao modelo dos agentes.
- **Jev** (TypeSafe AI): modelo System One pela API de decisões da OpenRouter. Precisa de `OPENROUTER_API_KEY`.
- **Laya** (Convai Innovations): pesos abertos rodando no próprio computador (`pip install laya`; não roda no Streamlit Cloud gratuito).

Quando Jev ou Laya sinalizam fraude ou fora do tema, o LLM confere antes de bloquear. A área escolhida indica ao modo KAG por quais leis começar. O botão "Comparar decisões" mostra os três lado a lado; "Comparar os três modos" gera o parecer com LLM, RAG e KAG para a mesma consulta.

## Raio-X do processo

Quando a consulta traz um número no padrão CNJ (NNNNNNN-DD.AAAA.J.TR.OOOO), o app decodifica a estrutura (segmento da Justiça, tribunal, ano e unidade de origem, com o dígito verificador conferido) e busca na API pública DataJud do CNJ o órgão julgador, a classe, os assuntos, as instâncias e as últimas movimentações (`processo.py`). Esses dados também vão como contexto para os agentes. Só aparecem metadados de processos públicos; a chave pública do DataJud pode ser trocada pelo CNJ (variável `DATAJUD_API_KEY`).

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

## Segurança e direitos

- Nenhuma chave ou senha está neste repositório. A chave da OpenAI e a senha do app ficam no arquivo `.env` local (fora do Git, ver `.gitignore`) e nos secrets do Streamlit Cloud.
- **Todos os direitos reservados** (ver `LICENSE`). O código está público só para consulta e avaliação; copiar, modificar, distribuir ou usar o código, a marca Probitas.AI ou a identidade visual exige autorização prévia e por escrito do autor.

> Este conteúdo não substitui orientação jurídica profissional.

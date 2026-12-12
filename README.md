# Probitas.AI

Sistema multiagente de apoio jurídico para consultas de rotina, desenvolvido na Dinâmica 3 (Mentes Colaborativas), Cenário 4 — Assistência Jurídica Automatizada, do MBA em BI e Big Data.

*Probitas*, do latim: integridade, retidão.

## Como funciona

Três agentes (CrewAI) trabalham em sequência:

| Agente | Papel |
|---|---|
| Consultor | Interpreta leis e jurisprudência pesquisando apenas em fontes oficiais (.jus.br, .leg.br, planalto.gov.br) |
| Documentador | Redige a minuta do parecer com base na fundamentação |
| Ético | Revisa coerência legal, remove dados pessoais e promessas de resultado, preenche o checklist |

O parecer só é considerado aprovado depois da revisão humana na tela.

## Guardrails (15)

- **Entrada (E1 a E7):** dados pessoais, manipulação, tamanho, caso real, fraude, fora do tema, urgência
- **Busca (R1 a R3):** somente sites oficiais e limite de custo
- **Saída (S1 a S4):** fundamentação com fonte oficial, sem dados pessoais, sem promessa de resultado, aviso obrigatório
- **Supervisão (H1):** revisão humana

## Executar localmente

```bash
pip install -r requirements.txt
streamlit run app.py
```

Crie um arquivo `.env` com `OPENAI_API_KEY=...`. Publicado na Streamlit Community Cloud, o app exige os secrets `OPENAI_API_KEY` e `SENHA_APP`.

> Este conteúdo não substitui orientação jurídica profissional.

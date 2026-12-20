# Changelog

Formato baseado em [Keep a Changelog](https://keepachangelog.com/pt-BR/1.1.0/). Versões seguem
[SemVer](https://semver.org/lang/pt-BR/). Números citados vêm de medição registrada nos docs indicados.

## [Unreleased]

## [2.0.1] - 2026-12-20

### Corrigido
- `pregao_incompleto` ignora pregão registrado como `pregao_ausente_na_fonte` e passa a esperar o pregão
  anterior, o mesmo critério do teste dbt `pregao_faltando` (#26).
- Publicador de alertas renomeia a Issue aberta quando o título do alerta muda (a #8 seguia com
  "8 linha(s)" depois de cair para 3) (#27).
- App: o card "Preço Atual" vira "Fechamento em dd/mm/aaaa", com a data do pregão; sem ela, faltando o
  último pregão no gold, o fechamento anterior aparecia como atual (#29).
- App: avisa quando o último run registrou `pregao_incompleto`, citando ticker e pregão. O aviso por
  calendário continua com limite de 2 pregões, para não alarmar toda manhã antes do run do dia (#29).
- App: recarrega os módulos de `src/stock_pipeline` quando o código muda. O Streamlit Cloud reexecuta o
  `dashboard.py` novo no mesmo processo, com os módulos antigos em memória; em 14/12/2026 isso derrubou o
  app (AttributeError) até um reboot manual (#30).

## [2.0.0] - 2026-12-12

A v2 transforma o dashboard que baixava cotações na hora num pipeline diário (bronze → silver → gold) que o
app passa a ler.

### Adicionado
- Pipeline bronze/silver incremental e idempotente: reexecutar o mesmo dia gera o mesmo arquivo (#3).
- Gold com dbt-duckdb: `fato_cotacao_diaria`, `dim_ativo`, `dim_calendario` com calendário de pregão e
  testes de qualidade (#4).
- Orquestração diária no GitHub Actions, com estado e gold publicados na Release `data-latest` em duas fases
  e um nível de rollback (`.anterior`) (#5).
- Alertas de qualidade como Issues no GitHub, com dedup e fechamento automático (#6), e triagem dos saltos
  de preço com fonte em `eventos_conhecidos` (#9).
- App lendo do gold, com fallback para o yfinance ao vivo se o gold estiver indisponível (#10).
- Aviso no app quando o gold atrasa 2 ou mais pregões (#13).
- Gatilho externo diário pelo cron-job.org, porque o cron nativo do Actions atrasa horas (`docs/fase5/gatilho-externo.md`).
- Ruff no CI (#15).
- ADR-001 (stack) e ADR-002 (sem retenção do bronze; export do gold já atômico).
- Detecção de pregão incompleto: `pregao_incompleto` no last_run, alerta de aviso e reexecução no mesmo dia (#23).
- Triagem do salto da NVDA em 23/11/2026 (volta do CEO) em `eventos_conhecidos`.

### Alterado
- Código reorganizado em módulos sem mudar o comportamento (#1).
- RSI passa de média simples (Cutler) para Wilder, padrão de mercado: os valores de RSI no app mudam (#2).
- Indicadores validados contra referência externa (#2).
- Agendamento resiliente: 3 crons, atalho `ja-rodou` e data de hoje sempre em BRT (#12).
- App não baixa mais o `dim_ativo`, que baixava sem usar; ele segue publicado na Release (#19).
- Actions atualizadas (`checkout@v5`, `setup-python@v6`) (#17).

### Corrigido
- Retry por ticker ausente e cache SQLite do yfinance isolado, depois do lock de 30/11 (#14).
- KPIs sem NaN em janela curta e aquecimento dos indicadores no fallback (#16).
- Fallback do app usa a data em BRT em vez de `date.today()` (#17).

## v1

Dashboard Streamlit que baixava as cotações do yfinance a cada acesso, sem armazenamento nem histórico.

[Unreleased]: https://github.com/Daviramos7/stock_data_pipeline/compare/v2.0.1...HEAD
[2.0.1]: https://github.com/Daviramos7/stock_data_pipeline/compare/v2.0.0...v2.0.1
[2.0.0]: https://github.com/Daviramos7/stock_data_pipeline/releases/tag/v2.0.0

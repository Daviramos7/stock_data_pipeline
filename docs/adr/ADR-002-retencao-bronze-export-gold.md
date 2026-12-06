# ADR-002 — Retenção do bronze e export atômico do gold (status: PROPOSTA em 05/12/2026)

## Contexto medido (05/12/2026 ~22:00 BRT)
Comando: `gh api repos/Daviramos7/stock_data_pipeline/releases/454619569/assets --jq ".[] | [.name, .size, .updated_at] | @tsv"`
(Release `data-latest`, run de 05/12/2026 15:02 BRT).

| Asset | Atual (B) | `.anterior` (B) | Diferença em 1 run diário |
| --- | ---: | ---: | ---: |
| `bronze.tar.gz` | 1 207 567 | 1 206 207 | +1 360 |
| `silver.parquet` | 1 197 855 | 1 202 812 | −4 957 |
| `fato_cotacao_diaria.parquet` | 2 828 852 | 2 824 761 | +4 091 |

Teto da Release: 2 GiB por arquivo (`docs/fase5/orquestracao.md`, seção 5).

## Retenção do bronze: NÃO implementar agora
- O silver é reconstruído a partir de **todo** o bronze (`silver.construir_silver` → `bronze.ler_bronze`).
  Apagar partição velha muda o silver e pode perder dado bom, o que viola a regra do projeto de nunca perder dado
  bom por causa de um dia de falha.
- No run medido, o bronze cresceu ~1,4 KB. Mesmo multiplicando por 10 (re-download de histórico quando entra
  dividendo/split), dá algo na casa de poucos MB por ano, longe do teto. Isso é **estimativa** a partir de um único
  run, não medição de tendência.
- Se um dia for preciso, o caminho é **compactar** (juntar partições antigas numa só, com o mesmo dedup
  "último ingest ganha" do silver) e provar com teste que o silver sai idêntico (sha256), não apagar.
- Gatilho pra revisar: `bronze.tar.gz` acima de 50 MB, ou o passo "Orquestrar" passando de 5 min.

## Export atômico do gold: já garantido no nível que importa
- O orquestrador apaga `PUBLICAR` no começo e só recria no fim se todas as etapas passaram
  (`orquestrar.py`). Se o export do gold cair no meio, nada é publicado.
- A Release é atualizada em duas fases (sobe tudo como `.novo`, depois renomeia), então o app nunca baixa um
  gold pela metade, e o `.anterior` dá 1 nível de rollback.
- O que sobra é o diretório `data/gold/` do runner, que é efêmero. Não vale código novo.

## Pendente
Aprovação do Davi. Reavaliar retenção quando o gatilho acima for atingido.

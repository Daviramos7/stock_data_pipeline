# Gatilho externo opcional (`cron-job.org`)

> **Status:** ativo desde 04/12/2026 (cron-job.org, seg–sáb 07:07 America/Sao_Paulo). Token vence em 05/03/2027 21:22 BRT (06/03/2027 00:22 UTC).

O `schedule` do GitHub Actions não garante horário e chegou a atrasar ~10 h (ver [`docs/fase5/orquestracao.md`](orquestracao.md)). Já existem 3 crons diários no workflow; se quiser garantir execução cedo em horário previsível, dá para disparar o mesmo workflow via `workflow_dispatch` usando o serviço gratuito `cron-job.org`.

Como o disparo envia `modo = diario` sem `forcar`, ele coopera com os crons nativos:
- se o cron das 06:17 BRT já tiver concluído com sucesso, o disparo externo das 07:07 BRT vê `ja-rodou = pular` e termina sem publicar nem commitar;
- se o disparo externo rodar primeiro às 07:07 BRT, os crons das 09:47 e 13:17 BRT pulam automaticamente.

## 1. Criar um token fine-grained no GitHub

1. Acesse **GitHub → Settings → Developer settings → Personal access tokens → Fine-grained tokens → Generate new token**.
2. Preencha:
   - **Token name:** ex.: `stock-data-pipeline-cron-trigger`
   - **Expiration:** **90 days** (coloque um lembrete para rotacionar antes de vencer)
   - **Repository access:** **Only select repositories** → selecione apenas `Daviramos7/stock_data_pipeline`
   - **Permissions → Repository permissions:**
     - **Actions:** **Read and write**
     - Deixe todas as outras permissões como **No access**.
3. Gere o token e copie-o apenas para o cofre/configuração do `cron-job.org`. **Nunca salve o token no repositório, em scripts ou em Issues.**

## 2. Configurar o agendamento no `cron-job.org`

Crie um novo cronjob com os campos abaixo:

- **URL:**
  ```
  https://api.github.com/repos/Daviramos7/stock_data_pipeline/actions/workflows/pipeline.yml/dispatches
  ```
- **Schedule:** segunda a sábado às **07:07**
- **Timezone:** `America/Sao_Paulo`
- **Request method:** `POST`
- **Headers:**
  - `Authorization: Bearer <SEU_TOKEN_FINE_GRAINED>`
  - `Accept: application/vnd.github+json`
  - `X-GitHub-Api-Version: 2022-11-28`
  - `Content-Type: application/json`
- **Request body:**
  ```json
  {"ref":"main","inputs":{"modo":"diario"}}
  ```

### Conferindo se funcionou

- Use o botão **Test run** do `cron-job.org`.
- **Resposta esperada:** HTTP **`204 No Content`** (corpo vazio).
- Em poucos segundos, um novo run de **pipeline** aparece na aba **Actions** do repositório (disparado como `workflow_dispatch`).
- Se o pipeline já tiver rodado com sucesso hoje (BRT), o run vai terminar verde no passo **Verificar se já rodou hoje** com a mensagem `já atualizado hoje, nada a fazer`.

## 3. Riscos e limites

- O token fica armazenado em um serviço de terceiros (`cron-job.org`). Por isso ele deve ter escopo estrito (um único repositório, apenas `Actions: Read and write` e expiração de 90 dias).
- Com `Actions: Read and write`, quem obtiver o token pode disparar ou cancelar workflows deste repositório, mas **não** pode dar push em código, alterar secrets ou editar configurações do repositório.
- O `cron-job.org` é opcional: se ele falhar ou o token expirar, os 3 crons nativos do GitHub Actions continuam rodando como rede de segurança.
- A versão `X-GitHub-Api-Version: 2022-11-28` tem Sunset anunciado em 10/03/2028; antes disso, trocar o header pela versão vigente.

## 4. Como revogar ou rotacionar

1. Acesse **GitHub → Settings → Developer settings → Personal access tokens → Fine-grained tokens**.
2. Clique no token `stock-data-pipeline-cron-trigger`:
   - Para **revogar imediatamente**: clique em **Delete** (ou desative o job no `cron-job.org`).
   - Para **rotacionar** (a cada ~90 dias): clique em **Regenerate token** (ou crie um novo com as mesmas permissões e apague o antigo) e atualize o header `Authorization` no `cron-job.org`.

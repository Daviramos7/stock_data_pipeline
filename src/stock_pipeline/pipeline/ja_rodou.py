"""Data atual em BRT e decisão idempotente de pular run diário já concluído hoje.

Módulo propositalmente só com stdlib: pode ser importado por `cli.py`, `fetch.py`,
`alertas.py` e `orquestrar.py` sem puxar duckdb ou dependências do pipeline.
"""
from __future__ import annotations

import json
from datetime import UTC, date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

BRT = ZoneInfo("America/Sao_Paulo")
EVENTOS_PULAVEIS = frozenset({"schedule", "workflow_dispatch"})


def hoje_brt(agora: datetime | None = None) -> date:
    """Data atual no fuso de Brasília (America/Sao_Paulo)."""
    instante = datetime.now(UTC) if agora is None else agora
    if instante.tzinfo is None:
        instante = instante.replace(tzinfo=UTC)
    return instante.astimezone(BRT).date()


def _data_execucao_brt(last_run: dict) -> date | None:
    """Extrai a data de execução em BRT de `iniciado_em_brt` (ou fallback `iniciado_em_utc`)."""
    for campo in ("iniciado_em_brt", "iniciado_em_utc"):
        valor = last_run.get(campo)
        if not isinstance(valor, str) or not valor.strip():
            continue
        try:
            dt = datetime.fromisoformat(valor.strip().replace("Z", "+00:00"))
        except ValueError:
            continue
        if dt.tzinfo is None:
            if campo == "iniciado_em_brt":
                return dt.date()
            dt = dt.replace(tzinfo=UTC)
        return dt.astimezone(BRT).date()
    return None


def ler_last_run(caminho: Path | None) -> dict | None:
    """Lê `last_run.json`. Arquivo ausente, ilegível ou JSON não-dict devolve None."""
    if caminho is None:
        return None
    try:
        dados = json.loads(Path(caminho).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return dados if isinstance(dados, dict) else None


def decidir(
    last_run: dict | None,
    *,
    evento: str,
    modo: str,
    forcar: bool = False,
    hoje: date | None = None,
) -> str:
    """Devolve `'pular'` ou `'rodar'`.

    Pula SÓ quando:
    - evento é `schedule` ou `workflow_dispatch`;
    - `forcar` é False;
    - `modo` é `'diario'`;
    - `last_run` tem `status == 'ok'`, sem `pregao_incompleto` (vazio, `null` ou ausente)
      e data de execução em BRT igual a hoje (BRT).
    """
    if forcar or modo != "diario" or evento not in EVENTOS_PULAVEIS:
        return "rodar"
    if not isinstance(last_run, dict) or last_run.get("status") != "ok":
        return "rodar"
    incompleto = last_run.get("pregao_incompleto")
    if isinstance(incompleto, dict) and incompleto:
        return "rodar"
    data_run = _data_execucao_brt(last_run)
    if data_run is None:
        return "rodar"
    referencia = hoje_brt() if hoje is None else hoje
    return "pular" if data_run == referencia else "rodar"


def decidir_arquivo(
    caminho: Path | None,
    *,
    evento: str,
    modo: str,
    forcar: bool = False,
    hoje: date | None = None,
) -> str:
    """Lê o `last_run.json` em `caminho` e devolve `'pular'` ou `'rodar'`."""
    return decidir(ler_last_run(caminho), evento=evento, modo=modo, forcar=forcar, hoje=hoje)

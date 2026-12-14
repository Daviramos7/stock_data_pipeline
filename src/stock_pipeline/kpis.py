"""Montagem dos KPIs do dashboard e recorte com aquecimento para o fallback (sem Streamlit)."""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import timedelta

import pandas as pd

from stock_pipeline.indicators import processar_indicadores

SEM_DADO = "—"

# Mínimos de pregões necessários para cada indicador deixar de ser NaN.
MIN_PREGOES_RSI = 15
MIN_PREGOES_SMA = 20
MIN_PREGOES_VOLATILIDADE = 22

# 120 dias corridos equivalem a ~80 pregões: cobre SMA_50 (50 pregões),
# Volatilidade_Anual (22), SMA_20 (20) e RSI(14) com folga mesmo com feriados.
DIAS_AQUECIMENTO = 120
AQUECIMENTO = timedelta(days=DIAS_AQUECIMENTO)


@dataclass(frozen=True)
class KpiCard:
    valor: str
    delta: str | None = None
    ajuda: str | None = None
    delta_color: str = "normal"
    rotulo: str | None = None


def _numero_valido(valor) -> bool:
    if valor is None or pd.isna(valor):
        return False
    try:
        return math.isfinite(float(valor))
    except (TypeError, ValueError):
        return False


def recortar_com_aquecimento(
    df_raw: pd.DataFrame,
    data_inicio,
    data_fim=None,
) -> pd.DataFrame:
    """Calcula indicadores sobre a série completa (com aquecimento) e só depois recorta a janela."""
    if df_raw.empty:
        return df_raw.copy()

    df_ind, _ = processar_indicadores(df_raw.sort_values(by="data"))
    datas = pd.to_datetime(df_ind["data"])
    mascara = datas >= pd.Timestamp(data_inicio)
    if data_fim is not None:
        mascara &= datas <= pd.Timestamp(data_fim)
    return df_ind.loc[mascara].reset_index(drop=True)


def montar_kpis(df: pd.DataFrame, moeda: str) -> dict[str, KpiCard]:
    """Formata os 4 KPIs do dashboard sem expor NaN nem tendência falsa.

    Requer pelo menos 2 linhas para calcular a variação de preço entre os dois
    últimos pregões. Indicadores ausentes (NaN/infinito) viram `"—"` com texto
    de ajuda explicando o histórico mínimo necessário.
    """
    if len(df) < 2:
        raise ValueError("montar_kpis precisa de pelo menos 2 pregões.")

    ultimo = df.iloc[-1]
    penultimo = df.iloc[-2]

    # A data vai no rótulo: sem ela, faltando o último pregão no gold, o card mostraria o
    # fechamento anterior como se fosse o atual.
    data_ult = pd.to_datetime(ultimo.get("data"), errors="coerce")
    rotulo_preco = "Fechamento" if pd.isna(data_ult) else f"Fechamento em {data_ult:%d/%m/%Y}"

    fechamento = ultimo.get("fechamento")
    fechamento_ant = penultimo.get("fechamento")
    if _numero_valido(fechamento):
        fechamento_f = float(fechamento)
        valor_preco = f"{moeda} {fechamento_f:.2f}"
        if _numero_valido(fechamento_ant) and float(fechamento_ant) != 0.0:
            fechamento_ant_f = float(fechamento_ant)
            var_pct = ((fechamento_f - fechamento_ant_f) / fechamento_ant_f) * 100
            delta_preco = f"{var_pct:.2f}%"
        else:
            delta_preco = None
        card_preco = KpiCard(valor=valor_preco, delta=delta_preco, rotulo=rotulo_preco)
    else:
        card_preco = KpiCard(valor=SEM_DADO, ajuda="Preço indisponível no período.",
                             rotulo=rotulo_preco)

    rsi = ultimo.get("RSI")
    if _numero_valido(rsi):
        card_rsi = KpiCard(valor=f"{float(rsi):.1f}")
    else:
        card_rsi = KpiCard(
            valor=SEM_DADO,
            ajuda=f"Indisponível: precisa de ao menos {MIN_PREGOES_RSI} pregões.",
        )

    vol = ultimo.get("Volatilidade_Anual")
    if _numero_valido(vol):
        card_vol = KpiCard(valor=f"{float(vol):.1f}%")
    else:
        card_vol = KpiCard(
            valor=SEM_DADO,
            ajuda=f"Indisponível: precisa de ao menos {MIN_PREGOES_VOLATILIDADE} pregões.",
        )

    sma_20 = ultimo.get("SMA_20")
    if _numero_valido(sma_20) and _numero_valido(fechamento):
        tendencia = "Alta" if float(fechamento) > float(sma_20) else "Baixa"
        cor_tend = "normal" if tendencia == "Alta" else "off"
        card_tendencia = KpiCard(valor=tendencia, delta_color=cor_tend)
    else:
        card_tendencia = KpiCard(
            valor=SEM_DADO,
            delta_color="off",
            ajuda=f"Indisponível: precisa de ao menos {MIN_PREGOES_SMA} pregões.",
        )

    return {
        "preco": card_preco,
        "rsi": card_rsi,
        "volatilidade": card_vol,
        "tendencia": card_tendencia,
    }

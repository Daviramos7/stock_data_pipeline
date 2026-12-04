"""Download bruto em batch (uma chamada pra todos os tickers) com retry.

Comportamento do yfinance 1.8 que molda este módulo (medido em 22/11/2026):
- num batch, ticker que falha NÃO lança exceção: vira coluna toda NaN e só sai um print;
- o índice do batch é a união das datas, então num feriado da B3 o .SA aparece
  com linha toda NaN porque a bolsa americana abriu. Essas linhas são descartadas.

Incidente de 30/11/2026 (run #11, 46529056793):
- `ERROR yfinance: ['GOOGL']: OperationalError('database is locked')` deixou GOOGL vazio
  enquanto os outros 9 tickers voltaram, derrubando a ingestão do dia em 1,578 s.
- Mitigação: isolar o cache SQLite do yfinance por processo (`set_tz_cache_location` em
  pasta temporária) e refazer tickers ausentes do batch um a um (`threads=False`) com backoff.
"""
import atexit
import logging
import shutil
import tempfile
import time
from datetime import date, timedelta

import pandas as pd

from .esquema import COLUNAS_LONGAS, MAPA_YF, vazio_longo
from .ja_rodou import hoje_brt

log = logging.getLogger(__name__)

TENTATIVAS = 3
ESPERA_BASE_S = 2  # backoff exponencial entre tentativas: 2s, 4s (2 * 2**(k-1))

_CACHE_YF_DIR: str | None = None
_CACHE_YF_CONFIGURADO = False


class FalhaDownload(RuntimeError):
    """O batch inteiro falhou depois de todas as tentativas."""


def fim_exclusivo_seguro(fim: date, hoje: date) -> date:
    """`fim` exclusivo nunca passa de hoje: só pregão fechado (no máximo ontem)."""
    return min(fim, hoje)


def _configurar_cache_yf(yf_mod) -> str | None:
    """Isola o cache SQLite de fusos do yfinance numa pasta temporária do processo (1x)."""
    global _CACHE_YF_DIR, _CACHE_YF_CONFIGURADO
    if _CACHE_YF_CONFIGURADO:
        return _CACHE_YF_DIR
    setter = getattr(yf_mod, "set_tz_cache_location", None)
    if callable(setter):
        pasta = tempfile.mkdtemp(prefix="yf-cache-")
        atexit.register(shutil.rmtree, pasta, True)
        setter(pasta)
        _CACHE_YF_DIR = pasta
    _CACHE_YF_CONFIGURADO = True
    return _CACHE_YF_DIR


def _fetcher_padrao(**kwargs):
    import yfinance as yf

    _configurar_cache_yf(yf)
    return yf.download(**kwargs)


def _para_longo(bruto: pd.DataFrame, tickers: list[str]) -> pd.DataFrame:
    if bruto is None or bruto.empty:
        return vazio_longo()

    if isinstance(bruto.columns, pd.MultiIndex):
        nivel = "Ticker" if "Ticker" in bruto.columns.names else 1
        longo = bruto.stack(level=nivel, future_stack=True)
        longo.index = longo.index.set_names(["data", "ticker"])
        longo = longo.reset_index()
    elif len(tickers) == 1:
        longo = bruto.rename_axis("data").reset_index()
        longo["ticker"] = tickers[0]
    else:
        raise ValueError("formato inesperado do yfinance: colunas sem nível de ticker")

    longo = longo.rename(columns=MAPA_YF)
    for coluna in ("dividends", "splits"):
        if coluna not in longo:
            longo[coluna] = 0.0
    faltando = set(COLUNAS_LONGAS) - set(longo.columns)
    if faltando:
        raise ValueError(f"colunas faltando no retorno do yfinance: {sorted(faltando)}")

    # Linha toda NaN = artefato da união de calendários (feriado) ou ticker que falhou.
    longo = longo.dropna(subset=["open", "high", "low", "close", "adj_close", "volume"], how="all")
    longo["data"] = pd.to_datetime(longo["data"]).dt.tz_localize(None).dt.date
    longo["dividends"] = longo["dividends"].fillna(0.0).astype("float64")
    longo["splits"] = longo["splits"].fillna(0.0).astype("float64")
    longo["volume"] = longo["volume"].round().astype("Int64")
    longo["ticker"] = longo["ticker"].astype(str)
    return longo[COLUNAS_LONGAS].sort_values(["ticker", "data"]).reset_index(drop=True)


def _baixar_ticker(
    ticker: str,
    inicio: date,
    fim: date,
    *,
    hoje: date,
    fetcher,
    sleep,
) -> pd.DataFrame:
    """Refaz o download de 1 ticker ausente no batch, sem threads e com backoff.

    Não espera antes da 1ª tentativa individual (o batch já terminou e esta chamada roda
    com `threads=False`). Entre falhas, espera 2s após a 1ª e 4s após a 2ª (até 3 tentativas).
    """
    motivo = "ausente no batch"
    for tentativa in range(1, TENTATIVAS + 1):
        log.warning(
            "retry ticker %s (tentativa %d/%d): %s",
            ticker, tentativa, TENTATIVAS, motivo,
        )
        try:
            bruto = fetcher(
                tickers=[ticker], start=inicio.isoformat(), end=fim.isoformat(),
                auto_adjust=False, actions=True, progress=False,
                group_by="column", threads=False,
            )
            longo = _para_longo(bruto, [ticker])
            longo = longo[(longo["data"] < hoje) & (longo["ticker"] == ticker)]
            if not longo.empty:
                return longo.reset_index(drop=True)
            motivo = "retorno vazio"
        except Exception as erro:  # noqa: BLE001 — qualquer erro de rede/API conta como tentativa
            motivo = f"{type(erro).__name__}: {erro}"
        if tentativa < TENTATIVAS:
            sleep(ESPERA_BASE_S * 2 ** (tentativa - 1))
    log.warning(
        "retry ticker %s falhou após %d/%d tentativas: %s",
        ticker, TENTATIVAS, TENTATIVAS, motivo,
    )
    return vazio_longo()


def baixar_bruto(tickers, inicio: date, fim: date, *, hoje: date | None = None,
                 fetcher=None, sleep=time.sleep) -> pd.DataFrame:
    """Baixa [inicio, fim) bruto, em formato longo.

    1) Batch com todos os tickers (`threads=True`): tenta até 3 vezes (esperas de 2s e 4s
       entre tentativas) se lançar exceção ou voltar vazio pra TODOS os tickers. Esgotadas
       as tentativas, lança `FalhaDownload`.
    2) Retry por ticker (mitigação do incidente de 30/11/2026, lock SQLite em GOOGL):
       tickers ausentes num resultado parcial do batch são baixados um a um (`threads=False`),
       até 3 tentativas cada (sem espera antes da 1ª; 2s e 4s após falhas). Os recuperados
       entram no resultado; os que continuarem vazios ficam ausentes para o chamador
       registrar em `tickers_falha`.
    """
    tickers = list(tickers)
    hoje = hoje or hoje_brt()
    fim = fim_exclusivo_seguro(fim, hoje)
    if inicio >= fim:
        return vazio_longo()
    fetcher = fetcher or _fetcher_padrao

    longo = None
    ultimo_erro = "sem dados"
    for tentativa in range(1, TENTATIVAS + 1):
        try:
            bruto = fetcher(
                tickers=tickers, start=inicio.isoformat(), end=fim.isoformat(),
                auto_adjust=False, actions=True, progress=False,
                group_by="column", threads=True,
            )
            candidato = _para_longo(bruto, tickers)
            candidato = candidato[candidato["data"] < hoje]  # defesa extra: nada do pregão em curso
            if not candidato.empty:
                longo = candidato.reset_index(drop=True)
                break
            ultimo_erro = "retorno vazio"
        except Exception as erro:  # noqa: BLE001 — qualquer erro de rede/API conta como tentativa
            ultimo_erro = f"{type(erro).__name__}: {erro}"
        log.warning("tentativa %d/%d falhou: %s", tentativa, TENTATIVAS, ultimo_erro)
        if tentativa < TENTATIVAS:
            sleep(ESPERA_BASE_S * 2 ** (tentativa - 1))

    if longo is None:
        raise FalhaDownload(ultimo_erro)

    presentes = set(longo["ticker"].unique())
    ausentes = [t for t in dict.fromkeys(tickers) if t not in presentes]
    if not ausentes:
        return longo

    partes = [longo]
    for ticker in ausentes:
        recuperado = _baixar_ticker(
            ticker, inicio, fim, hoje=hoje, fetcher=fetcher, sleep=sleep,
        )
        if not recuperado.empty:
            partes.append(recuperado)

    if len(partes) == 1:
        return longo
    return pd.concat(partes, ignore_index=True).sort_values(["ticker", "data"]).reset_index(drop=True)


def janela_diaria(hoje: date, lookback_dias: int = 7) -> tuple[date, date]:
    return hoje - timedelta(days=lookback_dias), hoje

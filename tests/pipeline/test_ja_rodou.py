"""Testes sem rede para hoje_brt(), ja_rodou e subcomando CLI `ja-rodou`."""
import json
from datetime import UTC, date, datetime

import pytest

from stock_pipeline.pipeline import cli, ja_rodou
from stock_pipeline.pipeline.ja_rodou import decidir, decidir_arquivo, hoje_brt

HOJE = date(2026, 11, 26)


def _last_run(status="ok", iniciado_em_brt="2026-11-26T06:17:05-03:00",
              iniciado_em_utc="2026-11-26T09:17:05+00:00"):
    dados = {"status": status}
    if iniciado_em_brt is not None:
        dados["iniciado_em_brt"] = iniciado_em_brt
    if iniciado_em_utc is not None:
        dados["iniciado_em_utc"] = iniciado_em_utc
    return dados


def test_hoje_brt_virada_utc_x_brt():
    # 26/11 01:30 UTC = 25/11 22:30 BRT
    assert hoje_brt(datetime(2026, 11, 26, 1, 30, tzinfo=UTC)) == date(2026, 11, 25)
    # 26/11 02:59 UTC = 25/11 23:59 BRT
    assert hoje_brt(datetime(2026, 11, 26, 2, 59, tzinfo=UTC)) == date(2026, 11, 25)
    # 26/11 03:00 UTC = 26/11 00:00 BRT
    assert hoje_brt(datetime(2026, 11, 26, 3, 0, tzinfo=UTC)) == date(2026, 11, 26)


@pytest.mark.parametrize("evento", ["schedule", "workflow_dispatch"])
def test_ok_hoje_pula(evento):
    assert decidir(_last_run(), evento=evento, modo="diario", hoje=HOJE) == "pular"


def test_falha_hoje_roda():
    lr = _last_run(status="falha")
    assert decidir(lr, evento="schedule", modo="diario", hoje=HOJE) == "rodar"
    assert decidir(lr, evento="workflow_dispatch", modo="diario", hoje=HOJE) == "rodar"


def test_ok_ontem_roda():
    lr = _last_run(iniciado_em_brt="2026-11-25T16:20:00-03:00",
                   iniciado_em_utc="2026-11-25T19:20:00+00:00")
    assert decidir(lr, evento="schedule", modo="diario", hoje=HOJE) == "rodar"


@pytest.mark.parametrize("evento", ["schedule", "workflow_dispatch"])
def test_forcar_sempre_roda(evento):
    assert decidir(_last_run(), evento=evento, modo="diario", forcar=True, hoje=HOJE) == "rodar"


def test_backfill_sempre_roda():
    assert decidir(_last_run(), evento="workflow_dispatch", modo="backfill", hoje=HOJE) == "rodar"
    assert decidir(_last_run(), evento="schedule", modo="backfill", hoje=HOJE) == "rodar"


def test_evento_desconhecido_roda():
    assert decidir(_last_run(), evento="push", modo="diario", hoje=HOJE) == "rodar"


def test_arquivo_ausente_ou_ilegivel_roda(tmp_path):
    assert decidir_arquivo(tmp_path / "nao_existe.json", evento="schedule",
                           modo="diario", hoje=HOJE) == "rodar"
    quebrado = tmp_path / "quebrado.json"
    quebrado.write_text("{nao e json", encoding="utf-8")
    assert decidir_arquivo(quebrado, evento="schedule", modo="diario", hoje=HOJE) == "rodar"
    lista = tmp_path / "lista.json"
    lista.write_text("[]", encoding="utf-8")
    assert decidir_arquivo(lista, evento="schedule", modo="diario", hoje=HOJE) == "rodar"


def test_virada_de_dia_utc_x_brt_na_decisao():
    # Run rodou às 22:30 BRT de 25/11 (= 01:30 UTC de 26/11), só com timestamp UTC no JSON
    lr_so_utc = _last_run(iniciado_em_brt=None, iniciado_em_utc="2026-11-26T01:30:00+00:00")
    hoje_22h45_brt = hoje_brt(datetime(2026, 11, 26, 1, 45, tzinfo=UTC))  # 25/11 BRT
    hoje_06h17_brt = hoje_brt(datetime(2026, 11, 26, 9, 17, tzinfo=UTC))  # 26/11 BRT
    assert decidir(lr_so_utc, evento="schedule", modo="diario", hoje=hoje_22h45_brt) == "pular"
    assert decidir(lr_so_utc, evento="schedule", modo="diario", hoje=hoje_06h17_brt) == "rodar"


def test_cli_ja_rodou_imprime_pular_e_rodar(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(ja_rodou, "hoje_brt", lambda agora=None: HOJE)
    arq = tmp_path / "last_run.json"
    arq.write_text(json.dumps(_last_run()), encoding="utf-8")

    assert cli.main(["ja-rodou", "--last-run", str(arq),
                     "--evento", "schedule", "--modo", "diario"]) == 0
    assert capsys.readouterr().out.strip() == "pular"

    assert cli.main(["ja-rodou", "--last-run", str(arq),
                     "--evento", "workflow_dispatch", "--modo", "diario", "--forcar"]) == 0
    assert capsys.readouterr().out.strip() == "rodar"

    assert cli.main(["ja-rodou", "--last-run", str(arq),
                     "--evento", "workflow_dispatch", "--modo", "backfill"]) == 0
    assert capsys.readouterr().out.strip() == "rodar"

    assert cli.main(["ja-rodou", "--last-run", str(tmp_path / "ausente.json"),
                     "--evento", "schedule", "--modo", "diario"]) == 0
    assert capsys.readouterr().out.strip() == "rodar"


@pytest.mark.parametrize("evento", ["schedule", "workflow_dispatch"])
def test_pregao_incompleto_nao_vazio_forca_rodar(evento):
    lr = {**_last_run(), "pregao_incompleto": {"PETR4.SA": "2026-11-25"}}
    assert decidir(lr, evento=evento, modo="diario", hoje=HOJE) == "rodar"


@pytest.mark.parametrize("valor", [{}, None])
def test_pregao_incompleto_vazio_ou_nulo_pula(valor):
    lr = {**_last_run(), "pregao_incompleto": valor}
    assert decidir(lr, evento="schedule", modo="diario", hoje=HOJE) == "pular"


def test_pregao_incompleto_ausente_pula():
    lr = _last_run()
    assert "pregao_incompleto" not in lr
    assert decidir(lr, evento="schedule", modo="diario", hoje=HOJE) == "pular"

import json

import httpx
import pandas as pd
import pytest

from forecast_client import Model, ServiceError

NAME = "demo.fuel.demand"
PATH = f"/v1/models/{NAME}"


@pytest.fixture
def card() -> dict:
    """Описание выпуска с двумя публичными выходами."""

    return {
        "model_id": NAME,
        "model_version": "2.0.4",
        "registry_version": "9",
        "git_commit": "a" * 40,
        "manifest_sha256": "b" * 64,
        "alias": "prod",
        "frequency": "Y",
        "first_period": "2026",
        "last_period": "2027",
        "factors": ["FLEET"],
        "outputs": ["FUEL", "COST"],
    }


@pytest.fixture
def history() -> list:
    """Последовательность HTTP-запросов клиента."""

    return []


@pytest.fixture
def api(card, history) -> httpx.MockTransport:
    """Вернуть карточку, контрольную таблицу или сразу оба показателя."""

    def handle(request) -> httpx.Response:
        history.append(request)
        path = request.url.path
        if path == "/v1/models":
            return httpx.Response(200, json=[card])
        assert request.url.params["alias"] == card["alias"]
        if path == PATH:
            return httpx.Response(200, json=card)
        if path == f"{PATH}/scenario":
            return httpx.Response(
                200,
                json={
                    "rows": [
                        {"period": "2026", "factors": {"FLEET": 1}},
                        {"period": "2027", "factors": {"FLEET": 2}},
                    ],
                    "params": {"rate": 3},
                },
            )
        assert request.method == "POST"
        assert path == f"{PATH}/predict"
        body = json.loads(request.content)
        rate = body.get("params", {}).get("rate", 1)
        forecast = []
        for row in body["rows"]:
            value = row["factors"][card["factors"][0]] * rate
            forecast.append(
                {
                    "period": row["period"],
                    "values": {"FUEL": value, "COST": value * 10},
                }
            )
        return httpx.Response(200, json=card | {"forecast": forecast})

    return httpx.MockTransport(handle)


def test_table(api, history) -> None:
    """Один POST возвращает таблицу за оба периода по двум показателям."""

    assert [m.model_id for m in Model.available(transport=api)] == [NAME]
    with Model(NAME, transport=api, api_key="client-key") as model:
        frame = pd.DataFrame({"FLEET": [1, 2]}, index=[2026, 2027])
        result = model.predict(frame, params={"rate": 2})
        assert model.info.outputs == ["FUEL", "COST"]
    assert model.http.is_closed
    assert [r.url.path for r in history] == [
        "/v1/models",
        PATH,
        f"{PATH}/predict",
    ]
    assert history[-1].headers["X-API-Key"] == "client-key"
    assert json.loads(history[-1].content) == {
        "rows": [
            {"period": "2026", "factors": {"FLEET": 1}},
            {"period": "2027", "factors": {"FLEET": 2}},
        ],
        "out_of_range": "reject",
        "params": {"rate": 2},
    }
    assert result.model_version == "2.0.4"
    assert result.registry_version == "9"
    expected = pd.DataFrame(
        {"FUEL": [2.0, 4.0], "COST": [20.0, 40.0]},
        index=pd.period_range("2026", periods=2, freq="Y", name="year"),
    )
    pd.testing.assert_frame_equal(result.to_frame(), expected)


def test_baseline(api, card) -> None:
    """Параметры базового сценария можно заменить явно."""

    card["alias"] = "challenger"
    with Model(NAME, alias="challenger", transport=api) as model:
        frame = model.scenario()
        assert frame.index.name == "year"
        assert frame.attrs["params"] == {"rate": 3}
        frame["FLEET"] *= 2
        assert model.predict(frame).to_frame()["FUEL"].tolist() == [6, 12]
        assert model.predict(frame, params={}).to_frame()["FUEL"].tolist() == [
            2,
            4,
        ]


def test_monthly(api, card) -> None:
    """Передать месяцы из Date и получить PeriodIndex."""

    card.update(frequency="M", first_period="2026-03", last_period="2026-04")
    with Model(NAME, transport=api) as model:
        data = pd.DataFrame({"Date": ["2026-03", "2026-04"], "FLEET": [1, 2]})
        table = model.predict(data).to_frame()
    assert table.index.name == "month"
    assert list(map(str, table.index)) == ["2026-03", "2026-04"]


@pytest.mark.parametrize("value", ["", "a..b", "../a", "foo?x=1", "/x"])
def test_invalid_model_id(api, history, value) -> None:
    """Проверить идентификатор до первого запроса."""

    with pytest.raises(ValueError, match="model_id"):
        Model(value, transport=api)
    assert not history


def test_incomplete_response(card) -> None:
    """Не выдавать пропущенный показатель как NaN в DataFrame."""

    def handle(request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(200, json=card)
        body = {
            "forecast": [
                {"period": "2026", "values": {"FUEL": 1, "COST": 2}},
                {"period": "2027", "values": {"FUEL": 3}},
            ],
        }
        return httpx.Response(200, json=card | body)

    with Model(NAME, transport=httpx.MockTransport(handle)) as model:
        frame = pd.DataFrame({"FLEET": [1, 2]}, index=[2026, 2027])
        with pytest.raises(ServiceError, match="набор выходов"):
            model.predict(frame)


def test_scenario_from_different_alias(api, card) -> None:
    """Параметры кандидата не переходят в расчёт под prod."""

    card["alias"] = "challenger"
    with Model(NAME, alias="challenger", transport=api) as candidate:
        frame = candidate.scenario()
    card["alias"] = "prod"
    with Model(NAME, transport=api) as model:
        assert model.predict(frame).to_frame()["FUEL"].tolist() == [1, 2]


def test_version_switch(api, card) -> None:
    """Результат показывает версию, фактически выполнившую расчёт."""

    with Model(NAME, transport=api) as model:
        data = model.scenario()
        card.update(registry_version="10", model_version="2.1.0")
        assert model.predict(data).model_version == "2.1.0"
        assert model.refresh().registry_version == "10"


def test_date_factor_and_output_order(api, card, history) -> None:
    """Сохранить фактор Date и порядок столбцов из карточки."""

    card.update(factors=["Date"], outputs=["COST", "FUEL"])
    with Model(NAME, transport=api) as model:
        frame = pd.DataFrame({"Date": [1, 2]}, index=[2026, 2027])
        result = model.predict(frame).to_frame()
    assert result.columns.tolist() == ["COST", "FUEL"]
    assert json.loads(history[-1].content)["rows"][0] == {
        "period": "2026",
        "factors": {"Date": 1},
    }


@pytest.mark.parametrize("names", [[1, "1"], ["FLEET", "FLEET"]])
def test_duplicate_names(api, names, history) -> None:
    """Отклонить неоднозначные столбцы до преобразования в JSON."""

    with Model(NAME, transport=api) as model:
        frame = pd.DataFrame([[2, 3]], columns=names, index=[2026])
        with pytest.raises(ValueError, match="Имена столбцов"):
            model.predict(frame)
    assert [r.method for r in history] == ["GET"]

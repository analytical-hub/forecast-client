import math
import re
import warnings
from dataclasses import dataclass
from typing import Any, ClassVar, Self

import pandas as pd

from forecast_client.exceptions import (
    ClientError,
    ModelNotFoundError,
    ServiceError,
)
from forecast_client.schemas import (
    ALIAS_PATTERN,
    MODEL_ID_PATTERN,
    NAME_PATTERN,
    ForecastRequest,
    ForecastResponse,
    Frequency,
    ModelAlias,
    ModelCard,
    ModelInfo,
    OutOfRange,
    Point,
    PredictionResponse,
    Row,
)
from forecast_client.transport import connect, parse, send


def check(
    value,
    pattern,
    what,
) -> None:
    """
    Проверить имя до запроса: оно попадает в путь или query.

    Raises:
        ValueError: значение не строка или не подходит под pattern.
    """

    if not isinstance(value, str) or not re.fullmatch(pattern, value):
        msg = f"{what} {value!r} не подходит под {pattern}"
        raise ValueError(msg)


def catalog(
    http,
    retries,
    desk=None,
) -> list[ModelInfo]:
    """
    Модели сервиса; с desk — только этого деска, по деску из ответа сервиса.
    """

    body = send(
        http,
        retries,
        "GET",
        "/models",
    )
    return [
        parse(ModelInfo, item)
        for item in body
        if desk is None or item.get("desk") == desk
    ]


def desks(
    host=None,
    api_key=None,
    transport=None,
) -> list[str]:
    """
    Дески, модели которых сейчас отдаёт сервис.

    Parameters:
        - host: адрес сервиса; без него — из настроек клиента;
        - api_key: ключ клиента; без него — из настроек клиента;
        - transport: транспорт httpx, только для тестов.

    Returns:
        Имена десков по алфавиту — значения DeskModel.desk.
    """

    http, retries = connect(
        host,
        api_key,
        transport,
    )
    with http:
        return sorted({info.desk for info in catalog(http, retries)})


def periods(index, frequency) -> pd.PeriodIndex:
    """
    Периоды из индекса: строки ГГГГ-ММ или ГГГГ, годы числом, даты, периоды.
    """

    return pd.PeriodIndex(pd.to_datetime(index.astype(str)), freq=frequency)


def index_name(frequency) -> str:
    """
    Имя индекса таблиц клиента: month или year.
    """

    return "month" if frequency == Frequency.MONTH else "year"


def rows(
    factors, frequency=Frequency.MONTH, *, date_is_factor: bool = False
) -> list[dict[str, Any]]:
    """
    Строки запроса из таблицы факторов: периоды — индекс или столбец Date.

    Raises:
        TypeError: не DataFrame;
        ValueError: пустая таблица, нечисловые столбцы, периоды не
            разбираются или повторяются, NaN и бесконечности.
    """

    if not isinstance(factors, pd.DataFrame):
        msg = f"факторы — DataFrame, а не {type(factors).__name__}"
        raise TypeError(msg)
    if len(set(map(str, factors.columns))) != len(factors.columns):
        msg = "Имена столбцов факторов повторяются"
        raise ValueError(msg)
    if not date_is_factor and "Date" in factors.columns:
        factors = factors.set_index("Date")
    if factors.empty:
        msg = "таблица факторов пустая"
        raise ValueError(msg)
    text = [
        str(name)
        for name in factors.columns
        if not pd.api.types.is_numeric_dtype(factors[name])
    ]
    if text:
        msg = f"нечисловые столбцы: {', '.join(text)}"
        raise ValueError(msg)
    try:
        index = periods(factors.index, frequency)
    except (TypeError, ValueError) as error:
        msg = (
            "периоды — индекс или столбец Date: ГГГГ-ММ или ГГГГ, даты или "
            "периоды"
        )
        raise ValueError(msg) from error
    if index.has_duplicates:
        repeated = ", ".join(map(str, index[index.duplicated()]))
        msg = f"периоды повторяются: {repeated}"
        raise ValueError(msg)

    names = [str(name) for name in factors.columns]
    values = factors.to_numpy(dtype=float)
    bad = [
        f"{period} · {name}"
        for period, row in zip(index, values, strict=True)
        for name, value in zip(names, row, strict=True)
        if not math.isfinite(value)
    ]
    if bad:
        msg = f"NaN или бесконечность: {'; '.join(bad)}"
        raise ValueError(msg)
    return [
        Row(
            period=str(period),
            factors=dict(zip(names, row.tolist(), strict=True)),
        ).model_dump()
        for period, row in zip(index, values, strict=True)
    ]


@dataclass(frozen=True, repr=False)
class Forecast:
    """
    Прогноз модели по периодам сценария.
    """

    commodity: str
    version: str
    alias: str
    points: list[Point]
    ignored_factors: list[str]
    frequency: Frequency = Frequency.MONTH
    # значения вне границ модели: обрезаны или экстраполированы
    warnings: tuple[str, ...] = ()

    def __repr__(self) -> str:
        span = f"{self.points[0].period}–{self.points[-1].period}"
        unit = "месяцев" if self.frequency == Frequency.MONTH else "лет"
        return (
            f"Forecast({self.commodity} v{self.version} @{self.alias}, "
            f"{span}, {unit}: {len(self.points)})"
        )

    def to_frame(self) -> pd.DataFrame:
        """
        Таблица по периодам со столбцом forecast: индекс month или year.
        """

        index = pd.Index([point.period for point in self.points])
        table = pd.DataFrame(
            {"forecast": [point.value for point in self.points]},
            index=periods(index, self.frequency),
        )
        table.index.name = index_name(self.frequency)
        return table


def scenario_frame(body: ForecastRequest, frequency: Frequency) -> pd.DataFrame:
    """Собрать факторы по периодам в порядке базового сценария."""

    index = pd.Index([row.period for row in body.rows])
    table = pd.DataFrame(
        [row.factors for row in body.rows],
        index=periods(index, frequency),
    )
    table.index.name = index_name(frequency)
    return table


class RemoteModel:
    """Соединение с моделью под выбранным алиасом."""

    def __init__(self, host, alias, api_key, transport) -> None:
        check(
            alias,
            ALIAS_PATTERN,
            "алиас",
        )
        self.alias = alias
        self.http, self.retries = connect(
            host,
            api_key,
            transport,
        )

    # Форма JSON-ответа зависит от ручки
    def request(
        self,
        method,
        path,
        payload=None,
    ) -> Any:  # noqa: ANN401
        """
        Запрос к сервису по алиасу модели.
        """

        return send(
            self.http,
            self.retries,
            method,
            path,
            payload,
            params={"alias": self.alias},
        )

    @staticmethod
    def warn(model: str, body: ForecastResponse | PredictionResponse) -> None:
        """Показать предупреждения по месту вызова predict."""

        if body.ignored_factors:
            warnings.warn(
                f"{model} не использует факторы: "
                f"{', '.join(body.ignored_factors)}",
                stacklevel=3,
            )
        if body.warnings:
            warnings.warn(
                f"{model}: {'; '.join(body.warnings)}",
                stacklevel=3,
            )

    def close(self) -> None:
        """
        Закрыть соединения с сервисом.
        """

        self.http.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_) -> None:
        self.close()


class DeskModel(RemoteModel):
    """
    Модель деска на сервисе прогноза.

    Деск задаёт подкласс в репозитории деска (`desk = "agro"`): в запросы
    подставляется только товар. Модель проверяется на сервисе при создании.

    Parameters:
        - commodity: товар, например wheat;
        - host: адрес сервиса; без него — из настроек клиента;
        - alias: версия модели по алиасу;
        - api_key: ключ клиента; без него — из настроек клиента;
        - transport: транспорт httpx, только для тестов.

    Raises:
        ValueError: товар, алиас или адрес не по формату;
        ModelNotFoundError: модели нет на сервисе;
        ServiceUnavailableError: сервис не ответил.
    """

    desk: ClassVar[str]

    def __init_subclass__(cls, **kwargs) -> None:
        super().__init_subclass__(**kwargs)
        check(
            getattr(cls, "desk", None),
            NAME_PATTERN,
            "деск",
        )

    def __init__(
        self,
        commodity,
        host=None,
        alias=ModelAlias.PROD,
        api_key=None,
        transport=None,
    ) -> None:
        check(
            commodity,
            NAME_PATTERN,
            "товар",
        )
        self.commodity = commodity
        super().__init__(host, alias, api_key, transport)
        try:
            self.refresh()
        except ClientError:
            self.http.close()
            raise

    @classmethod
    def available(
        cls,
        host=None,
        api_key=None,
        transport=None,
    ) -> list[ModelInfo]:
        """
        Модели деска, которые сейчас отдаёт сервис.

        Parameters:
            - host: адрес сервиса; без него — из настроек клиента;
            - api_key: ключ клиента; без него — из настроек клиента;
            - transport: транспорт httpx, только для тестов.

        Returns:
            Описания моделей с основным алиасом сервиса.
        """

        http, retries = connect(
            host,
            api_key,
            transport,
        )
        with http:
            return catalog(
                http,
                retries,
                cls.desk,
            )

    def refresh(self) -> ModelInfo:
        """
        Обновить описание модели: на сервисе могла выйти новая версия.

        Raises:
            ModelNotFoundError: модели или её алиаса нет на сервисе.
        """

        name = f"{self.desk}.{self.commodity}@{self.alias}"
        try:
            info = parse(
                ModelInfo,
                self.request("GET", f"/models/{self.desk}/{self.commodity}"),
            )
        except ModelNotFoundError as error:
            available = catalog(
                self.http,
                self.retries,
                self.desk,
            )
            commodities = [model.commodity for model in available]
            if self.commodity in commodities:
                model = f"{self.desk}.{self.commodity}"
                msg = f"У модели {model} нет алиаса {self.alias}"
                raise ModelNotFoundError(msg) from error
            msg = f"Модели {name} нет на сервисе"
            raise ModelNotFoundError(msg, commodities) from error
        self.info = info
        return info

    def scenario(self) -> pd.DataFrame:
        """
        Базовый сценарий модели: прогнозы факторов из её постановки.

        Returns:
            Факторы по периодам — готовый вход для predict.
        """

        body = parse(
            ForecastRequest,
            self.request(
                "GET", f"/models/{self.desk}/{self.commodity}/scenario"
            ),
        )
        return scenario_frame(body, self.info.frequency)

    def predict(
        self,
        factors,
        out_of_range=OutOfRange.REJECT,
        *,
        params=None,
    ) -> Forecast:
        """
        Прогноз на сценарий факторов.

        Parameters:
            - factors: факторы по периодам — индекс или столбец Date;
            - out_of_range: значения вне границ модели (info.bounds) —
                reject: отклонить, clip: считать при границе, extrapolate:
                считать как есть.
            - params: словарь параметров модели для этого прогноза.

        Returns:
            Прогноз, версия модели, неиспользованные факторы и предупреждения
                о значениях вне границ.

        Raises:
            TypeError, ValueError: таблица не годится для запроса,
                out_of_range не из OutOfRange;
            ForecastRequestError: сервис отклонил сценарий.
        """

        payload = {
            "rows": rows(factors, self.info.frequency),
            "out_of_range": OutOfRange(out_of_range).value,
        }
        if params is not None:
            payload["params"] = params
        body = parse(
            ForecastResponse,
            self.request(
                "POST",
                f"/forecast/{self.desk}/{self.commodity}",
                payload,
            ),
        )
        self.warn(body.model, body)
        return Forecast(
            commodity=self.commodity,
            version=body.version,
            alias=body.alias,
            points=body.forecast,
            ignored_factors=body.ignored_factors,
            frequency=self.info.frequency,
            warnings=tuple(body.warnings),
        )

    def __repr__(self) -> str:
        info = self.info
        return (
            f"{type(self).__name__}({self.commodity} v{info.version} "
            f"@{self.alias}, с {info.first_period}, "
            f"факторов: {len(info.factors)})"
        )


class Prediction(PredictionResponse):
    """Результат расчёта со всеми показателями и версией модели."""

    def to_frame(self) -> pd.DataFrame:
        """Вернуть по столбцу на показатель с индексом month или year."""

        index = pd.Index([row.period for row in self.forecast])
        frequency = Frequency.YEAR if index[0].isdigit() else Frequency.MONTH
        table = pd.DataFrame(
            # values — поле ответа HTTP, содержащее словарь показателей.
            [row.values for row in self.forecast],  # noqa: PD011
            index=periods(index, frequency),
        )
        table.index.name = index_name(frequency)
        return table


class Model(RemoteModel):
    """Независимая модель по model_id из каталога платформы."""

    def __init__(
        self,
        model_id: str,
        host=None,
        alias=ModelAlias.PROD,
        api_key=None,
        transport=None,
    ) -> None:
        check(model_id, MODEL_ID_PATTERN, "model_id")
        self.model_id = model_id
        self.path = f"/v1/models/{model_id}"
        super().__init__(host, alias, api_key, transport)
        try:
            self.refresh()
        except ClientError:
            self.close()
            raise

    @staticmethod
    def available(host=None, api_key=None, transport=None) -> list[ModelCard]:
        """Получить каталог моделей под prod."""

        http, retries = connect(host, api_key, transport)
        with http:
            body = send(http, retries, "GET", "/v1/models")
        if not isinstance(body, list):
            raise ServiceError(200, "Ожидается список моделей")
        return [parse(ModelCard, item) for item in body]

    def refresh(self) -> ModelCard:
        """Обновить карточку текущей версии модели."""

        info = parse(ModelCard, self.request("GET", self.path))
        if (info.model_id, info.alias) != (self.model_id, self.alias):
            raise ServiceError(
                200, "Получена карточка другой модели или алиаса"
            )
        self.info = info
        return info

    def scenario(self) -> pd.DataFrame:
        """Получить таблицу примера для ручной проверки модели."""

        body = parse(
            ForecastRequest, self.request("GET", f"{self.path}/scenario")
        )
        table = scenario_frame(body, self.info.frequency)
        table.attrs["forecast_model"] = (self.model_id, self.alias)
        table.attrs["params"] = body.params
        return table

    def predict(
        self,
        factors: pd.DataFrame,
        out_of_range=OutOfRange.REJECT,
        *,
        params=None,
    ) -> Prediction:
        """Рассчитать все показатели по таблице факторов за один запрос."""

        data = rows(
            factors,
            self.info.frequency,
            date_is_factor="Date" in self.info.factors,
        )
        source = factors.attrs.get("forecast_model")
        if params is None and source == (self.model_id, self.alias):
            params = factors.attrs.get("params")
        payload = {
            "rows": data,
            "out_of_range": OutOfRange(out_of_range).value,
        }
        if params is not None:
            payload["params"] = params
        result = parse(
            Prediction, self.request("POST", f"{self.path}/predict", payload)
        )
        if (result.model_id, result.alias) != (self.model_id, self.alias):
            raise ServiceError(200, "Получен прогноз другой модели или алиаса")
        if [row.period for row in result.forecast] != [
            item["period"] for item in data
        ]:
            raise ServiceError(200, "Периоды ответа расходятся с запросом")
        codes = self.info.outputs
        if result.registry_version != self.info.registry_version:
            codes = list(result.forecast[0].values)
        expected = set(codes)
        for row in result.forecast:
            # values — поле ответа API со значениями за один период.
            values = row.values  # noqa: PD011
            if values.keys() != expected:
                raise ServiceError(200, "Неполный набор выходов прогноза")
            row.values = {code: values[code] for code in codes}
        self.warn(self.model_id, result)
        return result

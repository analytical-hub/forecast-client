from enum import StrEnum
from typing import Final

from pydantic import BaseModel, Field, FiniteFloat, JsonValue

# Деск и товар попадают в путь и в имя модели {desk}.{commodity}: латиница,
# цифры, подчёркивание, до 64
NAME_PATTERN: Final = r"^[a-z0-9_]{1,64}$"
MODEL_ID_PATTERN: Final = r"^[a-zA-Z0-9_-]+(\.[a-zA-Z0-9_-]+)*$"
ALIAS_PATTERN: Final = r"^[a-z0-9_-]{1,64}$"


class ModelAlias(StrEnum):
    """
    Алиасы версий модели в реестре: выкаченная и кандидат на выкатку.
    """

    PROD = "prod"
    CHALLENGER = "challenger"


class RegistryTag(StrEnum):
    """
    Теги зарегистрированной модели: деск, товар и что это за запись.
    """

    DESK = "desk"
    COMMODITY = "commodity"
    KIND = "kind"


class VersionTag(StrEnum):
    """
    Теги версии модели: где её исполнять и каким SDK она опубликована.

    У весов foundation — sha256 файла.
    """

    RUNTIME = "runtime"
    SDK_VERSION = "sdk_version"
    SHA256 = "sha256"


class ModelKind(StrEnum):
    """
    Записи реестра.

    model и ensemble — товары, которые отдаёт шлюз; member — участник
    ансамбля, его MLServer исполняет только в составе ансамбля; foundation —
    веса, на которые ссылаются модели.
    """

    MODEL = "model"
    ENSEMBLE = "ensemble"
    MEMBER = "member"
    FOUNDATION = "foundation"


class Frequency(StrEnum):
    """
    Частота ряда модели: значение — частота периода pandas.
    """

    MONTH = "M"
    YEAR = "Y"


class OutOfRange(StrEnum):
    """
    Что делать со значением фактора вне границ модели.

    reject — отклонить запрос, clip — считать при границе, extrapolate —
    считать как есть: модель продолжает зависимость за данные.
    """

    REJECT = "reject"
    CLIP = "clip"
    EXTRAPOLATE = "extrapolate"


class Row(BaseModel):
    """
    Период прогноза и значения факторов на него.

    Период — ГГГГ-ММ у помесячной модели, ГГГГ у годовой.
    """

    period: str = Field(
        pattern=r"^\d{4}(-(0[1-9]|1[0-2]))?$",
        examples=["2026-09"],
    )
    factors: dict[str, float] = Field(examples=[{"Brent": 107.7}])


class ForecastRequest(BaseModel):
    """
    Периоды прогноза подряд с первого периода после истории модели.
    """

    rows: list[Row] = Field(min_length=1, max_length=240)
    out_of_range: OutOfRange = Field(
        default=OutOfRange.REJECT,
        description="Значения факторов вне границ модели",
    )
    params: dict[str, JsonValue] = Field(
        default_factory=dict,
        description="Параметры модели для этого прогноза",
    )


class Point(BaseModel):
    """
    Прогноз модели на период.
    """

    period: str
    value: float


class ForecastResponse(BaseModel):
    """
    Прогноз модели {desk}.{commodity} с указанием версии.
    """

    model: str
    version: str
    alias: str
    git_commit: str | None = None
    manifest_sha256: str | None = None
    forecast: list[Point]
    ignored_factors: list[str] = Field(
        description="Факторы запроса, которые модель не использует",
    )
    warnings: list[str] = Field(
        default_factory=list,
        description="Значения вне границ модели: обрезаны или экстраполированы",
    )


class ModelInfo(BaseModel):
    """
    Загруженная модель и требования к запросу.
    """

    model: str = Field(description="Имя модели в реестре MLflow")
    git_commit: str | None = None
    manifest_sha256: str | None = None
    outputs: dict[str, str] | None = None
    desk: str = Field(pattern=NAME_PATTERN)
    commodity: str = Field(pattern=NAME_PATTERN)
    version: str
    alias: str
    frequency: Frequency = Frequency.MONTH
    first_period: str
    factors: list[str]
    bounds: dict[str, tuple[float, float]] = Field(
        default_factory=dict,
        description="Границы факторов: за ними у модели нет данных",
    )


class ReleaseInfo(BaseModel):
    """Фактически обслуживающий запрос выпуск модели."""

    model_id: str = Field(pattern=MODEL_ID_PATTERN)
    model_version: str
    alias: str
    registry_version: str
    git_commit: str
    manifest_sha256: str


class ModelCard(ReleaseInfo):
    """Периоды, входные факторы и публичные показатели модели."""

    frequency: Frequency
    first_period: str
    last_period: str
    factors: list[str]
    outputs: list[str] = Field(min_length=1)


class ForecastRow(BaseModel):
    """Значения всех публичных показателей за один период."""

    period: str
    values: dict[str, FiniteFloat] = Field(min_length=1)


class PredictionResponse(ReleaseInfo):
    """Прогноз за весь горизонт одним ответом."""

    forecast: list[ForecastRow] = Field(min_length=1)
    ignored_factors: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)

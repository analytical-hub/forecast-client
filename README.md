# forecast-client

Клиент Python для прогноза по `model_id`. Таблица факторов передаётся
в `predict` одним запросом. Результат содержит все публичные показатели
и версию модели, выполнившую расчёт.

## Быстрый старт

Для примера в каталоге должна быть доступна модель `demo.fuel.demand`.
Идентификаторы, факторы и коды выходов своего стенда можно получить
через `Model.available()`.

```python
import pandas as pd
from forecast_client import Model

for card in Model.available():
    print(card.model_id, card.factors, card.outputs)

factors = pd.DataFrame(
    {"FLEET_A": [0.9214, 0.9378]},
    index=[2026, 2027],
)

with Model("demo.fuel.demand") as model:
    result = model.predict(factors, params={"rate": 7.5})

print(result.model_id, result.model_version)
print(result.to_frame())
```

| year | FUEL_A |
|---|---:|
| 2026 | 870.7230 |
| 2027 | 886.2210 |

У модели с несколькими выходами каждый показатель занимает свой столбец.
Например, для выходов `PRICE`, `DEMAND`, `SUPPLY` вызов
`result.to_frame()["PRICE"]` вернёт ряд цен без повторного расчёта.

## Установка и доступ

Нужны Python 3.12 или новее и шлюз с API v1. Класс `Model` доступен
начиная с версии `0.16.0`.

```bash
python -m pip install https://github.com/analytical-hub/forecast-client/archive/refs/tags/v0.16.0.zip
```

Для локальной установки из каталога клиента используйте
`python -m pip install .`. Из корня платформы выполните `uv sync --locked`.

Получите адрес и личный ключ у владельца сервиса. Задайте их в окружении
или в локальном файле `.env`.

```bash
FORECAST_URL=http://<адрес сервиса>:<порт>
FORECAST_API_KEY=<ключ>
```

Также можно передать `host` и `api_key` в `Model` или `Model.available()`.
По умолчанию используется `prod`. Для проверки кандидата передайте
`alias="challenger"` при создании `Model`.

## Таблица факторов

- В `model.info` указаны `factors`, `outputs`, `frequency`, `first_period`
  и `last_period`. Метод `model.refresh()` обновляет карточку.
- Периоды задаёт индекс или столбец `Date`. Укажите все периоды подряд,
  например `2026-09` у помесячной модели или `2026` у годовой.
  Если `Date` входит в список факторов, периоды задаёт индекс.
- Имена факторов должны быть уникальны. Нужны числа без пропусков. Шлюз
  перечислит неиспользованные факторы в `result.ignored_factors`.
- Версия пакета содержится в `result.model_version`, номер записи MLflow
  в `result.registry_version`. После переключения алиаса прогноз может
  относиться к более новой версии, чем карточка.

## Ручная проверка

```python
with Model("demo.fuel.demand") as model:
    example = model.scenario()
    print(example.attrs["params"])
    baseline = model.predict(example).to_frame()
    example["FLEET_A"] *= 1.1
    changed = model.predict(example).to_frame()
```

`scenario()` возвращает пример входной таблицы без расчёта прогноза.
Если у примера есть параметры, клиент сохраняет их в `DataFrame.attrs`
и применяет при вызове той же модели и алиаса. Явный словарь `params`
заменяет их на один вызов. Передайте `params={}` для значений по умолчанию.
При загрузке своей таблицы вызов `scenario()` не нужен.

## Клиенты десков

Существующие подклассы `DeskModel` и функция `desks()` работают для
моделей, у которых настроены отдельные адреса десков. В этом интерфейсе
`forecast.to_frame()` по-прежнему возвращает один столбец `forecast`.

## Ошибки

Исключения клиента наследуются от `ClientError`.

- `AuthError` — сервис отклонил ключ.
- `RateLimitError` — превышен лимит запросов.
- `ModelNotFoundError` — нет такой модели или алиаса.
- `ForecastRequestError` — проверьте факторы, периоды и параметры.
- `ServiceError` — ошибка сервиса или нарушение формата ответа.
- `ServiceUnavailableError` — сервис не ответил.

## Без Python

Сервис — HTTP API с ключом в заголовке `X-API-Key`. Описание и песочница —
`http://<адрес сервиса>:<порт>/docs`, ключ — кнопкой Authorize.

## Лицензия

Исходный код открыт для ознакомления, использование — по ключу от
правообладателя: [LICENSE](LICENSE). Репозиторий — зеркало только для чтения:
issues и pull requests здесь не принимаются.

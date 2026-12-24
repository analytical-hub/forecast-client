# forecast-client

Клиент Python для прогноза по `model_id`. Таблица факторов передаётся
в `predict` одним запросом. Результат содержит все публичные показатели
и версию модели, выполнившую расчёт.

## Установка и доступ

Нужны Python 3.12 или новее и шлюз с API v1. Класс `Model` доступен
начиная с версии `0.16.0`.

```bash
python -m pip install https://github.com/analytical-hub/forecast-client/archive/refs/tags/v0.16.0.zip
```
Либо uv:
```bash
uv add "forecast-client @ https://github.com/analytical-hub/forecast-client/archive/refs/tags/v0.16.0.zip"
```

Получите адрес и личный ключ у владельца сервиса. Задайте их в окружении
или в локальном файле `.env`.

```bash
FORECAST_URL=http://45.132.178.79:5001
FORECAST_API_KEY=<ключ>
```

Также можно передать `host` и `api_key` в `Model` или `Model.available()`.

## Как выбрать модель

`Model.available()` показывает модели под алиасом `prod`. Для каждой модели
можно посмотреть её идентификатор, входные факторы и выходные показатели.

```python
from forecast_client import Model

for card in Model.available():
    print(card.model_id, card.factors, card.outputs)
```

## Быстрый старт

Сколько бензина потребуется в 2027 году, если автопарк сократится
на 40 000 машин по сравнению с базовым сценарием?

*Пример на синтетической модели:*
```python
from forecast_client import Model

# 1. Выбираем модель
model = Model("demo.fuel.demand", alias="challenger")

# 2. Получаем базовый сценарий в виде pandas.DataFrame
baseline = model.scenario()

# 3. Уменьшаем автопарк на 40 000 машин только в 2027 году
scenario = baseline.copy()
scenario.loc["2027", "FLEET_A"] -= 0.04

# 4. Рассчитываем прогноз по изменённому сценарию
result = model.predict(scenario)

# 5. Получаем таблицу с прогнозом по годам
table = result.to_frame()
print(table)
```

## Таблица факторов

Если у вас уже есть свои данные, передайте таблицу сразу в `predict()`:

```python
import pandas as pd

from forecast_client import Model

factors = pd.DataFrame(
    {"FLEET_A": [0.9214, 0.9378]},
    index=[2026, 2027],
)

with Model("demo.fuel.demand", alias="challenger") as model:
    result = model.predict(factors, params={"rate": 7.5}) # значение 7.5 во всех наблюдениях

print(result.to_frame())
```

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

`scenario()` возвращает пример входной таблицы без расчёта прогноза.
Клиент сохраняет параметры в `baseline.attrs["params"]` и применяет их
при вызове той же модели и алиаса. Явный словарь `params`
заменяет их на один вызов. Передайте `params={}` для значений по умолчанию.

## Ошибки

Исключения клиента наследуются от `ClientError`.

- `AuthError` — сервис отклонил ключ.
- `RateLimitError` — превышен лимит запросов.
- `ModelNotFoundError` — нет такой модели или алиаса.
- `ForecastRequestError` — проверьте факторы, периоды и параметры.
- `ServiceError` — ошибка сервиса или нарушение формата ответа.
- `ServiceUnavailableError` — сервис не ответил.

## Без Python

Сервис — HTTP API с ключом в заголовке `X-API-Key`.
Swagger UI — `http://45.132.178.79:5001/docs`, ключ — кнопкой Authorize.

## Лицензия

Исходный код открыт для ознакомления, использование — по ключу от
правообладателя: [LICENSE](LICENSE). Репозиторий — зеркало только для чтения:
issues и pull requests здесь не принимаются.

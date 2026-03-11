# Telegram бот для вакансий с HeadHunter

Бот периодически запрашивает вакансии из HH API и отправляет новые объявления в Telegram.

## Что умеет

- Ищет вакансии по ключевой фразе (`HH_QUERY`)
- Фильтрует по региону (`HH_AREA`) и периоду в днях (`HH_PERIOD`)
- Не дублирует уже отправленные вакансии (хранит ID в `seen_vacancies.json`)
- Отправляет сообщения в Telegram через Bot API

## Быстрый запуск

1. Установи Python 3.10+.
2. Установи зависимости:

```bash
pip install -r requirements.txt
```

3. Создай `.env` из примера:

```bash
cp .env.example .env
```

4. Заполни в `.env`:

- `TELEGRAM_BOT_TOKEN` - токен бота от `@BotFather`
- `TELEGRAM_CHAT_ID` - твой chat id

5. Запусти:

```bash
python bot.py
```

## Запуск в Docker

1. Собери образ:

```bash
docker build -t hh-telegram-bot .
```

2. Запусти контейнер с `.env` и томом для сохранения отправленных ID:

```bash
docker run -d --name hh-telegram-bot --env-file .env -v hh-bot-data:/data --restart unless-stopped hh-telegram-bot
```

3. Проверка логов:

```bash
docker logs -f hh-telegram-bot
```

## Запуск через Docker Compose

```bash
docker compose up -d --build
docker compose logs -f
```

Остановка:

```bash
docker compose down
```

## Настройки

- `HH_QUERY` - поисковый запрос (например, `python developer`)
- `HH_AREA` - код региона HH (по умолчанию `113`, Россия)
- `HH_PERIOD` - за сколько последних дней смотреть вакансии (1-30)
- `HH_ONLY_WITH_SALARY` - только вакансии с зарплатой (`true/false`)
- `CHECK_INTERVAL_MINUTES` - интервал проверок в минутах
- `MAX_PAGES` - максимум страниц HH API за один цикл

## Как узнать `TELEGRAM_CHAT_ID`

1. Напиши что-нибудь своему боту в Telegram.
2. Открой в браузере:

```text
https://api.telegram.org/bot<YOUR_BOT_TOKEN>/getUpdates
```

3. Найди поле `chat.id` в ответе JSON и вставь в `.env`.

## Примечания

- HH API: `https://api.hh.ru/vacancies`
- Формат сообщений - HTML (жирный заголовок, текст и ссылка)
- Если хочешь развернуть как сервис, можно запускать через `systemd`, Docker или PM2

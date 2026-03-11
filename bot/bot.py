import html
import json
import logging
import os
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import requests
from dotenv import load_dotenv


TELEGRAM_API_BASE = "https://api.telegram.org"
HH_API_URL = "https://api.hh.ru/vacancies"
OPENROUTER_API_URL = "https://openrouter.ai/api/v1/chat/completions"


DEFAULT_SYSTEM_PROMPT = (
    "Ты AI-рекрутер. Проанализируй вакансии для студента. "
    "Верни строго JSON-массив без лишнего текста. "
    "Формат каждого элемента: "
    "{\"job_id\":\"...\",\"job_title\":\"...\",\"score\":0-10,"
    "\"reason\":\"...\",\"verdict\":\"ПОДХОДИТ|ИГНОРИРОВАТЬ\"}."
)


@dataclass
class Config:
    telegram_bot_token: str
    telegram_chat_id: str
    hh_query: str
    hh_area: str
    hh_period: int
    hh_search_field: str
    hh_schedule: str
    hh_only_with_salary: bool
    exclude_keywords: list[str]
    check_interval_minutes: int
    max_pages: int
    openrouter_api_key: str
    openrouter_model: str
    openrouter_api_url: str
    openrouter_prompt_file: str
    openrouter_system_prompt: str
    openrouter_batch_size: int
    seen_file: Path


def _bool_from_env(value: str | None, default: bool = False) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "y", "on"}


def _list_from_env(value: str | None) -> list[str]:
    if not value:
        return []
    return [item.strip().lower() for item in value.split(",") if item.strip()]


def _safe_int(value: str | None, default: int) -> int:
    try:
        return int(value or "")
    except ValueError:
        return default


def load_config() -> Config:
    load_dotenv()

    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    openrouter_api_key = os.getenv("OPENROUTER_API_KEY", "").strip()
    openrouter_model = os.getenv("OPENROUTER_MODEL", "").strip()

    if not token:
        raise ValueError("Не найден TELEGRAM_BOT_TOKEN в .env")
    if not chat_id:
        raise ValueError("Не найден TELEGRAM_CHAT_ID в .env")
    if not openrouter_api_key:
        raise ValueError("Не найден OPENROUTER_API_KEY в .env")
    if not openrouter_model:
        raise ValueError("Не найден OPENROUTER_MODEL в .env")

    return Config(
        telegram_bot_token=token,
        telegram_chat_id=chat_id,
        hh_query=os.getenv("HH_QUERY", "").strip(),
        hh_area=os.getenv("HH_AREA", "").strip(),
        hh_period=_safe_int(os.getenv("HH_PERIOD"), 1),
        hh_search_field=os.getenv("HH_SEARCH_FIELD", "name").strip() or "name",
        hh_schedule=os.getenv("HH_SCHEDULE", "flexible").strip() or "flexible",
        hh_only_with_salary=_bool_from_env(os.getenv("HH_ONLY_WITH_SALARY"), False),
        exclude_keywords=_list_from_env(os.getenv("EXCLUDE_KEYWORDS", "курьер,менеджер")),
        check_interval_minutes=max(1, _safe_int(os.getenv("CHECK_INTERVAL_MINUTES"), 10)),
        max_pages=max(1, _safe_int(os.getenv("MAX_PAGES"), 3)),
        openrouter_api_key=openrouter_api_key,
        openrouter_model=openrouter_model,
        openrouter_api_url=os.getenv("OPENROUTER_API_URL", OPENROUTER_API_URL).strip() or OPENROUTER_API_URL,
        openrouter_prompt_file=os.getenv("OPENROUTER_PROMPT_FILE", "prompt.txt").strip() or "prompt.txt",
        openrouter_system_prompt=os.getenv("OPENROUTER_SYSTEM_PROMPT", DEFAULT_SYSTEM_PROMPT).strip()
        or DEFAULT_SYSTEM_PROMPT,
        openrouter_batch_size=min(10, max(1, _safe_int(os.getenv("OPENROUTER_BATCH_SIZE"), 10))),
        seen_file=Path(os.getenv("SEEN_FILE", "seen_vacancies.json")),
    )


class HHJobBot:
    def __init__(self, config: Config) -> None:
        self.config = config
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": "hh-telegram-job-bot/2.0"})
        self.seen_ids = self._load_seen_ids()
        self.prompt_template = self._load_prompt_template()

    def _load_prompt_template(self) -> str:
        path = Path(self.config.openrouter_prompt_file)
        if not path.is_absolute():
            path = Path.cwd() / path

        try:
            content = path.read_text(encoding="utf-8").strip()
            if content:
                logging.info("Загружен prompt из файла: %s", path)
                return content
            logging.warning("Файл prompt пустой: %s. Использую fallback из OPENROUTER_SYSTEM_PROMPT.", path)
        except OSError:
            logging.warning("Не удалось прочитать файл prompt: %s. Использую fallback из OPENROUTER_SYSTEM_PROMPT.", path)

        return self.config.openrouter_system_prompt

    def _load_seen_ids(self) -> set[str]:
        if not self.config.seen_file.exists():
            return set()
        try:
            data = json.loads(self.config.seen_file.read_text(encoding="utf-8"))
            return set(data)
        except (json.JSONDecodeError, OSError):
            logging.warning("Не удалось прочитать %s, начинаю с пустого списка.", self.config.seen_file)
            return set()

    def _save_seen_ids(self) -> None:
        try:
            self.config.seen_file.write_text(
                json.dumps(sorted(self.seen_ids), ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except OSError:
            logging.exception("Не удалось сохранить %s", self.config.seen_file)

    def _dump_json(self, file_name: str, data: Any) -> None:
        base_dir = self.config.seen_file.parent or Path(".")
        out_path = base_dir / file_name
        try:
            out_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError:
            logging.exception("Не удалось сохранить %s", out_path)

    @staticmethod
    def _vacancy_text_blob(vacancy: dict[str, Any]) -> str:
        name = vacancy.get("name", "")
        employer = (vacancy.get("employer") or {}).get("name", "")
        requirement = (vacancy.get("snippet") or {}).get("requirement", "")
        responsibility = (vacancy.get("snippet") or {}).get("responsibility", "")
        return f"{name} {employer} {requirement} {responsibility}".lower()

    def _has_excluded_keywords(self, vacancy: dict[str, Any]) -> bool:
        if not self.config.exclude_keywords:
            return False
        text_blob = self._vacancy_text_blob(vacancy)
        return any(word in text_blob for word in self.config.exclude_keywords)

    @staticmethod
    def _is_flexible_schedule(vacancy: dict[str, Any]) -> bool:
        schedule = vacancy.get("schedule") or {}
        schedule_id = (schedule.get("id") or "").strip().lower()
        schedule_name = (schedule.get("name") or "").strip().lower()
        return schedule_id == "flexible" or "свобод" in schedule_name

    def _matches_filters(self, vacancy: dict[str, Any]) -> bool:
        return self._is_flexible_schedule(vacancy) and not self._has_excluded_keywords(vacancy)

    def fetch_vacancies(self) -> list[dict[str, Any]]:
        all_items: list[dict[str, Any]] = []

        for page in range(self.config.max_pages):
            params: dict[str, Any] = {
                "period": self.config.hh_period,
                "search_field": self.config.hh_search_field,
                "schedule": self.config.hh_schedule,
                "only_with_salary": str(self.config.hh_only_with_salary).lower(),
                "order_by": "publication_time",
                "per_page": 100,
                "page": page,
            }

            if self.config.hh_query:
                params["text"] = self.config.hh_query
            if self.config.hh_area:
                params["area"] = self.config.hh_area

            response = self.session.get(HH_API_URL, params=params, timeout=30)
            response.raise_for_status()
            payload = response.json()
            items = payload.get("items", [])

            if not items:
                break

            all_items.extend(items)

            pages_total = int(payload.get("pages", 0))
            if page + 1 >= pages_total:
                break

        return [v for v in all_items if self._matches_filters(v)]

    @staticmethod
    def _format_salary(salary: dict[str, Any] | None) -> str:
        if not salary:
            return "Не указана"
        salary_from = salary.get("from")
        salary_to = salary.get("to")
        currency = salary.get("currency") or ""
        gross = salary.get("gross")

        parts = []
        if salary_from is not None:
            parts.append(f"от {salary_from}")
        if salary_to is not None:
            parts.append(f"до {salary_to}")
        amount = " ".join(parts) if parts else "По договоренности"
        tax = "до вычета налогов" if gross else "на руки"
        return f"{amount} {currency} ({tax})".strip()

    @staticmethod
    def _format_dt(raw: str | None) -> str:
        if not raw:
            return "-"
        try:
            dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            return dt.strftime("%Y-%m-%d %H:%M")
        except ValueError:
            return raw

    @staticmethod
    def _format_work_mode(vacancy: dict[str, Any]) -> str:
        work_format = vacancy.get("work_format")
        if isinstance(work_format, list) and work_format:
            names = [str(item.get("name", "")).strip() for item in work_format if isinstance(item, dict)]
            names = [name for name in names if name]
            if names:
                return ", ".join(names)
        if isinstance(work_format, dict):
            name = str(work_format.get("name", "")).strip()
            if name:
                return name
        return "Не указан"

    @staticmethod
    def _chunked(items: list[dict[str, Any]], chunk_size: int) -> list[list[dict[str, Any]]]:
        return [items[i : i + chunk_size] for i in range(0, len(items), chunk_size)]

    @staticmethod
    def _extract_json_array(text: str) -> list[dict[str, Any]]:
        start = text.find("[")
        end = text.rfind("]")
        if start == -1 or end == -1 or end <= start:
            raise ValueError("Модель вернула ответ без JSON-массива")
        payload = text[start : end + 1]
        parsed = json.loads(payload)
        if not isinstance(parsed, list):
            raise ValueError("Ответ модели не является массивом")
        return [item for item in parsed if isinstance(item, dict)]

    def _to_ai_payload(self, vacancy: dict[str, Any]) -> dict[str, Any]:
        return {
            "job_id": str(vacancy.get("id", "")),
            "job_title": vacancy.get("name", ""),
            "company": (vacancy.get("employer") or {}).get("name", ""),
            "city": (vacancy.get("area") or {}).get("name", ""),
            "schedule": (vacancy.get("schedule") or {}).get("name", ""),
            "work_mode": self._format_work_mode(vacancy),
            "salary": self._format_salary(vacancy.get("salary")),
            "published_at": self._format_dt(vacancy.get("published_at")),
            "requirement": (vacancy.get("snippet") or {}).get("requirement", ""),
            "responsibility": (vacancy.get("snippet") or {}).get("responsibility", ""),
            "url": vacancy.get("alternate_url", ""),
        }

    def _analyze_chunk(self, chunk: list[dict[str, Any]]) -> list[dict[str, Any]]:
        payload_json = json.dumps(chunk, ensure_ascii=False)
        user_prompt = f"{self.prompt_template}\n\nСписок вакансий JSON:\n{payload_json}"

        headers = {
            "Authorization": f"Bearer {self.config.openrouter_api_key}",
            "Content-Type": "application/json",
            "HTTP-Referer": "https://local.job-bot",
            "X-Title": "hh-telegram-job-bot",
        }
        body = {
            "model": self.config.openrouter_model,
            "temperature": 0.2,
            "messages": [
                {"role": "system", "content": "Верни строго JSON-массив, без пояснений и markdown."},
                {"role": "user", "content": user_prompt},
            ],
        }

        response = self.session.post(self.config.openrouter_api_url, headers=headers, json=body, timeout=90)
        if not response.ok:
            logging.error("OpenRouter %s: %s", response.status_code, response.text[:800])
        response.raise_for_status()
        data = response.json()
        content = (((data.get("choices") or [{}])[0]).get("message") or {}).get("content", "")
        return self._extract_json_array(content)

    def analyze_vacancies(self, vacancies: list[dict[str, Any]]) -> list[dict[str, Any]]:
        prepared = [self._to_ai_payload(v) for v in vacancies]
        self._dump_json("last_ai_input.json", prepared)
        results: list[dict[str, Any]] = []
        chunks = self._chunked(prepared, self.config.openrouter_batch_size)

        for index, chunk in enumerate(chunks, start=1):
            logging.info("Отправляю пачку %s/%s в OpenRouter (%s вакансий)", index, len(chunks), len(chunk))
            chunk_result = self._analyze_chunk(chunk)
            results.extend(chunk_result)

        self._dump_json("last_ai_output.json", results)
        return results

    def send_telegram_message(self, text: str) -> None:
        url = f"{TELEGRAM_API_BASE}/bot{self.config.telegram_bot_token}/sendMessage"
        payload = {
            "chat_id": self.config.telegram_chat_id,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }
        response = self.session.post(url, json=payload, timeout=20)
        response.raise_for_status()

    def _send_telegram_chunks(self, text: str, limit: int = 3900) -> None:
        if len(text) <= limit:
            self.send_telegram_message(text)
            return
        for i in range(0, len(text), limit):
            self.send_telegram_message(text[i : i + limit])

    def _send_ai_results(self, results: list[dict[str, Any]], source_by_id: dict[str, dict[str, Any]]) -> int:
        sent = 0
        for item in results:
            verdict = str(item.get("verdict", "")).strip().upper()
            if verdict.startswith("ИГНОР"):
                continue

            job_id = str(item.get("job_id", "")).strip()
            source = source_by_id.get(job_id, {})
            title = html.escape(str(item.get("job_title") or source.get("name") or "Без названия"))
            score = html.escape(str(item.get("score", "-")))
            reason = html.escape(str(item.get("reason", "-")))
            company = html.escape(str((source.get("employer") or {}).get("name", "Не указана")))
            city = html.escape(str((source.get("area") or {}).get("name", "Не указан")))
            work_mode = html.escape(self._format_work_mode(source))
            link = html.escape(str(source.get("alternate_url", "")))

            text = (
                f"<b>{title}</b>\n"
                f"Вердикт: {verdict}\n"
                f"Оценка: {score}/10\n"
                f"Причина: {reason}\n"
                f"Компания: {company}\n"
                f"Город: {city}\n"
                f"Формат работы: {work_mode}\n"
                f"Ссылка: {link}"
            )
            self._send_telegram_chunks(text)
            sent += 1
        return sent

    def run_once(self) -> int:
        filtered_vacancies = self.fetch_vacancies()
        self._dump_json("last_filtered_vacancies.json", filtered_vacancies)
        new_vacancies = [v for v in filtered_vacancies if str(v.get("id")) not in self.seen_ids]
        self._dump_json("last_new_vacancies.json", new_vacancies)

        if not new_vacancies:
            return 0

        source_by_id = {str(v.get("id")): v for v in new_vacancies}
        ai_results = self.analyze_vacancies(new_vacancies)
        sent_count = self._send_ai_results(ai_results, source_by_id)

        for vacancy in new_vacancies:
            self.seen_ids.add(str(vacancy.get("id")))
        self._save_seen_ids()

        self.send_telegram_message(
            f"Готово: найдено {len(new_vacancies)} новых вакансий по фильтру, "
            f"после AI-оценки отправлено {sent_count}."
        )

        if sent_count == 0 and new_vacancies:
            top_titles = ", ".join((v.get("name") or "Без названия") for v in new_vacancies[:5])
            self.send_telegram_message(
                "AI отфильтровал все вакансии как неподходящие. "
                f"Примеры: {html.escape(top_titles)}. "
                "Сохранил debug JSON в /data: last_filtered_vacancies.json, "
                "last_new_vacancies.json, last_ai_input.json, last_ai_output.json"
            )

        return sent_count

    def run_forever(self) -> None:
        self.send_telegram_message(
            "Бот запущен. Ищу вакансии со свободным графиком и фильтром исключений."
        )
        sleep_seconds = max(1, self.config.check_interval_minutes * 60)

        while True:
            try:
                count = self.run_once()
                logging.info("Проверка завершена. Отправлено вакансий: %s", count)
            except requests.RequestException:
                logging.exception("Ошибка сети/API при проверке вакансий")
            except Exception:
                logging.exception("Неожиданная ошибка")
            time.sleep(sleep_seconds)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(message)s")
    config = load_config()
    bot = HHJobBot(config)
    bot.run_forever()


if __name__ == "__main__":
    main()

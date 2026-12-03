# Farm Radar

Радар перспективных лекарственных молекул. Python 3.12.

## Установка (PowerShell)

```powershell
python -m pip install -r requirements.txt
$env:PUBMED_EMAIL = "your-email@example.com"
$env:ROSPATENT_API_TOKEN = "your-token"
```

NCBI_API_KEY и OPENFDA_API_KEY необязательны. `.env.example` — справочник; файл .env автоматически не загружается. Не сохраняйте реальные ключи в Git.

## Запуск

```powershell
python main.py --condition "Ischemic Heart Disease" --start 2010 --end 2026 --source pubmed --dry-run
python main.py --condition "Ischemic Heart Disease" --start 2010 --end 2026 --source pubmed
python main.py --condition "Prostate Cancer" --start 2023 --end 2026 --resume --offline
```

Для --source и --export-only необходим существующий набор данных. Кэш по умолчанию в data/ (совместимость с текущей установкой); --cache-dir позволяет указать другой путь. Не запускайте несколько процессов с общим кэшем одновременно. Для нового периода/заболевания используйте --previous-dir с актуальным реестром ID; глобального распределителя ID нет.

## Отчёты

```powershell
python builders/unified_statistics_builder.py --data-dir data --ru-dir data/ru_final_v6 --output Unified_2010_2025.xlsx
python analytics/analytics_builder.py --historical-dir data --recent-dir data/prostate_cancer/2023_2026 --output Analytics2.xlsx
```

## Источники и ограничения

ClinicalTrials.gov — исследования и текущие статусы по году начала; PubChem — идентификация; ChEMBL — дополнительный поиск; openFDA — первое найденное одобрение, не обязательно по показанию; PubMed — число публикаций по запросу; Роспатент — документы по датам подачи и публикации (не выдачи); Geotar и Brandquad — отдельные источники регистраций РФ. Для IHD маркеры efficacy, improved perfusion, cardioprotection; для рака простаты efficacy, clinical benefit, PSA response. Пропуски не равны нулям. Данные и отчёты не входят в Git. Аналитические формулы предварительные; генератор гипотез пока не включён.

Коды выхода main.py: 0 — полный результат, 1 — ошибка, 2 — неполные данные, 130 — прерывание.

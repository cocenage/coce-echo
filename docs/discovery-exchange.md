# Обмен данными Discovery 0.2

В разделе «Импорт и экспорт» доступен JSON формата `0.2`. Импорт принимает файл UTF-8 до 2 МиБ с максимумом 1000 организаций и 1000 источников. Предпросмотр не меняет базу. При подтверждении новые записи добавляются одной транзакцией. Совпадения по названию и городу, адресу и городу, либо нормализованному URL пропускаются. Объединение пользователь подтверждает отдельно в реестре организаций.

```json
{
  "schema_version": "0.2",
  "organizations": [
    {
      "ref": "org-1",
      "name": "Пример названия из проверенного источника",
      "city": "Город",
      "website": "https://example.org/",
      "organization_type": "direct",
      "verification_status": "unverified"
    }
  ],
  "sources": [
    {
      "organization_ref": "org-1",
      "original_url": "https://example.org/",
      "source_type": "website",
      "availability_status": "unchecked"
    }
  ]
}
```

Этот фрагмент описывает структуру и не содержит результатов исследования. В реальный файл вносите только проверяемые сведения. `ref` связывает записи внутри одного файла. Передача `id`, `project_id` и `organization_id` отклоняется. Для организации обязательны `name` и `city`. Дополнительные поля — `address`, `category`, `website`, `yandex_maps`, `doublegis`, `social_links` как массив URL, `discovery_source`, `discovered_at` в ISO 8601, `comment`. `organization_type` принимает `direct`, `indirect`, `reference` и `own`; `verification_status` принимает `unverified`, `verified` и `rejected`. Источник дополнительно может содержать `added_at` в ISO 8601. `source_type` принимает `website`, `maps`, `directory`, `social`, `catalog`, `mention`. `availability_status` принимает `unchecked`, `available`, `unavailable`.

Для CSV используйте заголовки `name,city` и любые перечисленные поля организации. `social_links` записывается как JSON-массив в одной ячейке. CSV не содержит отдельных источников; URL организации автоматически попадают в реестр источников. Скачиваемый JSON можно повторно импортировать в другой проект. Повторный импорт пропускает найденные совпадения. Задание для ChatGPT сохраняется как текстовый файл, пользователь выполняет исследование во внешнем сервисе и вставляет полученный JSON в форму.

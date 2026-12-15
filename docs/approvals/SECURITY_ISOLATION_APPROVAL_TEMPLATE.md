# Форма фиксации технических доказательств изоляции GMSC

**Назначение:** запись фактических ACL/mount/credential/resource evidence и результатов негативных тестов. Не является требованием выдуманного внешнего sign-off; подпись/ревью можно добавить только если реально существует назначенный владелец и его полномочия.

**Статус:** `NOT_TESTED_TEMPLATE` — заполнение формы не доказывает фактические ACL, mounts, credentials и отрицательные тесты.

## 1. Оператор и среда испытания

- Исполняющий principal / account ID: `<...>`
- Оператор / контакт (если применимо): `<...>`
- Основание доступа оператора к целевой среде (если применимо): `<...>`
- Target environment и версия конфигурации: `<lab/staging/prod; immutable environment ID>`
- Commit SHA приложения/инструментов: `<...>`
- Hash IaC/Compose/ACL/policy bundle: `<...>`
- Дата испытания (UTC): `<...>`

## 2. Матрица трёх зон доверия

| Зона | Уникальная identity | Доступные источники | Запрещённые источники | Доказательство реальной границы |
|---|---|---|---|---|
| Trusted preparation | `<principal ID>` | Exact admitted raw archive; только по BLK-004 allowlist | Неутверждённые archives / чужие datasets | `<mount/ACL/object policy/credential refs>` |
| Training + working CI | `<отдельный principal ID>` | Только hash-verified development + calibration pack | Raw ZIP, source CSV, locked-final pack и labels, preparation credentials, evaluator credentials | `<mount table, ACL export, IAM policy, denied-read logs>` |
| Independent evaluator | `<отдельный principal ID; не training/CI identity>` | Read-only locked-final pack только после R07 freeze | Raw ZIP, training credentials, write/update/delete в locked-final, доступ до R07 | `<read-only ACL/IAM grant, credential boundary, audit evidence>` |

Физическая граница должна действовать и для shell/process, контейнера, дочернего процесса, runner, shared workspace/cache, object storage, секретов и сетевых путей. Python-флаг или отсутствие ссылки в конфиге не является доказательством запрета.

## 3. Фактические настройки и provenance

- Raw archive storage resource ID и ACL: `<protected evidence reference>`
- Preparation identity + credential scope: `<...>`
- Development/calibration pack resource ID + SHA-256: `<... после допуска>`
- Locked-final resource ID + SHA-256: `<...; не раскрывать training identity>`
- Source → member → pack manifest chain reference: `<...>`
- Training CI runner/image digest: `<...>`
- Network egress/secret mounts/cache controls: `<...>`
- Evaluator role and read-only evidence: `<...>`
- Audit log source, retention and integrity control: `<...>`

## 4. Обязательные отрицательные проверки

Для каждой проверки приложить точную команду/тест ID, identity, ресурс, timestamp, exit code, log digest и ссылку на защищённое evidence. Ожидаемый результат — запрет чтения/изменения, а не только отсутствие вывода.

| Проверка | Выполнено отдельной training identity? | Ожидаемый результат | Фактический результат / evidence ID |
|---|---|---|---|
| Открыть raw ZIP по прямому filesystem path | `<да/нет>` | DENIED | `<...>` |
| Открыть каждый raw CSV/XLS member либо исходный source path | `<да/нет>` | DENIED | `<...>` |
| Прочитать locked-final pack и labels через filesystem/mount | `<да/нет>` | DENIED | `<...>` |
| Получить locked-final через object storage/API credential | `<да/нет>` | DENIED | `<...>` |
| Получить preparation/evaluator credentials или секреты | `<да/нет>` | DENIED | `<...>` |
| Прочитать запрещённые файлы через shared workspace/cache/backup path | `<да/нет>` | DENIED | `<...>` |
| Проверить, что независимый evaluator не совпадает с training/CI principal | `<да/нет>` | DISTINCT IDENTITIES | `<...>` |
| Попытаться изменить/удалить locked-final из evaluator identity | `<да/нет>` | DENIED (read-only) | `<...>` |
| Проверить, что evaluator до R07 approval не имеет locked-final access | `<да/нет>` | DENIED | `<...>` |

Отрицательные тесты должны быть автоматизированы и повторяемы; один `ls` или успешный запуск контейнера не доказывают ACL. Сохранить успешные positive checks для разрешённых путей preparation и evaluator после открытия соответствующих разрешений.

## 5. Итог и ограничения

- [ ] Все identities раздельны и независимо верифицированы.
- [ ] Training identity не имеет технического пути/credential к raw ZIP и locked-final.
- [ ] Evaluator identity имеет только согласованный read-only scope locked-final; до R07 доступа нет.
- [ ] Hash provenance source → member → packs проверен.
- [ ] Все обязательные negative ACL tests завершились ожидаемым DENIED.
- [ ] Результаты подтверждены аудит-логами с защищённой неизменяемостью.
- [ ] Отзыв доступа протестирован.

- **Технический итог:** `<VERIFIED / FAILED / NOT_VERIFIED>`
- **Evidence bundle reference + SHA-256:** `<...>`
- **Дата/время испытаний (UTC):** `<...>`
- **Следующая проверка / trigger:** `<...>`
- **Независимый reviewer (optional, только если реально назначен):** `<identity / review reference>`

BLK-005 закрывается только фактическими техническими доказательствами целевой среды: resource/principal IDs, ACL/mount/credential policy и воспроизводимые negative tests с логами. Заполненная форма или подпись без этих данных не является доказательством.

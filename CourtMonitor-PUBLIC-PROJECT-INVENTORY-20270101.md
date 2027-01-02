# CourtMonitor — опись публичных результатов разработки

Дата сверки: 01.01.2027 UTC. Репозиторий: [alexandervdanchenko-ai/Court](https://github.com/alexandervdanchenko-ai/Court).

**Статус:** коммерческий релиз ещё не опубликован. Последний публичный Release — [v0.69.3-build211](https://github.com/alexandervdanchenko-ai/Court/releases/tag/v0.69.3-build211), 21.12.2026, 3 вложения; это предыдущая персональная версия, не новый коммерческий выпуск. Ветки кандидатов, результаты CI и отчёты не являются готовыми установщиками.

## Windows

- Восстановительные метаданные: исходное ожидаемое дерево `729ed4016771deaefca49115a79050b2db6d0aa5`, 1313 файлов; ожидаемое промежуточное дерево `a8d6dd4077c86dd62ead77a73a6cc3dadce31311`, 1318 файлов; ожидаемая календарная интеграция `65322227920af2e08e629ea38177caca90daa042`. Это расчётные деревья, не фактически восстановленный полный исходник.
- Фактическая проверка резервной копии и метаданных: PASS, 17 изменённых компонентов проверены, одна предполагаемая операция удаления только в метаданных. [Отчёт](https://github.com/alexandervdanchenko-ai/Court/blob/a87e2742f87ee55d62e6c4fecde1268b70f53b14/CourtMonitor-Windows-offline-backup-integrity-metadata-only-PASS-20270101.json). Восстановление исходника, сборка, установщик и коммерческая приёмка не выполнены.
- [Опись изменений](https://github.com/alexandervdanchenko-ai/Court/blob/a87e2742f87ee55d62e6c4fecde1268b70f53b14/CourtMonitor-Windows-18-delta-recovery-manifest-HOLD-20270101.json); [Отчёт по сторонним лицензиям (R5)](https://github.com/alexandervdanchenko-ai/Court/blob/a87e2742f87ee55d62e6c4fecde1268b70f53b14/CourtMonitor-Windows-NOTICE-R5-verification-evidence-HOLD.json). Полное соответствие финального установщика не подтверждено.

- Дополнение от 02.01.2027: [PR №98](https://github.com/alexandervdanchenko-ai/Court/pull/98) объединил две точные текстовые копии обычных модулей Windows в ветке проверки: [ui_compact_navigation.py.txt](https://github.com/alexandervdanchenko-ai/Court/blob/60f99807ea631ac08a420b5bdc47c937a7bcb1d9/consolidation/source-only/windows/courtmon/ui_compact_navigation.py.txt) — компактная навигация и переключение вкладок; [ui_windows.py.txt](https://github.com/alexandervdanchenko-ai/Court/blob/60f99807ea631ac08a420b5bdc47c937a7bcb1d9/consolidation/source-only/windows/courtmon/ui_windows.py.txt) — управление отдельными немодальными окнами, повторное открытие и фокус. Изолированные нативные проверки Windows: [5/5](https://github.com/alexandervdanchenko-ai/Court/actions/runs/53280633414) для навигации и окон; [10/10](https://github.com/alexandervdanchenko-ai/Court/actions/runs/53281332753) для их сочетания с ограниченным геометрическим фрагментом; [4/4](https://github.com/alexandervdanchenko-ai/Court/actions/runs/53285288662) для [ui_control_style.py.txt](https://github.com/alexandervdanchenko-ai/Court/blob/60f99807ea631ac08a420b5bdc47c937a7bcb1d9/consolidation/source-only/windows/courtmon/ui_control_style.py.txt) — выбор проверенного Inter, кириллические глифы, оформление кнопок, полей и фокуса. Во всех трёх проверках сохранённых артефактов — 0. Это отдельные проверки компонентов, а не приёмка полного приложения, поставляемого шрифта, установщика или коммерческого релиза.

## Android

- Коммерческий кандидат (91 исходный файл): commit `d711fb0c801205f377cd71bbe747510134c903e5`, tree `413490874af03dd7b0f926ee2b14fc7af3b0e88a`.
- [Ветка сборки](https://github.com/alexandervdanchenko-ai/Court/tree/review/android-commercial-source91-localization-20270101) — commit `9bb8f5d9e992f231f24a1b0f62fccaf98cbbfb6f`, tree `7e9339e23bd32cade332dde3fe8d14d09534be75`.
- Фактический CI [53178013881](https://github.com/alexandervdanchenko-ai/Court/actions/runs/53178013881): SUCCESS, 7/7 этапов. Неподписанный APK был собран; сохранённых артефактов — 0. Не доказаны подпись, обновление существующей установки и работа на физическом устройстве. [Точный отчёт](https://github.com/alexandervdanchenko-ai/Court/blob/a87e2742f87ee55d62e6c4fecde1268b70f53b14/CourtMonitor-Android-actual-corrected-unsigned-ci-receipt-HOLD-20270101.json).

## iPhone

- [Коммерческий кандидат, 23 исходных файла](https://github.com/alexandervdanchenko-ai/Court/tree/review/ios-commercial-source23-prefix-only-accessibility-20270101) — commit `85399cfad0a8c02d5d6c84332904da9395632d61`, tree `babbfa6d619bec9bf261fe7640508bdc11d54c13`.
- Исходник с двумя добавленными файлами только для проверки: commit `ac38941e0efa5e303a4cf211aa888955afc619f4`, tree `64df9475bec6f0ae1b973a68a78a8f46f527f19d`.
- [Ветка полной проверки приложения](https://github.com/alexandervdanchenko-ai/Court/tree/review/ios-commercial-source23-prefix-only-accessibility-offline-smoke-20270101) — commit `afc84bc6ee0e417cca2065a14e6f43e5641cd728`, tree `350f26b85181e240074b984e2747a3a9c29ecb2f`.
- Фактический CI [53184076633](https://github.com/alexandervdanchenko-ai/Court/actions/runs/53184076633): SUCCESS, 7/7 этапов, 1/1 тест без пропусков. Полное коммерческое приложение с новым исправлением скомпилировано и проверено в новом симуляторе без подключённой рабочей учётной записи.
- [Изолированная проверка представления](https://github.com/alexandervdanchenko-ai/Court/tree/review/ios-prefix-only-accessibility-exact-row-20270101) — commit `60cf427556f81fee2d201054f69e6e9f62e6db82`, tree `5244aeec11bfe7dc1dad61f123203602bedc0de4`.
- Фактический CI [53184131380](https://github.com/alexandervdanchenko-ai/Court/actions/runs/53184131380): SUCCESS, 7/7 этапов, 1/1 тест без пропусков; семь сценариев доступности и визуальные сравнения в изолированном тесте. Исправление озвучивания номера подтверждено на реальном SwiftUI-компоненте, не на реальных данных полного приложения.
- [Объединённый отчёт двух разных проверок](https://github.com/alexandervdanchenko-ai/Court/blob/a87e2742f87ee55d62e6c4fecde1268b70f53b14/CourtMonitor-iOS-prefix-only-accessibility-combined-native-proof-PASS-20270101.json). Артефакты обеих проверок — 0; подписанный IPA, реальное устройство, App Store и полный путь покупателя не приняты.

## macOS

- [Кандидат переноса](https://github.com/alexandervdanchenko-ai/Court/tree/candidate/macos-ordinary-port-aaf095ba) — commit `286cea62652a2baf68a59408fd85953f014114bb`, tree `5e1f0860d00f3d2db938d1b3508a23a9e828d8f2`.
- [Кандидат профиля и контрактов](https://github.com/alexandervdanchenko-ai/Court/tree/candidate/macos-profile-contract-286cea) — commit `defd07642401d21eb384415425737d7017172e72`, tree `a128d2cc05310c22182d4c10b7c9c54febfdd5a5`.
- Последняя проверенная попытка упаковки изолированного компонента [53151684995](https://github.com/alexandervdanchenko-ai/Court/actions/runs/53151684995): FAILURE, до проверки полноценного продукта; сохранённых артефактов — 0. Коммерческое приложение, установочный пакет, подпись, notarization и фактическая установка не подтверждены. HOLD.

## Сайт и коммерческий запуск

- Сайт [courtmonitor.ru](https://courtmonitor.ru/): подготовленные тексты ожидают проверенной публикации; фактическое размещение новой версии не подтверждено.
- Коммерческий путь: регистрация, пробный период, оплата, выдача лицензии и работа обычного покупателя должны пройти сквозную проверку. Публичный новый релиз, автоматическое обновление и штатный запуск не подтверждены.

## Описание функционала и планы (публичные документы)

Документы описывают назначение, существующие ранее возможности и планы. Это не доказательство завершения всех заявленных функций нового выпуска. Прежняя модель подписки, оплаты и роли телефона из исторического плана коммерческой версии заменена последующими решениями владельца и не является актуальным требованием.

| Документ | Точная публичная ссылка | Назначение |
|---|---|---|
| CourtMonitor — мониторинг судебных дел | [README.md](https://github.com/alexandervdanchenko-ai/Court/blob/8f6542e4351cacf5615737f557f8a285bb6ceba6/README.md) | Проверенное описание назначения и основных функций Windows, статус выпуска на дату редакции. |
| Мониторинг судебных дел (CourtMonitor) | [README.md](https://github.com/alexandervdanchenko-ai/Court/blob/cc95eff4374c81568424e51276fd373484556cd5/README.md) | Историческая документация основной ветки. |
| План функционального совершенствования | [docs/FUNCTIONAL_IMPROVEMENTS_PLAN.md](https://github.com/alexandervdanchenko-ai/Court/blob/cc95eff4374c81568424e51276fd373484556cd5/docs/FUNCTIONAL_IMPROVEMENTS_PLAN.md) | План развития функций. |
| План коммерческой версии | [docs/COMMERCIAL_VERSION_PLAN.md](https://github.com/alexandervdanchenko-ai/Court/blob/cc95eff4374c81568424e51276fd373484556cd5/docs/COMMERCIAL_VERSION_PLAN.md) | План коммерческой версии, не подтверждение её выпуска. |
| Генеральный план оптимизации потребления ресурсов | [docs/PERFORMANCE_OPTIMIZATION_PLAN.md](https://github.com/alexandervdanchenko-ai/Court/blob/cc95eff4374c81568424e51276fd373484556cd5/docs/PERFORMANCE_OPTIMIZATION_PLAN.md) | План оптимизации, не результаты приёмки. |

Файлы существуют в GitHub; публичные названия и точные ссылки проверены. Указанные планы перечислены по метаданным и заголовкам, не как результат полной ревизии их содержимого. Основная ветка `main` на дату сверки: commit `cc95eff4374c81568424e51276fd373484556cd5`, tree `0c0c63960c1a17bd3d87f4cebd3c2b6aa4bec600`. Ветка актуализированного README: [review/readme-commercial-status-20261231](https://github.com/alexandervdanchenko-ai/Court/tree/review/readme-commercial-status-20261231), commit `8f6542e4351cacf5615737f557f8a285bb6ceba6`, tree `cb243b73a709e784f8f042eb1cb612c2227729a4`.

В проверенном README описаны реестр дел, карточки, поиск/фильтры, работа с доверителями, проверка поддерживаемых судебных источников, календарь и напоминания, сохранение доступных судебных актов, экспорт Excel, локальная база/папки и зависимые от версии уведомления. Отдельные руководства, сценарии приёмки и документы вне проверенных публичных файлов учитываются в отдельной описи; закрытые материалы здесь не раскрываются.

## Сводные публичные доказательства

- [Ветка описи и отчётов](https://github.com/alexandervdanchenko-ai/Court/tree/review/commercial-integration-metadata-20270101) — commit `a87e2742f87ee55d62e6c4fecde1268b70f53b14`, tree `591e4b59c42bbc834ab0d6c8c93423b5d9f6eaa7`.
- В этой ветке на проверенном коммите 9 файлов (метаданные/отчёты и README), без поставляемого продукта.
- [Архив проверенных правок представления](https://github.com/alexandervdanchenko-ai/Court/tree/review/presentation-fixes-20270101), commit `bb9dfdd0be8b1bcc4d92878eaa90c4b63220c49f`, tree `052357b6b2ac2e685610eebcbf0ae93911ede34e`. Материалы проверки, не дистрибутив.
- [Ранее рассчитанные ожидаемые деревья — не фактические сборки](https://github.com/alexandervdanchenko-ai/Court/blob/a87e2742f87ee55d62e6c4fecde1268b70f53b14/CourtMonitor-commercial-integration-expected-trees-HOLD.json). Старые расчёты не отменяют более новые результаты, перечисленные выше.

Опись фиксирует только подтверждённые публичные сведения на дату сверки. Отсутствие готового коммерческого релиза не означает утрату исходников; разные виды доказательств нельзя складывать в факт выпущенной программы. Состояние частных архивов и локальных копий не включено в публичную опись, проверяется отдельно.

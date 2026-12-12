# Open OnDemand и HTCondor

Веб-интерфейс Project Manager передаёт задание локальному HTCondor.
Очередью, размещением, переносом файлов и отменой управляет HTCondor.
Проверить интеграцию можно через [шаблон проекта](project-template/.ondemand/manifest.yml)
с [коротким сценарием](project-template/smoke.sh). Форма задаёт CPU, память
в МиБ, входной файл и длительность. Возвращаемый `result.txt` должен содержать
содержимое `input.txt` и отметку `completed=yes`.

## Установка и обновление

[Сценарий Ansible](ansible/ood-htcondor-repair.yml) применяет две правки.

| Компонент | База | Что проверять |
|---|---|---|
| [Адаптер ood_core](patches/ood-core-0.31.1-htcondor.patch) | [0.31.1](https://github.com/OSC/ood_core/blob/v0.31.1/lib/ood_core/job/adapters/htcondor.rb) | Обработка пустых параметров, передача `-a` и `key=value` отдельными аргументами, чтение истории и отмена |
| [Панель Open OnDemand](patches/ondemand-4.2.5-project-manager-memory-input.patch) | 4.2.5 | Полные номера `ClusterId.ProcId` в маршрутах и карточках, выделение памяти, список входов, обновление раскрытой карточки |

Проверьте изменения относительно установленной версии. Сценарий использует
пробное наложение патча и, при его неудаче, проверяет обратное применение.
При расхождении обоих вариантов сопоставьте исходники с новой версией.
Сохраните исходные файлы вне Git. Если после применения патча прервалась сборка
ресурсов панели, проверьте журнал и повторите выполнение с параметром
`-e qcl_rebuild_ood_assets=true`.

[Шаблон формы](project-template/.ondemand/launchers/qclsmoke/form.yml)
использует [SmartAttributes](https://osc.github.io/ood-documentation/latest/how-tos/project-management/project-manager.html).
Адаптер передаёт память через `native.request_memory`, копирует скрипт и только
выбранные входы. Непустые зависимости заданий требуют отдельной реализации.

## Проверка

Из корня приложения при пакетной установке OOD выполните тесты с исходниками
установленных компонентов. В тестах вызовы планировщика и запись кеша заменены
локальными имитациями.

```sh
export OOD_DASHBOARD_ROOT=/var/www/ood/apps/sys/dashboard
export BUNDLE_GEMFILE="$OOD_DASHBOARD_ROOT/Gemfile"
export BUNDLE_WITHOUT=development:test:doc
export GEM_HOME=/opt/ood/gems
export GEM_PATH="/opt/ood/gems:$(env -u GEM_HOME -u GEM_PATH ruby -e 'puts Gem.path.join(File::PATH_SEPARATOR)')"
export OODCORE_ROOT=$(/opt/ood/gems/bin/bundle show ood_core)
/opt/ood/gems/bin/bundle exec ruby lab/tests/ood_adapter_test.rb
/opt/ood/gems/bin/bundle exec ruby lab/tests/job_details_test.rb
```

После развёртывания отдельно проверьте подачу, статус и отмену своего
тестового задания из интерфейса. Сверьте поля формы с `RequestCpus`,
`RequestMemory` и `TransferInput` в ClassAd, затем журналы и переданные файлы.
Исчезнувшее из очереди задание ищите в `condor_history`. При отсутствии обеих
записей его состояние остаётся неизвестным. Для отмены подтвердите событие
`REMOVED`, завершение процессов и освобождение слота. Проверьте светлую тему
и читаемость экранов, включая загрузку и ошибки.

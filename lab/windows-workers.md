# Windows в пуле HTCondor

Обычное задание передаёт входы и получает результаты через HTCondor.
Для диагностики администратор может отдельно проверить доступ по SSH
или RDP. Приведённый ниже сценарий подготовки Ansible рассчитан на
PSRP через WinRM HTTPS. Доступность этих каналов проверяют независимо.

## Проверить адресата

На узле подачи прочитайте объявления исполнителей.

```sh
condor_status -af Machine QCLWorkerId Arch OpSys State Activity LastHeardFrom
condor_status -startd -af Machine QCLWorkerId MyAddress
```

Сверьте время последнего обновления, имя и адрес станции с частным
перечнем узлов. Поле `QCLWorkerId` может отсутствовать. Адрес посредника
CCB в `MyAddress` относится к отдельной роли. Когда несколько станций
объявляют одно имя, шаблон [windows.submit](smoke/windows.submit) подойдёт
любой из них. Для проверки конкретной машины уточните `requirements`
в копии шаблона по уникальному `TARGET.QCLWorkerId` и проверьте ClassAd
до подачи. Если однозначно определить станцию нельзя, остановитесь.

## Проба передачи файлов

На узле подачи задайте переменные `checkout` с абсолютным путём к приложению,
`run` с путём к [новому каталогу попытки](README.md) и `worker` с точным
значением `Machine`. Для следующих команд имя должно быть однозначным.
Понадобятся утилиты HTCondor, `jq` и `sha256sum`.

```sh
(
  set -eu
  : "${checkout:?Specify the repository path}" "${run:?Specify the attempt path}" "${worker:?Specify the machine}"
  cd "$run"
  test ! -e windows.submit
  cp "$checkout"/lab/smoke/windows.submit "$checkout"/lab/smoke/windows-payload.ps1 .
  printf 'qcl-windows-smoke %s %s\n' "$(date -u +%FT%TZ)" "${run##*/}" > challenge.txt
  sha256sum challenge.txt > challenge.sha256
  condor_submit -dry-run windows.ad windows.submit "worker=$worker"
)
```

В `windows.ad` проверьте выбор Windows x86-64, имя станции, передачу файлов
и `RunAsOwner = false`. Проба запрашивает 1 CPU, 256 МБ памяти и 32 МБ диска.
Политика удаления учитывает время в очереди и срабатывает после 120 секунд
с момента подачи при очередной проверке планировщика.

Команды ниже действительно ставят одно задание в очередь. При задержке
просмотрите очередь и журналы для полученного идентификатора. Сохраняйте
данные неудачной попытки отдельно от следующей.

```sh
(
  set -eu
  cd "$run"
  test ! -e jobid.txt
  condor_submit -terse windows.submit "worker=$worker" > jobid.txt
  job=$(awk 'NR == 1 && $1 ~ /^[0-9]+\.[0-9]+$/ {print $1}' jobid.txt)
  test -n "$job"
  condor_wait -wait 150 "windows.$job.log" "$job"
  condor_history "$job" -limit 1 -json > history.json
  jq -e --arg job "$job" --arg machine "$worker" '
    length == 1 and (.[0] |
      ((.ClusterId|tostring) + "." + (.ProcId|tostring)) == $job and
      .JobStatus == 4 and .ExitBySignal == false and .ExitCode == 0 and
      ((.LastRemoteHost // "") | endswith("@" + $machine)))
  ' history.json
  sha256sum --check challenge.sha256
  jq -e --arg hash "$(cut -d ' ' -f 1 challenge.sha256)" '
    .InputSHA256 == $hash and .IsAdministrator == false and
    .HasAdministratorsSid == false and
    (.User | type == "string" and length > 0) and
    (.Hostname | type == "string" and length > 0) and
    (.UserSid | type == "string" and test("^S-1-5-21-([0-9]+-){3}[0-9]+$"))
  ' result.json
  sha256sum result.json > result.sha256
  result_hash=$(cut -d ' ' -f 1 result.sha256)
  sed 's/\r$//' "windows.$job.out" | grep -Fx "QCL_WINDOWS_RESULT_SHA256=$result_hash"
  sed 's/\r$//' "windows.$job.out" | grep -Fx 'QCL_WINDOWS_SMOKE_STDOUT'
  sed 's/\r$//' "windows.$job.err" | grep -Fx 'QCL_WINDOWS_SMOKE_STDERR'
)
```

Сопоставьте имя компьютера и пользователя из `result.json` с журналом
`StarterLog` того же задания. [Проверка PowerShell](smoke/windows-payload.ps1)
сверяет SID и права временной учётной записи, вычисляет хеши входа и результата.
Обмен файлами сам по себе не подтверждает работоспособность Julia или решателя.

## Добавить новый узел

1. Подготовьте уникальное имя, сетевой маршрут и доверенный сертификат WinRM
   для этого имени. Вне Git создайте [inventory](ansible/inventory.example.yml)
   с группой `windows_workers`, актуальными параметрами менеджера, путями
   `qcl_pool_key_file` и `qcl_windows_daemon_token_file`. Передавайте ключ
   подписи пула только доверенному исполнителю. Учётные данные WinRM
   и локального пользователя храните в отдельном защищённом файле переменных.
2. Перед изменениями проверьте роль HTCondor, резерв CPU и памяти и активные
   задания. [Установка рабочего узла](ansible/windows-worker.yml) использует
   существующую службу при её обнаружении. Изменение конфигурации может
   потребовать вывода слотов из работы и перезапуска службы. После обновления
   MSI проверьте загрузку локальной конфигурации и фактический `DAEMON_LIST`.
3. Для согласованного обслуживания из корня репозитория запустите
   `ansible-playbook -i "$inventory" -e "@$private_vars" lab/ansible/windows-worker.yml --limit "$clone"`,
   где `clone` — ровно один узел. Проверьте появление его `startd` и выполните
   пробу передачи выше.
4. [Подготовка Julia](ansible/windows-julia.yml) проверяет системный
   исполняемый файл и профиль пользователя. Дополнительно проверьте версию,
   доступность пакетов и права на запись во временный каталог от имени
   пользователя задания. Для общих пакетов и кешей проверяйте права
   и совместимость между учётными записями.

# Сборка Beszel со светлой темой

Изменения относятся к интерфейсу сервера Beszel и к панели администратора
PocketBase. Агенты собирают исходные метрики штатным способом. Для каждого
обновления сверяйте применимость патчей с выбранной версией.

| Компонент | Проверяемая версия | Изменения |
|---|---|---|
| [Beszel](https://github.com/henrygd/beszel/tree/v0.21.2) | `v0.21.2` | [Светлая тема](patches/beszel-v0.21.2-light-monitoring.patch), [отсутствующие метрики](patches/beszel-v0.21.2-missing-metrics.patch) |
| [PocketBase](https://ganigeorgiev.com/git/pocketbase/pocketbase) | `v0.42.2` | [Светлая панель администратора](patches/pocketbase-v0.42.2-light-admin.patch) |

## Сборка на Linux x86-64

Из корня приложения на свободном узле с Go, Node, npm, GNU Make и пользовательским
systemd запустите следующий сценарий. Он ограничивает сборку четырьмя CPU,
4 ГиБ памяти и 20 минутами. При отсутствии Bun в системе скачивает исполняемый
файл во временный каталог. Версию PocketBase берёт из зависимостей Beszel.
Путь к сборке хранится в `build_root`. Развёртывание выполняется отдельно.

```bash
export BESZEL_REF=v0.21.2
build_root=$(mktemp -d /tmp/beszel-light.XXXXXX)
cp lab/patches/*.patch "$build_root/"
cat > "$build_root/build.sh" <<'BUILD'
set -Eeuo pipefail
build_root=$BESZEL_BUILD_ROOT
exec > >(head -c 10485760 > "$build_root/build.log") 2>&1
trap 'printf "exit_code=%s\n" "$?" > "$build_root/outcome.txt"' EXIT
export GOMAXPROCS=4 CGO_ENABLED=0 GOTOOLCHAIN=auto
export GOPATH="$build_root/go-path" GOCACHE="$build_root/go-cache"
export GOMODCACHE="$build_root/go-mod-cache"
export npm_config_cache="$build_root/npm-cache"
export BUN_INSTALL_CACHE_DIR="$build_root/bun-cache"
if ! command -v bun >/dev/null; then
  mkdir -p "$build_root/tools"
  curl -fL --max-time 120 -o "$build_root/bun.zip" \
    https://github.com/oven-sh/bun/releases/latest/download/bun-linux-x64-baseline.zip
  unzip -p "$build_root/bun.zip" bun-linux-x64-baseline/bun > "$build_root/tools/bun"
  chmod 755 "$build_root/tools/bun"
  export PATH="$build_root/tools:$PATH"
fi
{ go version; node --version; npm --version; bun --version; } > "$build_root/toolversions.txt"
beszel_ref=${BESZEL_REF:-$(curl -fsSL https://api.github.com/repos/henrygd/beszel/releases/latest |
  python3 -c 'import json,sys; print(json.load(sys.stdin)["tag_name"])')}
git clone --depth 1 --branch "$beszel_ref" https://github.com/henrygd/beszel.git "$build_root/beszel"
pocketbase_ref=$(awk '$1 == "ganigeorgiev.com/pocketbase/pocketbase" { print $2 }' "$build_root/beszel/go.mod")
git clone --depth 1 --branch "$pocketbase_ref" \
  https://ganigeorgiev.com/git/pocketbase/pocketbase "$build_root/pocketbase"
patch -p1 -d "$build_root/beszel" -i "$build_root/beszel-v0.21.2-light-monitoring.patch"
patch -p1 -d "$build_root/beszel" -i "$build_root/beszel-v0.21.2-missing-metrics.patch"
patch -p1 -d "$build_root/pocketbase" -i "$build_root/pocketbase-v0.42.2-light-admin.patch"
git -C "$build_root/beszel" diff --check
git -C "$build_root/pocketbase" diff --check
(cd "$build_root/pocketbase/ui" && npm ci --no-audit --no-fund && npm run build)
(cd "$build_root/beszel/internal/site" && bun install --frozen-lockfile && bun run build)
cd "$build_root/beszel"
go mod edit -replace="ganigeorgiev.com/pocketbase/pocketbase=$build_root/pocketbase"
make build-hub SKIP_WEB=true
git diff --exit-code -- internal/site/bun.lock internal/site/package-lock.json
git -C "$build_root/pocketbase" diff --exit-code -- ui/package-lock.json
git diff --binary > "$build_root/beszel-source.diff"
git -C "$build_root/pocketbase" diff --binary > "$build_root/pocketbase-source.diff"
go version -m build/beszel_linux_amd64 > "$build_root/buildinfo.txt"
file build/beszel_linux_amd64 > "$build_root/linkage.txt"
grep -q 'statically linked' "$build_root/linkage.txt"
build/beszel_linux_amd64 --version
BUILD
systemd-run --user --wait --pipe --collect --unit=beszel-light-build \
  -p MemoryMax=4G -p MemorySwapMax=0 -p CPUQuota=400% -p RuntimeMaxSec=1200 \
  --setenv="BESZEL_BUILD_ROOT=$build_root" --setenv="BESZEL_REF=${BESZEL_REF:-}" /bin/bash "$build_root/build.sh"
```

Проверьте код завершения, журнал `build.log`, версии в `toolversions.txt`,
`buildinfo.txt` и сохранённые различия исходников. `SKIP_WEB=true`
использует уже собранные веб-интерфейсы. Локальная подстановка зависимости
Go включает исправленную панель PocketBase в исполняемый файл.

## Проверка после развёртывания

- Включите тёмную тему ОС и проверьте первый кадр, вход, графики, диалоги,
  журналы, загрузку, ошибки и панель PocketBase `/_/`. Сохранённые в браузере
  настройки темы и смена темы ОС должны оставлять вид светлым и читаемым.
- Дождитесь новых отсчётов, сопоставьте данные для каждого узла с историей.
  Интерфейс показывает числовые CPU, память и диск при `status=up`, заданной
  версии агента и конечных значениях. При паузе или отсутствии данных ожидается
  «—», измеренный ноль сохраняется. По одному числу нельзя установить,
  успешно ли отработал системный датчик.
- Для ресурсов отдельного задания смотрите ClassAd и события HTCondor.
  Beszel показывает состояние узла.

Обычное обновление сервера может заменить исправленную сборку. Перед заменой
повторно проверьте сборку и поведение интерфейса в выбранной версии.

# Установка unskill

Открой пустую папку проекта на macOS с Apple Silicon. Выполни блок из корня этой папки. В комплекте есть Python. Требуются доступ к GitHub и возможность запускать команды.

```sh
project_dir="$PWD"
stage=$(mktemp -d) || exit 1
(
  set -eu
  cd "$stage"
  curl -fL "https://raw.githubusercontent.com/mikegorelikoff/unskill/647ff8b7a75ae1d2c47be8d7fee98465ec633b8f/install.sh" -o install.sh
  curl -fL "https://raw.githubusercontent.com/mikegorelikoff/unskill/647ff8b7a75ae1d2c47be8d7fee98465ec633b8f/skill-sdk-macos-arm64.zip" -o skill-sdk-macos-arm64.zip
  echo "92b7db77c6518019646e26af67ec4c1a25e8c611438e894c7aacdee829fe35d0  install.sh" | shasum -a 256 -c -
  echo "ced2aaaf9f8d7fd3deebaca7db63e1ebf6c99d7ce4f8c9acbaada618d2061823  skill-sdk-macos-arm64.zip" | shasum -a 256 -c -
  /bin/sh install.sh "$project_dir"
)
```

После успешной установки запусти `.skill-sdk/bin/sdk init` из корня проекта. Если результат имеет статус `needs_input`, задай пользователю только возвращённый вопрос. Для имени проекта используй `--name`, для папки артефактов — `--artifacts` (предложи `_outdir_arfiracts`), для каждой разрешённой модели — `--model`. Повторяй init до ready. Проверь результат командой `.skill-sdk/bin/sdk settings`. Если пользователь хочет создать скилл, запусти `.skill-sdk/bin/sdk author guide` и задай первый вопрос о его задаче.

Для защищённых подтверждений человеком нужен отдельно настроенный review-host. Обычная установка готовит локальный SDK.

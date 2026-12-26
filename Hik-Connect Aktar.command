#!/bin/zsh
set -e

script_dir=$(cd -P -- "$(dirname -- "$0")" && pwd)
venv_dir="$script_dir/.hik-connect-venv"
python="$venv_dir/bin/python"

if [[ ! -x "$python" ]]; then
    if ! command -v python3 >/dev/null 2>&1; then
        print -u2 'Python 3 bulunamadı.'
        exit 1
    fi
    python3 -m venv "$venv_dir"
fi

if ! "$python" -c 'from ApplicationServices import AXValueGetValue; import AppKit; import Quartz' >/dev/null 2>&1; then
    "$python" -m pip install 'pyobjc-framework-ApplicationServices>=13.1,<14'
fi

exec "$python" "$script_dir/hik_connect_export.py" "$@"

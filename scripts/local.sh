#!/bin/sh
set -eu

cd "$(dirname "$0")/.."

case "${1:-}" in
    build)
        # Dùng lockfile để bản build khớp các phiên bản đã kiểm thử.
        uv sync --locked
        exec uv build
        ;;
    run|debug)
        if [ ! -f .env.local ]; then
            (umask 077; cp -n .env.local.example .env.local)
        fi
        # Ưu tiên Tesseract trên máy. Nếu thiếu, dùng Tesseract trong container chart-mcp.
        export PATH="$PATH:$PWD/scripts/ocr"
        if [ "$1" = debug ]; then
            # Luôn chạy lại OCR để có thể quan sát mỗi bước khi đặt breakpoint.
            export CHART_LOG_LEVEL=DEBUG
            export CHART_CACHE_ENABLED=false
        fi
        exec uv run --locked --env-file .env.local python -m app.main
        ;;
    *)
        printf 'Cách dùng: %s {build|run|debug}\n' "$0" >&2
        exit 2
        ;;
esac

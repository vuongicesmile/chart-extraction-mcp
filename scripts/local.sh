#!/bin/sh
# Thay đổi — Một lệnh chạy được build, server local và debug với cùng môi trường dự án.
# Đầu vào — build, run hoặc debug. Đầu ra — Gói trong dist/ hoặc server Python chạy MCP.
set -eu

# Dùng đường dẫn của script để cache và .env.local luôn tính từ gốc repo.
cd "$(dirname "$0")/.."

case "${1:-}" in
    build)
        # Dùng lockfile để bản build khớp các phiên bản đã kiểm thử.
        uv sync --locked
        # Tạo wheel và sdist vào dist/ để có gói cài đặt local.
        exec uv build
        ;;
    run|debug)
        # Khởi tạo từ mẫu ở checkout mới, giữ .env.local đã có của người dùng.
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
        # Nạp .env.local thay vì .env của Docker để cổng, cache và OCR dùng đúng profile.
        exec uv run --locked --env-file .env.local python -m app.main
        ;;
    *)
        printf 'Cách dùng: %s {build|run|debug}\n' "$0" >&2
        exit 2
        ;;
esac

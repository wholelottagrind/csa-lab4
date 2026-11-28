#!/bin/sh
set -eu

cd "$(dirname "$0")"
if command -v drawio >/dev/null 2>&1; then
    drawio=drawio
else
    drawio=/Applications/draw.io.app/Contents/MacOS/draw.io
    if [ ! -x "$drawio" ]; then
        echo "Для экспорта нужен draw.io Desktop." >&2
        exit 1
    fi
fi

export_png() {
    "$drawio" --export --format png --scale 1.5 --border 10 --output "$2" "$1"
}

export_png datapath.drawio datapath.png
export_png processor.drawio cu.png

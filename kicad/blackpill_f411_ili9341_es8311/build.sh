#!/usr/bin/env bash
# Полная сборка схемы: генерация -> ERC -> netlist -> PDF/SVG -> сверка.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"
source ../../tools/kicad_env.sh

PROJECT=blackpill_f411_ili9341_es8311
mkdir -p out

echo "== генерация =="
python3 gen.py

echo "== ERC =="
"$KICAD_BIN" sch erc "$PROJECT.kicad_sch" -o out/erc.rpt
tail -2 out/erc.rpt

echo "== netlist / PDF / SVG =="
"$KICAD_BIN" sch export netlist "$PROJECT.kicad_sch" -o "out/$PROJECT.net" >/dev/null
"$KICAD_BIN" sch export pdf "$PROJECT.kicad_sch" -o "out/$PROJECT.pdf" >/dev/null
"$KICAD_BIN" sch export svg "$PROJECT.kicad_sch" -o out >/dev/null
if command -v pdftoppm >/dev/null; then
    pdftoppm -png -r 110 -singlefile "out/$PROJECT.pdf" out/preview
fi

echo "== сверка netlist с распиновкой =="
python3 verify.py

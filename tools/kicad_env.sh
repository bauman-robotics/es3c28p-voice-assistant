#!/usr/bin/env bash
# Окружение KiCad для headless-работы (схемы, DRC, герберы, pcbnew API).
#
# Основной путь: портативная сборка KiCad 9.0.8, уже распакованная на машине
#   /home/ypc/projects/20_Dsh_sandbox__kicad/work/root  (623 МБ, snap не нужен)
# Резерв: snap KiCad 9.0.7 напрямую (в песочнице DSH snap-изоляция не работает,
# поэтому бинарники зовутся из /snap/kicad/current с шимом библиотек).
#
# Использование:
#   source tools/kicad_env.sh
#   kicad_cli sch export pdf my.kicad_sch -o out.pdf
#   kicad_py -c "import pcbnew; print(pcbnew.Version())"
#   freeroute board.dsn -do board.ses

PROJ="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
KICAD_PORTABLE="${KICAD_PORTABLE:-/home/ypc/projects/20_Dsh_sandbox__kicad/work/root}"
FR_JAR="${FR_JAR:-/home/ypc/projects/20_Dsh_sandbox__kicad/work/fr.jar}"

if [ -x "$KICAD_PORTABLE/usr/bin/kicad-cli" ]; then
    # --- портативная сборка (предпочтительно) ---
    export KICAD_ROOT="$KICAD_PORTABLE"
    export LD_LIBRARY_PATH="$KICAD_ROOT/usr/lib/x86_64-linux-gnu${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
    export PYTHONPATH="$KICAD_ROOT/usr/lib/python3/dist-packages${PYTHONPATH:+:$PYTHONPATH}"
    export KICAD9_SYMBOL_DIR="$KICAD_ROOT/usr/share/kicad/symbols"
    export KICAD9_FOOTPRINT_DIR="$KICAD_ROOT/usr/share/kicad/footprints"
    export KICAD9_3DMODEL_DIR="$KICAD_ROOT/usr/share/kicad/3dmodels"
    export KICAD9_TEMPLATE_DIR="$KICAD_ROOT/usr/share/kicad/template"
    export KICAD_BIN="$KICAD_ROOT/usr/bin/kicad-cli"
    KICAD_PYTHON=python3
else
    # --- резерв: snap ---
    K="$KICAD_PORTABLE"; unset K
    KICAD_SNAP="${KICAD_SNAP:-/snap/kicad/current}"
    G=/snap/gnome-46-2404/current; M=/snap/mesa-2404/current
    SHIM="$PROJ/.tmp/kicad_lib"
    if [ ! -d "$SHIM" ]; then
        mkdir -p "$SHIM"
        for d in "$KICAD_SNAP/usr/lib/x86_64-linux-gnu" "$KICAD_SNAP/usr/lib" \
                 "$G/usr/lib/x86_64-linux-gnu" "$G/usr/lib" "$M/usr/lib/x86_64-linux-gnu"; do
            [ -d "$d" ] || continue
            for f in "$d"/*.so*; do
                b=$(basename "$f")
                case "$b" in
                    libc.so*|libc-*.so*|ld-*.so*|ld.so*|libpthread.so*|libdl.so*|librt.so*|libm.so*|libm-*.so*) continue;;
                esac
                ln -sf "$f" "$SHIM/$b"
            done
        done
        ln -sf "$G/usr/lib/x86_64-linux-gnu/libproxy/"*.so* "$SHIM/" 2>/dev/null
    fi
    export LD_LIBRARY_PATH="$SHIM${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
    export PYTHONPATH="$KICAD_SNAP/usr/lib/python3/dist-packages${PYTHONPATH:+:$PYTHONPATH}"
    export KICAD9_SYMBOL_DIR="$KICAD_SNAP/usr/share/kicad/symbols"
    export KICAD9_FOOTPRINT_DIR="$KICAD_SNAP/usr/share/kicad/footprints"
    export KICAD9_3DMODEL_DIR="$KICAD_SNAP/usr/share/kicad/3dmodels"
    export KICAD9_TEMPLATE_DIR="$KICAD_SNAP/usr/share/kicad/template"
    export KICAD_BIN="$KICAD_SNAP/usr/bin/kicad-cli"
    KICAD_PYTHON=/snap/core24/current/usr/bin/python3.12
fi

# Песочница DSH: писать можно только в рабочую папку, а KiCad/Java любят ~/.cache,
# ~/.config, ~/.local/state — уводим их в проект.
export KICAD_HOME="${KICAD_HOME:-$PROJ/.tmp/kicad_home}"
mkdir -p "$KICAD_HOME/.config" "$KICAD_HOME/.cache" "$KICAD_HOME/.local/state" "$KICAD_HOME/.local/share"
export HOME="$KICAD_HOME"
export XDG_CONFIG_HOME="$KICAD_HOME/.config"
export XDG_DATA_HOME="$KICAD_HOME/.local/share"
export XDG_CACHE_HOME="$KICAD_HOME/.cache"
export XDG_STATE_HOME="$KICAD_HOME/.local/state"

# Таблицы библиотек по умолчанию (иначе ERC ругается на неизвестные библиотеки)
_cfg="$XDG_CONFIG_HOME/kicad/9.0"
mkdir -p "$_cfg"
for _t in sym-lib-table fp-lib-table; do
    [ -f "$_cfg/$_t" ] || cp "${KICAD9_TEMPLATE_DIR:-/nonexistent}/$_t" "$_cfg/$_t" 2>/dev/null || true
done
unset _cfg _t

kicad_cli() { "$KICAD_BIN" "$@"; }
kicad_py()  { "$KICAD_PYTHON" "$@"; }

# Автотрассировка: FreeRouting 2.6.0 (Java, headless).
#   freeroute in.dsn -do out.ses -mp 20
freeroute() {
    if [ ! -f "$FR_JAR" ]; then
        echo "freerouting jar не найден: $FR_JAR" >&2
        return 1
    fi
    java -jar "$FR_JAR" "$@"
}

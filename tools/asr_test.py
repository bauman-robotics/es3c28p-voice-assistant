#!/usr/bin/env python3
"""Прогон фраз через распознавание с записью звука — для сравнения моделей.

Что делает:
  1. поднимает ассистента (модель берётся из настроек GUI);
  2. ждёт загрузки модели и НАБОРА audio (иначе первые фразы теряются);
  3. проигрывает фразы с паузами, одновременно пишет звук платы в WAV;
  4. печатает, что распознано, и где лежит запись.

Запуск:
    python tools/asr_test.py                      # стандартный набор
    python tools/asr_test.py --gap 3 --wait 6     # пауза между фразами, прогрев
    python tools/asr_test.py --phrases data/tmp/a.wav data/tmp/b.wav

Файлы фраз — WAV (лучше с 0.4 с тишины в начале: paplay обрезает старт).
"""

import argparse
import json
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

SUP = "http://127.0.0.1:8095"
GUI = "http://127.0.0.1:8077"
PORT = "/dev/ttyACM0"
BAUD = 512000
PROJ = Path(__file__).resolve().parent.parent
TMP = PROJ / "data" / "tmp"
OUT = PROJ / "data" / "video"

# по умолчанию — фразы с 0.4 с тишины в начале (иначе начало срезается)
DEFAULT = ["php1_lead.wav", "php2_lead.wav", "php3b_lead.wav",
           "php4_lead.wav", "php5_lead.wav"]


def post(url: str, body: dict | None = None, timeout: float = 30.0) -> dict:
    r = urllib.request.Request(url, data=json.dumps(body or {}).encode(),
                               headers={"Content-Type": "application/json"},
                               method="POST")
    return json.loads(urllib.request.urlopen(r, timeout=timeout).read().decode())


def get(url: str) -> dict:
    return json.loads(urllib.request.urlopen(url, timeout=20).read().decode())



def wait_alive(gui_get, post_sup, port, baud, timeout=15.0, level_min=50):
    """Ждать, пока в потоке появится звук, а не только блоки.

    После CMD:asr микрофон иногда отдаёт нули (DMA поднялся, данные пустые).
    Тогда подталкиваем приём: micstop -> micrun -> micgain -> micstream 1.
    """
    import time as _t
    t0 = _t.time()
    nudged = 0
    while _t.time() - t0 < timeout:
        st = gui_get("/api/assistant/state")
        if st.get("level", 0) >= level_min:
            print(f"[asr] звук пошёл: level={st.get('level')} за {_t.time()-t0:.1f} с")
            return True
        if nudged < 3 and _t.time() - t0 > 3.0 * (nudged + 1):
            nudged += 1
            post_sup("/api/uart/write", {"port": port, "baud": baud,
                                         "text": "CMD:micstop\nCMD:micrun\n"
                                                 "CMD:micstream 1\n"})
            print(f"[asr] тишина — подталкиваю приём ({nudged}/3)")
        _t.sleep(0.3)
    st = gui_get("/api/assistant/state")
    print(f"[asr] звук так и не пошёл (level={st.get('level')})")
    return False

def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--gap", type=float, default=3.0, help="пауза между фразами, с")
    ap.add_argument("--wait", type=float, default=6.0,
                    help="сколько секунд звука набрать до первой фразы")
    ap.add_argument("--gain", type=int, default=-1,
                    help="усиление платы 0..6; -1 = как выставлено в GUI")
    ap.add_argument("--phrases", nargs="*", default=DEFAULT)
    ap.add_argument("--out", default=str(OUT / "asr_test.wav"))
    ap.add_argument("--model", default="", help="имя модели в data/models")
    ap.add_argument("--cmds", action="store_true",
                    help="выполнять команды платы (по умолчанию только распознавание)")
    args = ap.parse_args()

    files = [Path(f) if Path(f).is_absolute() else TMP / f for f in args.phrases]
    missing = [f.name for f in files if not f.is_file()]
    if missing:
        print(f"[asr] нет файлов: {', '.join(missing)}")
        return 1

    post(GUI + "/api/assistant/stop")
    time.sleep(1.5)
    # record: пишем в data/video/asr_self.wav ровно то, что уходит в Vosk
    settings = {"cmds": bool(args.cmds), "screen": 2, "clipboard": False,
                "record": True}
    if args.gain >= 0:
        settings["gain"] = args.gain
    if args.model:
        settings["model"] = args.model
    post(GUI + "/api/assistant/settings", settings)
    if args.gain >= 0:
        post(SUP + "/api/uart/write", {"port": PORT, "baud": BAUD,
                                       "text": f"CMD:micgain {args.gain}\n"})
    post(SUP + "/api/uart/write", {"port": PORT, "baud": BAUD, "text": "CMD:asr\n"})

    t0 = time.time()
    st = {}
    while time.time() - t0 < 90:
        time.sleep(1.0)
        st = get(GUI + "/api/assistant/state")
        if st.get("running") and not st.get("loading") \
                and st.get("seconds", 0) >= args.wait:
            break
    print(f"[asr] модель: {st.get('model')}, звука {st.get('seconds', 0):.1f} с "
          f"(ждали {time.time() - t0:.1f} с)")
    wait_alive(lambda path: get(GUI + path), post, PORT, BAUD)

    total = len(files) * (2.0 + args.gap) + 10
    rec = subprocess.Popen([sys.executable, str(PROJ / "tools" / "mic_record.py"),
                            "--seconds", str(total), "--out", args.out,
                            "--gain", str(args.gain)],
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    time.sleep(1.0)
    # разогрев вывода: PipeWire усыпляет sink, и первый paplay «съедает»
    # начало фразы — проверено: без этого терялась первая фраза
    subprocess.run(["paplay", "--volume=65536", str(TMP / "silence.wav")],
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15)
    time.sleep(0.5)
    for f in files:
        subprocess.run(["paplay", "--volume=65536", str(f)],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30)
        print(f"  ▶ {f.name}")
        time.sleep(args.gap)
    out, _ = rec.communicate(timeout=90)
    print((out or "").strip()[-140:])

    time.sleep(3)
    st = get(GUI + "/api/assistant/state")
    print(f"\n[asr] распознано фраз: {len(st.get('phrases', []))}")
    for p in st.get("phrases", [])[-10:]:
        print(f"   [{p['t']}] {p['text']}" + (f"  →  {p['cmd']}" if p.get("cmd") else ""))
    print(f"[asr] запись: {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

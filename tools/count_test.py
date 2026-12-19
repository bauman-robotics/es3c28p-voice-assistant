#!/usr/bin/env python3
"""Тест «счёт от 1 до N сразу после старта распознавания».

Показывает, какие числа распознались: если первые теряются, значит теряется
начало потока (а не середина/конец).

Запуск: python tools/count_test.py [--n 15] [--gap 1.2] [--wait 0]
"""
import argparse, json, subprocess, sys, time, urllib.request
from pathlib import Path

SUP="http://127.0.0.1:8095"; GUI="http://127.0.0.1:8077"; PORT="/dev/ttyACM0"; BAUD=512000
PROJ=Path(__file__).resolve().parent.parent; TMP=PROJ/"data"/"tmp"

def post(url,b=None,t=30):
    r=urllib.request.Request(url,data=json.dumps(b or {}).encode(),
                             headers={"Content-Type":"application/json"},method="POST")
    return json.loads(urllib.request.urlopen(r,timeout=t).read().decode())
def get(url): return json.loads(urllib.request.urlopen(url,timeout=20).read().decode())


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

ap=argparse.ArgumentParser()
ap.add_argument("--n", type=int, default=15)
ap.add_argument("--gap", type=float, default=1.2)
ap.add_argument("--wait", type=float, default=0.0, help="пауза перед первым числом")
ap.add_argument("--model", default="vosk-model-small-ru-0.22")
ap.add_argument("--gain", type=int, default=-1,
                help="усиление платы 0..6; -1 = как выставлено в GUI")
a=ap.parse_args()

# гарантируем чистый старт: остановить, дождаться обнуления, убрать старую запись
post(GUI+"/api/assistant/stop"); time.sleep(1.0)
for _ in range(20):
    _st=get(GUI+"/api/assistant/state")
    if not _st.get("running") and not _st.get("seconds"): break
    time.sleep(0.3)
(PROJ/"data"/"video"/"asr_self.wav").unlink(missing_ok=True)
_settings={"cmds":False,"screen":2,"clipboard":False,"model":a.model,"record":True}
if a.gain >= 0: _settings["gain"]=a.gain
post(GUI+"/api/assistant/settings", _settings)
if a.gain >= 0:
    post(SUP+"/api/uart/write",{"port":PORT,"baud":BAUD,"text":f"CMD:micgain {a.gain}\n"})
post(SUP+"/api/uart/write",{"port":PORT,"baud":BAUD,"text":"CMD:asr\n"})
t0=time.time()
# ждём именно готовности: модель загружена И с платы идёт звук
while time.time()-t0 < 60:
    st=get(GUI+"/api/assistant/state")
    if st.get("ready"): break
    time.sleep(0.2)
wait_alive(lambda path: get(GUI + path), post, PORT, BAUD)
print(f"готов к распознаванию за {time.time()-t0:.1f} с "
      f"(модель {st.get('model')}, звука {st.get('seconds',0):.1f} с, "
      f"блоков {st.get('blocks')})")
if a.wait: time.sleep(a.wait)
# разогрев вывода: PipeWire усыпляет sink, и первые paplay «съедают» начало
subprocess.run(["paplay", "--volume=65536", str(TMP / "silence.wav")],
               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15)
time.sleep(0.5)
for i in range(1, a.n+1):
    f=TMP/f"n{i}.wav"
    subprocess.run(["paplay","--volume=65536",str(f)],
                   stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=30)
    try:
        _st = get(GUI+"/api/assistant/state")
        print(f"  ▶ {i}   (звука {_st.get('seconds',0):5.1f} с, блоков {_st.get('blocks',0)})")
    except Exception:
        print(f"  ▶ {i}")
    time.sleep(a.gap)
time.sleep(4)
phr=[p["text"] for p in get(GUI+"/api/assistant/state").get("phrases",[])]
print(f"\nраспознано {len(phr)} фраз: {' | '.join(phr)}")

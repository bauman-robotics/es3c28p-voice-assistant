"""Ассистент: поток с микрофона платы → распознавание Vosk → текст в GUI.

Работает внутри веб-интерфейса: отдельная задача asyncio тянет поток
(`CMD:micstream`) через супервизор, приводит частоту к 16 кГц и отдаёт блоки
в Vosk. Наружу отдаёт состояние: распознанные фразы, недописанная фраза,
уровень, счётчики.

Ресурсы (замерено 2026-12-02): поток ~84 КБ/с по USB CDC, модель
vosk-model-small-ru-0.22 — 88 МБ на диске, распознавание в 4–5 раз быстрее
реального времени на одном ядре.
"""

import asyncio
import json
import os
import re
import subprocess
import queue
import threading
import time
from pathlib import Path
from datetime import datetime

import numpy as np
import httpx

BOARD_RATE = 16740          # измеренная частота I2S на плате (WS)
VOSK_RATE = 16000           # что ждёт модель
LINE_RE = re.compile(r"^M((?:[0-9A-Fa-f]{4})+)$")

PROJ = Path(__file__).resolve().parent.parent
DEFAULT_MODEL = PROJ / "data" / "models" / "vosk-model-small-ru-0.22"
OPS_ASR_URL = os.environ.get("OPS_ASR_URL", "http://192.168.31.53:18080").rstrip("/")

# Команды платы для голосового ввода в чат: (фраза для грамматики, команда).
# Грамматика Vosk резко повышает точность: модель выбирает только из этого
# списка, а не из всего русского языка.
VOICE_CHAT = [
    (("меню",),                          "CMD:menu"),
    (("часы",),                          "CMD:clock"),
    (("куб",),                           "CMD:cube"),
    (("клавиатура",),                    "CMD:keyboard"),
    (("калибровка", "калибровка тача"),  "CMD:calib"),
    (("визуализация звука", "визуализация", "звук"), "CMD:audio"),
    (("ассистент",),                     "CMD:asr"),
    (("картинка",),                      "CMD:img"),
    (("цвета",),                         "CMD:colors"),
    (("микрофон", "включи микрофон"),     "CMD:micrun"),
    (("тишина", "выключи микрофон"),      "CMD:micstop"),
    (("остановись", "стоп"),             "CMD:menu"),
    (("открыть окно", "открой окно"),    "CMD:text"),
    (("закрыть окно", "закрой окно"),    "CMD:menu"),
    (("звук тише",),                     "CMD:micgain 4"),
    (("звук громче",),                   "CMD:micgain 6"),
]

# Голосовые команды → команды платы. Сравнение по вхождению слова, потому что
# Vosk может вернуть «открой часы», «включи часы» и т.п.
VOICE_CMDS = [
    (("открыть окно", "открой окно", "окно"), "CMD:text"),
    (("закрыть окно", "закрой окно"),         "CMD:menu"),
    (("звук тише", "тише"),                   "CMD:micgain 4"),
    (("звук громче", "громче"),               "CMD:micgain 6"),
    (("часы", "время", "часов"),              "CMD:clock"),
    (("аудио", "звук", "микрофон", "осцилл"), "CMD:audio"),
    (("меню", "выбор режима", "домой"),       "CMD:menu"),
    (("куб", "кубик"),                        "CMD:cube"),
    (("клавиатура", "клавиши"),               "CMD:keyboard"),
    (("демо", "демонстрация"),                "CMD:demo"),
    (("картинка", "изображение"),             "CMD:img"),
    (("стоп", "остановись", "выход"),         "CMD:menu"),
]


def resample(x: np.ndarray, src: int, dst: int) -> np.ndarray:
    """Линейная интерполяция 16 740 → 16 000 Гц."""
    if src == dst or len(x) == 0:
        return x
    n_out = int(round(len(x) * dst / src))
    xi = np.arange(n_out) * (src / dst)
    i0 = np.floor(xi).astype(np.int64)
    i1 = np.minimum(i0 + 1, len(x) - 1)
    frac = xi - i0
    return (x[i0] * (1.0 - frac) + x[i1] * frac).astype(np.int16)


def match_command(text: str):
    """Вернуть (слово, команда) или (None, None)."""
    low = text.lower()
    # «1 стоп», «один старт» и всё, где есть слово «реле», — не команда
    # меню платы. Это либо реле (до этого слоя), либо свободная речь в LLM.
    if re.search(r"\bреле\b", low):
        return None, None
    if (re.search(r"\b(?:стоп|старт)\b", low) and
            re.search(r"\b(?:один|первый|два|второй|три|третий|четыре|четвертый|1|2|3|4)\b", low)):
        return None, None
    for words, cmd in VOICE_CMDS:
        for w in words:
            if w in low:
                return w, cmd
    return None, None


# ---------------------------------------------------------------------------
# Локальные команды USB-реле. Это отдельный, строгий слой перед LLM:
# «реле один старт» никогда не уходит в модель, а сразу идёт в супервизор.
# ---------------------------------------------------------------------------
_RELAY_NOUN = r"(?:реле|канал|контакт)"
_RELAY_START = ("старт", "старта", "стар", "стартовать", "запуск", "запусти",
                "включи", "включить", "включено", "включай", "вкл", "замкни")
_RELAY_STOP = ("стоп", "стопа", "стол", "сто", "останови", "выключи",
               "выключить", "выключено", "выключай", "выкл", "разомкни")
_RELAY_NUM = {
    "один": 1, "первый": 1, "первое": 1, "1": 1,
    "два": 2, "второй": 2, "второе": 2, "2": 2,
    "три": 3, "третий": 3, "третье": 3, "3": 3,
    "четыре": 4, "четвертый": 4, "четвертое": 4, "4": 4,
}


def _norm_voice(text: str) -> str:
    s = str(text or "").lower().replace("ё", "е")
    s = re.sub(r"[^а-яa-z0-9]+", " ", s).strip()
    s = re.sub(r"^(?:пожалуйста|ассистент)\s+", "", s)
    return s


_RELAY_PREFIX_ALIASES = (
    # Наблюдаемые ошибки Vosk/ops на «реле старт/стоп один-четыре».
    ("включи и", "включи реле"),
    ("как короли", "реле"),
    ("а где", "реле"),
    ("многим старк", "реле один старт"),
    ("реле стоит один", "реле стоп один"),
    ("при старта", "реле три старт"),
    ("бороде", "реле"),
    ("параллель", "реле"),
    ("ролей", "реле"),
    ("роли", "реле"),
    ("рыли", "реле"),
    ("религии", "реле"),
    ("леди", "реле"),
    ("радио", "реле"),
    ("рулет", "реле"),
    ("причалили", "реле"),
    ("чтения", "четыре"),
    ("дина", "два"),
    ("орви", "реле"),
    ("руле", "реле"),
    ("короли", "реле"),
    ("ноги", "реле"),
    ("прилетели", "реле три"),
    ("одиннадцатого", "один старт"),
    ("четыреста", "четыре старт"),
    ("ли одиннадцатая", "реле один старт"),
    ("или триста", "реле три старт"),
    ("где", "реле"),
    ("лет", "реле"),
    ("ли", "реле"),
    ("вест мертвы", "реле старт"),
    ("вест мертвый", "реле старт"),
    ("вест мертвые", "реле старт"),
    ("ключ в", "реле"),
    ("ключ", "реле"),
    ("в роли", "реле"),
    ("в роле", "реле"),
    ("рестарт", "реле старт"),
    ("рэле", "реле"),
    ("релле", "реле"),
    ("рели", "реле"),
    ("лестер", "реле старт"),
    ("леста", "реле старт"),
    ("или", "реле"),
)


def _apply_relay_aliases(s: str) -> str:
    for src, dst in _RELAY_PREFIX_ALIASES:
        s = re.sub(r"(?<!\w)" + re.escape(src) + r"(?!\w)", dst, s)
    s = re.sub(r"реле\s+старта(?=\s|$)", "реле старт", s)
    return s


def _fold_relay_action_prefix(s: str) -> str:
    """Привести естественные формы к «реле N старт/стоп».

    «включи реле один», «выключи реле два», «реле включи три» → канон.
    Возвращаемся к канону до разбиения на несколько команд.
    """
    starts = sorted(_RELAY_START, key=len, reverse=True)
    stops = sorted(_RELAY_STOP, key=len, reverse=True)
    acts = "|".join(re.escape(x) for x in starts + stops)
    nums = "|".join(re.escape(x) for x in _RELAY_NUM)
    target = rf"(?:номер\s+)?(?:{nums}|все|всех)"
    # Не трогаем фразу, где после номера уже стоит действие:
    # «включи реле один старт» иначе получило бы два «старт».
    def state_of(act: str) -> str:
        return "старт" if act in _RELAY_START else "стоп"

    def repl_action_first(m):
        act, n = m.group(1), m.group(2)
        return f"реле {n} {state_of(act)}"

    s = re.sub(
        rf"(?<!\w)({acts})\s+реле\s+({target})(?!\w)"
        rf"(?!\s+(?:{acts})\b)",
        repl_action_first, s)
    s = re.sub(
        rf"(?<!\w)реле\s+({acts})\s+({target})(?!\w)"
        rf"(?!\s+(?:{acts})\b)",
        repl_action_first, s)
    s = re.sub(
        rf"(?<!\w)({acts})\s+(все|всех)\s+реле\b",
        lambda m: f"реле {m.group(2)} {state_of(m.group(1))}", s)
    # Короткая форма без слова «реле»: только если это вся фраза
    # («включи два», «выключи один»), чтобы не трогать свободную речь.
    m = re.fullmatch(rf"(?:пожалуйста\s+)?({acts})\s+({target})", s)
    if m:
        return f"реле {m.group(2)} {state_of(m.group(1))}"
    return s


def _match_relay_segment(s: str):
    """Разобрать один сегмент, начинающийся с «реле»."""
    if not re.match(r"^реле(?:\s|$)", s):
        return None
    s = s[4:].strip()
    num = r"(один|первый|первое|1|два|второй|второе|2|три|третий|третье|3|четыре|четвертый|четвертое|4)"
    allnum = r"(все|всех)"
    act = r"(старт|запусти|включи|включить|вкл|замкни|стоп|останови|выключи|выключить|разомкни)"
    # «реле один» без глагола — короткая команда включения (частый обрывок
    # после ASR: «реле один старт» → «реле один»).
    m = re.fullmatch(rf"(?:номер\s+)?{num}", s)
    if m:
        ch = _RELAY_NUM.get(re.search(rf"{num}$", s).group(1))
        if ch:
            return f"RELAY:{ch}:1"
    m = re.fullmatch(rf"{allnum}", s)
    if m:
        return "RELAY:0:1"
    patterns = [
        (rf"^(?:номер\s+)?{num}\s+{act}$", False),
        (rf"^{allnum}\s+{act}$", False),
        (rf"^{act}(?:\s+номер)?\s+{num}$", True),
        (rf"^{act}\s+{allnum}$", True),
    ]
    for pat, act_first in patterns:
        m = re.match(pat, s)
        if not m or len(m.groups()) != 2:
            continue
        if act_first:
            a, n = m.groups()
        else:
            n, a = m.groups()
        if a in _RELAY_START:
            state = 1
        elif a in _RELAY_STOP:
            state = 0
        else:
            continue
        if n in ("все", "всех"):
            channel = 0
        else:
            channel = _RELAY_NUM.get(n)
            if not channel:
                continue
        return f"RELAY:{channel}:{state}"
    # Гибкий вариант в духе BPI: лишние слова между «реле», действием и
    # номером. Сначала проверяются строгие шаблоны выше.
    words = s.split()
    channel = None
    state = None
    for w in words:
        if w in ("все", "всех"):
            channel = 0
        elif w in _RELAY_NUM:
            channel = _RELAY_NUM[w]
        if w in _RELAY_START:
            state = 1
        elif w in _RELAY_STOP:
            state = 0
    if channel is not None and state is not None:
        return f"RELAY:{channel}:{state}"
    return None


def match_relay_commands(text: str) -> list[str]:
    """Все реле-команды в одной распознанной фразе."""
    s = _fold_relay_action_prefix(_apply_relay_aliases(_norm_voice(text)))
    out: list[str] = []
    # Несколько команд в одной фразе: «реле один старт реле два старт».
    for part in re.split(r"(?=\bреле(?:\s|$))", s):
        marker = _match_relay_segment(part.strip())
        if marker:
            out.append(marker)
    return out


def match_relay_command(text: str):
    """Первый маркер реле-команды (совместимость)."""
    cmds = match_relay_commands(text)
    return cmds[0] if cmds else None


def looks_like_relay_command(text: str) -> bool:
    """Реле-фраза с действием, но не по шаблону — тоже не отдавать в LLM."""
    s = _fold_relay_action_prefix(_apply_relay_aliases(_norm_voice(text)))
    return bool(re.search(r"\bреле\b", s) and
                re.search(r"\b(?:старт|стоп|включ|выключ|вкл|выкл|замкни|разомкни|запусти)\b", s))


COMMAND_MODE_TIMEOUT = 5.0
_MIC_MARK_PREFIX = "\x01MICMARK:"
_COMMAND_KEYWORD_RE = re.compile(r"\bкоманд(?:а|ы|е|у|ой)?\b")


def is_command_keyword(text: str) -> bool:
    """Ключевое слово перехода в поток команд."""
    return bool(_COMMAND_KEYWORD_RE.search(_norm_voice(text)))


def command_grammar_phrases() -> list[str]:
    """Ограниченный словарь для второго (командного) потока Vosk."""
    out: list[str] = []
    seen: set[str] = set()

    def add(x: str) -> None:

        x = x.strip()
        if x and x not in seen:
            seen.add(x)
            out.append(x)

    for ch in ("один", "два", "три", "четыре"):
        for act in ("старт", "стоп"):
            add(f"реле {ch} {act}")
        add(f"реле {ch}")
        add(f"включи реле {ch}")
        add(f"выключи реле {ch}")
        add(f"включи {ch}")
        add(f"выключи {ch}")
    for x in ("реле все старт", "реле все стоп", "реле все",
              "включи все реле", "выключи все реле"):
        add(x)
    for words, _cmd in VOICE_CMDS:
        for w in words:
            add(w)
    add("команда")
    return out


class Assistant:
    """Состояние и задача распознавания. Один экземпляр на процесс."""

    def __init__(self, sup, port: str, baud: int, model_path: Path = DEFAULT_MODEL):
        self._sup = sup                 # async функция (method, path, body)
        self._port = port
        self._baud = baud
        self._port_changed = False
        # Частота потока платы: INMP441/ESP отдают 16740, ES8311 — 16000.
        # Уточняется из CMD:info при старте (см. _start_locked).
        self.board_rate = BOARD_RATE
        # состояние ФВЧ (постоянная составляющая входа)
        self._dc_x1 = 0.0
        self._dc_y1 = 0.0
        self._wav = None                 # запись того, что идёт в Vosk
        self.record_path = ""
        # Циклический буфер последних N секунд ровно того PCM, который
        # уходит в распознаватель (16 кГц mono s16). Для отладки ASR.
        self.record_ring_sec = 120.0
        self._ring = bytearray()
        self._ring_lock = threading.Lock()
        self._ring_started_at = 0.0
        self._ring_written = 0
        self._ring_recording = True
        # Распознанные фразы, привязанные к аудио-часу кольца. В list лежат
        # start/end в секундах от начала текущего аудио-сегмента (после
        # последнего _ring_clear); при обрезании кольца старые записи удаляются.
        self._ring_phrases = []
        self._partial_start_audio = None
        self.paused = False              # пауза: поток идёт, в Vosk не отдаём
        self._prestarted = False         # поток включён до загрузки модели
        self._ready_logged = False       # отметка «готов» в лог (один раз)
        self.started_at = 0.0            # когда запустили (для сторожа [ASR] on)
        self._silent_since = 0.0         # с какого момента в потоке тишина
        self._dma_ht = -1                # последний HT из CMD:micseq
        self._dma_same = 0               # сколько раз HT не менялся
        self._dma_check = 0.0            # когда последний раз спрашивали micseq
        self._recover_left = 3           # сколько раз пробовать перезапуск приёма
        # Усиление перед Vosk по умолчанию ВЫКЛЮЧЕНО: уровень задаёт плата
        # (CMD:micgain). Включать осмысленно, если с платы приходит тихо —
        # тогда 4 (x4) заметно помогает на коротких словах.
        self.vosk_gain = 1
        # Как в BPI: очередь звука и выделенный поток распознавания.
        # Блоки кладёт asyncio-цикл (_run), забирает один рабочий поток —
        # без переключений пула потоков и с предсказуемой задержкой.
        self._audio_q: "queue.Queue" = queue.Queue(maxsize=50)
        self._worker = None
        self._shutdown = threading.Event()
        # Второй, командный поток: локальный Vosk с грамматикой команд.
        # Он работает параллельно основному (локальному или ops); активный
        # выбирает, чьи результаты применяются.
        self._cmd_q: "queue.Queue" = queue.Queue(maxsize=50)
        self._cmd_worker = None
        self._cmd_shutdown = threading.Event()
        self._cmd_rec = None
        self._cmd_lock = threading.Lock()
        self._phrase_lock = threading.Lock()
        # Прогрев не нужен: поток включается ДО загрузки модели и успевает
        # устояться, пока она грузится (проверено: прогрев съедал первые числа).
        self._warmup_blocks = 0
        self._warmup_left = self._warmup_blocks
        self._model_path = Path(model_path)
        self.model_name = Path(model_path).name

        self._task = None
        self._model = None
        self._rec = None
        # Vosk — C-библиотека. Если освободить распознаватель, пока рабочий
        # поток ещё в нём, процесс падает без трассировки. Поэтому старые
        # распознаватели не выбрасываем (их немного) и зовём C только под замком.
        self._retired = []
        self._lock = threading.Lock()

        self.running = False
        self.paused = False
        self.loading = False
        self.error = ""
        self.partial = ""
        self.phrases = []               # [{"text":..., "t":..., "cmd":...}]
        self.level = 0                  # rms последнего блока
        self.cmd_partial = ""
        self.cmd_level = 0
        self.cmd_blocks = 0
        self.cmd_dropped = 0
        self.cmd_last_text = ""
        self.active_stream = "main"     # main | command
        self._cmd_last_activity = 0.0
        self._cmd_mode_deadline = 0.0
        self._cmd_mode_changed_at = 0.0
        # Строка-индикатор на дисплее платы: отправляется, когда микрофон
        # снова включён (старт и после TTS/озвучки). Настраивается в
        # data/asr_settings*.json ключом mic_on_marker; пустая строка — выкл.
        self.mic_on_marker = "."
        # Копия строк, отправленных в текстовое окно платы: нужна, чтобы
        # «стереть» строку-приглашение микрофона очисткой/перерисовкой ASR.
        self._display_lines: list[str] = []
        self._mic_marker_pending = False
        self.redraw_until = 0.0
        # ESP32 firmware умеет CMD:micmark (строку-приглашение удаляет сама
        # плата). Для старой STM32-прошивки остаётся перерисовка через CMD:asr.
        self.native_micmarker = False
        self.seconds = 0.0              # сколько звука обработано
        self.blocks = 0
        self.rearms = 0
        self.dropped = 0                # блоков потеряно (не успели забрать)
        self.gain = 5
        self.cmds_on = False     # команды платы по умолчанию выключены
        self.grammar = None       # список фраз для грамматики Vosk
        self.voice_cmds = []      # распознанные команды для ввода в чат
        self.voice_chat = False   # режим грамматики (команды в чат)
        self.phrases_grammar: list[str] = []   # готовый список фраз для грамматики
        self.clipboard = False    # копировать распознанное в буфер обмена
        self.clip_ok = 0          # сколько раз удалось скопировать
        self._outbox = []        # что отправить плате (из _feed нельзя звать asyncio)
        self.screen = 2          # 0 — не трогать, 1 — визуализация, 2 — текст
        self.asr_backend = "local"   # local | ops
        # Голосовой LLM-режим: локальные команды — локально, свободная речь — в LLM.
        self.llm_mode = False
        self.tts_engine = "piper"     # piper | yandex
        self.llm_chat = None          # async callback(text) -> {"reply": ...}
        self.speak = None             # async callback(text, engine) -> dict
        self.speak_phrase = None      # async callback(phrase_id, assistant) — сохранённый WAV
        self._relay_confirm_task = None
        self.llm_busy = False
        self.llm_status = ""
        self.llm_reply = ""
        self.llm_error = ""
        self.llm_started_at = 0.0
        self.llm_answered_at = 0.0
        self.llm_tts_started_at = 0.0
        self.llm_tts_audio_started_at = 0.0
        self.llm_tts_ended_at = 0.0
        self.llm_finished_at = 0.0
        self._llm_queue = None
        self._llm_task = None
        self._loop = None
        self.remote_url = OPS_ASR_URL
        self._remote_sid = None
        self._remote_client = None
        self._remote_reset = False
        self._start_lock = asyncio.Lock()

    # ------------------------------------------------------------------
    def state(self) -> dict:
        return {
            "running": self.running,
            "loading": self.loading,
            "error": self.error,
            "partial": self.partial,
            "phrases": self.phrases[-40:],
            "level": int(self.level),
            "cmd_partial": self.cmd_partial,
            "cmd_level": int(self.cmd_level),
            "cmd_blocks": self.cmd_blocks,
            "cmd_dropped": self.cmd_dropped,
            "cmd_last_text": self.cmd_last_text,
            "active_stream": self.active_stream,
            "command_mode": self.active_stream == "command",
            "command_mode_timeout": COMMAND_MODE_TIMEOUT,
            "command_mode_remaining": round(max(
                0.0, self._cmd_mode_deadline - time.time()), 1)
                if self.active_stream == "command" else 0.0,
            "mic_on_marker": self.mic_on_marker,
            "native_micmarker": self.native_micmarker,
            "streams": {
                "main": {
                    "label": "Основной", "active": self.active_stream == "main",
                    "level": int(self.level), "blocks": self.blocks,
                    "partial": self.partial, "source": self.asr_backend,
                },
                "command": {
                    "label": "Команды", "active": self.active_stream == "command",
                    "level": int(self.cmd_level), "blocks": self.cmd_blocks,
                    "partial": self.cmd_partial, "last": self.cmd_last_text,
                },
            },
            "seconds": round(self.seconds, 2),
            "blocks": self.blocks,
            "rearms": self.rearms,
            "paused": self.paused,
            "worker": bool(self._worker is not None and self._worker.is_alive()),
            "cmd_worker": bool(self._cmd_worker is not None and self._cmd_worker.is_alive()),
            # «готов» = модель загружена и с платы уже идут блоки: только с
            # этого момента распознавание реально слышит (а не «загрузилось»)
            "ready": bool(self.running and not self.loading
                          and self.blocks >= 3),
            "dropped": self.dropped,
            "gain": self.gain,
            "cmds_on": self.cmds_on,
            "grammar": bool(self.grammar),
            "clipboard": self.clipboard,
            "clip_ok": self.clip_ok,
            "voice_cmds": self.voice_cmds[-20:],
            "screen": self.screen,
            "rate": self.board_rate,
            "model": self._model_path.name,   # что реально загружено
            "asr_backend": self.asr_backend,
            "llm_mode": self.llm_mode,
            "tts_engine": self.tts_engine,
            "llm_busy": self.llm_busy,
            "llm_task": bool(self._llm_task is not None and not self._llm_task.done()),
            "llm_queue": (self._llm_queue.qsize() if self._llm_queue is not None else -1),
            "llm_status": self.llm_status,
            "llm_reply": self.llm_reply,
            "llm_error": self.llm_error,
            "llm_started_at": self.llm_started_at,
            "llm_answered_at": self.llm_answered_at,
            "llm_tts_started_at": self.llm_tts_started_at,
            "llm_tts_audio_started_at": self.llm_tts_audio_started_at,
            "llm_tts_ended_at": self.llm_tts_ended_at,
            "llm_finished_at": self.llm_finished_at,
            "ops_asr_url": self.remote_url,
            **self.ring_state(),
        }

    # ------------------------------------------------------------------
    def _load_model(self):
        """Грузим модель один раз (4–5 с) — в отдельном потоке."""
        if self._model is not None:
            return
        import vosk
        vosk.SetLogLevel(-1)
        self._model = vosk.Model(str(self._model_path))

    async def set_model(self, name: str) -> dict:
        """Выбрать модель. Если она отличается от загруженной — сбросить.

        Vosk не умеет менять модель на ходу: старую держим в _retired, пока
        рабочий поток в неё не зайдёт (иначе падение без трассировки).
        """
        path = PROJ / "data" / "models" / name
        if not path.is_dir():
            return {"ok": False, "detail": f"нет модели {name}"}
        self.model_name = name
        if str(path) != str(self._model_path):
            self._model_path = path
            if self._model is not None:
                self._retired.append(self._model)
                self._model = None
        return {"ok": True, "model": name}

    def pause(self) -> dict:
        """Пауза распознавания: поток с платы идёт, но в Vosk не отдаётся."""
        self.paused = True
        self.partial = ""
        return {"ok": True, "paused": True}

    def resume(self) -> dict:
        """Снять с паузы. Прогрев включается заново: после паузы декодеру
        нужен чистый старт, иначе теряются первые слова (проверено)."""
        self.paused = False
        self._warmup_left = self._warmup_blocks
        self.active_stream = "main"
        self.cmd_partial = ""
        if self.asr_backend == "ops":
            self._remote_reset = True
        else:
            # новый распознаватель: старый контекст (обрывки фраз) не мешает
            try:
                import vosk
                if self._model is not None:
                    if self._rec is not None:
                        self._retired.append(self._rec)
                    self._rec = vosk.KaldiRecognizer(self._model, VOSK_RATE)
                    self._rec.SetWords(True)      # как в BPI: тайминги слов
                    self._start_worker()          # выделенный поток (как в BPI)
            except Exception:                               # noqa: BLE001
                pass
        # Командный recognizer тоже начинаем с чистого контекста.
        try:
            import vosk
            if self._model is not None:
                if self._cmd_rec is not None:
                    self._retired.append(self._cmd_rec)
                self._cmd_rec = vosk.KaldiRecognizer(
                    self._model, VOSK_RATE,
                    json.dumps(command_grammar_phrases(), ensure_ascii=False))
                self._cmd_rec.SetWords(True)
        except Exception:                                   # noqa: BLE001
            pass
        self._cmd_last_activity = time.time()
        self._cmd_mode_deadline = 0.0
        if self.running:
            self._queue_mic_marker()
        return {"ok": True, "paused": False}

    async def rearm_mic(self) -> None:
        """После TTS/приветствия заново поднять приём и вернуть точку."""
        if not self.running:
            return
        try:
            await self._sup("POST", "/api/uart/write",
                            {"port": self._port, "baud": self._baud,
                             "text": "CMD:micstop\n"
                                     "CMD:micrun\n"
                                     f"CMD:micgain {self.gain}\n"
                                     "CMD:micstream 1\n"},
                            timeout=20)
        except Exception:                       # noqa: BLE001
            pass
        # Маркер после TTS часто уже был в очереди и поэтому не пере-
        # отправлялся (см. _drain_outbox/_mic_marker_pending). Сбрасываем
        # флаг и заново просим точку у платы.
        self._mic_marker_pending = False
        self._queue_mic_marker()

    async def start(self, gain=None, cmds=None, screen=None,
                    voice_chat=None, clipboard=None, phrases=None,
                    model=None, record=None, asr_backend=None,
                    llm_mode=None, tts_engine=None) -> dict:
        """Запуск под замком: сторож экрана и кнопка GUI могут стартовать
        одновременно, и два Vosk/две ops-сессии мешали друг другу."""
        async with self._start_lock:
            return await self._start_locked(
                gain=gain, cmds=cmds, screen=screen, voice_chat=voice_chat,
                clipboard=clipboard, phrases=phrases, model=model,
                record=record, asr_backend=asr_backend,
                llm_mode=llm_mode, tts_engine=tts_engine)

    async def _start_locked(self, gain=None, cmds=None, screen=None,
                            voice_chat=None, clipboard=None, phrases=None,
                            model=None, record=None, asr_backend=None,
                            llm_mode=None, tts_engine=None) -> dict:
        if self.running:
            return {"ok": True, "detail": "уже работает"}
        if gain is not None:
            self.gain = max(0, min(int(gain), 6))
        if cmds is not None:
            self.cmds_on = bool(cmds)
        if screen is not None:
            self.screen = int(screen)
        if voice_chat is not None:
            self.voice_chat = bool(voice_chat)
        if model:
            await self.set_model(model)
        if record is not None:
            self.record_path = str(record) if record else ""
        if phrases is not None:
            # грамматика из готового списка фраз: для демо — чтобы Vosk выбирал
            # только эти фразы и не выдавал «растраты» вместо «раз два три»
            self.phrases_grammar = [str(p) for p in phrases if str(p).strip()]
        if clipboard is not None:
            self.clipboard = bool(clipboard)
        if asr_backend is not None:
            if str(asr_backend) not in ("local", "ops"):
                return {"ok": False, "detail": "ASR: local или ops"}
            self.asr_backend = str(asr_backend)
        if llm_mode is not None:
            self.llm_mode = bool(llm_mode)
        if tts_engine is not None:
            if str(tts_engine) not in ("piper", "yandex", "silero"):
                return {"ok": False, "detail": "TTS: piper, yandex или silero"}
            self.tts_engine = str(tts_engine)
        self.grammar = None
        self.voice_cmds = []
        if self.phrases_grammar:
            self.grammar = ["[unk]", *self.phrases_grammar]
        elif self.voice_chat:
            phrases = ["[unk]"]
            for words, _cmd in VOICE_CHAT:
                phrases.extend(words)
            self.grammar = phrases
        self.error = ""
        self.partial = ""
        self.phrases = []
        self.level = 0
        self.cmd_partial = ""
        self.cmd_level = 0
        self.cmd_blocks = 0
        self.cmd_dropped = 0
        self.cmd_last_text = ""
        self.active_stream = "main"
        self._cmd_last_activity = time.time()
        self._cmd_mode_deadline = 0.0
        self.seconds = 0.0
        self.blocks = 0
        self.rearms = 0
        self.dropped = 0
        self._ring_clear()

        # Уточняем частоту потока у платы (CMD:info). После прошивки/сброса
        # плата иногда отвечает не с первого раза, поэтому несколько попыток.
        # Старые прошивки без поля rate остаются на 16740 (INMP441/ESP).
        for attempt in range(3):
            try:
                bi = await self._sup("POST", "/api/board/info",
                                     {"port": self._port}, timeout=5)
                info = bi.get("info") or {}
                hw = str(info.get("hw") or "")
                br = int(info.get("rate") or 0)
                is_es8311 = "ES8311" in hw
                if br == 0 and is_es8311:
                    br = 16000
                if br in (16000, 16740, 24000):
                    self.board_rate = br
                if is_es8311 or br:
                    break
            except Exception:
                pass
            if attempt < 2:
                await asyncio.sleep(0.7)
        self.loading = True
        self._ready_logged = False
        import time as _t
        self.started_at = _t.time()
        self._silent_since = _t.time()   # отсчёт тишины начинаем с запуска
        self._recover_left = 3
        # запись того, что идёт в распознавание (для отладки провалов)
        try:
            if self.record_path:
                import wave as _wave
                Path(os.path.dirname(self.record_path)).mkdir(parents=True, exist_ok=True)
                self._wav = _wave.open(self.record_path, "wb")
                self._wav.setnchannels(1); self._wav.setsampwidth(2)
                self._wav.setframerate(VOSK_RATE)
        except Exception:                              # noqa: BLE001
            self._wav = None
        # ВАЖНО: включаем поток с платы сразу, ещё до загрузки модели.
        # У BPI распознавание живое через 2-3 с; у нас поток стартовал только
        # после загрузки, и первые слова терялись (замер: на числе «1» было
        # «звука 0.0 с, блоков 0»). Пока грузится модель (до 40 с) звук уже идёт.
        try:
            await self._sup("POST", "/api/uart/write",
                            {"port": self._port, "baud": self._baud,
                             "text": "CMD:micstop\n"
                                     f"CMD:micrun\nCMD:micgain {self.gain}\n"
                                     f"CMD:micstream 1\n"}, timeout=20)
            self._prestarted = True
        except Exception:                                # noqa: BLE001
            self._prestarted = False
        if self.asr_backend == "ops":
            try:
                await self._remote_open()
            except Exception as e:                   # noqa: BLE001
                self.loading = False
                self.error = f"ASR ops: {e}"
                try:
                    await self._sup("POST", "/api/uart/write",
                                    {"port": self._port, "baud": self._baud,
                                     "text": "CMD:micstream 0\nCMD:micstop\n"}, timeout=10)
                except Exception:                    # noqa: BLE001
                    pass
                return {"ok": False, "detail": self.error}
            self.loading = False
        else:
            try:
                await asyncio.to_thread(self._load_model)
                import vosk
                if self._rec is not None:
                    self._retired.append(self._rec)   # не даём освободить
                if self.grammar:
                    self._rec = vosk.KaldiRecognizer(self._model, VOSK_RATE,
                                                     json.dumps(self.grammar, ensure_ascii=False))
                    self._start_worker()          # выделенный поток (как в BPI)
                else:
                    self._rec = vosk.KaldiRecognizer(self._model, VOSK_RATE)
                    self._rec.SetWords(True)      # как в BPI: тайминги слов
                    self._start_worker()          # выделенный поток (как в BPI)
            except Exception as e:                       # noqa: BLE001
                self.loading = False
                self.error = f"модель не загрузилась: {e}"
                return {"ok": False, "detail": self.error}
            self.loading = False

        # Второй поток всегда локальный: даже при основном ops он даёт
        # ограниченную грамматику команд на этой машине.
        try:
            self.loading = True
            await asyncio.to_thread(self._load_model)
            import vosk
            if self._cmd_rec is not None:
                self._retired.append(self._cmd_rec)
            self._cmd_rec = vosk.KaldiRecognizer(
                self._model, VOSK_RATE,
                json.dumps(command_grammar_phrases(), ensure_ascii=False))
            self._cmd_rec.SetWords(True)
            self._start_cmd_worker()
            self.loading = False
        except Exception as e:                       # noqa: BLE001
            self.loading = False
            self.error = f"командная модель не загрузилась: {e}"
            return {"ok": False, "detail": self.error}

        # Что показать на экране платы:
        #   1 — визуализацию (красиво, но отрисовка отнимает поток:
        #       при 25 кадрах/с он падает до 6 половин/с из 261);
        #   2 — распознанный текст (дёшево: текст перерисовывается редко).
        try:
            if self.screen == 1:
                await self._sup("POST", "/api/uart/write",
                                {"port": self._port, "baud": self._baud,
                                 "text": "CMD:audio\nCMD:audioviz 3\n"
                                         "CMD:audioperiod 300\n"}, timeout=10)
            elif self.screen == 2:
                await self._sup("POST", "/api/uart/write",
                                {"port": self._port, "baud": self._baud,
                                 "text": "CMD:asr\n"}, timeout=10)
        except Exception:                                 # noqa: BLE001
            pass

        self.running = True
        self._display_lines = []
        self._mic_marker_pending = False
        self._queue_mic_marker()
        self._loop = asyncio.get_running_loop()
        self._llm_queue = asyncio.Queue(maxsize=8)
        self.llm_busy = False
        self.llm_status = ""
        self.llm_error = ""
        # Старая LLM-задача могла остаться ждать на предыдущей очереди
        # (например, после выхода платы из ассистента). Всегда стартуем новую.
        if self._llm_task is not None and not self._llm_task.done():
            self._llm_task.cancel()
        self._llm_task = asyncio.create_task(self._llm_loop())
        self._task = asyncio.create_task(self._run())
        return {"ok": True, "gain": self.gain, "screen": self.screen}

    async def stop(self, close_screen: bool = False) -> dict:
        """Остановить распознавание.

        close_screen=False — экран платы не трогаем (остановка по её же
        команде, перезапуск и т.п.). close_screen=True — вернуть плату в меню
        (когда «Стоп» нажали в GUI)."""
        self.running = False
        self.paused = False
        self.llm_busy = False
        self.llm_status = ""
        if self._llm_task is not None:
            self._llm_task.cancel()
            try:
                await self._llm_task
            except (asyncio.CancelledError, Exception):   # noqa: BLE001
                pass
            self._llm_task = None
        self._llm_queue = None
        self._stop_worker()
        self._stop_cmd_worker()
        self.active_stream = "main"
        self.cmd_partial = ""
        if self.asr_backend == "ops":
            try:
                await self._remote_close()
            except Exception:                        # noqa: BLE001
                pass
        try:
            if self._wav is not None:
                self._wav.close()
        except Exception:                              # noqa: BLE001
            pass
        self._wav = None
        t = self._task
        self._task = None
        if t:
            t.cancel()
            try:
                await t
            except (asyncio.CancelledError, Exception):   # noqa: BLE001
                pass
        try:
            # вернуть плату в меню (если экран включали мы)
            # Гасим и приём (такт I2S): микрофон должен работать только в
            # режиме ассистента, а не висеть включённым в фоне.
            text = "CMD:micstream 0\nCMD:micstop\n"
            if close_screen:
                text += "CMD:menu\n"
            await self._sup("POST", "/api/uart/write",
                            {"port": self._port, "baud": self._baud,
                             "text": text}, timeout=10)
        except Exception:                                   # noqa: BLE001
            pass
        return {"ok": True}

    # ------------------------------------------------------------------
    def _highpass(self, x: np.ndarray) -> np.ndarray:
        """Убрать постоянную составляющую и инфраниз (одно-полюсный ФВЧ).

        У INMP441 большой DC-офсет: на спектрограммах видна сплошная яркая
        полоса внизу. Она не несёт речи, но съедает динамический диапазон и
        мешает Vosk. R=0.995 при 16 кГц — срез около 13 Гц.
        """
        x = x.astype(np.float32)
        y = np.empty_like(x)
        x1, y1 = self._dc_x1, self._dc_y1
        for i in range(len(x)):
            y[i] = x[i] - x1 + 0.995 * y1
            x1 = x[i]
            y1 = y[i]
        self._dc_x1, self._dc_y1 = x1, y1
        return np.clip(y, -32768, 32767).astype(np.int16)

    def _write_wav(self, pcm16: np.ndarray) -> None:
        """Дописать блок в WAV (если включена запись)."""
        if self._wav is None or not self.record_path:
            return
        self._wav.writeframes(pcm16.tobytes())

    # ------------------------------------------------------------------ #
    # Отладочный циклический буфер: последние N секунд того, что уходит
    # в ASR (16 кГц mono s16le). Не путать с record_path (полная запись).
    # ------------------------------------------------------------------ #
    def _ring_clear(self) -> None:
        with self._ring_lock:
            self._ring.clear()
            self._ring_written = 0
            self._ring_started_at = time.time()
            self._ring_recording = True
            self._ring_phrases.clear()
            self._partial_start_audio = None

    def _ring_write(self, pcm) -> None:
        if self.record_ring_sec <= 0 or not self._ring_recording:
            return
        data = pcm.tobytes() if hasattr(pcm, "tobytes") else bytes(pcm)
        if not data:
            return
        max_bytes = max(2, int(self.record_ring_sec * VOSK_RATE * 2))
        with self._ring_lock:
            self._ring.extend(data)
            self._ring_written += len(data)
            if len(self._ring) > max_bytes:
                del self._ring[:len(self._ring) - max_bytes]
                base = (self._ring_written - len(self._ring)) / (VOSK_RATE * 2)
                self._ring_phrases = [p for p in self._ring_phrases
                                      if float(p.get("end", 0)) > base]

    def ring_state(self) -> dict:
        with self._ring_lock:
            n = len(self._ring)
            total = self._ring_written
            started = self._ring_started_at
        return {
            "ring_sec": round(float(self.record_ring_sec), 1),
            "ring_duration": round(n / (VOSK_RATE * 2), 2),
            "ring_total": round(total / (VOSK_RATE * 2), 2),
            "ring_started_at": started,
            "ring_recording": bool(self._ring_recording),
            "ring_phrases": len(self._ring_phrases),
        }

    def ring_wav(self, clear: bool = False) -> bytes:
        with self._ring_lock:
            pcm = bytes(self._ring)
            if clear:
                # Атомарно: отдать снимок и начать новый файл с нуля.
                self._ring.clear()
                self._ring_written = 0
                self._ring_started_at = time.time()
        import io
        import wave
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(VOSK_RATE)
            w.writeframes(pcm)
        return buf.getvalue()

    def ring_export(self, clear: bool = False) -> dict:
        """Снимок кольца: WAV + JSONL-лог фраз с таймкодами от начала файла.

        Оба снимка берутся под одним lock. Если clear=True (идёт запись),
        аудио и журнал фраз начинают новый сегмент с нуля; если False —
        остановленный буфер сохраняется для разбора.
        """
        bps = VOSK_RATE * 2
        with self._ring_lock:
            pcm = bytes(self._ring)
            written = self._ring_written
            base_s = max(0.0, (written - len(self._ring)) / bps)
            duration = len(pcm) / bps
            wall_start = self._ring_started_at + base_s
            phrases = []
            for p in self._ring_phrases:
                st = max(0.0, float(p.get("start", 0.0)) - base_s)
                en = min(duration, float(p.get("end", 0.0)) - base_s)
                if en <= 0 or st >= duration or en <= st:
                    continue
                item = {"t_start": round(st, 3), "t_end": round(en, 3),
                        "text": p.get("text", ""), "cmd": p.get("cmd")}
                if p.get("words"):
                    item["words"] = [{"t_start": round(max(0.0, float(w.get("start", 0.0)) - base_s), 3),
                                      "t_end": round(max(0.0, float(w.get("end", 0.0)) - base_s), 3),
                                      "word": w.get("word", "")}
                                     for w in p["words"]]
                phrases.append(item)
            if clear:
                self._ring.clear()
                self._ring_written = 0
                self._ring_started_at = time.time()
                self._ring_recording = True
                self._ring_phrases.clear()
                self._partial_start_audio = None
        import io
        import wave
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(VOSK_RATE)
            w.writeframes(pcm)
        meta = {
            "type": "meta", "version": 1,
            "sample_rate": VOSK_RATE, "channels": 1, "sample_width": 2,
            "duration_s": round(duration, 3),
            "audio_start": datetime.fromtimestamp(wall_start).isoformat(timespec="seconds"),
            "time_base": "seconds from the first audio sample in the WAV",
            "asr_backend": self.asr_backend,
            "created": datetime.now().isoformat(timespec="seconds"),
        }
        lines = [json.dumps(meta, ensure_ascii=False)]
        lines += [json.dumps({"type": "phrase", **p}, ensure_ascii=False)
                  for p in phrases]
        return {"wav": buf.getvalue(), "jsonl": "\n".join(lines) + "\n",
                "phrases": phrases, "duration": duration, "base_s": base_s,
                "wall_start": wall_start}

    async def _remote_open(self) -> None:
        if self._remote_sid:
            await self._remote_close()
        if self._remote_client is None:
            self._remote_client = httpx.AsyncClient(
                base_url=self.remote_url,
                timeout=httpx.Timeout(15.0, connect=3.0))
        r = await self._remote_client.post("/session")
        r.raise_for_status()
        data = r.json()
        if not data.get("ok") or not data.get("id"):
            raise RuntimeError(data.get("error") or "ops ASR: нет сессии")
        self._remote_sid = str(data["id"])
        self.error = ""

    async def _remote_feed(self, pcm: bytes) -> tuple[str, str]:
        for attempt in range(2):
            if not self._remote_sid:
                await self._remote_open()
            r = await self._remote_client.post(
                "/feed", params={"id": self._remote_sid}, content=pcm,
                headers={"Content-Type": "application/octet-stream"})
            r.raise_for_status()
            data = r.json()
            if data.get("ok"):
                return str(data.get("final") or ""), str(data.get("partial") or "")
            err = str(data.get("error") or "ops ASR: ошибка")
            if attempt == 0 and "нет сессии" in err:
                # Сервер перезапустился/сессия истекла — открываем новую.
                self._remote_sid = None
                continue
            raise RuntimeError(err)
        raise RuntimeError("ops ASR: нет сессии")

    async def _remote_close(self) -> None:
        sid, client = self._remote_sid, self._remote_client
        self._remote_sid = None
        if sid and client is not None:
            try:
                await client.post("/end", params={"id": sid}, timeout=5.0)
            except Exception:                        # noqa: BLE001
                pass
        if client is not None:
            try:
                await client.aclose()
            except Exception:                        # noqa: BLE001
                pass
            self._remote_client = None

    def _reset_command_recognizer(self) -> None:
        """Пересоздать командный Vosk с чистым контекстом грамматики."""
        if self._model is None:
            return
        try:
            import vosk
            with self._cmd_lock:
                if self._cmd_rec is not None:
                    self._retired.append(self._cmd_rec)
                self._cmd_rec = vosk.KaldiRecognizer(
                    self._model, VOSK_RATE,
                    json.dumps(command_grammar_phrases(), ensure_ascii=False))
                self._cmd_rec.SetWords(True)
        except Exception:                                # noqa: BLE001
            pass
        self.cmd_partial = ""

    def _queue_mic_marker(self) -> None:
        if self.mic_on_marker:
            self._outbox.append(_MIC_MARK_PREFIX + self.mic_on_marker)

    def _activate_command_mode(self, restart: bool = False) -> None:
        was = self.active_stream
        now = time.time()
        # Первый вход — всегда новый ограниченный поток. Повторное «команда»
        # перезапускает его, но гасим эхо того же слова в течение 1 с.
        reset = (was != "command")
        if restart and was == "command":
            reset = (now - self._cmd_mode_changed_at >= 1.0)
        self.active_stream = "command"
        self._cmd_last_activity = now
        self._cmd_mode_deadline = now + COMMAND_MODE_TIMEOUT
        self.cmd_partial = ""
        if reset:
            self._cmd_mode_changed_at = now
            self._reset_command_recognizer()
            # Видимая метка на экране самих плат (шрифт экрана ассистента).
            self._outbox.append("КОМАНДА")

    def _activate_main_mode(self) -> None:
        was = self.active_stream
        self.active_stream = "main"
        self._cmd_mode_deadline = 0.0
        self.cmd_partial = ""
        if was == "command":
            # Возврат в обычный режим — визуальный разделитель на дисплее.
            self._outbox.append("-----------")

    def _cmd_worker_loop(self) -> None:
        """Второй поток Vosk: ограниченная грамматика команд."""
        while not self._cmd_shutdown.is_set():
            try:
                block = self._cmd_q.get(timeout=0.1)
            except queue.Empty:
                continue
            if block is None:
                break
            try:
                self._cmd_feed(block)
            except Exception:                          # noqa: BLE001
                continue

    def _start_cmd_worker(self) -> None:
        if self._cmd_worker is not None and self._cmd_worker.is_alive():
            return
        self._cmd_shutdown.clear()
        self._cmd_worker = threading.Thread(target=self._cmd_worker_loop,
                                            name="VoskCmdWorker", daemon=True)
        self._cmd_worker.start()

    def _stop_cmd_worker(self) -> None:
        self._cmd_shutdown.set()
        try:
            while True:
                self._cmd_q.get_nowait()
        except queue.Empty:
            pass
        try:
            self._cmd_q.put_nowait(None)
        except queue.Full:
            pass
        w = self._cmd_worker
        self._cmd_worker = None
        if w is not None and w.is_alive():
            w.join(timeout=1.0)

    def _cmd_feed(self, pcm16: np.ndarray) -> None:
        """Подать блок в командный recognizer и обновить его индикаторы."""
        rec = self._cmd_rec
        if rec is None or len(pcm16) == 0:
            return
        if self.vosk_gain > 1:
            pcm16 = np.clip(pcm16.astype(np.int32) * self.vosk_gain,
                            -32768, 32767).astype(np.int16)
        self.cmd_level = int(np.sqrt(np.mean(pcm16.astype(np.float32) ** 2)))
        self.cmd_blocks += 1
        try:
            with self._cmd_lock:
                done = rec.AcceptWaveform(pcm16.tobytes())
                if done:
                    res = json.loads(rec.Result())
                    part = ""
                else:
                    res = None
                    part = json.loads(rec.PartialResult()).get("partial", "")
        except Exception:                              # noqa: BLE001
            return
        if done:
            text = ((res or {}).get("text") or "").strip()
            self.cmd_partial = ""
            if text:
                self.cmd_last_text = text
                self._cmd_last_activity = time.time()
                # Командный поток не должен попадать в LLM: в нём только
                # ограниченный словарь команд.
                self._add_phrase(text, words=(res or {}).get("result"),
                                 source="command")
        else:
            self.cmd_partial = part
            if self.active_stream == "main" and part and is_command_keyword(part):
                self._activate_command_mode()
            # Таймер паузы обновляем только по завершённой команде/ключевому
            # слову, а не по partial: иначе шум и «залипший» partial из
            # грамматики не дают вернуться в основной режим.

    def _worker_loop(self) -> None:
        """Выделенный поток: берёт блоки из очереди и отдаёт их в Vosk."""
        while not self._shutdown.is_set():
            try:
                block = self._audio_q.get(timeout=0.1)
            except queue.Empty:
                continue
            if block is None:
                break
            try:
                self._feed(block)
            except Exception:                          # noqa: BLE001
                continue

    def _start_worker(self) -> None:
        if self._worker is not None and self._worker.is_alive():
            return
        self._shutdown.clear()
        self._worker = threading.Thread(target=self._worker_loop,
                                        name="VoskWorker", daemon=True)
        self._worker.start()

    def _stop_worker(self) -> None:
        self._shutdown.set()
        # очередь общая на процесс: старые блоки не должны копиться
        try:
            while True:
                self._audio_q.get_nowait()
        except queue.Empty:
            pass
        try:
            self._audio_q.put_nowait(None)
        except queue.Full:
            pass
        w = self._worker
        self._worker = None
        if w is not None and w.is_alive():
            w.join(timeout=1.0)

    def _feed(self, pcm16: np.ndarray) -> None:
        """Отдать блок в Vosk (вызывается в отдельном потоке)."""
        rec = self._rec
        if rec is None or len(pcm16) == 0:
            return
        # Усиление перед распознаванием: с платы звук тихий (речь ~5-10 тыс
        # при шуме ~600), и Vosk теряет короткие слова. На той же записи
        # усиление x4 вернуло потерянные числа — это не фильтр, а уровень.
        if self.vosk_gain > 1:
            pcm16 = np.clip(pcm16.astype(np.int32) * self.vosk_gain,
                            -32768, 32767).astype(np.int16)
        self._ring_write(pcm16)
        self._write_wav(pcm16)
        try:
            with self._lock:          # C-библиотека не любит параллельных вызовов
                done = rec.AcceptWaveform(pcm16.tobytes())
                if done:
                    res = json.loads(rec.Result())
                else:
                    res = None
                    part = json.loads(rec.PartialResult()).get("partial", "")
                    if part and self._partial_start_audio is None:
                        self._partial_start_audio = max(
                            0.0, self._ring_written / (VOSK_RATE * 2)
                            - len(pcm16) / VOSK_RATE)
        except Exception:             # noqa: BLE001
            return
        if done:
            text = ((res or {}).get("text") or "").strip()
            if text:
                self._add_phrase(text, words=(res or {}).get("result"),
                                 start_hint=self._partial_start_audio)
            self._partial_start_audio = None
        else:
            self.partial = part
            # Ждать final необязательно: слово «команда» в partial уже
            # означает намерение, а метка появится на дисплее раньше.
            if self.active_stream == "main" and is_command_keyword(part):
                self._activate_command_mode()
                self.partial = ""

    def _voice_to_cmd(self, text: str):
        """Фраза → команда платы (по грамматике)."""
        low = text.lower().strip()
        for words, cmd in VOICE_CHAT:
            for w in words:
                if w in low:
                    return w, cmd
        return None, None

    def _to_clipboard(self, text: str) -> None:
        """Положить распознанное в буфер обмена ПК (wl-copy).

        Вызывается из рабочего потока распознавания. В окно чата харнесса
        вставка делается через буфер: пользователь жмёт Ctrl+V (автоввод
        клавиш невозможен — xdotool/wtype в системе нет)."""
        try:
            p = subprocess.Popen(["wl-copy"], stdin=subprocess.PIPE,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            p.communicate(text.encode("utf-8"), timeout=3)
            self.clip_ok += 1
        except Exception:                        # noqa: BLE001
            pass

    def _enqueue_llm(self, text: str) -> None:
        if not self.llm_mode or not self.running:
            return
        if self._llm_queue is None:
            self._llm_queue = asyncio.Queue(maxsize=8)
        if self._llm_task is None or self._llm_task.done():
            self._llm_task = asyncio.create_task(self._llm_loop())
        try:
            self._llm_queue.put_nowait(text)
        except asyncio.QueueFull:
            self.llm_error = "LLM: очередь переполнена"

    async def _llm_loop(self) -> None:
        """Обработка свободной речи: LLM → TTS. Локальные команды сюда не идут."""
        try:
            while self.running:
                q = self._llm_queue
                if q is None:
                    await asyncio.sleep(0.2)
                    continue
                text = await q.get()
                if not self.llm_mode:
                    continue
                self.llm_busy = True
                self.llm_status = "думаю"
                self.llm_error = ""
                self.llm_reply = ""
                self.llm_started_at = time.time()
                self.llm_answered_at = 0.0
                self.llm_tts_started_at = 0.0
                self.llm_tts_audio_started_at = 0.0
                self.llm_tts_ended_at = 0.0
                self.llm_finished_at = 0.0
                # Пока LLM думает и TTS играет, распознавание на паузе:
                # микрофон продолжает идти, но в Vosk блоки не отдаются.
                self.pause()
                try:
                    r = await self.llm_chat(text) if self.llm_chat else {}
                    self.llm_answered_at = time.time()
                    reply = str((r or {}).get("reply") or "").strip()
                    self.llm_reply = reply
                    if reply and self.speak:
                        self.llm_status = "озвучиваю"
                        self.llm_tts_started_at = time.time()
                        await self.speak(reply, self.tts_engine, self)
                        self.llm_tts_ended_at = time.time()
                    self.llm_status = "готово"
                except asyncio.CancelledError:
                    raise
                except Exception as e:                  # noqa: BLE001
                    self.llm_error = str(e)
                    self.llm_status = "ошибка"
                finally:
                    # Сначала возвращаем распознавание, и только потом снимаем
                    # llm_busy: иначе следующий вопрос можно задать в момент,
                    # когда recognizer ещё не пересоздан, и он потеряется.
                    if self.running:
                        self.resume()
                        await self.rearm_mic()
                    self.llm_finished_at = time.time()
                    self.llm_busy = False
        except asyncio.CancelledError:
            raise

    def _add_phrase(self, text: str, words: list | None = None,
                    start_hint: float | None = None,
                    source: str = "main") -> None:
        with self._phrase_lock:
            self._add_phrase_locked(text, words=words, start_hint=start_hint,
                                    source=source)

    def _add_phrase_locked(self, text: str, words: list | None = None,
                           start_hint: float | None = None,
                           source: str = "main") -> None:
        # Два потока распознавания работают параллельно; применяем только
        # результат выбранного активного потока.
        if source == "main":
            if self.active_stream == "command":
                return
            if is_command_keyword(text):
                self._activate_command_mode()
                self.partial = ""
                return
        else:  # source == "command"
            if self.active_stream == "main":
                # Командный поток тоже слышит ключевое слово и может
                # переключить режим, даже если основной его не расслышал.
                if is_command_keyword(text):
                    self._activate_command_mode()
                    self.cmd_partial = ""
                return
            if is_command_keyword(text):
                self._activate_command_mode(restart=True)
                self.cmd_partial = ""
                return
        word, cmd = (None, None)
        relay_cmds = match_relay_commands(text)
        # Реле — отдельный локальный слой. Строгая команда выполняется до LLM;
        # похожая, но некорректная фраза тоже не уходит в модель.
        if relay_cmds:
            word, cmd = "реле", ",".join(relay_cmds)
        elif looks_like_relay_command(text):
            word, cmd = "реле", "RELAY:invalid"
        elif self.cmds_on or self.llm_mode or source == "command":
            # В LLM-режиме одинокое «стоп» не должно уводить плату в меню:
            # это свободная речь/обрывок «реле стоп». Явное меню — «меню».
            if self.llm_mode and source == "main" and re.fullmatch(
                    r"\s*(?:стоп|остановись|выход)\s*", text.lower()):
                word, cmd = None, None
            else:
                word, cmd = match_command(text)
        # Журнал для машинного обучения: привязываем фразу к аудио-часу
        # кольца. Для Vosk есть точные границы слов; для ops — начало
        # текущей частичной фразы, иначе конец фразы.
        try:
            bps = VOSK_RATE * 2
            with self._ring_lock:
                if self._ring_recording:
                    end_abs = self._ring_written / bps
                    rel_words = []
                    dur = 0.0
                    ws = []
                    if words:
                        ws = [(float(w.get("start", 0.0)),
                               float(w.get("end", 0.0)), str(w.get("word", "")))
                              for w in words]
                        if ws:
                            lo = min(x[0] for x in ws)
                            hi = max(x[1] for x in ws)
                            dur = max(0.0, hi - lo)
                    if start_hint is not None:
                        start_abs = min(end_abs, max(0.0, float(start_hint)))
                    else:
                        start_abs = max(0.0, end_abs - dur)
                    if ws:
                        # слова храним в аудио-часе кольца (абсолютно),
                        # к началу текущего файла их пересчитает ring_export
                        lo = min(x[0] for x in ws)
                        rel_words = [{"start": round(start_abs + x[0] - lo, 3),
                                      "end": round(start_abs + x[1] - lo, 3),
                                      "word": x[2]} for x in ws]
                    if end_abs > start_abs:
                        self._ring_phrases.append({
                            "start": round(start_abs, 3),
                            "end": round(end_abs, 3),
                            "text": text, "cmd": cmd,
                            "words": rel_words,
                        })
        except Exception:                             # noqa: BLE001
            pass
        self.phrases.append({"text": text, "t": time.strftime("%H:%M:%S"),
                             "cmd": cmd})
        if self.clipboard and text:
            self._to_clipboard(text)
        if self.voice_chat:
            w, vc = self._voice_to_cmd(text)
            if vc:
                self.voice_cmds.append({"text": text, "cmd": vc,
                                        "t": time.strftime("%H:%M:%S")})
        if source == "main":
            self.partial = ""
        else:
            self.cmd_partial = ""
        # _feed вызывается в отдельном потоке: здесь только складываем в
        # очередь, отправляет цикл _run (иначе «no running event loop»).
        if self.screen == 2:
            self._outbox.append(text)
        if cmd:
            if relay_cmds:
                self._outbox.extend(relay_cmds)
            else:
                self._outbox.append(cmd)
        elif source == "main" and self.llm_mode and text \
                and self._llm_queue is not None and self._loop is not None:
            # _add_phrase может вызываться из потока Vosk — будим event loop.
            try:
                self._loop.call_soon_threadsafe(self._enqueue_llm, text)
            except RuntimeError:
                pass
        # Команда распознана/выполнена — сразу возвращаем основной поток
        # и только ПОСЛЕ неё отправляем разделитель на дисплей.
        if source == "command" and cmd:
            self._activate_main_mode()

    async def _relay_action(self, marker: str) -> None:
        """Выполнить RELAY:<канал>:<0/1> через наш супервизор (не через LLM)."""
        try:
            _, ch_s, st_s = marker.split(":")
            ch, state = int(ch_s), int(st_s)
        except Exception:
            return
        if marker == "RELAY:invalid" or ch not in (0, 1, 2, 3, 4) or state not in (0, 1):
            print(f"[relay] не понял команду: {marker}")
            return
        if ch == 0:
            path, body = "/api/relay4/all", {"state": state}
        else:
            path = "/api/relay4/on" if state else "/api/relay4/off"
            body = {"channel": ch}
        try:
            r = await self._sup("POST", path, body, timeout=15)
            if not r.get("ok"):
                print(f"[relay] ошибка: {r.get('detail')}")
                return
            # Подтверждение — сохранённым WAV, затем снова слушаем (LLM-режим
            # не выключаем). Пауза нужна, чтобы не распознать собственный ответ.
            if self.speak_phrase:
                if ch == 0:
                    phrase_id = f"relay_all_{'on' if state else 'off'}"
                else:
                    phrase_id = f"relay{ch}_{'on' if state else 'off'}"
                self.pause()
                self._relay_confirm_task = asyncio.create_task(
                    self._relay_confirm(phrase_id))
        except Exception as e:                           # noqa: BLE001
            print(f"[relay] супервизор недоступен: {e}")

    async def _relay_confirm(self, phrase_id: str) -> None:
        try:
            if self.speak_phrase:
                await self.speak_phrase(phrase_id, self)
        except Exception as e:                           # noqa: BLE001
            print(f"[relay] подтверждение не проиграно: {e}")
        finally:
            if self.running:
                self.resume()
                await self.rearm_mic()

    # ------------------------------------------------------------------
    async def _drain_outbox(self) -> None:
        """Отправить текстовые строки; при следующей строке заменить
        временную метку микрофона, перерисовав окно ASR через CMD:asr.

        Прошивка экрана пока умеет только дописывать строки, поэтому для
        замены одной строки перерисовываем накопленный текст заново.
        """
        while self._outbox:
            line = str(self._outbox.pop(0))
            if line.startswith("RELAY:"):
                await self._relay_action(line)
                continue
            if line.startswith(_MIC_MARK_PREFIX):
                marker = line[len(_MIC_MARK_PREFIX):]
                if not marker or self._mic_marker_pending:
                    continue
                self._display_lines.append(marker)
                self._display_lines = self._display_lines[-40:]
                self._mic_marker_pending = True
                try:
                    payload = (("CMD:micmark " + marker)
                               if self.native_micmarker else marker)
                    await self._sup("POST", "/api/uart/write",
                                    {"port": self._port, "baud": self._baud,
                                     "text": payload + "\n"}, timeout=10)
                except Exception:                 # noqa: BLE001
                    pass
                continue

            was_marker = self._mic_marker_pending
            if was_marker:
                if self._display_lines:
                    self._display_lines.pop()
                self._mic_marker_pending = False
            self._display_lines.append(line)
            self._display_lines = self._display_lines[-40:]
            try:
                if was_marker and not self.native_micmarker:
                    # textarea не умеет удалять строку: чистим окно ассистента
                    # и возвращаем в него весь текст уже без точки.
                    self.redraw_until = time.time() + 8.0
                    await self._sup("POST", "/api/uart/write",
                                    {"port": self._port, "baud": self._baud,
                                     "text": "CMD:asr\n"}, timeout=10)
                    for dl in self._display_lines:
                        await self._sup("POST", "/api/uart/write",
                                        {"port": self._port, "baud": self._baud,
                                         "text": dl + "\n"}, timeout=10)
                else:
                    await self._sup("POST", "/api/uart/write",
                                    {"port": self._port, "baud": self._baud,
                                     "text": line + "\n"}, timeout=10)
            except Exception:                     # noqa: BLE001
                pass

    async def _run(self) -> None:
        buf = []
        pend = ""
        tail = ""       # хвост текста: маркер [ASR] off может разрезаться
        last_data = time.time()   # когда последний раз приходили отсчёты
        try:
            await self._sup("POST", "/api/uart/write",
                            {"port": self._port, "baud": self._baud,
                             "text": "CMD:micstop\n"
                                     f"CMD:micrun\nCMD:micgain {self.gain}\n"
                                     f"CMD:micstream 1\n"}, timeout=20)
            mark = (await self._sup("POST", "/api/uart/pull",
                                    {"port": self._port, "baud": self._baud,
                                     "from": 10 ** 9}, timeout=20))["to"]
            if self.asr_backend != "ops":
                self._start_worker()      # выделенный поток распознавания

            while self.running:
                if (self.active_stream == "command" and
                        time.time() > self._cmd_mode_deadline):
                    self._activate_main_mode()
                r = await self._sup("POST", "/api/uart/pull",
                                    {"port": self._port, "baud": self._baud,
                                     "from": mark}, timeout=20)
                mark = r.get("to", mark)
                raw = r.get("text") or ""
                # Плата сообщает, что экран ассистента закрыт. Ловим сами:
                # сторож лога не успевает — пока идёт поток (84 КБ/с), кольцо
                # лога переполняется, и опрос раз в секунду теряет маркер.
                tail = (tail + raw)[-64:]
                if "[ASR] off" in tail:
                    break
                chunk = pend + raw.replace("\r", "")
                *lines, pend = chunk.split("\n")
                # Зависание DMA: HT в CMD:micseq перестаёт расти, а поток
                # продолжает слать один и тот же буфер (уровень «есть», речи нет).
                # Уровень это не ловит — проверяем счётчик.
                if time.time() - self._dma_check > 2.0:
                    self._dma_check = time.time()
                    try:
                        await self._sup("POST", "/api/uart/write",
                                        {"port": self._port, "baud": self._baud,
                                         "text": "CMD:micseq\n"}, timeout=10)
                    except Exception:                   # noqa: BLE001
                        pass
                for mm in re.finditer(r"HT=(\d+)", raw):
                    ht = int(mm.group(1))
                    if ht == self._dma_ht:
                        self._dma_same += 1
                    else:
                        self._dma_same = 0
                        self._dma_ht = ht
                    if self._dma_same >= 2 and self._recover_left > 0:
                        self._dma_same = 0
                        self._recover_left -= 1
                        await self._sup("POST", "/api/uart/write",
                                        {"port": self._port, "baud": self._baud,
                                         "text": "CMD:micstop\nCMD:micrun\n"
                                                 f"CMD:micgain {self.gain}\n"
                                                 "CMD:micstream 1\n"}, timeout=20)
                        print("[asr] DMA стоит (HT не растёт) — перезапускаю приём")
                got_samples = False
                for ln in lines:
                    m = LINE_RE.match(ln.strip())
                    if not m:
                        continue
                    hx = m.group(1)
                    for i in range(0, len(hx), 4):
                        v = int(hx[i:i + 4], 16)
                        buf.append(v - 0x10000 if v & 0x8000 else v)
                    got_samples = True
                # «Данные идут» считаем только по отсчётам: плата постоянно
                # сыплет [PERF]-строками, и по ним сторож потока не срабатывал.
                if got_samples:
                    last_data = time.time()
                    # Блоки идут, но в них тишина: такт микрофона на плате не
                    # поднялся (бывает при старте) — перезапускаем приём.
                    if self.level < 5 and time.time() - self._silent_since > 3.0 \
                            and self._recover_left > 0:
                        self._recover_left -= 1
                        await self._sup("POST", "/api/uart/write",
                                        {"port": self._port, "baud": self._baud,
                                         "text": "CMD:micstop\nCMD:micrun\n"
                                                 f"CMD:micgain {self.gain}\n"
                                                 "CMD:micstream 1\n"}, timeout=20)
                        self._silent_since = time.time()
                        print("[asr] поток тихий — перезапускаю приём на плате")
                    elif self.level >= 5:
                        self._silent_since = time.time()

                # отдаём блоками по ~200 мс звука
                if len(buf) >= 4096:
                    block = np.array(buf[:4096], dtype=np.int16)
                    del buf[:4096]
                    x16 = resample(block, self.board_rate, VOSK_RATE)
                    self.level = float(np.sqrt(np.mean(block.astype(np.float32) ** 2)))
                    self.seconds += len(block) / self.board_rate
                    self.blocks += 1
                    if not self._ready_logged and self.running \
                            and not self.loading and self.blocks >= 3:
                        self._ready_logged = True
                        print(f"[asr] готов к распознаванию: "
                              f"{self.seconds:.1f} с звука, {self.blocks} блоков")
                    if self.paused:
                        self.dropped += 1      # на паузе просто выбрасываем
                    elif self._warmup_left > 0:
                        # Начало потока — мусор: плата только подняла DMA, фаза
                        # не установилась. Эти блоки не отдаём в Vosk, иначе
                        # теряется первая фраза (проверено на повторах).
                        self._warmup_left -= 1
                        self.dropped += 1
                    else:
                        # Второй поток получает те же блоки, но со своей
                        # ограниченной грамматикой; активный выбирает, чьи
                        # результаты применяются.
                        try:
                            self._cmd_q.put_nowait(x16)
                        except queue.Full:
                            self.cmd_dropped += 1
                        if self.asr_backend == "ops":
                            try:
                                if self._remote_reset:
                                    await self._remote_open()
                                    self._remote_reset = False
                                self._ring_write(x16)
                                pos = self._ring_written / (VOSK_RATE * 2)
                                final, part = await self._remote_feed(x16.tobytes())
                                if final:
                                    self._add_phrase(final,
                                                     start_hint=self._partial_start_audio)
                                    self._partial_start_audio = None
                                elif part and self._partial_start_audio is None:
                                    self._partial_start_audio = max(
                                        0.0, pos - len(x16) / VOSK_RATE)
                                self.partial = part
                                if (self.active_stream == "main" and part
                                        and is_command_keyword(part)):
                                    self._activate_command_mode()
                                    self.partial = ""
                            except Exception as e:           # noqa: BLE001
                                self.error = f"ASR ops: {e}"
                                self._remote_reset = True
                        else:
                            try:
                                self._audio_q.put_nowait(x16)   # забирает поток
                            except queue.Full:
                                self.dropped += 1               # не копим задержку

                # отправить накопленное плате (фразы/команды)
                await self._drain_outbox()
                # Поток пропал (например, плату перезагрузили) — приём на ней
                # сброшен, а мы продолжаем ждать. Перевзводим командами.
                if time.time() - last_data > 3.0:
                    try:
                        await self._sup("POST", "/api/uart/write",
                                        {"port": self._port, "baud": self._baud,
                                         "text": f"CMD:micrun\nCMD:micgain {self.gain}\n"
                                                 f"CMD:micstream 1\n"}, timeout=10)
                        self.rearms += 1
                    except Exception:                 # noqa: BLE001
                        pass
                    last_data = time.time()

                await asyncio.sleep(0.002)
        except asyncio.CancelledError:
            raise
        except Exception as e:                              # noqa: BLE001
            self.error = f"поток прервался: {e}"
        finally:
            self.running = False
            self.active_stream = "main"
            self._stop_cmd_worker()
            # _run мог выйти сам по [ASR] off; LLM-задача при этом осталась бы
            # ждать старую очередь и новый start её переиспользовал. Гасим.
            if self._llm_task is not None and not self._llm_task.done():
                self._llm_task.cancel()
            self._llm_task = None
            self._llm_queue = None
        self.paused = False


class LiveSink:
    """Поток с платы → виртуальный аудиовход ПК (pacat).

    Даёт «обычный микрофон» любой программе: после запуска звук платы виден
    в источнике <sink>.monitor (например, dsh_mic.monitor).
    """

    def __init__(self, sup, port: str, baud: int, sink: str = "dsh_mic"):
        self._sup = sup
        self._port = port
        self._baud = baud
        self.sink = sink
        self.running = False
        self.paused = False
        self.error = ""
        self.seconds = 0.0
        self.level = 0
        self.gain = 5
        self._task = None
        self._proc = None
        self.rearms = 0

    def state(self) -> dict:
        return {"running": self.running, "error": self.error,
                "seconds": round(self.seconds, 2), "level": int(self.level),
                "gain": self.gain, "sink": self.sink,
                "source": f"{self.sink}.monitor"}

    async def _ensure_sink(self) -> tuple[bool, str]:
        """Создать виртуальный вход dsh_mic, если его ещё нет."""
        try:
            p = await asyncio.create_subprocess_exec(
                "pactl", "list", "short", "sinks",
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
            out, err = await p.communicate()
            names = []
            for ln in out.decode("utf-8", "replace").splitlines():
                parts = ln.split()
                if len(parts) >= 2:
                    names.append(parts[1])
            if self.sink in names:
                return True, ""
            if self.sink != "dsh_mic":
                return False, f"аудиовыход {self.sink} не найден"
            p = await asyncio.create_subprocess_exec(
                "pactl", "load-module", "module-null-sink",
                "sink_name=dsh_mic", "sink_properties=device.description=DSH_Mic",
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
            out, err = await p.communicate()
            if p.returncode != 0:
                return False, "pactl: " + (err.decode("utf-8", "replace") or out.decode("utf-8", "replace")).strip()
            return True, ""
        except Exception as e:                            # noqa: BLE001
            return False, f"не удалось проверить аудиовыход: {e}"

    async def start(self, gain: int = 5) -> dict:
        if self.running:
            return {"ok": True, "detail": "уже идёт"}
        self.gain = max(0, min(int(gain), 6))
        self.error = ""
        self.seconds = 0.0
        ok, why = await self._ensure_sink()
        if not ok:
            self.error = why
            return {"ok": False, "detail": why}
        try:
            self._proc = await asyncio.create_subprocess_exec(
                "pacat", "--playback", f"--rate={VOSK_RATE}", "--channels=1",
                "--format=s16le", f"--device={self.sink}",
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL)
        except Exception as e:                        # noqa: BLE001
            self.error = f"pacat не запустился: {e}"
            return {"ok": False, "detail": self.error}
        self.running = True
        self._task = asyncio.create_task(self._run())
        return {"ok": True, "sink": self.sink, "source": f"{self.sink}.monitor"}

    async def stop(self) -> dict:
        self.running = False
        self.paused = False
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):   # noqa: BLE001
                pass
            self._task = None
        if self._proc:
            try:
                self._proc.stdin.close()
            except Exception:                             # noqa: BLE001
                pass
            try:
                self._proc.terminate()
            except Exception:                             # noqa: BLE001
                pass
            self._proc = None
        try:
            await self._sup("POST", "/api/uart/write",
                            {"port": self._port, "baud": self._baud,
                             "text": "CMD:micstream 0\n"}, timeout=10)
        except Exception:                                 # noqa: BLE001
            pass
        return {"ok": True}

    async def _run(self) -> None:
        buf = []
        pend = ""
        tail = ""       # хвост текста: маркер [ASR] off может разрезаться
        last_data = time.time()   # когда последний раз приходили отсчёты
        try:
            await self._sup("POST", "/api/uart/write",
                            {"port": self._port, "baud": self._baud,
                             "text": "CMD:micstop\n"
                                     f"CMD:micrun\nCMD:micgain {self.gain}\n"
                                     f"CMD:micstream 1\n"}, timeout=20)
            mark = (await self._sup("POST", "/api/uart/pull",
                                    {"port": self._port, "baud": self._baud,
                                     "from": 10 ** 9}, timeout=20))["to"]

            while self.running:
                r = await self._sup("POST", "/api/uart/pull",
                                    {"port": self._port, "baud": self._baud,
                                     "from": mark}, timeout=20)
                mark = r.get("to", mark)
                raw = r.get("text") or ""
                # Плата сообщает, что экран ассистента закрыт. Ловим сами:
                # сторож лога не успевает — пока идёт поток (84 КБ/с), кольцо
                # лога переполняется, и опрос раз в секунду теряет маркер.
                tail = (tail + raw)[-64:]
                if "[ASR] off" in tail:
                    break
                chunk = pend + raw.replace("\r", "")
                *lines, pend = chunk.split("\n")
                got_samples = False
                for ln in lines:
                    m = LINE_RE.match(ln.strip())
                    if not m:
                        continue
                    hx = m.group(1)
                    for i in range(0, len(hx), 4):
                        v = int(hx[i:i + 4], 16)
                        buf.append(v - 0x10000 if v & 0x8000 else v)
                    got_samples = True
                # «Данные идут» считаем только по отсчётам: плата постоянно
                # сыплет [PERF]-строками, и по ним сторож потока не срабатывал.
                if got_samples:
                    last_data = time.time()
                if len(buf) >= 4096:
                    block = np.array(buf[:4096], dtype=np.int16)
                    del buf[:4096]
                    self.level = float(np.sqrt(np.mean(block.astype(np.float32) ** 2)))
                    self.seconds += len(block) / self.board_rate
                    x16 = resample(block, self.board_rate, VOSK_RATE)
                    if self._proc and self._proc.stdin:
                        self._proc.stdin.write(x16.tobytes())
                        await self._proc.stdin.drain()
                # Поток пропал (например, плату перезагрузили) — приём на ней
                # сброшен, а мы продолжаем ждать. Перевзводим командами.
                if time.time() - last_data > 3.0:
                    try:
                        await self._sup("POST", "/api/uart/write",
                                        {"port": self._port, "baud": self._baud,
                                         "text": f"CMD:micrun\nCMD:micgain {self.gain}\n"
                                                 f"CMD:micstream 1\n"}, timeout=10)
                        self.rearms += 1
                    except Exception:                 # noqa: BLE001
                        pass
                    last_data = time.time()

                await asyncio.sleep(0.002)
        except asyncio.CancelledError:
            raise
        except Exception as e:                        # noqa: BLE001
            self.error = f"поток прервался: {e}"
        finally:
            self.running = False
        self.paused = False

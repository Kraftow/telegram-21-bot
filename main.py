import os
import random
import logging
from contextlib import asynccontextmanager
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
import httpx

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    try:
        await set_menu()
    except Exception as exc:
        logger.error("set_menu failed: %s", exc)
    yield


app = FastAPI(lifespan=lifespan)

BOT_TOKEN = os.environ["BOT_TOKEN"]
BASE_URL = f"https://api.telegram.org/bot{BOT_TOKEN}"

SUIT_SYM = {"s": "♠", "h": "♥", "d": "♦", "c": "♣"}
VAL_NAME = {"2": "2", "3": "3", "4": "4", "5": "5",
            "6": "6", "7": "7", "8": "8", "9": "9",
            "T": "10", "J": "J", "Q": "Q", "K": "K", "A": "A"}
VAL_SCORE = {"2": 2, "3": 3, "4": 4, "5": 5, "6": 6,
             "7": 7, "8": 8, "9": 9, "T": 10, "J": 10,
             "Q": 10, "K": 10, "A": 11}
ALL_CARDS = [v + s for s in "shdc" for v in "23456789TJQKA"]

HELP_TEXT = (
    "🎴 *Игра в 21*\n\n"
    "Нажмите 🃏 Взять, чтобы взять карту, или ✋ Хватит, чтобы остановиться.\n"
    "Цель — набрать больше дилера, но не более 21.\n\n"
    "Команды: /play — новая игра"
)


def draw(n=1):
    return [random.choice(ALL_CARDS) for _ in range(n)]


def display(code):
    return f"{SUIT_SYM[code[1]]}{VAL_NAME[code[0]]}"


def score(cards):
    total = sum(VAL_SCORE[c[0]] for c in cards)
    aces = sum(1 for c in cards if c[0] == "A")
    while total > 21 and aces:
        total -= 10
        aces -= 1
    return total


def fmt(cards):
    return " ".join(display(c) for c in cards)


def enc(pcards, dcards):
    return f"{','.join(pcards)}|{','.join(dcards)}"


def dec(s):
    p, d = s.split("|", 1)
    return p.split(","), d.split(",")


async def tg(method, **kw):
    try:
        async with httpx.AsyncClient() as client:
            resp = await client.post(f"{BASE_URL}/{method}", json=kw, timeout=10)
        data = resp.json()
        if not data.get("ok"):
            logger.warning("Telegram %s failed: %s", method, data)
        return data
    except Exception as exc:
        logger.error("Telegram %s error: %s", method, exc)
        return {"ok": False, "error": str(exc)}


def kb_play(pcards, dcards):
    st = enc(pcards, dcards)
    return {"inline_keyboard": [[
        {"text": "🃏 Взять", "callback_data": f"h:{st}"},
        {"text": "✋ Хватит", "callback_data": f"s:{st}"}
    ]]}


def kb_again():
    return {"inline_keyboard": [[
        {"text": "🔄 Ещё раз", "callback_data": "new"}
    ]]}


def dealer_draws(dcards):
    while score(dcards) < 17:
        dcards = dcards + draw(1)
    return dcards


def result_text(ps, ds):
    if ds > 21:
        return f"🎉 Дилер перебрал ({ds})! Вы выиграли!"
    if ds < ps:
        return f"🎉 Вы выиграли! ({ps} > {ds})"
    if ds == ps:
        return f"🤝 Ничья! ({ps} = {ds})"
    return f"😞 Дилер выиграл ({ds} > {ps})"


def game_message(pcards, dcards, phase="play"):
    ps = score(pcards)
    header = (
        f"🎴 *Игра в 21*\n\n"
        f"🂠 Ваши карты: {fmt(pcards)}\n"
        f"   Счёт: *{ps}*\n\n"
    )
    if phase == "play":
        ds_vis = VAL_SCORE[dcards[0][0]]
        body = (
            f"🃏 Дилер: {display(dcards[0])} 🂠\n"
            f"   Счёт: *{ds_vis} + ?*\n\n"
            f"_Выберите действие:_"
        )
        return header + body, kb_play(pcards, dcards)
    # phase == end
    ds = score(dcards)
    if ps > 21:
        verdict = "💥 Перебор! Дилер выиграл."
    elif ps == 21 and len(pcards) == 2:
        if ds == 21 and len(dcards) == 2:
            verdict = "🤝 Оба набрали 21!"
        else:
            verdict = "🎉 Блэкджек! Вы выиграли!"
    else:
        verdict = result_text(ps, ds)
    body = (
        f"🃏 Дилер: {fmt(dcards)}\n"
        f"   Счёт: *{ds}*\n\n"
        f"{verdict}"
    )
    return header + body, kb_again()


def new_game():
    pcards = draw(2)
    dcards = draw(2)
    phase = "end" if score(pcards) == 21 else "play"
    text, rm = game_message(pcards, dcards, phase)
    return pcards, text, rm


@app.get("/")
async def root():
    return JSONResponse({"status": "ok", "service": "21-bot"})


async def set_menu():
    await tg("setMyCommands", commands=[
        {"command": "play",    "description": "🎴 Начать новую игру в 21"},
        {"command": "newgame", "description": "🔄 Перезапустить игру"},
        {"command": "help",    "description": "❓ Правила и помощь"},
    ])


@app.get("/setwebhook")
async def set_webhook():
    external = os.environ.get("RENDER_EXTERNAL_URL", "")
    if not external:
        return JSONResponse({"error": "RENDER_EXTERNAL_URL not set"}, status_code=400)
    result = await tg("setWebhook", url=external + "/webhook",
                      allowed_updates=["message", "callback_query", "inline_query"])
    return JSONResponse(result)


@app.get("/webhook")
async def webhook_get():
    return JSONResponse({"ok": True})


@app.post("/webhook")
async def webhook(request: Request):
    try:
        data = await request.json()
        await handle_update(data)
    except Exception as exc:
        # Всегда отвечаем 200, чтобы Telegram не копил повторные отправки
        logger.exception("Update error: %s", exc)
    return JSONResponse({"ok": True})


async def handle_update(data: dict):
    # ── Message ──────────────────────────────────────────────
    if "message" in data:
        msg = data["message"]
        cid = msg["chat"]["id"]
        # убираем суффикс @botname (в группах команды приходят как /play@bot)
        text = (msg.get("text") or "").strip().lower().split("@")[0].split(" ")[0]

        if text in ("/start", "/play", "/newgame", "play", "newgame"):
            _, game_text, rm = new_game()
            await tg("sendMessage", chat_id=cid, text=game_text,
                     parse_mode="Markdown", reply_markup=rm)
        elif text == "/help":
            await tg("sendMessage", chat_id=cid,
                     text=HELP_TEXT, parse_mode="Markdown")
        return

    # ── Inline query ──────────────────────────────────────────
    if "inline_query" in data:
        iq = data["inline_query"]
        qid = iq["id"]
        q = iq.get("query", "").strip().lower()

        if q and q not in ("21", "очко", "play", "bj", "blackjack", "game"):
            await tg("answerInlineQuery", inline_query_id=qid,
                     results=[], cache_time=0, is_personal=True)
            return

        pcards, text, rm = new_game()
        ps = score(pcards)

        await tg("answerInlineQuery",
                 inline_query_id=qid,
                 results=[{
                     "type": "article",
                     "id": "21game",
                     "title": "🎴 Играть в 21",
                     "description": f"{fmt(pcards)} = {ps} очков",
                     "input_message_content": {
                         "message_text": text,
                         "parse_mode": "Markdown"
                     },
                     "reply_markup": rm
                 }],
                 cache_time=0,
                 is_personal=True)
        return

    # ── Callback query ────────────────────────────────────────
    if "callback_query" in data:
        cq = data["callback_query"]
        cqid = cq["id"]
        cb = cq.get("data", "")
        msg = cq.get("message") or {}
        cid = msg.get("chat", {}).get("id")
        mid = msg.get("message_id")
        imid = cq.get("inline_message_id")

        # Обычное сообщение или сообщение, отправленное через inline-режим
        if imid:
            target = {"inline_message_id": imid}
        elif cid and mid:
            target = {"chat_id": cid, "message_id": mid}
        else:
            await tg("answerCallbackQuery", callback_query_id=cqid)
            return

        try:
            # ── New game ────────────────────────────────────────
            if cb == "new":
                _, text, rm = new_game()

            # ── Hit ─────────────────────────────────────────────
            elif cb.startswith("h:"):
                _, state = cb.split(":", 1)
                pcards, dcards = dec(state)
                pcards = pcards + draw(1)
                ps = score(pcards)
                if ps == 21:
                    dcards = dealer_draws(dcards)
                text, rm = game_message(pcards, dcards,
                                        "end" if ps >= 21 else "play")

            # ── Stand ───────────────────────────────────────────
            elif cb.startswith("s:"):
                _, state = cb.split(":", 1)
                pcards, dcards = dec(state)
                dcards = dealer_draws(dcards)
                text, rm = game_message(pcards, dcards, "end")

            else:
                await tg("answerCallbackQuery", callback_query_id=cqid)
                return

            await tg("editMessageText", text=text, parse_mode="Markdown",
                     reply_markup=rm, **target)

        except Exception as exc:
            logger.exception("Callback error: %s", exc)

        await tg("answerCallbackQuery", callback_query_id=cqid)

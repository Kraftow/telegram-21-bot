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
    await set_menu()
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
    async with httpx.AsyncClient() as client:
        resp = await client.post(f"{BASE_URL}/{method}", json=kw, timeout=10)
    return resp.json()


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
        dcards += draw(1)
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
    result = await tg("setWebhook", url=external + "/webhook")
    return JSONResponse(result)


@app.get("/webhook")
async def webhook_get():
    return JSONResponse({"ok": True})

@app.post("/webhook")
async def webhook(request: Request):
    data = await request.json()

    # ── Message ──────────────────────────────────────────────
    if "message" in data:
        msg = data["message"]
        cid = msg["chat"]["id"]
        text = msg.get("text", "").strip().lower()

        if text in ("/play", "/newgame", "play", "newgame"):
            pcards = draw(2)
            dcards = draw(2)
            ps = score(pcards)
            game_text, rm = game_message(pcards, dcards,
                                         "end" if ps == 21 else "play")
            await tg("sendMessage", chat_id=cid, text=game_text,
                     parse_mode="Markdown", reply_markup=rm)
        elif text == "/help":
            await tg("sendMessage", chat_id=cid,
                     text="🎴 *Игра в 21*\n\nНажмите 🃏 Взять, чтобы взять карту, или ✋ Хватит, чтобы остановиться.\nЦель — набрать больше дилера, но не более 21.",
                     parse_mode="Markdown")

        return JSONResponse({"ok": True})

    # ── Inline query ──────────────────────────────────────────
    if "inline_query" in data:
        iq = data["inline_query"]
        qid = iq["id"]
        q = iq.get("query", "").strip().lower()

        if q and q not in ("21", "очко", "play", "bj", "blackjack", "game"):
            return JSONResponse({"ok": True})

        pcards = draw(2)
        dcards = draw(2)
        ps = score(pcards)

        text, rm = game_message(pcards, dcards,
                                "end" if ps == 21 else "play")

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
        return JSONResponse({"ok": True})

    # ── Callback query ────────────────────────────────────────
    if "callback_query" in data:
        cq = data["callback_query"]
        cqid = cq["id"]
        cb = cq["data"]
        msg = cq.get("message") or {}
        cid = msg.get("chat", {}).get("id")
        mid = msg.get("message_id")

        if not cid or not mid:
            await tg("answerCallbackQuery", callback_query_id=cqid)
            return JSONResponse({"ok": True})

        try:
            # ── New game ────────────────────────────────────────
            if cb == "new":
                pcards = draw(2)
                dcards = draw(2)
                text, rm = game_message(pcards, dcards, "play")
                await tg("editMessageText",
                         chat_id=cid, message_id=mid,
                         text=text, parse_mode="Markdown", reply_markup=rm)

            # ── Hit ─────────────────────────────────────────────
            elif cb.startswith("h:"):
                _, state = cb.split(":", 1)
                pcards, dcards = dec(state)
                pcards += draw(1)
                ps = score(pcards)
                text, rm = game_message(pcards, dcards,
                                        "end" if ps >= 21 else "play")
                await tg("editMessageText",
                         chat_id=cid, message_id=mid,
                         text=text, parse_mode="Markdown", reply_markup=rm)

            # ── Stand ───────────────────────────────────────────
            elif cb.startswith("s:"):
                _, state = cb.split(":", 1)
                pcards, dcards = dec(state)
                dcards = dealer_draws(dcards)
                text, rm = game_message(pcards, dcards, "end")
                await tg("editMessageText",
                         chat_id=cid, message_id=mid,
                         text=text, parse_mode="Markdown", reply_markup=rm)

        except Exception as exc:
            logger.error("Callback error: %s", exc)

        await tg("answerCallbackQuery", callback_query_id=cqid)
        return JSONResponse({"ok": True})

    return JSONResponse({"ok": True})
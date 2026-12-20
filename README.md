# ASTER AI SIGNAL — Bot + Website (free, runs by itself)

GitHub Actions runs the bot every hour → saves `docs/signals.json` → GitHub Pages shows it on your website.
Signals also go to Telegram (use a Telegram **Channel** so the public can join).

## Files (upload keeping these paths)
- `bot.py`, `requirements.txt`
- `.github/workflows/signals.yml`
- `docs/index.html`, `docs/signals.json`

## Setup on phone (~15 min)
1. **Telegram bot**: @BotFather → /newbot → copy TOKEN.
2. **Telegram channel** (public viewers): create a Channel, set a public link (t.me/yourname), add your bot as **Admin**.
   Chat id = `@yourname`.  (For private use, run mode `chatid` instead.)
3. **GitHub**: new repository `aster-ai-signal` → **Public** (free Pages needs public).
   Add file → Create new file → type the full path (e.g. `docs/index.html`) → paste → Commit. Repeat for all 5 files.
4. **Secrets**: Settings → Secrets and variables → Actions:
   `TELEGRAM_TOKEN`, `TELEGRAM_CHAT_ID`, optional `ANTHROPIC_API_KEY`.
   (Secrets stay hidden even in a public repo.)
5. **Website**: Settings → Pages → Source: *Deploy from a branch* → Branch `main`, folder `/docs` → Save.
   Your site: `https://YOURNAME.github.io/aster-ai-signal/`
6. **Test**: Actions → ASTER Signal Bot → Run workflow → `test`, then `backtest`, then `scan`.
7. In `docs/index.html` replace `https://t.me/YOUR_CHANNEL` with your channel link (shows the Join button).
8. **Own domain** (optional): buy e.g. asteraisignal.com → Settings → Pages → Custom domain.

## Important
- The site shows REAL tracked results (TP/SL of signals actually issued), not backtests. Don't edit them.
- Public repo + scheduled runs: GitHub may pause schedules after 60 days without activity. The bot's own commits normally count; check the Actions tab monthly.
- Offering signals publicly may need a licence in some countries. Keep the disclaimer, never promise profit, don't take client money.
- Data = Yahoo Finance (delayed, differs from brokers). Not investment advice.

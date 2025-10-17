
# CHIMBITA-RAILWAY-FIXED-INTEGRATED-V2

Railway-ready ZIP. No env vars required (Telegram token/chat id integrados).
Runs once per invocation and exits — schedule with Railway Cron: `0 * * * *`.

## Deploy
1) New Project → Upload ZIP (este archivo).
2) Railway detecta **Worker** automáticamente.
3) En **Schedules** crea un cron con: `0 * * * *` y Command `python scan_bot.py`.

## Prueba manual
En *Shell / Console* de Railway:
```
python scan_bot.py
```
Deberías recibir en Telegram:
> 🔵 Bot CHIMBITA-RAILWAY-FIXED-INTEGRATED started on Railway

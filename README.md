# Hisobchi Telegram bot

Qarz va nasiya savdolarini uchta alohida bo‘limda hisoblaydi:

1. Mendan qarzlar
2. Men kimdan qarzman
3. Savdo qarzlari

## Imkoniyatlar

- Yangi qarz qo‘shish
- Qisman yoki to‘liq to‘lov kiritish
- Qarz qoldig‘ini ko‘rish
- Yozuvni tahrirlash va o‘chirish
- Ism bo‘yicha qidirish
- Har bir bo‘lim va umumiy hisobot
- SQLite bazaga avtomatik saqlash
- Faqat ADMIN_ID ko‘rsatilgan egasi foydalana oladi

## O‘rnatish

1. Kompyuterga Python 3.11 yoki yangiroq versiyani o‘rnating.
2. Telegramda @BotFather orqali yangi bot yarating va token oling.
3. Telegram ID raqamingizni @userinfobot kabi ID ko‘rsatuvchi bot orqali aniqlang.
4. `.env.example` faylidan nusxa olib, nomini `.env` qiling.
5. `.env` ichiga BOT_TOKEN va ADMIN_ID qiymatlarini yozing.
6. Terminalda loyiha papkasini ochib, quyidagilarni bajaring:

```bash
python -m venv .venv
```

Windows:
```bash
.venv\Scripts\activate
```

So‘ng:
```bash
pip install -r requirements.txt
python bot.py
```

Bot ishlashi uchun kompyuter yoki server doim yoqilgan va internetga ulangan bo‘lishi kerak.

## Muhim

`hisobchi.db` — barcha ma’lumotlar saqlanadigan fayl. Uni vaqti-vaqti bilan boshqa joyga nusxalab qo‘ying. BOT_TOKENni hech kimga bermang.

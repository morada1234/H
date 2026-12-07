# Quran Shorts
1. ارفع كل الملفات إلى مستودع GitHub (بما فيها مجلد .github).
2. أضف الأسرار في Settings > Secrets and variables > Actions:
   YT_CLIENT_ID, YT_CLIENT_SECRET, YT_REFRESH_TOKEN, GEMINI_API_KEY, PIXABAY_API_KEY,
   TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID, QF_CLIENT_ID, QF_CLIENT_SECRET
3. YT_REFRESH_TOKEN: افتح رابط الموافقة، ضع رابط localhost الناتج في Secret باسم YT_AUTH_CODE، شغّل "YouTube Auth"، ثم احفظ الرمز الواصل في Telegram واحذف YT_AUTH_CODE.
4. شغّل Actions بوضع candidates، شاهد المقاطع، وضع المقبولة في Variable باسم BG_IDS (مفصولة بفواصل).
5. شغّل preview وراجع الفيديو في Telegram: النص، التشكيل، المزامنة.
6. شغّل publish (الرفع خاص افتراضياً). بعد التأكد: PRIVACY=public و AUTO_PUBLISH=true.

متغيرات اختيارية: RECITER_ID (الافتراضي 7، مشاري العفاسي)، GEMINI_MODEL.
الجدولة: 3 شورتات وفيديو سورة كاملة يومياً.
بعد المقاطع المختارة ينتقل النظام تلقائياً إلى بقية المصحف بالترتيب (planner.py). السور الطويلة جداً تُقسم أجزاء في الفيديو.

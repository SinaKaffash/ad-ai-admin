# Telegram tariff message format

This document is a layout reference only. It is never parsed or sent to a customer.
All values in a live message are rendered from active, published database records.

```text
⚜️ تعرفه پکیج «{package_name}» ⚜️

کانال‌های پکیج:
🔻 {channel_name} — @{telegram_username_if_published}
  اعضای ثبت‌شده: {subscriber_count_if_published}
  • {placement_name}: {published_price}

مجموع تعرفه پکیج:
• مجموع {shared_plan_code}: {sum_of_all_member_published_prices}

برای بررسی ظرفیت، تاریخ و ساعت مدنظرتان را بفرمایید.
```

The renderer omits unavailable optional fields, never invents discounts or contact details,
and omits a package total unless every active member has the same published plan code in one currency.
